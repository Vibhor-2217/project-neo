"""The privacy ledger: every network connection NEO makes, so "what did you send to the internet today?" has a true answer.

How: Python's own `socket.connect` and `socket.getaddrinfo` are wrapped once, so every connection NEO's process opens is recorded,
whatever library opened it (urllib, http.client, requests, the model server, a model download). Pages NEO hands to a separate
program (your browser, or NEO's own browser window) are recorded where they are handed over, because those connections are made by
that program, not by NEO.

Reads: nothing. Writes: data/ledger/YYYY-MM-DD.jsonl: one line per connection with the time, host, port, whether it stays on this
computer or your home network ("local"), and which part of NEO made it. Never what was sent or received, never full addresses of
pages (only the site's host). Days older than KEEP_DAYS are deleted.

`block_internet(True)` makes every connection that leaves this computer fail, for measuring the "works offline" claim; the
attempts are still recorded (as blocked).
"""

import ipaddress
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

KEEP_DAYS = 90
_NEO_PACKAGE = str(Path(__file__).resolve().parent)

_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex
_original_getaddrinfo = socket.getaddrinfo
_original_gethostbyname = socket.gethostbyname
_original_gethostbyname_ex = socket.gethostbyname_ex
_installed = False
_active: "NetworkLedger | None" = None
_blocked = False
_names: dict[str, str] = {}           # address -> the host name it was looked up as


class InternetBlocked(OSError):
    pass


