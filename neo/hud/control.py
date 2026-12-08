"""The control centre behind the dashboard's second page: approvals, the task timeline, the memory manager, notifications, models, a
read-only view of permissions, and the camera and recording lights. Everything here is plain data, so it is tested without a browser."""

import time
from pathlib import Path

from neo.hud.models import ModelError, OllamaModels


class ControlError(Exception):
    """A readable reason an action from the dashboard was refused."""


class ControlCentre:
    def __init__(self, tasks, memory, notifications, approvals, indicators: dict, registry, settings, tools, models: OllamaModels, llm=None, orchestrator=None,
                 audit=None, clock=time.time):
        self.tasks, self.memory, self.notifications, self.approvals = tasks, memory, notifications, approvals
        self.indicators, self.registry, self.settings, self.tools, self.models = indicators, registry, settings, tools, models
        self.llm, self.orchestrator, self.audit, self.clock = llm, orchestrator, audit, clock

    def _log(self, event: str, **data) -> None:
        if self.audit:
            self.audit.record(event, source="dashboard", **data)

    # ---- the lights and the top line ----------------------------------------------------------------------------------------------------
    def overview(self) -> dict:
        orch = self.orchestrator
        return {
            "indicators": {"camera": bool(self.indicators.get("camera")), "recording": bool(self.indicators.get("recording")),
                           "dry_run": bool(getattr(orch, "dry_run", False)), "stood_down": bool(getattr(self.registry, "stood_down", False))},
            "pending_approvals": len(self.approvals.pending()), "unread": self.notifications.unread_count(),
            "approvals_by_button": bool(getattr(self.settings, "hud_approvals", False)),
            "running": [n for n in self.registry.running()] if self.registry else [],
        }

    # ---- tasks ----------------------------------------------------------------------------------------------------------------------
    def timeline(self, limit: int = 40) -> list[dict]:
        now = self.clock()
        out = []
        for t in reversed(self.tasks.all()[-limit:]):
            end = t.updated if t.finished else now
            out.append({"id": t.id, "goal": t.goal[:120], "status": t.status, "agent": t.agent, "kind": t.kind, "parent": t.parent, "attempts": t.attempts,
                        "seconds": round(max(0.0, end - t.created), 1), "started": t.created, "error": t.error[:160],
                        "notes": [h.get("note", "") for h in t.history[-3:]]})
        return out

    # ---- memory ---------------------------------------------------------------------------------------------------------------------
    def memories(self, kind: str = "", query: str = "") -> dict:
        store = self.memory.store
        items = store.all(kind or None, include_inactive=True)
        if query.strip():
            q = query.lower()
            items = [i for i in items if q in i.text.lower()]
        rows = [{"id": i.id, "kind": i.kind, "text": i.text, "importance": round(i.importance, 2), "project": i.project, "source": i.source, "uses": i.uses,
                 "state": "replaced" if i.superseded_by else "set aside" if i.disabled else "faded" if store.faded(i) else "active"} for i in items[-200:]]
        stats = store.stats()
        return {"items": list(reversed(rows)), "stats": stats, "locked": bool(getattr(store, "locked", False)),
                "encrypted": bool(getattr(getattr(store, "cipher", None), "encrypt_on_write", False)),
                "conflict": ({"key": store.pending_conflict.key, "old": getattr(store.get(store.pending_conflict.old_id), "text", ""),
                              "new": getattr(store.get(store.pending_conflict.new_id), "text", "")} if store.pending_conflict else None)}

    def memory_edit(self, memory_id: str, text: str) -> dict:
        item = self.memory.store.get(memory_id)
        if item is None:
            raise ControlError("that memory no longer exists")
        if getattr(self.memory.store, "locked", False):
            raise ControlError("the memory is locked (its key is missing), so nothing can be changed")
        try:
            self.memory.edit(item, text)
        except ValueError as exc:
            raise ControlError(str(exc)) from exc
        self._log("dashboard_memory_edit", id=memory_id)
        return {"ok": True}

    def memory_delete(self, memory_id: str) -> dict:
        item = self.memory.store.get(memory_id)
        if item is None:
            raise ControlError("that memory no longer exists")
        if getattr(self.memory.store, "locked", False):
            raise ControlError("the memory is locked (its key is missing), so nothing can be changed")
        self.memory.delete(item)
        self._log("dashboard_memory_delete", id=memory_id, kind=item.kind)
        return {"ok": True}

    def memory_answer(self, which: str) -> dict:
        said = self.memory.answer_conflict(which if which in ("old", "new", "both", "neither") else "")
        if said is None:
            raise ControlError("there is no question waiting, or that answer is not one of old, new, both, neither")
        self._log("dashboard_memory_conflict", answer=which)
        return {"ok": True, "said": said}

    # ---- models ---------------------------------------------------------------------------------------------------------------------
    def model_view(self) -> dict:
        try:
            installed, reachable = self.models.installed(), True
        except ModelError:
            installed, reachable = [], False
        return {"reachable": reachable, "installed": installed, "loaded": self.models.loaded() if reachable else [],
                "chat": getattr(self.llm, "model", self.settings.ollama_model), "vision": self.settings.vision_model,
                "note": "Switching uses models already installed. Downloading or deleting models is not done from here."}

    def set_model(self, role: str, name: str) -> dict:
        if role not in ("chat", "vision"):
            raise ControlError("the role must be chat or vision")
        try:
            names = {m["name"] for m in self.models.installed()}
        except ModelError as exc:
            raise ControlError(str(exc)) from exc
        if name not in names:
            raise ControlError(f"{name} is not installed")
        if role == "chat":
            if self.llm is not None:
                self.llm.model = name
            self.settings.ollama_model = name
            self.settings.save_overrides(ollama_model=name)
        else:
            self.settings.vision_model = name
            self.settings.save_overrides(vision_model=name)
        self._log("dashboard_model_switch", role=role, model=name)
        return {"ok": True}

    # ---- permissions (read-only) ----------------------------------------------------------------------------------------------------------
    def permissions(self) -> dict:
        tiers: dict[str, list[str]] = {"low": [], "medium": [], "high": []}
        for t in self.tools.all():
            tiers.setdefault(t.risk, []).append(t.name)
        s = self.settings
        return {"read_only": True, "folders": [str(p) for p in s.allowed_roots], "read": [str(p) for p in getattr(s, "read_roots", [])],
                "secrets": len(getattr(s, "secret_paths", [])), "apps": sorted(s.apps), "sites": len(s.sites), "ui_apps": sorted(s.ui_apps),
                "apis": sorted(s.apis), "tiers": {k: sorted(v) for k, v in tiers.items()},
                "never": ["send email", "push code", "trade or pay", "change its own code or limits", "raise its own Windows rights"],
                "how_to_change": "These limits are in neo/config.py and cannot be changed from here or by NEO."}

    # ---- what NEO sent out, what it proved, what it notices, what it learned, away mode (the dashboard's insight cards) ------------------
    def insights(self) -> dict:
        orch = self.orchestrator
        out: dict = {}
        ledger = getattr(orch, "ledger", None)
        if ledger is not None:
            entries = [e for e in ledger.entries() if e.get("kind") != "dns" or not e.get("local")]
            outside = [e for e in entries if not e.get("local")]
            hosts: dict[str, int] = {}
            for e in outside:
                hosts[e["host"]] = hosts.get(e["host"], 0) + 1
            out["ledger"] = {"outside": len(outside), "local": len(entries) - len(outside), "blocked": sum(1 for e in outside if e.get("blocked")),
                             "hosts": sorted(([h, n] for h, n in hosts.items()), key=lambda x: -x[1])[:8]}
        proof = getattr(orch, "last_proof", None)
        if proof:
            out["proof"] = {"tool": proof.get("tool", ""), "at": proof.get("at", ""), "verified": proof.get("verified"),
                            "evidence": str(proof.get("evidence") or "")[:200]}
        signals = getattr(orch, "signals", None)
        if signals is not None:
            out["signals"] = {"window": bool(signals.is_on("window")), "files": bool(signals.is_on("files"))}
        adapter = getattr(orch, "pronunciation", None)
        if adapter is not None:
            out["corrections"] = [{"n": n, "heard": heard, "meant": e.get("to", ""), "status": e.get("status", ""), "count": e.get("count", 0)}
                                  for n, (heard, e) in enumerate(adapter.numbered(), 1)][:12]
        away = getattr(orch, "away", None)
        if away is not None:
            report = away.last_report
            out["away"] = {"active": bool(away.active), "since": away.started.strftime("%H:%M") if away.active and away.started else "",
                           "watch": away.watched, "noted": len(away.events) if away.active else 0,
                           "last": report.display().splitlines()[:12] if report is not None and not away.active else []}
        cipher = getattr(getattr(self.memory, "store", None), "cipher", None)
        out["encrypted"] = bool(getattr(cipher, "encrypt_on_write", False))
        out["dry_run"] = bool(getattr(orch, "dry_run", False))
        return out

    def set_signal(self, name: str, on: bool) -> dict:
        signals = getattr(self.orchestrator, "signals", None)
        if signals is None or name not in ("window", "files"):
            raise ControlError("that switch is not available")
        signals.set(name, bool(on))
        self._log("dashboard_signal_switch", signal=name, on=bool(on))
        return {"ok": True}

    def set_away(self, on: bool, watch: str = "") -> dict:
        away = getattr(self.orchestrator, "away", None)
        if away is None:
            raise ControlError("away mode is not available")
        if on:
            said = away.start(str(watch or "")[:60])
            self._log("dashboard_away", on=True)
            return {"ok": True, "said": said}
        report = away.stop()
        self._log("dashboard_away", on=False)
        return {"ok": True, "summary": report.display() if report is not None else "Away mode was off."}

    def correction(self, number: int, action: str) -> dict:
        adapter = getattr(self.orchestrator, "pronunciation", None)
        heard = adapter.by_number(int(number)) if adapter is not None else None
        if heard is None or action not in ("accept", "forget"):
            raise ControlError("there is no such correction")
        if action == "accept":
            adapter.accept(heard)
        else:
            adapter.forget(heard)
        self._log("dashboard_correction", action=action, heard=heard)
        return {"ok": True}

    # ---- the big red button ---------------------------------------------------------------------------------------------------------------
    def stand_down(self) -> dict:
        denied = self.approvals.cancel_all("stand down")
        stopped = self.registry.stand_down() if self.registry else []
        self._log("dashboard_stand_down", stopped=len(stopped), approvals=denied)
        return {"ok": True, "stopped": stopped, "approvals_denied": denied}

    def resume(self) -> dict:
        if self.registry:
            self.registry.resume()
        self._log("dashboard_resume")
        return {"ok": True}

    def voices(self) -> dict:
        from neo.voice.voices import VOICES
        current = self.settings.kokoro_voice if self.settings.tts_engine == "kokoro" else (self.settings.tts_voice_hint or self.settings.tts_engine)
        return {
            "engine": self.settings.tts_engine,
            "current": current,
            "options": [{"key": v.key, "label": v.label, "voice_id": v.voice_id, "engine": v.engine} for v in VOICES],
        }

    def set_voice(self, key: str) -> dict:
        from neo.voice.voices import find_voice, settings_for
        prof = find_voice(key)
        if prof is None:
            raise ControlError(f"unknown voice '{key}'")
        updates = settings_for(prof)
        for k, v in updates.items():
            setattr(self.settings, k, v)
        self.settings.save_overrides(**updates)
        self._log("dashboard_voice_set", voice=prof.key, engine=prof.engine)
        return {"ok": True, "voice": prof.label}
