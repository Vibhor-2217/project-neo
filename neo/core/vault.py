"""Memory encrypted at rest. The key lives in the Windows Credential Manager (never in a file next to the data); the files hold only
ciphertext that also detects tampering (Fernet: AES-128-CBC with an HMAC).

A file that cannot be decrypted is *locked*, not empty: NEO refuses to overwrite it, so a lost or wrong key can never wipe your memory.
"""

from pathlib import Path
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken

MAGIC = "NEOENC1:"
KEY_NAME = "memory_key"


class VaultError(Exception):
    """The file cannot be decrypted (wrong key, damaged, or tampered with)."""


class FileCipher:
    """`get_key()` returns the key text, or None. It is only called when a file must be written encrypted or an encrypted file read."""

    def __init__(self, get_key: Callable[[], str | None], make_key: Callable[[str], None] | None = None, encrypt_on_write: bool = False):
        self._get_key, self._make_key, self.encrypt_on_write = get_key, make_key, encrypt_on_write
        self._fernet: Fernet | None = None

    @classmethod
    def from_secrets(cls, secrets, encrypt_on_write: bool = False) -> "FileCipher":
        return cls(lambda: secrets.get(KEY_NAME), lambda value: secrets.set(KEY_NAME, value), encrypt_on_write)

    def _cipher(self, create: bool) -> Fernet:
        if self._fernet is None:
            try:
                key = self._get_key()
                if not key:
                    if not create or self._make_key is None:
                        raise VaultError("the encryption key is not in the Credential Manager")
                    key = Fernet.generate_key().decode()
                    self._make_key(key)
                    if self._get_key() != key:                       # never encrypt with a key that was not saved
                        raise VaultError("I could not save the key, so I did not encrypt anything")
            except VaultError:
                raise
            except Exception as exc:                                 # the Credential Manager itself failed
                raise VaultError("I could not reach the Credential Manager") from exc
            try:
                self._fernet = Fernet(key.encode())
            except (ValueError, TypeError) as exc:
                raise VaultError("the stored key is not valid") from exc
        return self._fernet

    # ---- text ------------------------------------------------------------------------------------------------------------------
    def encrypt(self, text: str) -> str:
        return MAGIC + self._cipher(create=True).encrypt(text.encode("utf-8")).decode("ascii")

    def decrypt(self, text: str) -> str:
        try:
            return self._cipher(create=False).decrypt(text[len(MAGIC):].encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError, ValueError) as exc:
            raise VaultError("this file cannot be decrypted: wrong key, or it was changed") from exc

    # ---- files -----------------------------------------------------------------------------------------------------------------
    def read_text(self, path: Path) -> str:
        """The plain text of a file, whether it is stored encrypted or (an older file) in plain text."""
        raw = Path(path).read_text(encoding="utf-8")
        return self.decrypt(raw) if raw.startswith(MAGIC) else raw

    def write_text(self, path: Path, text: str, tmp_suffix: str = ".tmp") -> None:
        from neo.core.atomic import write_text_atomic          # flushed, uniquely named temp file, one replace (P12)
        write_text_atomic(Path(path), self.encrypt(text) if self.encrypt_on_write else text)


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_in_place(path: Path, cipher: FileCipher, keep_backup: bool = True) -> str:
    """Encrypt one existing plain file. Returns "encrypted", "already" or "missing". A plain backup is kept next to it unless told otherwise."""
    path = Path(path)
    if not path.exists():
        return "missing"
    if is_encrypted(path):
        return "already"
    plain = path.read_text(encoding="utf-8")
    token = cipher.encrypt(plain)                                # fails before anything is touched if the key cannot be saved
    if cipher.decrypt(token) != plain:                           # prove it reads back before the original is touched
        raise VaultError("the encrypted copy did not read back correctly")
    if keep_backup:
        path.with_suffix(path.suffix + ".plain.bak").write_text(plain, encoding="utf-8")
    from neo.core.atomic import write_text_atomic
    write_text_atomic(path, token)
    return "encrypted"
