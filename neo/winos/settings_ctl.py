"""Small machine settings and facts: brightness, network status, clipboard history."""

import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass

import psutil

from neo.core.secrets import redact_patterns


class SettingsError(Exception):
    """A setting could not be read or changed."""


# ---- brightness -------------------------------------------------------------------------------------------------------------

def _powershell(script: str, timeout: float = 15) -> str:
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                            timeout=timeout)
    return (result.stdout or "").strip()


def get_brightness(run=_powershell) -> int | None:
    """The screen brightness in percent, or None when the display does not allow it (most desktop monitors)."""
    out = run("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness")
    return int(out) if out.isdigit() else None


def set_brightness(percent: int, run=_powershell) -> int:
    percent = max(0, min(100, int(percent)))
    if get_brightness(run) is None:
        raise SettingsError("this screen does not let me change its brightness (external monitors usually don't)")
    run(f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods).WmiSetBrightness(1, {percent})")
    return percent


# ---- network ---------------------------------------------------------------------------------------------------------------------

@dataclass
class NetworkStatus:
    online: bool
    adapters: list[str]
    dns_ok: bool = False
    wifi: str = ""
    latency_ms: float | None = None

    def sentence(self) -> str:
        if not self.adapters:
            return "You are not connected to any network."
        if self.online:
            extra = f" on {self.wifi}" if self.wifi else ""
            speed = f", about {self.latency_ms:.0f} milliseconds to the internet" if self.latency_ms else ""
            return f"You are online{extra}{speed}."
        if self.dns_ok:
            return "Your network is up and names resolve, but I could not reach the internet."
        return "You are connected to a network, but the internet does not answer."


def network_status(run=_powershell, connect=None, resolve=None) -> NetworkStatus:
    """Is the internet reachable? One tiny connection to a public DNS server, and one name lookup. Nothing is sent."""
    connect = connect or (lambda address, timeout: socket.create_connection(address, timeout=timeout))   # looked up now, so the
    resolve = resolve or (lambda host: socket.gethostbyname(host))                                         # privacy ledger sees them
    adapters = [name for name, stat in psutil.net_if_stats().items() if stat.isup and not name.lower().startswith(("loopback", "lo"))
                and any(a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")) for a in psutil.net_if_addrs().get(name, []))]
    status = NetworkStatus(False, adapters)
    if not adapters:
        return status
    try:
        resolve("example.com")
        status.dns_ok = True
    except OSError:
        pass
    began = time.perf_counter()
    try:
        connect(("1.1.1.1", 53), timeout=2).close()
        status.online, status.latency_ms = True, (time.perf_counter() - began) * 1000
    except OSError:
        pass
    ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", run("netsh wlan show interfaces"), re.M)
    status.wifi = ssid.group(1).strip() if ssid else ""
    return status


# ---- clipboard history ----------------------------------------------------------------------------------------------------------

def _clipboard_api():
    """The Windows clipboard functions, with their argument and return types declared.

    Without these declarations ctypes passes and returns plain C ints, which overflow on 64-bit Windows
    as soon as a memory handle is larger than 32 bits."""
    import ctypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    handle_t = ctypes.c_void_p
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = handle_t
    user32.SetClipboardData.argtypes = [ctypes.c_uint, handle_t]
    user32.SetClipboardData.restype = handle_t
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = handle_t
    kernel32.GlobalLock.argtypes = [handle_t]
    kernel32.GlobalLock.restype = handle_t
    kernel32.GlobalUnlock.argtypes = [handle_t]
    return user32, kernel32


def read_clipboard_text() -> str:
    """The text on the clipboard now (empty if it is not text)."""
    import ctypes

    user32, kernel32 = _clipboard_api()
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(13)                      # CF_UNICODETEXT
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(pointer) if pointer else ""
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def write_clipboard_text(text: str) -> None:
    import ctypes

    user32, kernel32 = _clipboard_api()
    data = (text + "\0").encode("utf-16-le")
    handle = kernel32.GlobalAlloc(0x0042, len(data))               # GMEM_MOVEABLE | GMEM_ZEROINIT
    pointer = kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    kernel32.GlobalUnlock(handle)
    if not user32.OpenClipboard(0):
        raise SettingsError("the clipboard is busy")
    try:
        user32.EmptyClipboard()
        user32.SetClipboardData(13, ctypes.c_void_p(handle))
    finally:
        user32.CloseClipboard()


class ClipboardHistory:
    """The last things you copied, kept in memory only (never written to disk), off unless you turn it on.

    Text that looks like a password or key, and anything very long, is never kept."""

    def __init__(self, read=read_clipboard_text, limit: int = 20, max_chars: int = 2000):
        self.read, self.limit, self.max_chars = read, limit, max_chars
        self.items: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> bool:
        """Look at the clipboard once. Returns True if something new was kept."""
        try:
            text = self.read().strip()
        except Exception:
            return False
        if not text or len(text) > self.max_chars or (self.items and self.items[-1] == text):
            return False
        if redact_patterns(text) != text:                         # looks like a credential: not kept
            return False
        self.items.append(text)
        del self.items[:-self.limit]
        return True

    def start(self, every: float = 1.0) -> None:
        if self._thread is not None:
            return

        def loop():
            while not self._stop.wait(every):
                self.poll()

        self._thread = threading.Thread(target=loop, name="clipboard-history", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def recent(self, n: int = 5) -> list[str]:
        return list(reversed(self.items[-n:]))

    def clear(self) -> None:
        self.items.clear()
