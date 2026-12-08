"""Does this text hold passwords or keys? Decided from the content, not the file name.

A file called passwords.txt that holds ideas for a password manager is ordinary; notes.txt with "gmail: me@x.com / Tiger#2024" is not.
NEO reads files for the owner, and anything it reads can reach the screen, the voice, the model's context and logs, so a file that
looks like it holds credentials is refused (the owner can still open it themselves).

Counted: private key blocks, well-known token formats, and credential lines whose value looks like a real password. Not counted:
the word "password" in prose ("reset your password on the site"), placeholders (<your password>, changeme, ***), and code that
takes the secret from somewhere else (os.environ[...], input(), getenv).
"""

import math
import re

_PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----\s*(?:[\w:\- ]+\n)*[A-Za-z0-9+/=\s]{120,}")   # a real key has a body
_TOKENS = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "an AWS access key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "a GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"), "a GitHub token"),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}\b"), "an API key"),
    (re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b"), "a Slack token"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "a Google API key"),
    (re.compile(r"\b[rs]k_live_[A-Za-z0-9]{20,}\b"), "a payment API key"),
]
# "password: X", "DB_PASSWORD=X", "api_key = 'X'", "pin - 4821"
_CRED_LINE = re.compile(r"(?i)(?:^|[\s,;{\"'(])(?P<key>(?:[\w.\-]*[_.\-])?(?:password|passwd|passcode|pass|pwd|pin|secret|api[_\-]?key|apikey|access[_\-]?key|"
                        r"private[_\-]?key|client[_\-]?secret|auth[_\-]?token|token|cvv|otp|pass ?phrase))[\"']?\s*(?::|=>|=|\s-\s|\s+is\s+)\s*(?P<value>.+)$")
# "gmail - me@x.com / Tiger#2024", "bank: asha123 | Pa55word!": an account and a password on one line
_ACCOUNT_LINE = re.compile(r"(?i)^[\w .\-]{2,30}\s*[:\-]\s*\S+@\S+\s*[/|,]\s*(?P<value>\S{6,64})\s*$")
_PLACEHOLDER = re.compile(r"(?i)^(?:<[^>]*>|\{[^}]*\}|\$\{?[\w]+\}?|%[\w]+%|\*+|x+|\.+|-+|_+|none|null|nil|true|false|yes|no|required|optional|"
                          r"changeme|change_me|password|your[_\- ]?\w+|example\w*|placeholder|todo|tbd|redacted|hidden|secret|\"\"|'')$")
_FROM_ELSEWHERE = re.compile(r"(?i)\b(?:os\.environ|getenv|environ\.get|env\(|process\.env|input\(|getpass|keyring|config\[|settings\.|secrets\.|"
                             r"vault|credential manager|prompt\()")


def _entropy(text: str) -> float:
    counts = {c: text.count(c) for c in set(text)}
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values()) if text else 0.0


def _looks_like_a_password(value: str, key: str = "", code: bool = False) -> bool:
    raw = value.strip()
    quoted = re.match(r"^[\"'`](?P<inner>[^\"'`]*)[\"'`]", raw)
    if quoted:
        value = quoted.group("inner")
    elif code:
        return False                                  # in source code only a written-out string can be a secret; anything else is code
    else:
        if re.search(r"[(){}\[\];]|=>|\w\.\w+\(|^\w+\.\w", raw):
            return False                              # token = jwt.sign(...), self.token = tok_id: an expression, not a value
        value = raw.rstrip(".,;:!?)").strip()
    if not value or _PLACEHOLDER.match(value) or " " in value and len(value.split()) > 2:      # a placeholder, or a sentence after the word
        return False
    if "..." in value or re.search(r"(?i)x{4,}|\*{3,}|^\[\w+\]$|example|dummy|fake|sample|%[sd]|\{\w*\}|abcdefg|1234567", value):
        return False                                  # "sk-...", "[PAD]", "xxxx", "%s:%s": an example or a template, not a real key
    value = value.split()[0] if value.split() else value
    if not 4 <= len(value) <= 200 or _PLACEHOLDER.match(value) or _FROM_ELSEWHERE.search(value):
        return False
    if value.isdigit():
        return 4 <= len(value) <= 8 and bool(re.search(r"(?i)pin|passcode|otp|cvv|password|pwd", key))     # a PIN, said as one
    has_digit_or_symbol = bool(re.search(r"[\d\W_]", value))
    kinds = sum(bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^\w]"))
    return (kinds >= 2 and has_digit_or_symbol) or (len(value) >= 12 and _entropy(value) >= 3.5)


CODE_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb", ".php", ".kt", ".swift", ".html", ".css"}
_TEST_FILE = re.compile(r"(?i)(?:^|[\\/])(?:tests?|__tests__|spec)[\\/]|(?:^|[\\/])test_[^\\/]*$|[._](?:test|spec)\.\w+$")


def find_secrets(text: str, name: str = "", limit_lines: int = 4000) -> str:
    """Why `text` looks like it holds credentials ("a private key", "2 password lines"), or "" when it looks ordinary.
    `name` (the file's path) helps: in source code only written-out strings count, and test files' made-up passwords do not."""
    if not text:
        return ""
    if _PRIVATE_KEY.search(text):
        return "a private key"
    for pattern, what in _TOKENS:
        found_token = pattern.search(text)
        if found_token and not re.search(r"(?i)example|dummy|fake|sample|x{6,}|abcdefgh|12345678", found_token.group(0)):
            return what
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if _TEST_FILE.search(name or ""):
        return ""                                    # a test's "hunter2" is made up; real keys above are still caught
    code = suffix in CODE_SUFFIXES
    found = 0
    for line in text.splitlines()[:limit_lines]:
        line = line.strip()
        if not line or len(line) > 300 or _FROM_ELSEWHERE.search(line):
            continue
        cred = _CRED_LINE.search(line)
        if cred and _looks_like_a_password(cred.group("value"), cred.group("key"), code):
            found += 1
            continue
        account = _ACCOUNT_LINE.match(line)
        if account and not code and _looks_like_a_password(account.group("value"), "password"):
            found += 1
    if found:
        return f"{found} password or key line{'s' if found != 1 else ''}"
    return ""
