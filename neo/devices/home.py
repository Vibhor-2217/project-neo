"""Home Assistant and MQTT, read-only. Home Assistant is asked with GET /api/states only (no services, so no switch can be flipped). MQTT can
connect, subscribe and read for a few seconds; the client has no publish function at all."""

import json
import socket
import struct
import time
import urllib.parse
import urllib.request
from typing import Callable


class HomeError(Exception):
    """A readable reason a home query failed."""


class HomeAssistantReader:
    def __init__(self, base_url: str, token: Callable[[], str | None], get: Callable[[str, dict], object] | None = None):
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise HomeError("the Home Assistant address must start with http:// or https://")
        self.base, self.token = base_url.rstrip("/"), token
        self.get = get or self._http_get

    @staticmethod
    def _http_get(url: str, headers: dict):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="GET"), timeout=8) as r:
                return json.loads(r.read(3_000_000))
        except (OSError, ValueError) as exc:
            raise HomeError(f"Home Assistant did not answer ({str(exc)[:60]})") from exc

    def states(self) -> list[dict]:
        token = self.token()
        if not token:
            raise HomeError("there is no Home Assistant token. Store one as 'ha_token' in the Credential Manager")
        data = self.get(self.base + "/api/states", {"Authorization": f"Bearer {token}"})
        return [s for s in data if isinstance(s, dict) and "entity_id" in s] if isinstance(data, list) else []

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for s in self.states():
            domain = s["entity_id"].split(".")[0]
            counts[domain] = counts.get(domain, 0) + 1
        return "Home Assistant has " + ", ".join(f"{n} {d}" for d, n in sorted(counts.items(), key=lambda kv: -kv[1])[:10]) + "." if counts else "Home Assistant reported no entities."

    def entity(self, name: str) -> str:
        low = name.lower().strip()
        for s in self.states():
            friendly = str(s.get("attributes", {}).get("friendly_name", "")).lower()
            if low in (s["entity_id"].lower(), friendly) or (low and low in friendly):
                unit = s.get("attributes", {}).get("unit_of_measurement", "")
                return f"{s.get('attributes', {}).get('friendly_name', s['entity_id'])} is {s.get('state')}{(' ' + unit) if unit else ''}."
        raise HomeError(f"I can't find anything called {name} in Home Assistant")


# ---- MQTT 3.1.1, subscribe only -------------------------------------------------------------------------------------------------------------

def _utf(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _remaining(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (128 if n else 0))
        if not n:
            return bytes(out)


class MqttReader:
    """Connects, subscribes to one topic filter and collects messages for a few seconds. Cannot publish."""

    def __init__(self, host: str, port: int = 1883, connect: Callable[..., socket.socket] = socket.create_connection):
        self.host, self.port, self.connect = host, port, connect

    def listen(self, topic: str, seconds: float = 5.0, limit: int = 20) -> list[tuple[str, str]]:
        if not topic or len(topic) > 200 or "\x00" in topic:
            raise HomeError("give a topic to listen to")
        seconds = max(1.0, min(float(seconds), 30.0))
        try:
            sock = self.connect((self.host, self.port), timeout=5)
        except OSError as exc:
            raise HomeError(f"I could not reach the MQTT broker ({str(exc)[:60]})") from exc
        messages: list[tuple[str, str]] = []
        try:
            var = _utf("MQTT") + b"\x04\x02\x00\x3c"
            payload = _utf("neo-reader-" + str(int(time.time()) % 100000))
            sock.sendall(b"\x10" + _remaining(len(var) + len(payload)) + var + payload)
            if self._read(sock, 4)[:2] != b"\x20\x02":
                raise HomeError("the broker refused the connection")
            sub = struct.pack(">H", 1) + _utf(topic) + b"\x00"
            sock.sendall(b"\x82" + _remaining(len(sub)) + sub)
            end = time.time() + seconds
            buffer = b""
            sock.settimeout(0.5)
            while time.time() < end and len(messages) < limit:
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buffer += chunk
                buffer = self._parse(buffer, messages)
            try:
                sock.sendall(b"\xe0\x00")
            except OSError:
                pass
        finally:
            sock.close()
        return messages[:limit]

    @staticmethod
    def _read(sock, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise HomeError("the broker closed the connection")
            data += chunk
        return data

    @staticmethod
    def _parse(buffer: bytes, out: list) -> bytes:
        while len(buffer) >= 2:
            multiplier, length, i = 1, 0, 1
            while i < len(buffer):
                byte = buffer[i]
                length += (byte & 127) * multiplier
                i += 1
                if not byte & 128:
                    break
                multiplier *= 128
            else:
                return buffer
            if len(buffer) < i + length:
                return buffer
            body, kind, buffer = buffer[i:i + length], buffer[0] >> 4, buffer[i + length:]
            if kind == 3 and len(body) >= 2:
                tlen = struct.unpack(">H", body[:2])[0]
                topic = body[2:2 + tlen].decode("utf-8", "replace")
                rest = body[2 + tlen:]
                out.append((topic, rest.decode("utf-8", "replace")[:300]))
        return buffer
