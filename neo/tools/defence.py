"""Tools for security and defence. Everything reports; the only things that ask are accepting a new baseline and encrypting your memory."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo.core import vault
from neo.defence import integrity, scan, system, urlcheck
from neo.response import Response
from neo.tools import Tool, ToolError


@dataclass
class DefenceEnv:
    settings: object
    tools: object                                           # the tool registry, for the permission review
    secrets: object                                         # SecretStore
    monitor: integrity.IntegrityMonitor
    talkers: scan.TalkerBaseline
    clipboard: Callable[[], str]
    cipher: vault.FileCipher
    memory_files: list = field(default_factory=list)
    processes: Callable = scan.live_processes
    connections: Callable = scan.live_connections
    run: Callable = system.run_powershell
    backup_folders: list = field(default_factory=list)
    onedrive: Path | None = None
    secret_names: tuple = ("mail_app_password", "google_access_token", "memory_key", "integrity_key")
    journal_folder: Path | None = None                      # day journal (neo/journal.py): its existing days are encrypted too

    def journal_days(self) -> list[Path]:
        return sorted(Path(self.journal_folder).glob("????-??-??.jsonl")) if self.journal_folder and Path(self.journal_folder).exists() else []


def build_defence_tools(env: DefenceEnv) -> list[Tool]:
    def sec_processes() -> Response:
        found = scan.scan_processes(env.processes())
        if not found:
            return Response.of("I looked at every running program and none shows the warning signs I check for. That is not a guarantee.")
        lines = [f.line() for f in found[:15]]
        return Response("\n".join(lines + ["(A flag is a reason to look, not proof. I stop nothing; you decide.)"]),
                        f"I found {len(found)} program{'s' if len(found) != 1 else ''} worth a look. The top one is {found[0].subject.split(' (')[0]}: {found[0].reasons[0]}.")

    def sec_network() -> Response:
        connections = env.connections()
        if not connections:
            return Response.of("I couldn't read the network connections. Windows may be hiding them without administrator rights, and I do not raise my own rights.")
        known = env.talkers.load()
        found = scan.assess_network(connections, known)
        talkers = len({c["process"] for c in connections if (c.get("status") or "").upper() == "ESTABLISHED" and c.get("process")})
        head = f"{len(connections)} connections from {talkers} programs." + ("" if known is not None else " (I have no 'normal' picture yet; say 'learn what is normal on my network' when you trust the current state.)")
        if not found:
            return Response.of(head + " Nothing unusual.")
        return Response(head + "\n" + "\n".join(f.line() for f in found[:12]), f"{head} {len(found)} things look unusual. The top one is {found[0].subject}: {found[0].reasons[0]}.")

    def sec_network_baseline() -> Response:
        count = env.talkers.learn(env.connections())
        return Response.of(f"Noted: {count} programs normally use the internet. I will point out any new ones.")

    def sec_integrity_check() -> Response:
        try:
            report = env.monitor.check()
        except integrity.IntegrityError as exc:
            raise ToolError(str(exc)) from exc
        text = integrity.describe(report)
        return Response(text, text.splitlines()[0])

    def sec_integrity_baseline() -> Response:
        try:
            count = env.monitor.take_baseline()
        except integrity.IntegrityError as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(f"Baseline taken: {count} files are now the normal state, signed with a key in the Credential Manager.")

    def sec_url_check(url: str) -> Response:
        if not url.strip():
            raise ToolError("which link?")
        finding = urlcheck.check_url(url)
        return Response(urlcheck.describe_url(finding), ("This looks dangerous. Do not open it." if finding.score >= 5 else "This looks suspicious." if finding.score >= 3 else
                                                         "I see no warning signs in the address, but that is not a guarantee."))

    def sec_message_check() -> Response:
        text = env.clipboard().strip()
        if not text:
            raise ToolError("copy the email or message first, then ask again")
        verdict = urlcheck.check_message(text[:20000])
        return Response(urlcheck.describe_message(verdict), f"This looks like: {verdict.level}.")

    def sec_logins(days: int = 3) -> Response:
        report = system.login_activity(int(days), env.run)
        return Response(report.text, f"I found {report.events} sign-in events." + ("" if report.security_log_readable else " I can't see failed attempts without administrator rights."))

    def sec_backups() -> Response:
        text = system.backup_status(env.backup_folders, onedrive=env.onedrive)
        return Response(text, text.splitlines()[-1].strip() if "backup soon" in text or "No backup folder" in text else "Your backups look fresh.")

    def sec_review() -> Response:
        text = system.permission_review(env.settings, env.tools.all(), list(env.secret_names), lambda n: bool(env.secrets.get(n)))
        return Response(text, "This is what I am allowed to do. It is on your screen. I cannot change these limits myself.")

    def sec_memory() -> Response:
        rows = []
        for path in env.memory_files:
            path = Path(path)
            rows.append(f"  {path.name}: " + ("missing (nothing saved yet)" if not path.exists() else "encrypted" if vault.is_encrypted(path) else "PLAIN TEXT"))
        mode = "on" if env.cipher.encrypt_on_write else "off"
        days = env.journal_days()
        plain_days = [d for d in days if not vault.is_encrypted(d)]
        if days:
            rows.append(f"  journal: {len(days)} day{'s' if len(days) != 1 else ''}, " + (f"{len(plain_days)} in PLAIN TEXT" if plain_days else "all encrypted"))
        text = f"Memory encryption is {mode}.\n" + "\n".join(rows)
        return Response(text, f"Memory encryption is {mode}. " + ("Some memory files are plain text." if "PLAIN" in text else "Nothing is stored in plain text."))

    def sec_memory_encrypt() -> Response:
        results = []
        for path in [*env.memory_files, *env.journal_days()]:       # the conversation journal's existing days too, not only new ones
            try:
                results.append((Path(path).name, vault.encrypt_in_place(Path(path), env.cipher)))
            except vault.VaultError as exc:
                raise ToolError(str(exc)) from exc
        env.settings.save_overrides(encrypt_memory=True)
        env.cipher.encrypt_on_write = True
        done = [n for n, r in results if r == "encrypted"]
        days = [n for n in done if n[:4].isdigit()]
        named = [n for n in done if not n[:4].isdigit()] + ([f"{len(days)} journal day{'s' if len(days) != 1 else ''}"] if days else [])
        text = (f"Encrypted {len(done)} file{'s' if len(done) != 1 else ''} ({', '.join(named) or 'none'}). From now on memory is saved encrypted. "
                "Each file's old plain copy was kept next to it as .plain.bak in case something goes wrong: once NEO starts fine, delete those .bak files yourself. "
                "The key is in the Windows Credential Manager under NEO, memory_key. If you lose it, the memory cannot be read.")
        return Response.of(text)

    return [
        Tool("sec_processes", "Look for suspicious running programs and say why.", {}, "low", sec_processes),
        Tool("sec_network", "Look for unusual network connections.", {}, "low", sec_network),
        Tool("sec_network_baseline", "Treat the programs using the internet now as normal.", {}, "medium", sec_network_baseline,
             ask=lambda a: "Treat the programs using the internet right now as normal? Only do this if you trust them."),
        Tool("sec_integrity_check", "Check watched files for changes since the baseline.", {}, "low", sec_integrity_check),
        Tool("sec_integrity_baseline", "Accept the watched files as they are now.", {}, "medium", sec_integrity_baseline,
             ask=lambda a: "Accept the watched files as they are now as the normal state? Only do this if you trust them."),
        Tool("sec_url_check", "Check a link for phishing signs without opening it.", {"url": "the link"}, "low", sec_url_check),
        Tool("sec_message_check", "Check the email or message on the clipboard for phishing signs.", {}, "low", sec_message_check),
        Tool("sec_logins", "Show recent sign-in activity on this computer.", {"days": "how many days"}, "low", sec_logins),
        Tool("sec_backups", "Check how fresh your backups are.", {}, "low", sec_backups),
        Tool("sec_review", "Show what NEO is allowed to do (read-only).", {}, "low", sec_review),
        Tool("sec_memory", "Say whether memory files are encrypted.", {}, "low", sec_memory),
        Tool("sec_memory_encrypt", "Encrypt NEO's memory files and keep the key in the Credential Manager.", {}, "medium", sec_memory_encrypt,
             ask=lambda a: "Encrypt your memory files? A plain backup of each is kept until you delete it."),
    ]
