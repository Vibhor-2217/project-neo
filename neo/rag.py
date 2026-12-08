"""Phase 1: Local Document RAG ("Second Brain") — 100% on-device, zero network, secret-blocked.

Implements the 2026 production-reference hybrid retrieval pipeline locally:
1. Contextual Chunking: prepends `[Document: <name> | Folder: <parent>]` to each overlapping chunk so isolated
   passages never lose their source identity.
2. Hybrid Retrieval (BM25 + Dense Embeddings via `fastembed` on CPU, zero GPU VRAM):
   - BM25 preserves exact lexical matches (names, numbers, dates, company names, acronyms).
   - Dense embeddings (`BAAI/bge-small-en-v1.5`) capture semantic meaning & paraphrases.
   - Reciprocal Rank Fusion (RRF, k=60) combines both rank lists without score-scale distortion.
   - Gracefully degrades to BM25-only when offline or if the embedding model is not cached.
3. Strict Privacy & Security:
   - Reads ONLY inside `allowed_roots` + `notes.txt`.
   - Runs `secret_sniff.find_secrets` on EVERY file before indexing — files with passwords, tokens or private keys
     are NEVER indexed.
   - Incremental mtime cache stored atomically in `data/rag_index.json` so re-indexing skips unchanged files.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from neo.core.atomic import write_text_atomic
from neo.core.secret_sniff import find_secrets
from neo.documents import TEXT_SUFFIXES, read_document

INDEXABLE = set(TEXT_SUFFIXES) | {".pdf", ".docx"}
MAX_INDEX_BYTES = 2_000_000          # skip huge binaries/logs (> 2 MB) to keep indexing fast
CHUNK_CHARS = 650
CHUNK_OVERLAP = 120
RRF_K = 60
TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def contextual_chunks(path: Path, text: str, chunk_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split `text` into overlapping passages, each prefixed with document + folder context."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    header = f"[Document: {path.name} | Folder: {path.parent.name}] "
    chunks, step = [], max(100, chunk_chars - overlap)
    for start in range(0, len(cleaned), step):
        piece = cleaned[start:start + chunk_chars].strip()
        if piece:
            chunks.append(header + piece)
        if start + chunk_chars >= len(cleaned):
            break
    return chunks[:40]               # cap per document so one giant log never floods the index


@dataclass(frozen=True)
class Hit:
    path: str
    name: str
    snippet: str
    score: float


class LocalRag:
    def __init__(self, index_path: Path, roots: list[Path], extra_files: list[Path] | None = None,
                 embedder: Callable[[list[str]], list[list[float]]] | None = None, use_dense: bool = True):
        self.index_path = Path(index_path)
        self.roots = [Path(r) for r in roots]
        self.extra_files = [Path(f) for f in (extra_files or [])]
        self._custom_embedder = embedder
        self.use_dense = use_dense
        self._dense_model = None
        self._docs: dict[str, dict] = {}       # str(path) -> {"mtime": float, "name": str, "chunks": [str]}
        self._vectors: list[list[float]] | None = None
        self._flat: list[tuple[str, str, str, list[str]]] = []   # (path, name, text, tokens)
        self._load()

    def _load(self) -> None:
        if not self.index_path.is_file():
            return
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("docs"), dict):
                self._docs = data["docs"]
                self._rebuild_flat()
        except Exception:
            self._docs = {}

    def _save(self) -> None:
        write_text_atomic(self.index_path, json.dumps({"docs": self._docs}))

    def _rebuild_flat(self) -> None:
        flat = []
        for path, meta in self._docs.items():
            name = meta.get("name", Path(path).name)
            for chunk in meta.get("chunks", []):
                flat.append((path, name, chunk, _tokens(chunk)))
        self._flat = flat
        self._vectors = None

    def _embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.use_dense or not texts:
            return None
        if self._custom_embedder is not None:
            return self._custom_embedder(texts)
        try:
            if self._dense_model is None:
                from fastembed import TextEmbedding
                self._dense_model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
            return [vec.tolist() for vec in self._dense_model.embed(texts)]
        except Exception:
            return None

    def _iter_files(self, max_files: int = 400) -> list[Path]:
        found, seen = [], set()
        for f in self.extra_files:
            if f.is_file() and str(f).lower() not in seen:
                seen.add(str(f).lower())
                found.append(f)
        for root in self.roots:
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                if len(found) >= max_files:
                    return found
                if not p.is_file() or p.suffix.lower() not in INDEXABLE:
                    continue
                if any(part.startswith(".") or part in ("node_modules", "__pycache__", "archive", ".venv", "venv") for part in p.parts):
                    continue
                key = str(p).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(p)
        return found

    def index(self, max_files: int = 400) -> dict:
        """Incrementally index readable, non-secret files under allowed roots."""
        files = self._iter_files(max_files=max_files)
        live_keys = set()
        added = updated = skipped_secret = skipped_unreadable = 0

        for path in files:
            key = str(path)
            live_keys.add(key)
            try:
                stat = path.stat()
                if stat.st_size == 0 or stat.st_size > MAX_INDEX_BYTES:
                    continue
                mtime = stat.st_mtime
            except OSError:
                continue
            existing = self._docs.get(key)
            if existing and existing.get("mtime") == mtime:
                continue
            try:
                text = read_document(path, max_chars=40_000)
            except Exception:
                skipped_unreadable += 1
                continue
            if find_secrets(str(text), str(path)):
                skipped_secret += 1
                self._docs.pop(key, None)
                continue
            chunks = contextual_chunks(path, str(text))
            if not chunks:
                continue
            if existing:
                updated += 1
            else:
                added += 1
            self._docs[key] = {"mtime": mtime, "name": path.name, "chunks": chunks}

        removed = [k for k in list(self._docs) if k not in live_keys]
        for k in removed:
            del self._docs[k]
        if added or updated or removed:
            self._save()
            self._rebuild_flat()
        return {
            "files": len(self._docs),
            "chunks": len(self._flat),
            "added": added,
            "updated": updated,
            "removed": len(removed),
            "skipped_secret": skipped_secret,
        }

    def _bm25_ranks(self, q_tokens: list[str]) -> list[int]:
        n = len(self._flat)
        if not n or not q_tokens:
            return []
        avg_len = sum(len(item[3]) for item in self._flat) / max(1, n)
        df: Counter = Counter()
        for _, _, _, toks in self._flat:
            for t in set(toks):
                df[t] += 1
        k1, b = 1.5, 0.75
        scores = []
        for idx, (_, _, _, toks) in enumerate(self._flat):
            tf = Counter(toks)
            dl = len(toks)
            score = 0.0
            for t in q_tokens:
                if t not in tf:
                    continue
                idf = math.log((n - df[t] + 0.5) / (df[t] + 0.5) + 1.0)
                score += idf * (tf[t] * (k1 + 1)) / (tf[t] + k1 * (1 - b + b * dl / max(1.0, avg_len)))
            if score > 0:
                scores.append((score, idx))
        scores.sort(key=lambda x: x[0], reverse=True)
        return [idx for _, idx in scores[:30]]

    def _dense_ranks(self, query: str) -> list[int]:
        if not self._flat or not self.use_dense:
            return []
        if self._vectors is None:
            self._vectors = self._embed([item[2] for item in self._flat])
        if not self._vectors:
            return []
        q_vecs = self._embed([query])
        if not q_vecs:
            return []
        qv = q_vecs[0]
        q_norm = math.sqrt(sum(x * x for x in qv)) or 1.0
        scored = []
        for idx, vec in enumerate(self._vectors):
            dot = sum(a * b for a, b in zip(qv, vec))
            v_norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            scored.append((dot / (q_norm * v_norm), idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [idx for _, idx in scored[:30]]

    def search(self, query: str, top_k: int = 4) -> list[Hit]:
        """Hybrid BM25 + Dense Vector retrieval fused with Reciprocal Rank Fusion (k=60)."""
        if not self._flat:
            self.index()
        if not self._flat:
            return []
        q_tokens = _tokens(query)
        bm25 = self._bm25_ranks(q_tokens)
        dense = self._dense_ranks(query)
        rrf: Counter = Counter()
        for rank, idx in enumerate(bm25, 1):
            rrf[idx] += 1.0 / (RRF_K + rank)
        for rank, idx in enumerate(dense, 1):
            rrf[idx] += 1.0 / (RRF_K + rank)
        if not rrf:
            return []
        hits = []
        for idx, score in rrf.most_common(top_k):
            path, name, text, _ = self._flat[idx]
            hits.append(Hit(path=path, name=name, snippet=text, score=round(score, 4)))
        return hits
