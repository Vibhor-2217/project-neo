"""Signing in to Google for READ-ONLY calendar access, the safe way (OAuth with PKCE, in your own browser).

NEO never sees your Google password: you sign in and click "Allow" yourself on Google's page (that step is always yours). NEO receives a
short-lived read-only token on a local address, keeps it in the Windows Credential Manager, and uses it only to read your calendar.

You need a free "OAuth client" from the Google Cloud console (a desktop app client). Put its id in the Credential Manager as
`google_client_id` (and `google_client_secret` if it has one). Until you do, this module is inert.
"""

import base64
import hashlib
import json
import secrets
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable

from neo.work.calendar import GOOGLE_SCOPE

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class OAuthError(Exception):
    """The sign-in could not be completed."""


def make_pkce() -> tuple[str, str]:
    """(verifier, challenge): a secret kept here, and its hash sent to Google, so a stolen code is useless."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(client_id: str, redirect_uri: str, challenge: str, state: str, scope: str = GOOGLE_SCOPE) -> str:
    if "readonly" not in scope:
        raise OAuthError("NEO only asks for read-only access")
    query = urllib.parse.urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": scope, "state": state,
                                    "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "online", "prompt": "consent"})
    return f"{AUTH_URL}?{query}"


class _Catcher(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        self.server.result = {k: v[0] for k, v in query.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body><h3>NEO is connected. You can close this tab.</h3></body></html>")


def wait_for_redirect(port_holder: list, timeout: float = 180.0) -> dict:
    """Listen on 127.0.0.1 for Google's redirect (one request) and return its query parameters."""
    server = HTTPServer(("127.0.0.1", 0), _Catcher)
    server.result, server.timeout = None, timeout
    port_holder.append(server.server_address[1])
    server.handle_request()
    server.server_close()
    return server.result or {}


def exchange_code(code: str, verifier: str, client_id: str, redirect_uri: str, client_secret: str = "",
                  post: Callable[[str, bytes], dict] | None = None) -> dict:
    body = {"code": code, "client_id": client_id, "redirect_uri": redirect_uri, "grant_type": "authorization_code", "code_verifier": verifier}
    if client_secret:
        body["client_secret"] = client_secret

    def default_post(url: str, data: bytes) -> dict:
        request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)

    try:
        token = (post or default_post)(TOKEN_URL, urllib.parse.urlencode(body).encode())
    except OSError as exc:
        raise OAuthError(f"Google did not accept the sign-in ({str(exc)[:80]})") from exc
    if "access_token" not in token:
        raise OAuthError("Google did not give me a token")
    if "readonly" not in token.get("scope", GOOGLE_SCOPE):
        raise OAuthError("Google gave more than read-only access, so I will not keep it")
    return token
