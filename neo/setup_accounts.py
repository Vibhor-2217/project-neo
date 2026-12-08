"""Securely connect read-only Email (IMAP) and Calendar (Google/Outlook .ics feed) to NEO.

    python -m neo.setup_accounts            interactive setup
    python -m neo.setup_accounts --status   show what is connected (never prints passwords or URLs)
    python -m neo.setup_accounts --remove   delete stored email/calendar secrets from Windows Credential Manager

Security:
* App passwords and private .ics URLs are stored ONLY in the Windows Credential Manager (via `keyring` / `SecretStore`).
* They are NEVER written to `data/settings.json`, logs, or source code.
* NEO's mail client is strictly read-only (IMAP EXAMINE / SELECT readonly=True); it can never send or delete email.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from neo.config import Settings
from neo.core.secrets import SecretStore
from neo.work.calendar import parse_ics
from neo.work.mail import ImapMailbox, MailError

PROVIDERS = {
    "1": ("Gmail", "imap.gmail.com"),
    "2": ("Outlook / Hotmail / Office 365", "outlook.office365.com"),
    "3": ("iCloud Mail", "imap.mail.me.com"),
    "4": ("Custom IMAP server", ""),
}


def status(secrets: SecretStore | None = None, settings: Settings | None = None) -> dict:
    secrets = secrets or SecretStore()
    settings = settings or Settings.load()
    return {
        "mail_host": settings.mail_host or "",
        "mail_user": settings.mail_user or "",
        "mail_password_stored": bool(secrets.get("mail_app_password")),
        "calendar_ics_url_stored": bool(secrets.get("calendar_ics_url")),
        "calendar_ics_path": settings.ics_path or "",
        "google_calendar_oauth": bool(settings.google_calendar and secrets.get("google_access_token")),
    }


def _normalise_password(host: str, raw: str) -> tuple[str, str]:
    """Strip invisible whitespace; for Gmail/iCloud 16-char App Passwords (shown as 'xxxx xxxx xxxx xxxx'), remove internal spaces.
    Returns (cleaned_password, warning_if_any)."""
    import re
    cleaned = raw.strip()
    compact = re.sub(r"\s+", "", cleaned)
    is_gmail = "gmail" in host.lower()
    is_icloud = "icloud" in host.lower() or "me.com" in host.lower()
    if (is_gmail or is_icloud) and len(compact) == 16 and compact.isalpha():
        return compact, ""
    if is_gmail and len(compact) != 16:
        return compact or cleaned, (
            "Gmail requires a 16-letter App Password (not your regular Gmail password). "
            "Make sure 2-Step Verification is ON, then create one at https://myaccount.google.com/apppasswords"
        )
    return cleaned, ""


def save_mail(host: str, user: str, app_password: str, secrets: SecretStore | None = None,
              test_connection: bool = True) -> tuple[bool, str]:
    """Store host/user in settings.json and password ONLY in Windows Credential Manager."""
    host, user = host.strip(), user.strip()
    password, hint = _normalise_password(host, app_password)
    if not (host and user and password):
        return False, "Host, email address, and app password are all required."
    if test_connection:
        try:
            box = ImapMailbox(host, user, password)
            unread = box.unread(limit=3)
            msg = f"Verified read-only IMAP sign-in ({len(unread)} recent unread message(s) seen)."
        except MailError as exc:
            extra = (f"\n  Fix: {hint}" if hint else
                     "\n  Checklist for Gmail:\n"
                     "   1. Turn ON 2-Step Verification in your Google Account.\n"
                     "   2. Create a 16-letter App Password at https://myaccount.google.com/apppasswords (do NOT use your normal Gmail password).\n"
                     "   3. Paste all 16 letters (spaces are fine — NEO removes them automatically).\n"
                     "   4. In Gmail web -> Settings -> See all settings -> Forwarding and POP/IMAP -> Enable IMAP.")
            return False, f"Sign-in check failed: {exc}{extra}"
    else:
        msg = "Saved without live sign-in check."
    store = secrets or SecretStore()
    store.set("mail_app_password", password)
    Settings.load().save_overrides(mail_host=host, mail_user=user)
    return True, msg + " Password stored securely in Windows Credential Manager."


def save_calendar_ics_url(url: str, secrets: SecretStore | None = None, test_fetch: bool = True) -> tuple[bool, str]:
    """Store private Google/Outlook .ics URL ONLY in Windows Credential Manager."""
    url = url.strip()
    if not url.startswith(("https://", "http://")):
        return False, "Calendar URL must start with https://"
    if test_fetch:
        try:
            import urllib.request
            req = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                events = parse_ics(resp.read().decode("utf-8", errors="ignore"), "online calendar")
            msg = f"Verified calendar feed ({len(events)} event(s) parsed)."
        except Exception as exc:
            return False, f"Could not fetch calendar feed: {exc}"
    else:
        msg = "Saved without live fetch check."
    store = secrets or SecretStore()
    store.set("calendar_ics_url", url)
    return True, msg + " URL stored securely in Windows Credential Manager."


def save_cloud_key(api_key: str, secrets: SecretStore | None = None) -> tuple[bool, str]:
    """Store optional opt-in cloud reasoning API key ONLY in Windows Credential Manager."""
    key = api_key.strip()
    if len(key) < 10:
        return False, "That does not look like a valid API key."
    store = secrets or SecretStore()
    store.set("cloud_api_key", key)
    return True, "Cloud API key stored securely in Windows Credential Manager. Say 'deep think about ...' when you want to use it."


def remove_all(secrets: SecretStore | None = None) -> str:
    store = secrets or SecretStore()
    for key in ("mail_app_password", "calendar_ics_url", "google_access_token", "google_refresh_token", "cloud_api_key"):
        try:
            store.delete(key)
        except Exception:
            pass
    Settings.load().save_overrides(mail_host=None, mail_user=None, ics_path=None, google_calendar=False)
    return "Removed stored email and calendar credentials from Windows Credential Manager."


def interactive() -> int:
    print("NEO Secure Account Setup (Read-Only Email & Calendar)")
    print("=" * 54)
    print("Credentials are stored ONLY in Windows Credential Manager.\n")
    choice = input("Set up: [1] Email (IMAP read-only)  [2] Calendar (.ics link)  [3] Both  [q] Quit > ").strip().rstrip(".").lower()
    if choice in ("1", "3"):
        print("\nEmail provider:")
        for k, (label, _) in PROVIDERS.items():
            print(f"  {k}. {label}")
        p = input("Choose [1-4]: ").strip().rstrip(".") or "1"
        host = PROVIDERS.get(p, ("", ""))[1] or input("IMAP host (e.g. imap.gmail.com): ").strip()
        user = input("Email address: ").strip()
        print("Tip: For Gmail, create a 16-character App Password at myaccount.google.com/apppasswords.")
        pw = getpass.getpass("App password (hidden): ")
        ok, msg = save_mail(host, user, pw)
        print(("OK: " if ok else "ERROR: ") + msg)
    if choice in ("2", "3"):
        print("\nCalendar (.ics private read-only link):")
        print("Tip: In Google Calendar -> Settings -> Integrate calendar -> copy 'Secret address in iCal format'.")
        print("     In Outlook -> Settings -> Shared calendars -> Publish a calendar -> ICS link.")
        url = getpass.getpass("Private .ics URL (hidden): ")
        ok, msg = save_calendar_ics_url(url)
        print(("OK: " if ok else "ERROR: ") + msg)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Securely connect read-only Email and Calendar to NEO.")
    parser.add_argument("--status", action="store_true", help="show connection status (never prints secrets)")
    parser.add_argument("--cloud", action="store_true", help="store an optional opt-in cloud API key in Credential Manager")
    parser.add_argument("--remove", action="store_true", help="remove stored email, calendar and cloud credentials")
    args = parser.parse_args(argv)
    if args.cloud:
        key = getpass.getpass("Opt-in Cloud API key (hidden, stored in Windows Credential Manager): ")
        ok, msg = save_cloud_key(key)
        print(("OK: " if ok else "ERROR: ") + msg)
        return 0 if ok else 1
    if args.status:
        st = status()
        print("Email:    " + (f"{st['mail_user']} @ {st['mail_host']} (password in Credential Manager)"
                              if st["mail_host"] and st["mail_password_stored"] else "not connected"))
        cal = ("online .ics feed (in Credential Manager)" if st["calendar_ics_url_stored"]
               else f"local file {st['calendar_ics_path']}" if st["calendar_ics_path"]
               else "Google OAuth" if st["google_calendar_oauth"] else "local NEO calendar only")
        print("Calendar: " + cal)
        return 0
    if args.remove:
        print(remove_all())
        return 0
    return interactive()


if __name__ == "__main__":
    sys.exit(main())
