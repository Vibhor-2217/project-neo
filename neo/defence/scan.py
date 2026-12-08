"""Suspicious programs and odd network activity. Both are judged by plain rules with a stated reason for each finding, so you can
see *why* something was flagged. A finding is a reason to look, never proof. Nothing is stopped or blocked."""

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

CRITICAL = {  # a Windows program name -> where the real one lives
    "svchost.exe": ("\\windows\\system32\\",), "lsass.exe": ("\\windows\\system32\\",), "csrss.exe": ("\\windows\\system32\\",),
    "winlogon.exe": ("\\windows\\system32\\",), "services.exe": ("\\windows\\system32\\",), "smss.exe": ("\\windows\\system32\\",),
    "wininit.exe": ("\\windows\\system32\\",), "taskhostw.exe": ("\\windows\\system32\\",), "dwm.exe": ("\\windows\\system32\\",),
    "spoolsv.exe": ("\\windows\\system32\\",), "explorer.exe": ("\\windows\\",), "conhost.exe": ("\\windows\\system32\\",),
    "runtimebroker.exe": ("\\windows\\system32\\",), "searchindexer.exe": ("\\windows\\system32\\",),
}
RISKY_DIRS = ("\\appdata\\local\\temp\\", "\\windows\\temp\\", "\\downloads\\", "\\$recycle.bin\\", "\\users\\public\\", "\\appdata\\local\\microsoft\\windows\\inetcache\\")
SCRIPT_HOSTS = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "certutil.exe", "bitsadmin.exe"}
# Strong signs are rarely innocent. Weak ones (a launcher that says "bypass" or "hidden") are common in legitimate tools, so they only count together.
SCRIPT_STRONG = ("-enc ", "-encodedcommand", "frombase64string", "downloadstring", "downloadfile", "mshta http", "regsvr32 /s /n /u /i:http", "certutil -urlcache",
                 "vssadmin delete", "bcdedit /set", "-nop -w hidden", "invoke-webrequest http", "iwr http")
SCRIPT_WEAK = ("invoke-expression", "iex(", "iex ", "-windowstyle hidden", "-w hidden", "bypass")
BAD_PORTS = {4444, 5555, 1337, 31337, 6667, 6697, 9001, 12345, 54321, 8333}
QUIET_LISTENERS = {"system", "svchost.exe", "lsass.exe", "services.exe", "wininit.exe", "spoolsv.exe", "System Idle Process", "ollama.exe", "python.exe", "code.exe", "chrome.exe", "msedge.exe"}


@dataclass
class Finding:
    subject: str
    score: int
    reasons: list[str] = field(default_factory=list)

    @property
    def level(self) -> str:
        return "high" if self.score >= 5 else "medium" if self.score >= 3 else "low"

    def line(self) -> str:
        return f"[{self.level}] {self.subject}: " + "; ".join(self.reasons)


def entropy(text: str) -> float:
    if not text:
        return 0.0
    return -sum((text.count(c) / len(text)) * math.log2(text.count(c) / len(text)) for c in set(text))


# ---- programs ------------------------------------------------------------------------------------------------------------------------

def assess_process(name: str, exe: str, cmdline: str = "") -> Finding | None:
    """Judge one running program from its name, where it lives, and how it was started."""
    low_name, low_exe, low_cmd = (name or "").lower(), (exe or "").lower().replace("/", "\\"), (cmdline or "").lower()
    score, reasons = 0, []
    expected = CRITICAL.get(low_name)
    if expected and low_exe and not any(e in low_exe for e in expected):
        score += 5
        reasons.append(f"called {name} like a Windows program but runs from {exe}")
    if low_exe and any(d in low_exe for d in RISKY_DIRS):
        score += 3
        reasons.append("runs from a temporary, downloads or shared folder")
    if re.search(r"\.(?:pdf|docx?|xlsx?|jpg|jpeg|png|txt|mp3|mp4)\s*\.(?:exe|scr|com|bat|cmd|js|vbs)$", low_name) or "\u202e" in (name or ""):
        score += 4
        reasons.append("its name hides that it is a program (double extension or reversed text)")
    stem = low_name.rsplit(".", 1)[0]
    vowels = sum(stem.count(v) for v in "aeiou") / max(len(stem), 1)
    if len(stem) >= 10 and entropy(stem) > 3.3 and vowels < 0.2 and stem not in {c.rsplit(".", 1)[0] for c in CRITICAL}:
        score += 2
        reasons.append("its name looks random")
    if low_name in SCRIPT_HOSTS:
        strong = [f for f in SCRIPT_STRONG if f in low_cmd]
        weak = [f for f in SCRIPT_WEAK if f in low_cmd]
        if strong:
            score += 4 + (2 if weak else 0)
            reasons.append("started with options often used to hide or download code (" + ", ".join((strong + weak)[:3]) + ")")
        elif len(weak) >= 3:
            score += 3
            reasons.append("started with several options that hide or run text as code (" + ", ".join(weak[:3]) + ")")
    return Finding(name, score, reasons) if score else None


