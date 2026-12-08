"""Secrets: passwords, tokens and API keys live in the Windows Credential Manager, never in a file.

This uses the `keyring` library, which stores values in the operating system's own vault. A secret is
never written to data/, never logged, and never shown in chat. `redact()` removes anything that looks like a
secret from text before it reaches the audit log or the screen.

If no vault is available the store refuses to save (it does NOT fall back to a file). Tests use an
in-memory vault so they never touch the real Credential Manager.
"""

import re
from typing import Protocol

SERVICE = "NEO"


class SecretError(Exception):
    """A secret could not be stored or read."""


class Vault(Protocol):
    def get_password(self, service: str, name: str) -> str | None: ...
    def set_password(self, service: str, name: str, value: str) -> None: ...
    def delete_password(self, service: str, name: str) -> None: ...


class MemoryVault:
    """A vault that lives only in memory. For tests, and for sessions with no OS vault."""

    def __init__(self):
        self._items: dict[tuple[str, str], str] = {}

    def get_password(self, service, name):
        return self._items.get((service, name))

    def set_password(self, service, name, value):
        self._items[(service, name)] = value

    def delete_password(self, service, name):
        self._items.pop((service, name), None)


def os_vault() -> Vault:
    """The Windows Credential Manager through keyring. Raises SecretError if keyring is missing."""
    try:
        import keyring
    except ImportError as exc:
        raise SecretError("the keyring package is not installed, so secrets cannot be stored safely") from exc
    return keyring


class SecretStore:
    def __init__(self, vault: Vault | None = None, service: str = SERVICE):
        self.vault = vault if vault is not None else os_vault()
        self.service = service
        self._seen: set[str] = set()      # values handed out in this session, so redact() can hide them

    def set(self, name: str, value: str) -> None:
        if not name or not value:
            raise SecretError("a secret needs a name and a value")
        try:
            self.vault.set_password(self.service, name, value)
        except Exception as exc:                       # keyring raises its own error types
            raise SecretError(f"could not store '{name}' in the vault") from exc
        self._seen.add(value)

    def get(self, name: str) -> str | None:
        try:
            value = self.vault.get_password(self.service, name)
        except Exception as exc:
            raise SecretError(f"could not read '{name}' from the vault") from exc
        if value:
            self._seen.add(value)
        return value

    def delete(self, name: str) -> None:
        try:
            self.vault.delete_password(self.service, name)
        except Exception:
            pass                                       # deleting what is not there is fine

    def redact(self, text: str) -> str:
        """`text` with every secret this store has handled replaced by ***, plus anything that looks like one."""
        for value in self._seen:
            if len(value) >= 4:
                text = text.replace(value, "***")
        return redact_patterns(text)


# Things that look like credentials whatever their value: key=..., Bearer tokens, long key-like strings.
_PATTERNS = [
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|authorization|auth)\b(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp]|AKIA)[-_A-Za-z0-9]{16,}\b"),
]


def redact_patterns(text: str) -> str:
    """Hide credential-looking text. Used on everything written to the audit log."""
    text = _PATTERNS[1].sub(lambda m: f"{m.group(1)} ***", text)      # "Bearer <token>" first, so a header keeps its shape
    text = _PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}***" if m.group(3).lower() != "bearer" else m.group(0), text)
    return _PATTERNS[2].sub("***", text)
