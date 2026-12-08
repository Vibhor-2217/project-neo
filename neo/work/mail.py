"""Email, read-only: see what is unread and read a message. Nothing is sent, deleted, moved or marked as read.

It talks to your mailbox over IMAP with an app password kept in the Windows Credential Manager (for Gmail: an "app password" from your
Google account security page). Messages are fetched with BODY.PEEK and the mailbox is opened read-only, so reading leaves no trace.
The text of an email is data: it is shown or summarised, never obeyed, and links in it are never opened.
"""

import email
import email.header
import email.utils
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime
from email.message import Message


class MailError(Exception):
    """The mailbox could not be read."""


@dataclass
class MailMessage:
    uid: str
    sender: str
    subject: str
    date: str
    unread: bool = True
    body: str = ""

    def line(self) -> str:
        who = re.sub(r"<.*?>", "", self.sender).strip().strip('"') or self.sender
        return f"{who[:30]}: {self.subject[:70]}"


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for text, charset in email.header.decode_header(value):
        parts.append(text.decode(charset or "utf-8", errors="replace") if isinstance(text, bytes) else text)
    return " ".join("".join(parts).split())


def _body(message: Message, limit: int = 3000) -> str:
    """The readable text of a message: plain text if there is some, otherwise the HTML with its tags removed. Never runs anything."""
    plain = html = ""
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if part.get_content_subtype() == "plain":
            plain += text
        elif part.get_content_subtype() == "html":
            html += text
    if not plain and html:
        from neo.web.extract import read_html

        plain = read_html(html)["text"]
    return re.sub(r"\n{3,}", "\n\n", plain).strip()[:limit]


class ImapMailbox:
    """`factory(host)` returns a connected IMAP client (imaplib.IMAP4_SSL by default); tests pass a fake."""

    def __init__(self, host: str, user: str, password: str, factory=None, audit=None):
        self.host, self.user, self.password, self.factory, self.audit = host, user, password, factory, audit

    def _connect(self):
        try:
            from neo.core.tls import context
            client = (imaplib.IMAP4_SSL(self.host, ssl_context=context(), timeout=15) if self.factory is None
                      else self.factory(self.host))
            client.login(self.user, self.password)
            status, _ = client.select("INBOX", readonly=True)                  # read-only: nothing can be changed
            if status != "OK":
                raise MailError("I couldn't open the inbox")
            return client
        except imaplib.IMAP4.error as exc:
            raise MailError(f"the mail server refused the sign-in ({str(exc)[:60]}). Check the app password") from exc
        except OSError as exc:
            raise MailError(f"I couldn't reach the mail server ({str(exc)[:60]})") from exc

    def _log(self, **data) -> None:
        if self.audit:
            self.audit.record("mail_read", **data)

    def _fetch(self, client, uid: bytes, body: bool = False) -> MailMessage | None:
        parts = "(FLAGS BODY.PEEK[])" if body else "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
        status, data = client.uid("fetch", uid, parts)
        if status != "OK" or not data or not isinstance(data[0], tuple):
            return None
        meta = data[0][0].decode("ascii", errors="ignore")
        message = email.message_from_bytes(data[0][1])
        return MailMessage(uid.decode(), _decode(message.get("From")), _decode(message.get("Subject")) or "(no subject)", _decode(message.get("Date")),
                           "\\Seen" not in meta, _body(message) if body else "")

    def unread(self, limit: int = 10, with_body: bool = False) -> list[MailMessage]:
        """Unread messages, newest first. `with_body` also reads their text (BODY.PEEK: they stay unread)."""
        client = self._connect()
        try:
            status, data = client.uid("search", None, "UNSEEN")
            uids = (data[0].split() if status == "OK" and data and data[0] else [])[-limit:]
            messages = [m for m in (self._fetch(client, u, body=with_body) for u in reversed(uids)) if m]
            self._log(action="list_unread", count=len(messages))
            return messages
        finally:
            client.logout()

    def search(self, words: str, limit: int = 5) -> list[MailMessage]:
        words = re.sub(r"[^\w .@-]", "", words).strip()
        if not words:
            return []
        client = self._connect()
        try:
            status, data = client.uid("search", None, "TEXT", f'"{words}"')
            uids = (data[0].split() if status == "OK" and data and data[0] else [])[-limit:]
            found = [m for m in (self._fetch(client, u) for u in reversed(uids)) if m]
            self._log(action="search", count=len(found))
            return found
        finally:
            client.logout()

    def read(self, uid: str) -> MailMessage:
        client = self._connect()
        try:
            message = self._fetch(client, uid.encode(), body=True)
            if message is None:
                raise MailError("I couldn't find that message")
            self._log(action="read", uid=uid)
            return message
        finally:
            client.logout()
