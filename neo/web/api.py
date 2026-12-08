"""Calling a web API you configured: read-only GET requests, with the key kept in the Windows Credential Manager.

The list of APIs lives in neo/config.py (API_ENDPOINTS) and cannot be changed by voice. Each entry names a base address (https,
public), and optionally the name of a secret and the header to send it in. The key is added at the moment of the request, never
written into an address, a log or an answer. Responses are cut to a safe length. Only GET: nothing here changes anything remotely.
"""

import json
import re
import urllib.parse
import urllib.request
from typing import Callable

from neo.core.secrets import SecretStore
from neo.web.policy import USER_AGENT, RateLimiter, WebError, check_url, domain_of, safe_opener

MAX_BYTES = 40_000


class ApiClient:
    def __init__(self, endpoints: dict[str, dict], secrets: SecretStore | None = None, rate: RateLimiter | None = None,
                 opener: Callable | None = None, audit=None, allow_local: bool = False):
        self.endpoints = {k.lower(): dict(v) for k, v in endpoints.items()}          # a copy: voice cannot add to it
        self.secrets, self.rate, self.audit, self.allow_local = secrets, rate or RateLimiter(), audit, allow_local
        self.opener = opener or self._open

    def _open(self, request: urllib.request.Request) -> tuple[int, bytes]:
        def origin(url):
            parts = urllib.parse.urlsplit(url)
            return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)

        def same_site(new: str) -> None:                  # a redirect must never carry the API key to another site
            if origin(new) != origin(request.full_url):
                raise WebError(f"the API tried to send me to {domain_of(new)}, so I stopped")

        with safe_opener(self.allow_local, check=same_site).open(request, timeout=15) as response:
            return response.status, response.read(MAX_BYTES)

    def names(self) -> list[str]:
        return sorted(self.endpoints)

    def get(self, name: str, path: str = "/", params: dict | None = None) -> dict | list | str:
        endpoint = self.endpoints.get(name.lower())
        if endpoint is None:
            allowed = ", ".join(self.names()) or "none set up yet (add one in neo/config.py)"
            raise WebError(f"I have no API called '{name}'. Available: {allowed}")
        base = check_url(endpoint["base"], self.allow_local)
        if not path.startswith("/") or path.startswith("//") or ".." in path or re.search(r"[\s\\]", path):
            raise WebError("that API path is not allowed")
        query = urllib.parse.urlencode({k: str(v) for k, v in (params or {}).items() if re.fullmatch(r"[\w.\-]{1,40}", str(k))})
        url = base.rstrip("/") + path + (("?" + query) if query else "")
        if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(base).netloc:
            raise WebError("that address leaves the API's own site")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        secret_name = endpoint.get("secret")
        if secret_name:
            if not self.allow_local and urllib.parse.urlsplit(base).scheme != "https":
                raise WebError("An API with a key requires HTTPS.")
            if self.secrets is None or not (key := self.secrets.get(secret_name)):
                raise WebError(f"the key '{secret_name}' for {name} is not in the Credential Manager")
            header = endpoint.get("header", "Authorization")
            headers[header] = endpoint.get("prefix", "Bearer " if header == "Authorization" else "") + key
        self.rate.wait(domain_of(url))
        if self.audit:
            self.audit.record("api_call", api=name, path=path, params=list((params or {}).keys()))
        try:
            status, body = self.opener(urllib.request.Request(url, headers=headers, method="GET"))
        except OSError as exc:
            raise WebError(f"the {name} service did not answer ({str(exc)[:80]})") from exc
        text = body.decode("utf-8", errors="replace")
        try:
            return json.loads(text)
        except ValueError:
            return text[:2000]
