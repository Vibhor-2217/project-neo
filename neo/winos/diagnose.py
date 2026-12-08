"""Finding out why the computer feels wrong, and suggesting what to do. It looks and suggests; it never fixes anything by itself."""

import re
from dataclasses import dataclass

from neo.winos import processes
from neo.winos.settings_ctl import network_status

OK, WARN, BAD, UNKNOWN = "ok", "warn", "bad", "unchecked"     # UNKNOWN: the area could not be read, so nothing is claimed about it


@dataclass
class Finding:
    area: str
    level: str
    text: str
    advice: str = ""


class Diagnoser:
    """`status()` gives the machine health (neo.system_info.Status); `powershell` runs approved templates; the rest can be replaced in tests."""

    def __init__(self, status, powershell=None, network=network_status, top=processes.list_processes):
        self.status, self.powershell, self.network, self.top = status, powershell, network, top

    # ------------------------------------------------------------------ one area at a time
    def disk(self) -> Finding:
        s = self.status()
        if s.disk_percent is None:
            return Finding("disk", OK, "I couldn't read the disk.")
        free = f"{s.disk_free_gb:.0f} GB free ({s.disk_percent:.0f}% used)"
        if s.disk_percent >= 95:
            return Finding("disk", BAD, f"The system drive is almost full: {free}.",
                           "Empty the Recycle Bin, clear Downloads, or uninstall programs you don't use. Say: organise my downloads.")
        if s.disk_percent >= 85:
            return Finding("disk", WARN, f"The system drive is getting full: {free}.", "Clear what you don't need from Downloads soon.")
        return Finding("disk", OK, f"The system drive is fine: {free}.")

    def memory_and_cpu(self) -> Finding:
        s = self.status()
        busiest = processes.group_by_name(self.top("memory", 25, 0.2))[:3]
        names = ", ".join(f"{name.removesuffix('.exe')} ({mem / 1024:.1f} GB)" for name, _, _, mem in busiest)
        if s.memory_percent is not None and s.memory_percent >= 90:
            return Finding("memory", BAD, f"Memory is {s.memory_percent:.0f}% used. Biggest users: {names}.",
                           "Close what you are not using, starting with the first one listed.")
        if s.memory_percent is not None and s.memory_percent >= 80:
            return Finding("memory", WARN, f"Memory is {s.memory_percent:.0f}% used. Biggest users: {names}.", "Close a few tabs or programs if it feels slow.")
        return Finding("memory", OK, f"Memory is fine ({s.memory_percent:.0f}% used)." if s.memory_percent is not None else "Memory is fine.")

    def network_check(self) -> Finding:
        n = self.network()
        if not n.adapters:
            return Finding("network", BAD, "You are not connected to any network.", "Check that Wi-Fi is on, or plug in the cable. Say: network status.")
        if not n.online:
            reason = "names resolve but nothing connects" if n.dns_ok else "the internet does not answer"
            return Finding("network", BAD, f"You are on a network but {reason}.",
                           "Restart the router, then say: flush the DNS cache (I will ask you to confirm).")
        if n.latency_ms and n.latency_ms > 300:
            return Finding("network", WARN, f"The connection works but is slow ({n.latency_ms:.0f} ms).", "Move closer to the router or pause big downloads.")
        return Finding("network", OK, n.sentence())

    def battery(self) -> Finding:
        s = self.status()
        if s.battery_percent is None:
            return Finding("battery", OK, "No battery found.")
        if s.battery_percent <= 15 and not s.plugged_in:
            return Finding("battery", BAD, f"The battery is at {s.battery_percent}% and not charging.", "Plug in the charger now.")
        if s.battery_percent <= 30 and not s.plugged_in:
            return Finding("battery", WARN, f"The battery is at {s.battery_percent}%.", "Plug in soon.")
        return Finding("battery", OK, f"The battery is at {s.battery_percent}%{', charging' if s.plugged_in else ''}.")

    def crashes(self, days: int = 3) -> Finding:
        if self.powershell is None:
            return Finding("crashes", UNKNOWN, "I can't read the crash log here.")
        try:
            text = self.powershell.run("recent_app_crashes", days=str(-abs(days)))
        except Exception as exc:
            return Finding("crashes", UNKNOWN, f"I couldn't read the crash log: {exc}",
                           "To let me read it, say: any crashes recently, and approve the check once.")
        apps = re.findall(r"([\w.\-]+\.exe)", text, re.I)
        if not apps:
            return Finding("crashes", OK, f"No program has crashed in the last {days} days.")
        counts: dict[str, int] = {}
        for app in apps:
            counts[app.lower()] = counts.get(app.lower(), 0) + 1
        worst = max(counts, key=counts.get)
        listing = ", ".join(f"{name} x{n}" for name, n in sorted(counts.items(), key=lambda kv: -kv[1])[:4])
        level = BAD if counts[worst] >= 3 else WARN
        return Finding("crashes", level, f"Crashes in the last {days} days: {listing}.",
                       f"Update or reinstall {worst}. If it keeps crashing, check its own support page.")

    # ------------------------------------------------------------------ all of it
    def everything(self) -> list[Finding]:
        return [self.disk(), self.memory_and_cpu(), self.battery(), self.network_check(), self.crashes()]

    @staticmethod
    def recovery_plan(findings: list[Finding]) -> list[str]:
        """Numbered steps, worst problem first. These are suggestions only: NEO does none of them without being asked."""
        order = {BAD: 0, WARN: 1, UNKNOWN: 2, OK: 3}
        steps = [f"{f.area.capitalize()}: {f.advice}" for f in sorted(findings, key=lambda f: order[f.level]) if f.level != OK and f.advice]
        return [f"{i}. {s}" for i, s in enumerate(steps, 1)]

    @staticmethod
    def summary(findings: list[Finding]) -> str:
        problems = [f for f in findings if f.level in (BAD, WARN)]
        unchecked = [f.area for f in findings if f.level == UNKNOWN]
        missed = f" I couldn't check: {', '.join(unchecked)}." if unchecked else ""
        if not problems:
            if unchecked:
                fine = [f.area for f in findings if f.level == OK]
                return (f"No problems found with {', '.join(fine)}." + missed) if fine else missed.strip()
            return "Everything looks healthy: disk, memory, battery, network, and no recent crashes."
        return " ".join(f.text for f in sorted(problems, key=lambda f: f.level != BAD)[:3]) + missed
