"""NEO's awareness of the machine it runs on: CPU, memory, disk, GPU, battery, the language model.

Everything is read locally with the standard library, Windows itself, and `nvidia-smi`
(which only reads). One `collect_status()` call feeds the diagnostic command, the health
alerts, the morning briefing, the startup report and the HUD, so they always agree.
"""

import ctypes
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field

GIB = 1024 ** 3


@dataclass(frozen=True)
class Status:
    cpu_percent: float | None = None
    memory_percent: float | None = None
    memory_used_gb: float | None = None
    memory_total_gb: float | None = None
    disk_percent: float | None = None
    disk_free_gb: float | None = None
    battery_percent: int | None = None        # None on a desktop computer
    plugged_in: bool | None = None
    gpu_name: str | None = None
    gpu_used_mb: int | None = None
    gpu_total_mb: int | None = None
    gpu_percent: int | None = None
    gpu_temp_c: int | None = None
    model_loaded: str | None = None           # the language model Ollama currently holds in memory
    ollama_up: bool = False
    issues: list[str] = field(default_factory=list)


# ---- Windows readings ----------------------------------------------------------------------

class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong),
                ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong),
                ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong), ("avail_ext", ctypes.c_ulonglong)]


def memory_status() -> tuple[float, float, float] | None:
    """(percent used, GB used, GB total)."""
    if sys.platform != "win32":
        return None
    status = _MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    total, free = status.total_phys, status.avail_phys
    return float(status.load), (total - free) / GIB, total / GIB


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]


def _times() -> tuple[int, int, int]:
    idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    value = lambda t: (t.high << 32) | t.low
    return value(idle), value(kernel), value(user)


def cpu_percent(sample_s: float = 0.15) -> float | None:
    """Share of the processor in use over a short sample."""
    if sys.platform != "win32":
        return None
    idle1, kernel1, user1 = _times()
    time.sleep(sample_s)
    idle2, kernel2, user2 = _times()
    total = (kernel2 - kernel1) + (user2 - user1)          # kernel time includes idle time
    return max(0.0, min(100.0, 100.0 * (total - (idle2 - idle1)) / total)) if total else None


def disk_status(path: str = "C:\\") -> tuple[float, float] | None:
    """(percent used, GB free) of the system drive."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return 100.0 * usage.used / usage.total, usage.free / GIB


def gpu_status() -> dict | None:
    """Read-only query to nvidia-smi. None when there is no NVIDIA GPU."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4)
        name, used, total, util, temp = [part.strip() for part in result.stdout.strip().splitlines()[0].split(",")]
        return {"name": name, "used_mb": int(used), "total_mb": int(total), "percent": int(util), "temp_c": int(temp)}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def battery_status() -> tuple[int, bool] | None:
    """(percent, plugged in). None on a desktop."""
    if sys.platform != "win32":
        return None
    from neo.tools import system
    try:
        plugged, percent = system._power_status()
    except Exception:
        return None
    return None if percent == 255 else (percent, plugged == 1)


def ollama_status(url: str) -> tuple[bool, str | None]:
    """(is Ollama answering, name of the model it holds in memory)."""
    try:
        with urllib.request.urlopen(url.replace("//localhost", "//127.0.0.1").rstrip("/") + "/api/ps", timeout=1.5) as r:
            models = json.load(r).get("models", [])
        return True, (models[0]["name"] if models else None)
    except Exception:
        return False, None


# ---- putting it together --------------------------------------------------------------------------

LOW_BATTERY, CRITICAL_BATTERY = 20, 10
LOW_DISK_PERCENT, LOW_DISK_GB = 92.0, 8.0
HIGH_MEMORY = 96.0     # with the speech and language models loaded, 90% or so is normal here and not worth a warning
HOT_GPU_C = 85


