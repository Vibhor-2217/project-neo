"""Windows Desktop System Tray & Global Hotkey launcher for NEO (zero new dependencies: pure Win32 ctypes).

    python -m neo.tray                    run NEO in the Windows System Tray (launches voice + HUD)
    python -m neo.tray --startup on|off   add or remove NEO from Windows Startup
    python -m neo.tray --shortcut         create a 'NEO' shortcut on your Desktop

Features:
* Native Windows notification-area icon with right-click menu (Open Dashboard, Control Centre, System Readiness,
  Setup Email & Calendar, Start with Windows toggle, Quit).
* Global hotkey Ctrl+Shift+N to open/focus the NEO Dashboard from anywhere on Windows.
* Cleanly terminates the child `neo.voice_cli --hud` process when you choose Quit.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import subprocess
import sys
import threading
import webbrowser
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTUP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
STARTUP_LINK = STARTUP_DIR / "NEO.lnk"
DESKTOP_LINK = Path.home() / "Desktop" / "NEO.lnk"
HOTKEY_ID = 1001
MOD_CONTROL, MOD_SHIFT = 0x0002, 0x0004
VK_N = 0x4E


def _create_shortcut(link_path: Path, target: str, args: str = "", workdir: str = "") -> bool:
    """Create a Windows .lnk shortcut using WScript.Shell (no external packages)."""
    if sys.platform != "win32":
        return False
    link_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:NEO_LNK);"
        "$s.TargetPath = $env:NEO_TGT;"
        "$s.Arguments = $env:NEO_ARG;"
        "$s.WorkingDirectory = $env:NEO_DIR;"
        "$s.Description = 'NEO Local Personal Assistant';"
        "$s.Save()"
    )
    env = {**os.environ, "NEO_LNK": str(link_path), "NEO_TGT": target, "NEO_ARG": args, "NEO_DIR": workdir or str(ROOT)}
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True, timeout=15)
    return res.returncode == 0 and link_path.exists()


def set_startup(enabled: bool) -> str:
    if enabled:
        ok = _create_shortcut(STARTUP_LINK, str(ROOT / "NEO.bat"), "", str(ROOT))
        return f"NEO will start with Windows ({STARTUP_LINK})." if ok else "Could not create Windows Startup shortcut."
    if STARTUP_LINK.exists():
        STARTUP_LINK.unlink(missing_ok=True)
        return "Removed NEO from Windows Startup."
    return "NEO was not in Windows Startup."


def create_desktop_shortcut() -> str:
    ok = _create_shortcut(DESKTOP_LINK, str(ROOT / "NEO.bat"), "", str(ROOT))
    return f"Created Desktop shortcut: {DESKTOP_LINK}" if ok else "Could not create Desktop shortcut."


def dashboard_url(child, announced_port: int | None) -> str | None:
    """Require both the child's startup announcement and its continued ownership of the listener."""
    import psutil
    if child is None or not announced_port or child.poll() is not None:
        return None
    try:
        ports = {c.laddr.port for c in psutil.Process(child.pid).net_connections(kind="tcp4")
                 if c.status == psutil.CONN_LISTEN and c.laddr.ip == "127.0.0.1"}
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None
    if announced_port not in ports or child.poll() is not None:
        return None
    return f"http://127.0.0.1:{announced_port}/"


