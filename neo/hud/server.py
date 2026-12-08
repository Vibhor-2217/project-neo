"""The HUD server: a small local web page that shows what NEO is doing and lets you type commands.

Security, because this is a door into an assistant that can act on your computer:
  * it listens on 127.0.0.1 only, never on the network;
  * every request must carry a random token that is generated at start-up and embedded in the page;
  * the Host header must be 127.0.0.1 or localhost, which defeats "DNS rebinding" (a web page on the
    internet tricking your browser into talking to this server);
  * commands go through exactly the same safety checks as spoken ones.
Nothing is loaded from the internet, and the page writes text with textContent, never as HTML.
"""

import base64
import json
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from neo.events import EventHub
from neo.hud.control import ControlError

MAX_COMMAND_CHARS = 500
PAGE = Path(__file__).with_name("index.html")
PANEL = Path(__file__).with_name("panel.html")


class InfoFeeder(threading.Thread):
    """Refreshes the numbers on the dashboard (machine health, timers, applications) every few seconds."""

    def __init__(self, hub: EventHub, provider: Callable[[], dict], interval_s: float = 3.0):
        super().__init__(name="hud-feeder", daemon=True)
        self.hub, self.provider, self.interval_s = hub, provider, interval_s
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                for key, value in self.provider().items():
                    self.hub.set_info(key, value)
            except Exception:                                  # a failed reading must never take the HUD down
                pass
            self._stop_event.wait(self.interval_s)

    def stop(self) -> None:
        self._stop_event.set()


