"""Processes: what is running, what is using the machine, and ending an app (carefully).

Reading is free. Ending is not: system processes, anything run by the system account, NEO itself and the programs that started
NEO are never ended, whatever the request. A normal program is first asked to close politely; only if it ignores that, and only
when you said "force", is it killed.
"""

import os
import time
from dataclasses import dataclass

import psutil

# Ending any of these would break Windows or lose the session. The list is part of the safety layer: it is not read from a file.
PROTECTED = frozenset({
    "system", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "svchost.exe", "dwm.exe", "fontdrvhost.exe", "explorer.exe", "sihost.exe", "ctfmon.exe", "msmpeng.exe", "securityhealthservice.exe",
    "memory compression", "lsaiso.exe", "wudfhost.exe", "taskhostw.exe", "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "audiodg.exe", "spoolsv.exe", "dllhost.exe", "conhost.exe", "ntoskrnl.exe",
})


class ProcessError(Exception):
    """A process could not be found or may not be ended."""


@dataclass
class ProcessInfo:
    pid: int
    name: str
    cpu: float
    memory_mb: float
    threads: int = 0
    user: str = ""
    path: str = ""
    started: float = 0.0
    parent: int = 0


def _info(proc: psutil.Process, cpu: float | None = None, detail: bool = False) -> ProcessInfo | None:
    try:
        with proc.oneshot():
            info = ProcessInfo(proc.pid, proc.name(), cpu if cpu is not None else 0.0, proc.memory_info().rss / 1_048_576)
            if detail:
                info.threads = proc.num_threads()
                info.started = proc.create_time()
                info.parent = proc.ppid()
                for field, getter in (("user", proc.username), ("path", proc.exe)):
                    try:
                        setattr(info, field, getter())
                    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
                        pass
            return info
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None