def run_tray(hud_port: int = 8765, launch_voice: bool = True) -> int:
    if sys.platform != "win32":
        print("System tray is only supported on Windows.")
        return 1

    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    WM_DESTROY, WM_COMMAND, WM_HOTKEY, WM_USER = 0x0002, 0x0111, 0x0312, 0x0400
    WM_TRAY = WM_USER + 20
    WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0205, 0x0203
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
    NIM_ADD, NIM_DELETE = 0x00, 0x02
    TPM_LEFTALIGN, TPM_BOTTOMALIGN = 0x0000, 0x0020
    ID_OPEN, ID_PANEL, ID_DOCTOR, ID_ACCOUNTS, ID_STARTUP, ID_QUIT = 101, 102, 103, 104, 105, 106

    child = None
    announced_port = None
    if launch_voice:
        child = subprocess.Popen([sys.executable, "-u", "-m", "neo.voice_cli", "--hud", "--hud-port", str(hud_port), "--no-open"],
                                 cwd=str(ROOT), stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"})

        def watch_startup():
            nonlocal announced_port
            with child.stdout as output:
                for line in output:
                    if announced_port is None and (m := re.fullmatch(r"Dashboard: http://127\.0\.0\.1:(\d{1,5})/\s*", line)):
                        announced_port = int(m[1])
                    if sys.stdout is not None:
                        print(line.encode(sys.stdout.encoding or "utf-8", errors="backslashreplace")
                              .decode(sys.stdout.encoding or "utf-8"), end="", flush=True)

        threading.Thread(target=watch_startup, name="tray-status", daemon=True).start()

    def navigate(page=""):
        url = dashboard_url(child, announced_port)
        if url is not None:
            webbrowser.open(url + page)
        else:
            print("No dashboard listener verified for this tray session. Use the URL in the NEO terminal.", flush=True)

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
        ]

    WNDPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HCURSOR), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
        ]

    def show_menu(hwnd):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, 0, ID_OPEN, "Open NEO Dashboard (Ctrl+Shift+N)")
        user32.AppendMenuW(menu, 0, ID_PANEL, "Open Control Centre")
        user32.AppendMenuW(menu, 0x0800, 0, None)
        user32.AppendMenuW(menu, 0, ID_DOCTOR, "Run System Readiness Check")
        user32.AppendMenuW(menu, 0, ID_ACCOUNTS, "Setup Email & Calendar")
        label = "Remove from Windows Startup" if STARTUP_LINK.exists() else "Start NEO with Windows"
        user32.AppendMenuW(menu, 0, ID_STARTUP, label)
        user32.AppendMenuW(menu, 0x0800, 0, None)
        user32.AppendMenuW(menu, 0, ID_QUIT, "Quit NEO")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.DestroyMenu(menu)

    def wnd_proc(hwnd, msg, wp, lp):
        if msg == WM_HOTKEY and wp == HOTKEY_ID:
            navigate()
            return 0
        if msg == WM_TRAY:
            if lp == WM_RBUTTONUP:
                show_menu(hwnd)
            elif lp == WM_LBUTTONDBLCLK:
                navigate()
            return 0
        if msg == WM_COMMAND:
            cmd = wp & 0xFFFF
            if cmd == ID_OPEN:
                navigate()
            elif cmd == ID_PANEL:
                navigate("panel")
            elif cmd == ID_DOCTOR:
                subprocess.Popen(["cmd", "/k", sys.executable, "-m", "neo.doctor"], cwd=str(ROOT))
            elif cmd == ID_ACCOUNTS:
                subprocess.Popen(["cmd", "/k", sys.executable, "-m", "neo.setup_accounts"], cwd=str(ROOT))
            elif cmd == ID_STARTUP:
                print(set_startup(not STARTUP_LINK.exists()), flush=True)
            elif cmd == ID_QUIT:
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    hinst = kernel32.GetModuleHandleW(None)
    proc = WNDPROC(wnd_proc)
    cls_name = "NeoTrayWindow"
    wc = WNDCLASSW(0, proc, 0, 0, hinst, 0, 0, 0, None, cls_name)
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, cls_name, "NEO", 0, 0, 0, 0, 0, 0, 0, hinst, 0)

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAY
    nid.hIcon = user32.LoadIconW(0, 32512)                     # IDI_APPLICATION
    nid.szTip = "NEO — Local Personal Assistant (Ctrl+Shift+N)"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    user32.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT, VK_N)

    print("NEO tray is running. Ctrl+Shift+N opens its dashboard once ready.", flush=True)
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.UnregisterHotKey(hwnd, HOTKEY_ID)
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        if child is not None and child.poll() is None:
            child.terminate()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NEO Windows System Tray & Global Hotkey launcher.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-voice", action="store_true", help="start tray icon only without launching voice_cli")
    parser.add_argument("--startup", choices=["on", "off"], help="enable or disable Start with Windows")
    parser.add_argument("--shortcut", action="store_true", help="create a NEO shortcut on your Desktop")
    args = parser.parse_args(argv)
    if args.startup:
        print(set_startup(args.startup == "on"))
        return 0
    if args.shortcut:
        print(create_desktop_shortcut())
        return 0
    return run_tray(hud_port=args.port, launch_voice=not args.no_voice)


if __name__ == "__main__":
    sys.exit(main())
