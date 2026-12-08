"""Away mode: "I'm stepping away, keep an eye on my laptop" ... "I'm back, what did I miss?"

While the owner is away NEO samples the machine every 30 seconds and keeps a short list of what happened: battery plugged in or
out and running low, the processor busy for a while (and which program), downloads that finished, apps that were opened or
closed, the network dropping or coming back, and a program the owner asked about ("tell me when the build finishes") ending.
On return (or the owner's next request) it gives one summary, and the files that changed in Desktop, Documents and Downloads.

Everything here only looks: nothing is changed, nothing leaves the laptop. The summary goes to the screen, the voice, the audit
log and the day journal. The probe is a parameter, so tests drive it without touching the real machine.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

TEMP_SUFFIXES = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")
# Background programs that come and go all the time: never worth a line in the summary.
NOISE = {"svchost.exe", "conhost.exe", "runtimebroker.exe", "backgroundtaskhost.exe", "dllhost.exe", "searchprotocolhost.exe",
         "searchfilterhost.exe", "wmiprvse.exe", "audiodg.exe", "taskhostw.exe", "smartscreen.exe", "sihost.exe", "ctfmon.exe",
         "msedgewebview2.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "python.exe", "pythonw.exe", "git.exe", "node.exe",
         "wudfhost.exe", "consent.exe", "werfault.exe", "mpcmdrun.exe", "msmpeng.exe", "compattelrunner.exe", "trustedinstaller.exe",
         "tiworker.exe", "searchindexer.exe", "system", "registry", "idle", "nvcontainer.exe", "ollama.exe", "ollama_llama_server.exe",
         "crashpad_handler.exe", "rg.exe", "openconsole.exe", "windowsterminal.exe", "code.exe", "chrome.exe", "msedge.exe", "firefox.exe",
         "textinputhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe", "lockapp.exe", "useroobebroker.exe"}
CPU_BUSY = 85.0


@dataclass
class Event:
    at: datetime
    kind: str          # battery, cpu, download, app, network, watch
    text: str


class RealProbe:
    """Reads the machine with psutil. Each method is cheap and never raises."""

    def __init__(self, downloads: Path | None = None):
        self.downloads_dir = downloads or Path.home() / "Downloads"
        self._psutil = None
        try:
            import psutil
            self._psutil = psutil
            psutil.cpu_percent(None)                      # the first reading is always 0: prime it
        except Exception:
            pass

    def battery(self) -> tuple[int, bool] | None:
        try:
            b = self._psutil.sensors_battery()
            return (int(b.percent), bool(b.power_plugged)) if b else None
        except Exception:
            return None

    def cpu(self) -> tuple[float, str]:
        try:
            ps = self._psutil
            total = ps.cpu_percent(None)
            top = ""
            if total >= CPU_BUSY:
                procs = [(p.info.get("cpu_percent") or 0, p.info.get("name") or "") for p in ps.process_iter(["name", "cpu_percent"])]
                procs = [p for p in procs if p[1].lower() not in ("system idle process", "idle")]
                top = max(procs)[1] if procs else ""
            return total, top
        except Exception:
            return 0.0, ""

    def processes(self) -> set[str]:
        try:
            me = os.environ.get("USERNAME", "").lower()
            names = set()
            for p in self._psutil.process_iter(["name", "username"]):
                user = (p.info.get("username") or "").lower()
                if me and not user.endswith(me):
                    continue
                names.add((p.info.get("name") or "").lower())
            return {n for n in names if n and n not in NOISE}
        except Exception:
            return set()

    def downloads(self) -> dict[str, int]:
        try:
            return {e.name: e.stat().st_size for e in os.scandir(self.downloads_dir) if e.is_file()}
        except OSError:
            return {}

    def network_up(self) -> bool | None:
        try:
            stats, addrs = self._psutil.net_if_stats(), self._psutil.net_if_addrs()
            for name, st in stats.items():
                if not st.isup or "loopback" in name.lower():
                    continue
                for a in addrs.get(name, []):
                    if getattr(a, "family", None) == 2 and a.address and not a.address.startswith(("127.", "169.254.")):
                        return True
            return False
        except Exception:
            return None

    def running(self, name: str) -> bool:
        """Is a program called `name` running? Matched on the program's name, or (for "the build", "npm") its command line."""
        key = name.lower().strip().removesuffix(".exe")
        try:
            for p in self._psutil.process_iter(["name", "cmdline"]):
                if p.pid == os.getpid():
                    continue
                pname = (p.info.get("name") or "").lower().removesuffix(".exe")
                cmd = " ".join(p.info.get("cmdline") or []).lower()
                if pname == key or (len(key) >= 3 and all(word in cmd for word in key.split())):
                    return True
            return False
        except Exception:
            return False