def scan_processes(processes) -> list[Finding]:
    """`processes` yields dicts with pid, name, exe, cmdline (what psutil gives). Unreadable ones are skipped, not guessed."""
    found = []
    for p in processes:
        finding = assess_process(p.get("name") or "", p.get("exe") or "", " ".join(p.get("cmdline") or []))
        if finding:
            finding.subject = f"{finding.subject} (pid {p.get('pid')})"
            found.append(finding)
    return sorted(found, key=lambda f: -f.score)


def live_processes():
    import psutil

    for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            yield proc.info
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


# ---- network -------------------------------------------------------------------------------------------------------------------------

def _public(ip: str) -> bool:
    if not ip or ip in ("::", "::1", "0.0.0.0", "127.0.0.1"):
        return False
    return not re.match(r"^(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.|169\.254\.|127\.|fe80:|fc|fd)", ip.lower())


def assess_network(connections: list[dict], known_talkers: set[str] | None = None) -> list[Finding]:
    """`connections`: dicts with process (name), exe, status, laddr_ip, laddr_port, raddr_ip, raddr_port. Judges the whole picture."""
    findings: dict[str, Finding] = {}

    def add(subject: str, score: int, reason: str) -> None:
        item = findings.setdefault(subject, Finding(subject, 0))
        if reason in item.reasons:              # the same reason from several connections counts once
            return
        item.score += score
        item.reasons.append(reason)

    outbound: dict[str, int] = {}
    listening: dict[str, list[int]] = {}
    for c in connections:
        name = c.get("process") or "unknown program"
        status = (c.get("status") or "").upper()
        if status == "ESTABLISHED" and _public(c.get("raddr_ip", "")):
            outbound[name] = outbound.get(name, 0) + 1
            if c.get("raddr_port") in BAD_PORTS:
                add(name, 5, f"talks to a public address on port {c['raddr_port']}, a port often used by remote-control tools")
            if any(d in (c.get("exe") or "").lower().replace("/", "\\") for d in RISKY_DIRS):
                add(name, 4, "has internet connections but runs from a temporary or downloads folder")
        if status == "LISTEN" and c.get("laddr_ip") in ("0.0.0.0", "::") and name not in QUIET_LISTENERS and (c.get("laddr_port") or 0) > 1024:
            ports = listening.setdefault(name, [])
            if c["laddr_port"] not in ports:
                ports.append(c["laddr_port"])
    for name, ports in listening.items():
        # one finding per program, however many ports: a LAN service with 15 ports is not 15 times as suspicious (2 Dec)
        ports = sorted(ports)
        shown = ", ".join(str(p) for p in ports[:4]) + (f" and {len(ports) - 4} more" if len(ports) > 4 else "")
        add(name, 2, f"accepts connections from other computers on port{'s' if len(ports) > 1 else ''} {shown}")
    for name, count in outbound.items():
        if count >= 40:
            add(name, 3, f"has {count} connections open to the internet at once")
    if known_talkers is not None:
        for name in outbound:
            if name not in known_talkers:
                add(name, 1, "has not talked to the internet before (new compared with what you taught me is normal)")
    return sorted((f for f in findings.values() if f.score), key=lambda f: -f.score)


def live_connections() -> list[dict]:
    import psutil

    names: dict[int, tuple[str, str]] = {}
    out = []
    try:
        raw = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError):
        return []
    for c in raw:
        pid = c.pid
        if pid and pid not in names:
            try:
                p = psutil.Process(pid)
                names[pid] = (p.name(), p.exe())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                names[pid] = ("", "")
        name, exe = names.get(pid, ("", ""))
        out.append({"process": name, "exe": exe, "status": c.status, "laddr_ip": c.laddr.ip if c.laddr else "", "laddr_port": c.laddr.port if c.laddr else 0,
                    "raddr_ip": c.raddr.ip if c.raddr else "", "raddr_port": c.raddr.port if c.raddr else 0})
    return out


class TalkerBaseline:
    """The programs you have said are normal to use the internet. It only changes when you ask."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> set[str] | None:
        try:
            return {str(n) for n in json.loads(self.path.read_text(encoding="utf-8"))}
        except (OSError, ValueError, TypeError):
            return None

    def learn(self, connections: list[dict]) -> int:
        names = sorted({c["process"] for c in connections if c.get("process") and (c.get("status") or "").upper() == "ESTABLISHED" and _public(c.get("raddr_ip", ""))})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(names), encoding="utf-8")
        return len(names)