class _ExclusiveServer(ThreadingHTTPServer):
    """On Windows the default lets a second program bind the same port and quietly share (or steal) the
    traffic. Claim the port exclusively instead, so a busy port is reported and the next one is used."""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class HudServer:
    def __init__(self, hub: EventHub, submit: Callable[[str], None], info_provider: Callable[[], dict] | None = None,
                 host: str = "127.0.0.1", port: int = 8765, token: str | None = None, control=None, camera_preview=None):
        self.hub, self.submit, self.info_provider = hub, submit, info_provider
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("the HUD must listen on loopback")
        self.host, self.port = host, port
        self.token = token or secrets.token_urlsafe(24)
        self.pairing_password = secrets.token_urlsafe(16)
        self.control = control                                 # the control centre (Phase 11), or None for the plain dashboard
        self.camera_preview = camera_preview                   # neo.sight.camera_watch.Preview, or None
        self.last_seen = 0.0                                   # when a dashboard page last asked for anything
        self._server: ThreadingHTTPServer | None = None
        self._feeder: InfoFeeder | None = None

    def present(self, within: float = 6.0) -> bool:
        """Is a dashboard page open right now? Approval questions go to it only if so."""
        return time.time() - self.last_seen < within

    def _api_get(self, name: str, query: dict) -> dict | list:
        c = self.control
        if name == "glance":                                   # works without the control centre: empty lists then
            try:
                from neo.hud.feeds import build_glance
                return build_glance(c)
            except Exception:
                return {"news": [], "reference": [], "updates": [], "mail": [], "counts": {"news": 0, "reference": 0}}
        if name == "camera":                                   # the last picture NEO took: memory only, expires on its own
            item = self.camera_preview.get(query.get("seen", "")) if self.camera_preview is not None else None
            return item or {"image": None}
        if c is None:
            raise ControlError("the control centre is not available")
        if name == "overview":
            return c.overview()
        if name == "approvals":
            return c.approvals.view()
        if name == "timeline":
            return c.timeline()
        if name == "memory":
            return c.memories(query.get("kind", ""), query.get("q", ""))
        if name == "notifications":
            return c.notifications.view()
        if name == "models":
            return c.model_view()
        if name == "permissions":
            return c.permissions()
        if name == "insights":
            return c.insights()
        if name == "voices":
            return c.voices()
        raise KeyError(name)

    def _api_post(self, name: str, body: dict) -> dict:
        c = self.control
        if c is None:
            raise ControlError("the control centre is not available")
        if name == "approve":
            ok, message = c.approvals.resolve(int(body.get("id", 0)), str(body.get("decision", "")), str(body.get("phrase", "")))
            if not ok:
                raise ControlError(message)
            return {"ok": True, "message": message}
        if name == "memory_edit":
            return c.memory_edit(str(body.get("id", "")), str(body.get("text", ""))[:500])
        if name == "memory_delete":
            return c.memory_delete(str(body.get("id", "")))
        if name == "memory_answer":
            return c.memory_answer(str(body.get("which", "")))
        if name == "notify_read":
            ids = body.get("ids")
            return {"ok": True, "changed": c.notifications.mark_read([int(i) for i in ids] if isinstance(ids, list) else None)}
        if name == "notify_clear":
            return {"ok": True, "removed": c.notifications.clear_read()}
        if name == "model_set":
            return c.set_model(str(body.get("role", "")), str(body.get("name", "")))
        if name == "stand_down":
            return c.stand_down()
        if name == "resume":
            return c.resume()
        if name == "signal":
            return c.set_signal(str(body.get("name", "")), body.get("on") is True)
        if name == "away":
            return c.set_away(body.get("on") is True, str(body.get("watch", "")))
        if name == "correction":
            return c.correction(int(body.get("n", 0)), str(body.get("action", "")))
        if name == "voice_set":
            return c.set_voice(str(body.get("key", "")))
        raise KeyError(name)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> str:
        """Start serving in the background. If the port is busy, the next free one is used."""
        last_error = None
        for offset in range(0, 10 if self.port else 1):
            try:
                self._server = _ExclusiveServer((self.host, self.port + offset if self.port else 0), self._handler())
                break
            except OSError as exc:
                last_error = exc
        else:
            raise RuntimeError(f"could not open the dashboard port: {last_error}")
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, name="hud-server", daemon=True).start()
        if self.info_provider is not None:
            self._feeder = InfoFeeder(self.hub, self.info_provider)
            self._feeder.start()
        return self.url

    def stop(self) -> None:
        if self._feeder:
            self._feeder.stop()
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    # ------------------------------------------------------------------ requests
    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):                      # no console noise
                pass

            def _send(self, status: int, body: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if status == 401:
                    self.send_header("WWW-Authenticate", 'Basic realm="NEO - use neo and the password in your terminal"')
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; frame-ancestors 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; manifest-src 'self'; img-src data:")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, payload: dict) -> None:
                self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").split(":")[0].lower()
                return host in ("127.0.0.1", "localhost")

            def _token_ok(self) -> bool:
                return secrets.compare_digest(self.headers.get("X-NEO-Token", ""), server.token)

            def do_GET(self):
                if not self._host_ok():
                    return self._json(403, {"error": "bad host"})
                path, _, query = self.path.partition("?")
                if path in ("/", "/panel"):
                    expected = b"Basic " + base64.b64encode(("neo:" + server.pairing_password).encode())
                    supplied = self.headers.get("Authorization", "").encode("latin-1")
                    if not secrets.compare_digest(expected, supplied):
                        return self._json(401, {"error": "Use the session password from the NEO terminal."})
                if path == "/":
                    page = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", server.token)
                    return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                if path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                if path == "/workspace.css":
                    return self._send(200, PAGE.with_name("workspace.css").read_bytes(), "text/css; charset=utf-8")
                if path == "/manifest.json":
                    manifest = json.dumps({
                        "name": "NEO — Personal Assistant", "short_name": "NEO", "start_url": "/",
                        "display": "standalone", "background_color": "#142221", "theme_color": "#142221",
                    }).encode("utf-8")
                    return self._send(200, manifest, "application/manifest+json; charset=utf-8")
                if path == "/panel":
                    page = PANEL.read_text(encoding="utf-8").replace("__TOKEN__", server.token)
                    return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                if path.startswith("/api/"):
                    if not self._token_ok():
                        return self._json(403, {"error": "bad token"})
                    server.last_seen = time.time()
                    params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
                    params = {k: urllib.parse.unquote_plus(v)[:200] for k, v in params.items()}
                    try:
                        return self._json(200, {"data": server._api_get(path[5:], params)})
                    except KeyError:
                        return self._json(404, {"error": "not found"})
                    except ControlError as exc:
                        return self._json(400, {"error": str(exc)})
                if path == "/state":
                    if not self._token_ok():
                        return self._json(403, {"error": "bad token"})
                    server.last_seen = time.time()
                    after = 0
                    for part in query.split("&"):
                        if part.startswith("after=") and part[6:].isdigit():
                            after = int(part[6:])
                    return self._json(200, server.hub.snapshot(after))
                return self._json(404, {"error": "not found"})

            def do_POST(self):
                if not self._host_ok():
                    return self._json(403, {"error": "bad host"})
                if self.path.startswith("/api/"):
                    if not self._token_ok():
                        return self._json(403, {"error": "bad token"})
                    if "application/json" not in (self.headers.get("Content-Type") or ""):
                        return self._json(415, {"error": "send JSON"})
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        if not 0 <= length <= 4096:
                            return self._json(400, {"error": "bad length"})
                        body = json.loads(self.rfile.read(length) or b"{}")
                        if not isinstance(body, dict):
                            raise ValueError
                    except (ValueError, TypeError):
                        return self._json(400, {"error": "bad request"})
                    server.last_seen = time.time()
                    try:
                        return self._json(200, server._api_post(self.path[5:], body))
                    except KeyError:
                        return self._json(404, {"error": "not found"})
                    except (ControlError, ValueError, TypeError) as exc:
                        return self._json(400, {"error": str(exc)})
                if self.path != "/command":
                    return self._json(404, {"error": "not found"})
                if not self._token_ok():
                    return self._json(403, {"error": "bad token"})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096:
                        return self._json(400, {"error": "bad length"})
                    text = str(json.loads(self.rfile.read(length)).get("text", "")).strip()
                except (ValueError, AttributeError):
                    return self._json(400, {"error": "bad request"})
                if not text or len(text) > MAX_COMMAND_CHARS:
                    return self._json(400, {"error": f"send between 1 and {MAX_COMMAND_CHARS} characters"})
                server.submit(text)
                return self._json(200, {"ok": True})

        return Handler