def _clock(at: datetime) -> str:
    return at.strftime("%I:%M %p").lstrip("0")


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"


def changed_files(folders: list[Path], since: float, skip: list[Path], limit: int = 4000) -> list[Path]:
    """Files under the folders (two levels deep) changed after `since`. NEO's own data and logs are skipped."""
    found, seen = [], 0
    skip_text = [str(s).lower() for s in skip]
    for folder in folders:
        stack = [(Path(folder), 0)]
        while stack and seen < limit:
            here, depth = stack.pop()
            try:
                entries = list(os.scandir(here))
            except OSError:
                continue
            for e in entries:
                seen += 1
                low = e.path.lower()
                if e.name.startswith((".", "~$")) or any(low.startswith(s) for s in skip_text) or "__pycache__" in low:
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if depth < 2 and e.name.lower() not in ("node_modules", "venv", ".venv", ".git"):
                            stack.append((Path(e.path), depth + 1))
                    elif e.stat().st_mtime > since:
                        found.append(Path(e.path))
                except OSError:
                    continue
    return sorted(found, key=lambda p: -p.stat().st_mtime if p.exists() else 0)


@dataclass
class AwayReport:
    started: datetime
    ended: datetime
    events: list[Event]
    files: list[Path] = field(default_factory=list)
    watched: str = ""
    reminders: list[str] = field(default_factory=list)          # "remind me when I get back to call mom"

    @property
    def minutes(self) -> int:
        return max(0, round((self.ended - self.started).total_seconds() / 60))

    def display(self) -> str:
        lines = [f"You asked me to remind you: {r}" for r in self.reminders]
        lines.append(f"While you were away ({self.minutes} min, {_clock(self.started)} to {_clock(self.ended)}):")
        for e in self.events:
            lines.append(f"- {_clock(e.at)}  {e.text}")
        if self.files:
            names = ", ".join(p.name for p in self.files[:6]) + (f" and {len(self.files) - 6} more" if len(self.files) > 6 else "")
            lines.append(f"- Files changed: {len(self.files)} ({names})")
        if len(lines) == 1 + len(self.reminders):
            lines.append("- Nothing notable happened.")
        return "\n".join(lines)

    def speech(self) -> str:
        remind = "".join(f" You asked me to remind you to {r}." for r in self.reminders)
        if not self.events and not self.files:
            return f"Welcome back.{remind} You were away {self.minutes} minutes, and nothing notable happened."
        important = sorted(self.events, key=lambda e: {"watch": 0, "battery": 1, "network": 2, "download": 3, "cpu": 4, "app": 5}.get(e.kind, 9))
        said = "; ".join(e.text for e in important[:3])
        more = len(self.events) - 3
        tail = f", and {more} more thing{'s' if more != 1 else ''}" if more > 0 else ""
        files = f" {len(self.files)} file{'s' if len(self.files) != 1 else ''} changed." if self.files else ""
        happened = f" In {self.minutes} minutes: {said}{tail}.{files}" if self.events else f" In {self.minutes} minutes:{files}"
        return f"Welcome back.{remind}{happened} The full list is on your screen."