def is_local(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in ("localhost", "", "0.0.0.0"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith(".local")
    return address.is_loopback or address.is_private or address.is_link_local


def _caller() -> str:
    """The NEO module that asked for the connection (the first frame inside neo/ that is not this file)."""
    package = os.path.normcase(_NEO_PACKAGE)
    frame = sys._getframe(2)
    while frame is not None:
        filename = os.path.normcase(os.path.abspath(frame.f_code.co_filename))
        if filename.startswith(package) and not filename.endswith("ledger.py"):
            relative = filename[len(os.path.dirname(package)) + 1:]
            return os.path.splitext(relative)[0].replace(os.sep, ".")
        frame = frame.f_back
    return "outside NEO's code (a library or a test)"


class NetworkLedger:
    def __init__(self, folder: Path | None, now=datetime.now):
        self.folder = Path(folder) if folder else None
        self.now = now
        self.lock = threading.Lock()
        self.memory: list[dict] = []            # used when there is no folder (tests)
        self._pruned = False

    def record(self, kind: str, host: str, port: int | None, via: str, blocked: bool = False, address: str = "") -> None:
        moment = self.now()
        entry = {"at": moment.isoformat(timespec="seconds"), "kind": kind, "host": host, "port": port, "local": is_local(address or host),
                 "via": via}
        if address and address != host:
            entry["address"] = address
        if blocked:
            entry["blocked"] = True
        with self.lock:
            if self.folder is None:
                self.memory.append(entry)
                return
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                with (self.folder / f"{moment.date().isoformat()}.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
                if not self._pruned:
                    self._prune(moment.date())
            except OSError:
                pass                                   # a full disk must never break NEO; the connection still happens

    def _prune(self, today: date) -> None:
        self._pruned = True
        for file in self.folder.glob("*.jsonl"):
            try:
                if date.fromisoformat(file.stem) < today - timedelta(days=KEEP_DAYS):
                    file.unlink()
            except (ValueError, OSError):
                continue

    def entries(self, day: date | None = None) -> list[dict]:
        day = day or self.now().date()
        if self.folder is None:
            return [e for e in self.memory if e["at"].startswith(day.isoformat())]
        try:
            lines = (self.folder / f"{day.isoformat()}.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        found = []
        for line in lines:
            try:
                found.append(json.loads(line))
            except ValueError:
                continue
        return found

    def summary(self, day: date | None = None) -> tuple[str, str]:
        """(shown, spoken): what left this computer that day, and what stayed on it."""
        entries = [e for e in self.entries(day) if e["kind"] != "dns" or not e["local"]]
        outside = [e for e in entries if not e["local"]]
        inside = [e for e in entries if e["local"]]
        when = "today" if day in (None, self.now().date()) else day.isoformat()
        if not outside:
            spoken = (f"Nothing went out to the internet {when}." + (f" I made {len(inside)} connections that stayed on this computer or "
                      "your home network, such as the local model." if inside else ""))
            return spoken, spoken
        groups = Counter((e["host"], e["via"], e["kind"], bool(e.get("blocked"))) for e in outside)
        lines = [f"Connections to the internet {when}: {len(outside)}"]
        for (host, via, kind, blocked), count in groups.most_common(20):
            what = {"connect": "connected to", "dns": "looked up", "browser": "opened in your browser", "neo_browser": "opened in NEO's browser"}.get(kind, kind)
            lines.append(f"- {what} {host} x{count}  ({via}){'  [blocked]' if blocked else ''}")
        if inside:
            lines.append(f"Stayed on this computer or your home network: {len(inside)} (the local model and other local services)")
        hosts = sorted({e["host"] for e in outside})
        spoken = (f"{when.capitalize()}, {len(outside)} connection{'s' if len(outside) != 1 else ''} went out to the internet, to "
                  + ", ".join(hosts[:4]) + (f" and {len(hosts) - 4} more" if len(hosts) > 4 else "") + ". The list is on your screen.")
        return "\n".join(lines), spoken


# ---- the hooks ---------------------------------------------------------------------------------------------------------------------

def _address(address) -> tuple[str, int | None]:
    if isinstance(address, tuple) and address:
        return str(address[0]), (int(address[1]) if len(address) > 1 and isinstance(address[1], int) else None)
    return str(address), None


def _check(sock, address) -> None:
    if getattr(sock, "family", None) not in (socket.AF_INET, socket.AF_INET6):
        return
    host, port = _address(address)
    name = _names.get(host, host)
    blocked = _blocked and not is_local(host)
    if _active is not None:
        _active.record("connect", name, port, _caller(), blocked=blocked, address=host)
    if blocked:
        raise InternetBlocked(f"the internet is blocked for this measurement ({name}:{port})")


def _connect(self, address):
    _check(self, address)
    return _original_connect(self, address)


def _connect_ex(self, address):
    try:
        _check(self, address)
    except InternetBlocked:
        return 10065                                  # WSAEHOSTUNREACH: what an unplugged computer reports
    return _original_connect_ex(self, address)


def _getaddrinfo(host, *args, **kwargs):
    results = _original_getaddrinfo(host, *args, **kwargs)
    if isinstance(host, (bytes, bytearray)):
        host = host.decode("ascii", "replace")
    if host and not is_local(str(host)):
        try:
            ipaddress.ip_address(str(host))
        except ValueError:                             # a real name lookup (not an address given as text)
            for *_, sockaddr in results:
                _names[str(sockaddr[0])] = str(host)
            if _active is not None:
                _active.record("dns", str(host), None, _caller(), blocked=_blocked)
    return results


def _lookup_name(host) -> None:
    if host and not is_local(str(host)) and _active is not None:
        try:
            ipaddress.ip_address(str(host))
        except ValueError:
            _active.record("dns", str(host), None, _caller(), blocked=_blocked)
    if _blocked and host and not is_local(str(host)):
        raise InternetBlocked(f"the internet is blocked for this measurement (looking up {host})")


def _gethostbyname(host):
    _lookup_name(host)
    address = _original_gethostbyname(host)
    _names[address] = str(host)
    return address


def _gethostbyname_ex(host):
    _lookup_name(host)
    result = _original_gethostbyname_ex(host)
    for address in result[2]:
        _names[address] = str(host)
    return result


def install(ledger: NetworkLedger) -> None:
    """Start recording into `ledger` (the hooks are put in place once per process; a newer ledger takes over)."""
    global _installed, _active
    _active = ledger
    if not _installed:
        socket.socket.connect = _connect
        socket.socket.connect_ex = _connect_ex
        socket.getaddrinfo = _getaddrinfo
        socket.gethostbyname = _gethostbyname
        socket.gethostbyname_ex = _gethostbyname_ex
        _installed = True


def block_internet(on: bool) -> None:
    global _blocked
    _blocked = bool(on)


def handed_over(url: str, to: str = "browser") -> None:
    """A page handed to another program: `to` is "browser" (your browser) or "neo_browser" (NEO's own browser window)."""
    if _active is None:
        return
    parts = urllib.parse.urlsplit(url)
    host = "your mail program (a mail link)" if parts.scheme == "mailto" else (parts.hostname or parts.scheme or "a page")
    _active.record(to, host, None, _caller())
