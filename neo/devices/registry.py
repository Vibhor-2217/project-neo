"""Device enrolment. A new device is added only with a one-time pairing code that you start and read off the screen. The device then gets its own
secret key; messages from it are accepted only if signed with that key. Every device starts with read-only rights. A key can be revoked at any time."""

import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Callable

CODE_TTL_S = 300
MAX_ATTEMPTS = 5
SCOPES = ("read", "control")


class DeviceError(Exception):
    """A readable reason enrolment or authentication was refused."""


class DeviceRegistry:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time, audit=None):
        self.path, self.clock, self.audit = Path(path), clock, audit
        self._pending: dict[str, dict] = {}                     # code -> {name, kind, expires, attempts}; never saved to disk
        self._devices: dict[str, dict] = {}
        try:
            self._devices = {d["id"]: d for d in json.loads(self.path.read_text(encoding="utf-8"))}
        except (OSError, ValueError, KeyError, TypeError):
            self._devices = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(list(self._devices.values()), indent=1), encoding="utf-8")

    def _log(self, event: str, **data) -> None:
        if self.audit:
            self.audit.record(event, **data)

    def begin(self, name: str, kind: str = "sensor") -> str:
        """Start enrolment. Returns a 6-digit code to show you; the device must present it within 5 minutes."""
        name = " ".join(name.split())[:40]
        if not name:
            raise DeviceError("what is the device called?")
        if any(d["name"].lower() == name.lower() and not d.get("revoked") for d in self._devices.values()):
            raise DeviceError(f"a device called {name} is already enrolled")
        code = f"{secrets.randbelow(10**6):06d}"
        self._pending[code] = {"name": name, "kind": kind[:20], "expires": self.clock() + CODE_TTL_S, "attempts": 0}
        self._log("device_enrol_started", name=name)
        return code

    def complete(self, code: str) -> tuple[str, str]:
        """(device id, secret key) for a valid unexpired code. The key is returned once and only a hash is kept here."""
        entry = self._pending.get(code)
        if entry is None or entry["expires"] < self.clock():
            self._pending.pop(code, None)
            self._log("device_enrol_refused", reason="bad or expired code")
            raise DeviceError("that pairing code is wrong or has expired")
        self._pending.pop(code)
        device_id, key = secrets.token_hex(4), secrets.token_hex(32)
        self._devices[device_id] = {"id": device_id, "name": entry["name"], "kind": entry["kind"], "key_hash": hashlib.sha256(key.encode()).hexdigest(),
                                    "scopes": ["read"], "enrolled": self.clock(), "revoked": False, "last_seen": 0.0}
        self._save()
        self._log("device_enrolled", id=device_id, name=entry["name"])
        return device_id, key

    def authenticate(self, device_id: str, message: bytes, signature: str, key: str) -> dict:
        """The device proves itself by signing the message with its key (HMAC-SHA256). The key itself is checked against the stored hash."""
        device = self._devices.get(device_id)
        if device is None or device.get("revoked"):
            raise DeviceError("unknown or revoked device")
        if not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), device["key_hash"]):
            self._log("device_auth_failed", id=device_id)
            raise DeviceError("wrong key")
        expected = hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            self._log("device_auth_failed", id=device_id)
            raise DeviceError("bad signature")
        device["last_seen"] = self.clock()
        self._save()
        return device

    def allowed(self, device: dict, scope: str) -> bool:
        return scope in device.get("scopes", []) and not device.get("revoked")

    def grant_control(self, device_id: str) -> None:
        """Control rights are never given at enrolment; this is a separate, asked-for step."""
        self._devices[device_id]["scopes"] = ["read", "control"]
        self._save()
        self._log("device_control_granted", id=device_id)

    def revoke(self, name_or_id: str) -> dict:
        for d in self._devices.values():
            if name_or_id.lower() in (d["id"], d["name"].lower()) and not d.get("revoked"):
                d["revoked"], d["scopes"] = True, []
                self._save()
                self._log("device_revoked", id=d["id"])
                return d
        raise DeviceError(f"no enrolled device called {name_or_id}")

    def devices(self) -> list[dict]:
        return [{k: v for k, v in d.items() if k != "key_hash"} for d in self._devices.values()]