class AwayWatch:
    def __init__(self, probe=None, folders: list[Path] | None = None, skip: list[Path] | None = None, interval: float = 30.0,
                 now: Callable[[], datetime] = datetime.now, audit=None, journal=None):
        self.probe = probe if probe is not None else RealProbe()
        # an empty list watches nothing: falling back to the home folders would look outside the folders the owner allowed
        self.folders = folders if folders is not None else [Path.home() / d for d in ("Desktop", "Documents", "Downloads")]
        self.skip = skip or []
        self.interval, self.now, self.audit, self.journal = interval, now, audit, journal
        self.active = False
        self.started: datetime | None = None
        self.watched = ""
        self.events: list[Event] = []
        self.reminders: list[str] = []          # said back on return: "remind me when I get back to call mom"
        self.last_report: AwayReport | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict = {}

    # ---- control ------------------------------------------------------------------------------------------------------------
    def start(self, watch: str = "", background: bool = True) -> str:
        with self._lock:
            if self.active:
                if watch:
                    self.watched = watch
                return "I'm already keeping an eye on things" + (f", and now on {watch} too." if watch else ".")
            self.active, self.started, self.watched, self.events = True, self.now(), watch.strip(), []
            self._state = {"battery": self.probe.battery(), "procs": self.probe.processes(), "downloads": self.probe.downloads(),
                           "pending": {}, "network": self.probe.network_up(), "busy": 0, "cpu_said": 0.0, "low_said": set(),
                           "watch_seen": bool(self.watched) and self.probe.running(self.watched), "started_ts": time.time()}
        if self.audit:
            self.audit.record("away_start", watch=self.watched)
        if background:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="neo-away", daemon=True)
            self._thread.start()
        watching = f" I'll also tell you when {self.watched} finishes." if self.watched else ""
        if self.watched and not self._state["watch_seen"]:
            watching = f" I can't see {self.watched} running right now, so I'll only note if it starts and stops."
        return ("Okay. I'll keep an eye on the laptop while you're away: battery, downloads, apps, the network and busy programs."
                + watching + " Say I'm back when you return.")

    def remind_on_return(self, text: str) -> str:
        """"Remind me when I get back to call mom": kept until the owner is back, and said first then. Starts away mode if it is off."""
        text = " ".join(str(text).split()).strip(" .")[:200]
        if not text:
            return "What should I remind you about when you're back?"
        was_on = self.active
        if not was_on:
            self.start()
        with self._lock:
            self.reminders.append(text)
        if self.audit:
            self.audit.record("away_reminder", text=text)
        return (f"Okay. When you're back, I'll remind you to {text}."
                + ("" if was_on else " I'm keeping an eye on the laptop meanwhile. Say I'm back when you return."))

    def stop(self) -> AwayReport | None:
        with self._lock:
            if not self.active:
                return None
            self.active = False
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self.sample()                                                     # one last look, so nothing in the final seconds is missed
        files = changed_files(self.folders, self._state.get("started_ts", time.time()) - 2.0, self.skip)   # file times can lag the clock
        report = AwayReport(self.started or self.now(), self.now(), list(self.events), files, self.watched, list(self.reminders))
        self.reminders = []
        self.last_report = report
        if self.audit:
            self.audit.record("away_end", minutes=report.minutes, events=[e.text for e in report.events][:30], files=len(files))
        return report

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.sample()
            except Exception as exc:                                     # a bad reading must never kill the watcher
                if self.audit:
                    self.audit.record("away_error", error=str(exc)[:200])

    # ---- one look at the machine ------------------------------------------------------------------------------------------
    def _add(self, kind: str, text: str) -> None:
        self.events.append(Event(self.now(), kind, text))

    def sample(self) -> None:
        st, p = self._state, self.probe
        battery = p.battery()
        if battery and st.get("battery"):
            (pct, plugged), (old_pct, old_plugged) = battery, st["battery"]
            if plugged != old_plugged:
                self._add("battery", f"Charger {'plugged in' if plugged else 'unplugged'} (battery {pct}%)")
            for level in (20, 10):
                if not plugged and pct <= level < old_pct + 1 and level not in st["low_said"]:
                    st["low_said"].add(level)
                    self._add("battery", f"Battery low: {pct}%")
                    break
            if plugged and pct >= 100 > old_pct:
                self._add("battery", "Battery fully charged")
        if battery:
            st["battery"] = battery

        load, top = p.cpu()
        st["busy"] = st["busy"] + 1 if load >= CPU_BUSY else 0
        if st["busy"] == 2 and time.time() - st["cpu_said"] > 600:
            st["cpu_said"] = time.time()
            self._add("cpu", f"Processor busy at {load:.0f}%" + (f", mostly {top}" if top else ""))

        downloads, pending = p.downloads(), st["pending"]
        for name, size in downloads.items():
            if name.lower().endswith(TEMP_SUFFIXES) or name in st["downloads"]:
                continue
            if pending.get(name) == size:                                 # the same size twice: the download has finished
                self._add("download", f"Download finished: {name} ({_size(size)})")
                st["downloads"][name] = size
                pending.pop(name, None)
            else:
                pending[name] = size
        st["downloads"] = {k: v for k, v in st["downloads"].items() if k in downloads}      # deleted files are forgotten
        st["pending"] = {k: v for k, v in pending.items() if k in downloads}

        procs = p.processes()
        opened, closed = sorted(procs - st["procs"])[:5], sorted(st["procs"] - procs)[:5]
        if opened:
            self._add("app", "Started: " + ", ".join(n.removesuffix(".exe") for n in opened))
        if closed:
            self._add("app", "Closed: " + ", ".join(n.removesuffix(".exe") for n in closed))
        st["procs"] = procs

        net = p.network_up()
        if net is not None and st.get("network") is not None and net != st["network"]:
            self._add("network", "Network connected again" if net else "Network dropped")
        if net is not None:
            st["network"] = net

        if self.watched:
            running = p.running(self.watched)
            if running and not st["watch_seen"]:
                st["watch_seen"] = True
                self._add("watch", f"{self.watched} started")
            elif st["watch_seen"] and not running:
                st["watch_seen"] = False
                self._add("watch", f"{self.watched} finished")
