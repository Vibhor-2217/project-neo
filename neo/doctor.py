"""Customer-ready pre-flight diagnostic for NEO (`python -m neo.doctor`).

Checks every subsystem needed for a smooth local voice + HUD experience without touching `data/` or `logs/`:
Python version, Ollama + local model, faster-whisper, Kokoro voice files, openWakeWord detector, audio devices,
memory encryption support, and system resources.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import sys
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from neo.config import Settings

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Check:
    name: str
    status: str          # "ok", "warn", "fail"
    detail: str
    fix: str = ""


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_python() -> Check:
    v = sys.version_info
    text = f"Python {v.major}.{v.minor}.{v.micro} ({platform.system()} {platform.machine()})"
    if (v.major, v.minor) >= (3, 11):
        return Check("Python", "ok", text)
    return Check("Python", "fail", text, "Install Python 3.11 or newer.")


def check_ollama(settings: Settings) -> Check:
    url = settings.ollama_url.replace("//localhost", "//127.0.0.1").rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=2.5) as resp:
            data = json.load(resp)
        models = [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return Check("Local LLM (Ollama)", "warn", f"Not reachable at {settings.ollama_url}",
                     f"Start Ollama and run: ollama pull {settings.ollama_model}")
    if any(m == settings.ollama_model or m.startswith(settings.ollama_model + ":") for m in models):
        return Check("Local LLM (Ollama)", "ok", f"Reachable; '{settings.ollama_model}' installed ({len(models)} model(s))")
    return Check("Local LLM (Ollama)", "warn", f"Reachable, but '{settings.ollama_model}' is not pulled",
                 f"Run: ollama pull {settings.ollama_model}")


def check_stt(settings: Settings) -> Check:
    if not _has_module("faster_whisper"):
        return Check("Speech recognition", "fail", "faster-whisper is not installed", "Run: pip install faster-whisper")
    return Check("Speech recognition", "ok", f"faster-whisper installed (configured: {settings.whisper_model} on {settings.whisper_device})")


def check_tts(settings: Settings) -> Check:
    from neo.voice import kokoro_speaker
    if settings.tts_engine == "kokoro":
        if kokoro_speaker.available():
            return Check("Natural voice (Kokoro)", "ok", f"Ready (voice: {settings.kokoro_voice}, CPU)")
        return Check("Natural voice (Kokoro)", "warn", "Model files missing; will fall back to Windows voice",
                     "Place kokoro-v1.0.int8.onnx and voices-v1.0.bin in models/kokoro/, or set tts_engine='sapi'.")
    return Check("Voice output", "ok", f"Configured engine: {settings.tts_engine}")


def check_wake(settings: Settings) -> Check:
    if not settings.wake_model:
        return Check("Acoustic wake word", "ok", "Disabled in settings (word-based wake active)")
    model_file = ROOT / "models" / "openwakeword" / "hey_neo.npz"
    if _has_module("openwakeword") and model_file.is_file():
        return Check("Acoustic wake word", "ok", "openWakeWord + hey_neo.npz ready (CPU)")
    return Check("Acoustic wake word", "warn", "Detector not built; NEO will use word-based wake only",
                 "Run: python -m neo.voice.wake_train")


def check_audio() -> Check:
    if not _has_module("sounddevice"):
        return Check("Audio devices", "fail", "sounddevice is not installed", "Run: pip install sounddevice")
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        ins = sum(1 for d in devs if d.get("max_input_channels", 0) > 0)
        outs = sum(1 for d in devs if d.get("max_output_channels", 0) > 0)
        if ins and outs:
            return Check("Audio devices", "ok", f"{ins} microphone(s), {outs} speaker/output(s) found")
        return Check("Audio devices", "warn", f"{ins} input(s), {outs} output(s)", "Check your Windows audio settings or run: python -m neo.audio_check")
    except Exception as exc:
        return Check("Audio devices", "warn", f"Could not query audio devices ({exc})", "Run: python -m neo.audio_check")


def check_security() -> Check:
    has_crypto = _has_module("cryptography")
    has_keyring = _has_module("keyring")
    if has_crypto and has_keyring:
        return Check("Memory encryption", "ok", "cryptography + Windows Credential Manager available")
    missing = [n for n, ok in (("cryptography", has_crypto), ("keyring", has_keyring)) if not ok]
    return Check("Memory encryption", "warn", f"Missing: {', '.join(missing)}", "Run: pip install " + " ".join(missing))


def check_disk() -> Check:
    usage = shutil.disk_usage(ROOT)
    free_gb = usage.free / (1024 ** 3)
    if free_gb >= 5.0:
        return Check("Disk space", "ok", f"{free_gb:.1f} GB free on {ROOT.drive or '/'}")
    return Check("Disk space", "warn", f"Only {free_gb:.1f} GB free", "Free up space so logs, models and backups have room.")


def run_checks(settings: Settings | None = None, check_network: bool = True) -> list[Check]:
    settings = settings or Settings.load()
    results = [check_python()]
    if check_network:
        results.append(check_ollama(settings))
    results.extend([check_stt(settings), check_tts(settings), check_wake(settings), check_audio(), check_security(), check_disk()])
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check that NEO's models, audio and security subsystems are ready.")
    parser.add_argument("--json", action="store_true", help="output machine-readable JSON")
    parser.add_argument("--offline", action="store_true", help="skip the local Ollama HTTP check")
    args = parser.parse_args(argv)
    checks = run_checks(check_network=not args.offline)
    if args.json:
        print(json.dumps([asdict(c) for c in checks], indent=2))
    else:
        badge = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
        print("NEO System Readiness Check\n" + "-" * 40)
        for c in checks:
            print(f"{badge[c.status]} {c.name}: {c.detail}")
            if c.fix:
                print(f"       -> {c.fix}")
        fails = sum(c.status == "fail" for c in checks)
        warns = sum(c.status == "warn" for c in checks)
        print("-" * 40)
        print(f"Summary: {len(checks) - fails - warns} ok, {warns} warning(s), {fails} failure(s).")
    return 1 if any(c.status == "fail" for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