def find_issues(s: Status) -> list[str]:
    """Things that deserve a warning. The same rules drive the diagnostic and the alerts."""
    issues = []
    if s.battery_percent is not None and not s.plugged_in:
        if s.battery_percent <= CRITICAL_BATTERY:
            issues.append(f"battery is critically low at {s.battery_percent} percent")
        elif s.battery_percent <= LOW_BATTERY:
            issues.append(f"battery is low at {s.battery_percent} percent")
    if s.disk_percent is not None and (s.disk_percent >= LOW_DISK_PERCENT or (s.disk_free_gb or 99) < LOW_DISK_GB):
        issues.append(f"the system drive is nearly full, with {s.disk_free_gb:.0f} gigabytes free")
    if s.memory_percent is not None and s.memory_percent >= HIGH_MEMORY:
        issues.append(f"memory is {s.memory_percent:.0f} percent full")
    if s.gpu_temp_c is not None and s.gpu_temp_c >= HOT_GPU_C:
        issues.append(f"the graphics chip is hot at {s.gpu_temp_c} degrees")
    return issues


def collect_status(ollama_url: str | None = None, cpu_sample_s: float = 0.15) -> Status:
    memory = memory_status()
    disk = disk_status()
    gpu = gpu_status()
    battery = battery_status()
    up, model = ollama_status(ollama_url) if ollama_url else (False, None)
    status = Status(
        cpu_percent=cpu_percent(cpu_sample_s),
        memory_percent=memory[0] if memory else None,
        memory_used_gb=memory[1] if memory else None,
        memory_total_gb=memory[2] if memory else None,
        disk_percent=disk[0] if disk else None,
        disk_free_gb=disk[1] if disk else None,
        battery_percent=battery[0] if battery else None,
        plugged_in=battery[1] if battery else None,
        gpu_name=gpu["name"] if gpu else None,
        gpu_used_mb=gpu["used_mb"] if gpu else None,
        gpu_total_mb=gpu["total_mb"] if gpu else None,
        gpu_percent=gpu["percent"] if gpu else None,
        gpu_temp_c=gpu["temp_c"] if gpu else None,
        model_loaded=model,
        ollama_up=up,
    )
    return Status(**{**status.__dict__, "issues": find_issues(status)})


# ---- words ------------------------------------------------------------------------------------------

def describe(s: Status) -> tuple[str, str]:
    """(full report for the screen, short version for the voice)."""
    lines = []
    if s.cpu_percent is not None:
        lines.append(f"Processor: {s.cpu_percent:.0f}% busy")
    if s.memory_percent is not None:
        lines.append(f"Memory: {s.memory_used_gb:.1f} of {s.memory_total_gb:.1f} GB used ({s.memory_percent:.0f}%)")
    if s.disk_percent is not None:
        lines.append(f"System drive: {s.disk_free_gb:.0f} GB free ({s.disk_percent:.0f}% used)")
    if s.gpu_name:
        lines.append(f"Graphics: {s.gpu_name}, {s.gpu_used_mb / 1024:.1f} of {s.gpu_total_mb / 1024:.1f} GB in use, "
                     f"{s.gpu_percent}% busy, {s.gpu_temp_c} C")
    if s.battery_percent is not None:
        lines.append(f"Battery: {s.battery_percent}%, {'charging or plugged in' if s.plugged_in else 'on battery'}")
    lines.append("Language model: " + (f"ready ({s.model_loaded})" if s.model_loaded
                                       else "reachable, not loaded" if s.ollama_up else "not running"))
    for issue in s.issues:
        lines.append(f"WARNING: {issue}")

    # The voice gets the verdict and one or two numbers; the full report stays on screen.
    if s.issues:
        spoken = "Attention: " + "; ".join(s.issues[:2]) + "."
    else:
        spoken = "All systems nominal."
        if s.memory_percent is not None and s.battery_percent is not None:
            spoken += f" Memory {s.memory_percent:.0f} percent, battery {s.battery_percent} percent."
    return "\n".join(lines), spoken
