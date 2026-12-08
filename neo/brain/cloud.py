"""Optional opt-in Cloud Reasoning Mode (off by default, zero new dependencies).

NEO stays 100% local by default. A user who wants frontier-class reasoning for complex planning, coding,
or writing can store an API key in Windows Credential Manager (`SecretStore().set("cloud_api_key", ...)`),
configure an endpoint/model in `data/settings.json`, and invoke it explicitly.

Every outbound request is logged automatically by the Privacy Ledger (`neo/ledger.py`).
"""

from __future__ import annotations

import json
import urllib.request
from typing import Callable

from neo.core.secrets import SecretStore


class CloudError(Exception):
    """Cloud reasoning is not configured or could not be reached."""


class CloudBrain:
    """OpenAI-compatible /chat/completions client using only Python's built-in urllib."""

    def __init__(self, get_key: Callable[[], str | None], url: str = "https://api.openai.com/v1/chat/completions",
                 model: str = "gpt-4o-mini", timeout_s: float = 30.0, post: Callable | None = None):
        self._get_key = get_key
        self.url = url
        self.model = model
        self.timeout_s = timeout_s
        self._post = post

    @classmethod
    def from_secrets(cls, secrets: SecretStore | None = None, url: str = "https://api.openai.com/v1/chat/completions",
                     model: str = "gpt-4o-mini") -> "CloudBrain":
        store = secrets or SecretStore()
        return cls(lambda: store.get("cloud_api_key"), url=url, model=model)

    def configured(self) -> bool:
        try:
            return bool(self._get_key())
        except Exception:
            return False

    def complete(self, system: str, prompt: str) -> str:
        key = self._get_key()
        if not key:
            raise CloudError("Cloud reasoning is not set up. Store an API key in Windows Credential Manager to enable it.")
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.3,
        }
        if self._post is not None:
            data = self._post(self.url, payload, key)
        else:
            req = urllib.request.Request(
                self.url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                raise CloudError(f"Could not reach the cloud model ({exc})") from exc
        choices = data.get("choices") or []
        if not choices:
            raise CloudError("The cloud model returned no answer.")
        return str(choices[0].get("message", {}).get("content", "")).strip()
