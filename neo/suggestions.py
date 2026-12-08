"""The one switch for NEO's own suggestions.

NEO sometimes offers something you did not ask for: "I noticed you often do A, then B. Shall I save that as a routine?" or, after a
note that sounds like a task, "Shall I also put it on your task list?". Offers are only ever questions: nothing happens without your
yes. "Stop making suggestions" turns all of them off in one step; "turn suggestions back on" undoes it. Reminders and timers you set
yourself are not suggestions and are not affected.

Reads and writes: data/suggestions.json ({"on": true | false}). Each change is written to the audit log.
"""

import json
from pathlib import Path


class Suggestions:
    def __init__(self, path: Path | None, audit=None):
        self.path = Path(path) if path else None
        self.audit = audit

    @property
    def on(self) -> bool:
        if self.path is None:
            return True
        try:
            return bool(json.loads(self.path.read_text(encoding="utf-8")).get("on", True))
        except (OSError, ValueError, AttributeError, TypeError):
            return True

    def set_on(self, on: bool) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"on": bool(on)}), encoding="utf-8")
        if self.audit is not None:
            self.audit.record("suggestions_switch", on=bool(on))