def _windows_snapshot() -> dict[int, tuple[str, int, int, int]] | None:
    """{pid: (name, working set bytes, cpu time in 100 ns units, thread count)} for every process, from ONE system call
    (NtQuerySystemInformation, what Task Manager uses). psutil makes that same whole-system call once per process on Windows, which
    took ~30 ms each and ~30 s for 318 processes on the owner's laptop (2 Dec). None when unavailable: the caller uses psutil."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]

    class ProcessEntry(ctypes.Structure):          # SYSTEM_PROCESS_INFORMATION, up to WorkingSetSize
        _fields_ = [("NextEntryOffset", ctypes.c_ulong), ("NumberOfThreads", ctypes.c_ulong), ("WorkingSetPrivateSize", ctypes.c_longlong),
                    ("HardFaultCount", ctypes.c_ulong), ("NumberOfThreadsHighWatermark", ctypes.c_ulong), ("CycleTime", ctypes.c_ulonglong),
                    ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong), ("KernelTime", ctypes.c_longlong),
                    ("ImageName", UnicodeString), ("BasePriority", ctypes.c_long), ("UniqueProcessId", ctypes.c_void_p),
                    ("InheritedFromUniqueProcessId", ctypes.c_void_p), ("HandleCount", ctypes.c_ulong), ("SessionId", ctypes.c_ulong),
                    ("UniqueProcessKey", ctypes.c_void_p), ("PeakVirtualSize", ctypes.c_size_t), ("VirtualSize", ctypes.c_size_t),
                    ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t)]

    try:
        query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
        query.restype = ctypes.c_long
        query.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(wintypes.ULONG)]
        size = 1 << 20
        for _ in range(6):
            buffer = ctypes.create_string_buffer(size)
            needed = wintypes.ULONG(0)
            status = query(5, buffer, size, ctypes.byref(needed))           # 5 = SystemProcessInformation
            if status == 0:
                break
            if status & 0xFFFFFFFF != 0xC0000004:                           # anything but "buffer too small"
                return None
            size = max(size * 2, needed.value + (1 << 16))
        else:
            return None
        found, offset, base = {}, 0, ctypes.addressof(buffer)
        while offset + ctypes.sizeof(ProcessEntry) <= size:
            entry = ProcessEntry.from_address(base + offset)
            pid = entry.UniqueProcessId or 0
            name = ctypes.wstring_at(entry.ImageName.Buffer, entry.ImageName.Length // 2) if entry.ImageName.Buffer else \
                ("System Idle Process" if pid == 0 else "System")
            found[pid] = (name, int(entry.WorkingSetSize), int(entry.UserTime + entry.KernelTime), int(entry.NumberOfThreads))
            if not entry.NextEntryOffset:
                break
            offset += entry.NextEntryOffset
        return found or None
    except (OSError, AttributeError, ValueError):
        return None


def list_processes(sort: str = "memory", limit: int = 10, sample_s: float = 0.4) -> list[ProcessInfo]:
    """The busiest processes. `sort` is "memory" or "cpu". CPU is measured over `sample_s` seconds."""
    first = _windows_snapshot()
    if first is not None:
        began = time.perf_counter()
        time.sleep(sample_s)
        second = _windows_snapshot()
        if second is not None:
            elapsed = max(time.perf_counter() - began, 1e-3)
            cores = psutil.cpu_count() or 1
            found = []
            for pid, (name, working_set, cpu_time, _threads) in second.items():
                if pid == 0 or name.lower() == "system idle process":
                    continue
                before = first.get(pid)
                used = (cpu_time - before[2]) if before is not None and before[0] == name else 0
                cpu = max(0.0, used / 1e7 / elapsed / cores * 100)
                found.append(ProcessInfo(pid, name, cpu, working_set / 1_048_576))
            found.sort(key=lambda p: (p.cpu if sort == "cpu" else p.memory_mb), reverse=True)
            return found[:limit]
    return _list_processes_psutil(sort, limit, sample_s)


def _list_processes_psutil(sort: str, limit: int, sample_s: float) -> list[ProcessInfo]:
    procs = list(psutil.process_iter())
    for proc in procs:
        try:
            proc.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(sample_s)
    found = []
    cores = psutil.cpu_count() or 1
    for proc in procs:
        try:
            cpu = proc.cpu_percent(None) / cores
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        info = _info(proc, cpu)
        if info is not None and info.name.lower() not in ("system idle process",):
            found.append(info)
    found.sort(key=lambda p: (p.cpu if sort == "cpu" else p.memory_mb), reverse=True)
    return found[:limit]


def group_by_name(infos: list[ProcessInfo]) -> list[tuple[str, int, float, float]]:
    """(name, how many, total cpu, total memory MB): a browser is one line, not forty."""
    groups: dict[str, list[ProcessInfo]] = {}
    for info in infos:
        groups.setdefault(info.name, []).append(info)
    rows = [(name, len(items), sum(i.cpu for i in items), sum(i.memory_mb for i in items)) for name, items in groups.items()]
    return sorted(rows, key=lambda r: r[3], reverse=True)


def find(name_or_pid: str | int) -> list[psutil.Process]:
    """Processes matching a pid or a name ("chrome" matches chrome.exe)."""
    if isinstance(name_or_pid, int) or str(name_or_pid).isdigit():
        try:
            return [psutil.Process(int(name_or_pid))]
        except psutil.NoSuchProcess:
            return []
    wanted = str(name_or_pid).lower().removesuffix(".exe").strip()
    matches = []
    for proc in psutil.process_iter(["name"]):
        try:
            if proc.info["name"] and wanted and wanted in proc.info["name"].lower().removesuffix(".exe"):
                matches.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return matches


def inspect(name_or_pid: str | int) -> list[ProcessInfo]:
    infos = [_info(p, p.cpu_percent(None), detail=True) for p in find(name_or_pid)]
    return [i for i in infos if i is not None]


def why_protected(proc: psutil.Process) -> str:
    """Why this process must never be ended, or "" if it may be."""
    try:
        name = proc.name().lower()
    except psutil.NoSuchProcess:
        return "it has already ended"
    if proc.pid in (0, 4):
        return "it is part of Windows"
    # Windows' own programs are named first: explorer.exe is also the parent of NEO when it is started from VS Code or the Start menu,
    # and "part of Windows" is the true reason either way.
    if name in PROTECTED:
        return f"{proc.name()} is part of Windows"
    if proc.pid == os.getpid() or proc.pid in {p.pid for p in psutil.Process(os.getpid()).parents()}:
        return "it is NEO itself, or the program that started it"
    try:
        user = (proc.username() or "").lower()
    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return "I am not allowed to look inside it"
    if user.endswith("system") or "local service" in user or "network service" in user:
        return "it runs as the system, not as you"
    return ""


def refusal(name_or_pid: str | int) -> str:
    """The reason ending this would be refused ("I won't end explorer.exe: ..."), or "" if it may be asked about. Lets NEO refuse
    before asking for "I confirm", instead of asking and then refusing (2 Dec acceptance run)."""
    for proc in find(name_or_pid):
        reason = why_protected(proc)
        if reason:
            return f"I won't end {proc.name()}: {reason}"
    return ""


def end_process(name_or_pid: str | int, force: bool = False, wait_s: float = 3.0) -> list[str]:
    """Ask matching programs to close; kill them only when `force` is set and they ignore the request. Returns what was ended.

    Raises ProcessError when nothing matches or a match is protected (nothing is ended in that case)."""
    matches = find(name_or_pid)
    if not matches:
        raise ProcessError(f"I can't find anything running called '{name_or_pid}'")
    for proc in matches:
        reason = why_protected(proc)
        if reason:
            raise ProcessError(f"I won't end {proc.name()}: {reason}")
    ended = []
    for proc in matches:
        name = proc.name()
        try:
            proc.terminate()                                    # a polite request first
            proc.wait(wait_s)
        except psutil.TimeoutExpired:
            if not force:
                raise ProcessError(f"{name} did not close when asked. Say 'force' if you want me to kill it") from None
            proc.kill()
        except psutil.NoSuchProcess:
            pass
        ended.append(name)
    return ended
