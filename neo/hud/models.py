"""The model manager: which language and vision models are installed and loaded (asked of the local Ollama), and which one NEO uses for
what. Switching between models that are already installed is allowed; downloading or deleting a model is not done from here."""

import json
import urllib.request
from typing import Callable


class ModelError(Exception):
    """A readable reason the model list or switch failed."""


def _get(url: str, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as response:
        return json.load(response)


class OllamaModels:
    def __init__(self, base_url: str, get: Callable[[str], dict] = _get):
        self.base = base_url.replace("//localhost", "//127.0.0.1").rstrip("/")
        self.get = get

    def installed(self) -> list[dict]:
        try:
            data = self.get(self.base + "/api/tags")
        except (OSError, ValueError) as exc:
            raise ModelError("Ollama is not answering") from exc
        out = []
        for m in data.get("models", []) if isinstance(data, dict) else []:
            details = m.get("details") or {}
            out.append({"name": str(m.get("name", "")), "size_gb": round(float(m.get("size", 0)) / 1e9, 2), "params": details.get("parameter_size", ""),
                        "quant": details.get("quantization_level", ""), "family": details.get("family", "")})
        return sorted(out, key=lambda m: m["name"])

    def loaded(self) -> list[dict]:
        try:
            data = self.get(self.base + "/api/ps")
        except (OSError, ValueError):
            return []
        return [{"name": str(m.get("name", "")), "vram_gb": round(float(m.get("size_vram", 0)) / 1e9, 2)} for m in data.get("models", [])] if isinstance(data, dict) else []
