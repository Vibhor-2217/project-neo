"""Is this link or message a phishing attempt? Judged from the text alone. The link is never opened, so checking it cannot hurt you.

A "likely safe" answer only means no warning signs were found; it is never a guarantee.
"""

import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field

from neo.defence.scan import Finding

BRANDS = {"paypal": "paypal.com", "google": "google.com", "microsoft": "microsoft.com", "apple": "apple.com", "amazon": "amazon.com", "netflix": "netflix.com",
          "facebook": "facebook.com", "instagram": "instagram.com", "whatsapp": "whatsapp.com", "linkedin": "linkedin.com", "dropbox": "dropbox.com", "github": "github.com",
          "sbi": "sbi.co.in", "hdfc": "hdfcbank.com", "icici": "icicibank.com", "paytm": "paytm.com", "flipkart": "flipkart.com", "outlook": "outlook.com", "office365": "office.com"}
BRAND_OK = {"microsoft": {"microsoftonline.com", "live.com", "office.com", "windows.com", "azure.com", "sharepoint.com", "bing.com", "msn.com", "office365.com"},
            "google": {"googleapis.com", "gstatic.com", "youtube.com", "googleusercontent.com", "gmail.com", "goo.gl"}, "apple": {"icloud.com"},
            "amazon": {"amazonaws.com", "amazon-adsystem.com"}, "facebook": {"fb.com", "meta.com", "fbcdn.net"}, "github": {"githubusercontent.com", "github.io"},
            "dropbox": {"dropboxapi.com"}, "linkedin": {"licdn.com"}, "outlook": {"office.com", "live.com"}, "office365": {"office.com"}}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "cutt.ly", "rb.gy", "shorturl.at", "tiny.cc", "buff.ly"}
RISKY_TLDS = {"zip", "mov", "tk", "top", "xyz", "click", "country", "gq", "ml", "cf", "ga", "work", "support", "rest", "loan", "kim", "men", "icu", "cam"}
LOGIN_WORDS = ("login", "signin", "sign-in", "verify", "secure", "account", "update", "confirm", "password", "wallet", "bank", "billing", "suspended", "unlock")
TWO_PART_TLDS = {"co.in", "co.uk", "com.au", "co.jp", "com.br", "co.za", "org.uk", "ac.in", "gov.in", "com.sg"}
URGENT = ("urgent", "immediately", "within 24 hours", "account will be", "suspended", "locked", "verify your", "confirm your", "unusual activity", "final notice", "act now",
          "expires today", "limited time", "click here", "failure to", "security alert")
CREDENTIAL_ASK = ("password", "otp", "one-time", "pin ", "cvv", "card number", "ssn", "social security", "aadhaar", "bank details", "login details", "seed phrase", "recovery phrase")
MONEY_ASK = ("gift card", "wire transfer", "bitcoin", "crypto", "western union", "processing fee", "claim your prize", "you have won", "lottery", "inheritance")


def registered_domain(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in TWO_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _skeleton(text: str) -> str:
    """A lookalike-proof spelling: digits that stand for letters, and doubled letters, are normalised."""
    table = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "@": "a", "!": "i"})
    return re.sub(r"(.)\1+", r"\1", text.lower().translate(table).replace("rn", "m").replace("vv", "w"))


def _edit_distance(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 3
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        new = [i]
        for j, cb in enumerate(b, 1):
            new.append(min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (ca != cb)))
        row = new
    return row[-1]


