"""What the dashboard's side panels show: machine health, timers, applications, memory, and the briefing strip."""

import re
import time
from pathlib import Path

from neo.services import Services

# Words that move a new-mail announcement to the top of the dashboard's mail list. A plain keyword check, shown as such.
URGENT_MAIL = re.compile(r"\b(urgent|asap|immediately|today|tomorrow|deadline|overdue|interview|offer|invoice|payment|action required|"
                         r"security|password|verify|final notice)\b", re.I)


def build_glance(control, limit: int = 6, clock=time.time) -> dict:
    """The briefing strip: newest fetched facts (news and reference) and announcements waiting to be said (new mail, meetings).

    Read-only and cheap: it looks at what the knowledge store and the live-updates queue already hold and never fetches anything.
    Any part that is missing or fails is simply empty, so the dashboard works the same without mail or knowledge set up."""
    out: dict = {"news": [], "reference": [], "updates": [], "mail": [], "counts": {"news": 0, "reference": 0}}
    orch = getattr(control, "orchestrator", None)
    now = clock()
    try:
        knowledge = getattr(control, "knowledge", None) or getattr(orch, "knowledge", None)
        items = list(getattr(getattr(knowledge, "store", None), "items", None) or [])
        items.sort(key=lambda i: float(getattr(i, "fetched", 0) or 0), reverse=True)
        for item in items:
            kind = "news" if getattr(item, "kind", "") == "news" else "reference"
            out["counts"][kind] += 1
            if len(out[kind]) < limit:
                out[kind].append({"text": str(getattr(item, "text", ""))[:240], "source": str(getattr(item, "source", ""))[:60],
                                  "topic": str(getattr(item, "topic", ""))[:60],
                                  "age_s": max(0, int(now - float(getattr(item, "fetched", 0) or 0)))})
    except Exception:
        out["news"], out["reference"], out["counts"] = [], [], {"news": 0, "reference": 0}
    try:
        live = getattr(control, "live_updates", None) or getattr(orch, "live_updates", None)
        waiting = getattr(live, "updates", None)
        mutex = getattr(waiting, "mutex", None)
        if mutex is not None:
            with mutex:                                        # a peek: the assistant still says (and removes) these itself
                lines = [str(x) for x in list(getattr(waiting, "queue", []))]
        else:
            lines = []
        for line in lines[-limit:]:
            out["updates"].append(line[:240])
            if "email" in line.lower():
                out["mail"].append({"text": line[:240], "priority": "high" if URGENT_MAIL.search(line) else "normal"})
        out["mail"].sort(key=lambda m: m["priority"] != "high")
    except Exception:
        out["updates"], out["mail"] = [], []
    return out


def build_info_provider(services: Services):
    """A function the HUD calls every few seconds. Everything it returns is plain data."""
    settings = services.settings
    scheduler = services.scheduler

    def provide() -> dict:
        status = services.status()
        info = {
            "status": {**{k: v for k, v in status.__dict__.items() if k != "issues"}, "issues": status.issues},
            "applications": {"summary": services.tracker.summary(),
                             "follow_ups": [j["company"] for j in services.tracker.follow_ups_due()[:3]]},
        }
        notes_file = Path(settings.data_dir) / "notes.txt"
        notes = len([l for l in notes_file.read_text(encoding="utf-8").splitlines() if l.strip()]) if notes_file.exists() else 0
        info["memory"] = {"facts": services.facts.count(), "notes": notes}
        if scheduler is not None:
            now = scheduler.clock()
            info["timers"] = [{"label": t.label or t.kind, "seconds_left": max(0, int(t.due - now))} for t in scheduler.pending()]
        return info

    return provide