def check_url(url: str) -> Finding:
    """Warning signs in an address. Score 5 or more: do not open it."""
    raw = (url or "").strip().strip("<>\"'")
    finding = Finding(raw[:80], 0)
    if not raw:
        finding.reasons.append("no address given")
        return finding
    def flag(points: int, reason: str) -> None:
        finding.score += points
        finding.reasons.append(reason)

    scheme = re.match(r"^\s*(javascript|data|vbscript|file|blob)\s*:", raw, re.I)
    if scheme:
        flag(6, f"a {scheme.group(1).lower()}: link can run code or read files instead of opening a website")
        return finding
    parsed = urllib.parse.urlsplit(raw if "://" in raw else "//" + raw)
    try:
        host = (parsed.hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        finding.score, finding.reasons = 3, ["I couldn't find a website name in it"]
        return finding
    if re.fullmatch(r"[\d.]+|[0-9a-f:]+", host) and (host.count(".") == 3 or ":" in host):
        flag(4, "the address is a bare number, not a website name")
    if "@" in (parsed.netloc or "").split("]")[-1].rsplit(":", 1)[0] or "@" in raw.split("?")[0].split("//", 1)[-1].split("/")[0]:
        flag(5, "it has an @ sign, which can hide the real website (everything before the @ is ignored)")
    if host.startswith("xn--") or ".xn--" in host:
        flag(5, "the name uses international characters that can imitate a real site (punycode)")
    elif any(unicodedata.category(c) == "Lo" or ord(c) > 127 for c in host):
        flag(5, "the name contains letters from another alphabet that can imitate a real site")
    domain = registered_domain(host)
    tld = domain.rsplit(".", 1)[-1]
    if tld in RISKY_TLDS:
        flag(2, f"the ending .{tld} is often used for throwaway sites")
    if domain in SHORTENERS or host in SHORTENERS:
        flag(2, "a link shortener hides where it really goes")
    labels = host.split(".")
    if len(labels) >= 5:
        flag(2, "the name has a long chain of parts, a common trick")
    if parsed.scheme == "http" and any(w in raw.lower() for w in LOGIN_WORDS):
        flag(3, "it asks for a sign-in or account action over an unencrypted http link")
    for brand, real in BRANDS.items():
        real_domain = registered_domain(real)
        if domain == real_domain or domain.endswith("." + real_domain) or domain in BRAND_OK.get(brand, ()):
            break
        if domain.split(".")[0] == brand and tld not in RISKY_TLDS:           # the brand's own regional site: amazon.in, google.co.in
            break
        if brand in host.replace("-", "").replace(".", "") or any(_edit_distance(_skeleton(label), brand) <= 1 and len(brand) >= 5 for label in re.split(r"[.-]", host)):
            flag(5, f"it looks like {brand} but the real address is {real_domain}")
            break
    else:
        pass
    lowered = (parsed.path + "?" + (parsed.query or "")).lower()
    hits = [w for w in LOGIN_WORDS if w in host or w in lowered]
    if len(hits) >= 2 and finding.score:
        flag(1, "it mixes account words (" + ", ".join(hits[:3]) + ") into the address")
    if len(raw) > 200:
        flag(1, "the address is unusually long")
    if re.search(r"%[0-9a-f]{2}.*%[0-9a-f]{2}.*%[0-9a-f]{2}.*%[0-9a-f]{2}", raw.lower()):
        flag(1, "much of the address is hidden with percent codes")
    return finding


@dataclass
class MessageVerdict:
    score: int
    reasons: list[str] = field(default_factory=list)
    links: list[Finding] = field(default_factory=list)

    @property
    def level(self) -> str:
        return "likely phishing" if self.score >= 7 else "suspicious" if self.score >= 3 else "no obvious warning signs"


_HREF = re.compile(r"""<a\s[^>]*href\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", re.I | re.S)
_BARE = re.compile(r"https?://[^\s<>\"')]+|www\.[^\s<>\"')]+", re.I)


def check_message(text: str) -> MessageVerdict:
    """Judge an email or message you pasted or copied: its wording and every link in it."""
    body = text or ""
    low = body.lower()
    verdict = MessageVerdict(0)

    def flag(points: int, reason: str) -> None:
        verdict.score += points
        verdict.reasons.append(reason)

    urgent = [w for w in URGENT if w in low]
    if len(urgent) >= 2:
        flag(2, "it pressures you to act fast (" + ", ".join(urgent[:3]) + ")")
    ask = [w.strip() for w in CREDENTIAL_ASK if w in low]
    if ask:
        flag(3, "it asks for private details (" + ", ".join(ask[:3]) + "): real companies do not ask for these by message")
    money = [w for w in MONEY_ASK if w in low]
    if money:
        flag(3, "it mentions money tricks (" + ", ".join(money[:3]) + ")")
    if re.search(r"\.(?:exe|scr|bat|cmd|js|vbs|jar|msi|iso|lnk)\b", low) or re.search(r"\.(?:docm|xlsm|pptm)\b", low):
        flag(3, "it mentions an attachment type that can run programs or macros")
    seen = set()
    for href, label in _HREF.findall(body):
        shown = re.sub(r"<[^>]+>", "", label).strip()
        if re.match(r"(?:https?://|www\.)", shown, re.I) and registered_domain(urllib.parse.urlsplit(href if "://" in href else "//" + href).hostname or "") != \
                registered_domain(urllib.parse.urlsplit(shown if "://" in shown else "//" + shown).hostname or ""):
            flag(5, f"a link says {shown[:40]} but really goes to {href[:60]}")
        seen.add(href)
    for link in list(seen) + [m.group(0).rstrip(".,;") for m in _BARE.finditer(body)]:
        result = check_url(link)
        if result.score:
            verdict.links.append(result)
    for link in verdict.links:
        verdict.score += min(link.score, 5)
    if re.search(r"(?i)dear (?:customer|user|client|member|valued)", body):
        flag(1, "it greets you with a generic name")
    return verdict


def describe_url(finding: Finding) -> str:
    if not finding.score:
        return f"{finding.subject}: no warning signs in the address itself. That is not a guarantee. I did not open it."
    verdict = "DANGEROUS, do not open it" if finding.score >= 5 else "suspicious, be careful"
    return f"{finding.subject}: {verdict}.\n" + "\n".join(f"- {r}" for r in finding.reasons) + "\nI did not open the link."


def describe_message(verdict: MessageVerdict) -> str:
    lines = [f"This looks like: {verdict.level}."] + [f"- {r}" for r in verdict.reasons]
    lines += [f"- link {l.subject}: " + "; ".join(l.reasons) for l in verdict.links[:5]]
    if verdict.score < 3:
        lines.append("No obvious warning signs, but that is not a guarantee. If it asks you to act, go to the company's real website yourself.")
    else:
        lines.append("Do not click anything in it, and do not reply with private details. I opened nothing.")
    return "\n".join(lines)
