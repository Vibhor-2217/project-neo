"""PowerShell, but only from a short list of named, fixed templates. There is no way to run free-form PowerShell.

* Every template is code in this file: a name, a fixed script, and the parameters it accepts with a pattern each one must match.
* Parameter values never become part of the script text. They arrive in environment variables ($env:NEO_P_host), so a value like
  `x; Remove-Item C:\\` is just a string that fails its pattern, and even a value that passed could not be run as code.
* The first time a template is used you must approve it. The approval is stored as a hash of the template's exact text, so if the
  template changes later (or someone edits the script) the approval no longer applies and you are asked again.
* Templates marked "changes" need an explicit "I confirm" every time. Output is cut to a safe length.
"""

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

MAX_OUTPUT = 4000
TIMEOUT_S = 25


class TemplateError(Exception):
    """The template does not exist, a parameter is not allowed, or PowerShell failed."""


@dataclass(frozen=True)
class Template:
    name: str
    description: str
    script: str
    params: dict[str, str] = field(default_factory=dict)     # name -> regex the value must fully match
    changes: bool = False                                    # True: it changes the machine, so every run needs "I confirm"

    @property
    def fingerprint(self) -> str:
        """What an approval is bound to: the script and the parameter rules, exactly as written."""
        text = json.dumps({"n": self.name, "s": self.script, "p": self.params, "c": self.changes}, sort_keys=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


_HOST = r"[A-Za-z0-9]([A-Za-z0-9.\-]{0,60}[A-Za-z0-9])?"

TEMPLATES: dict[str, Template] = {t.name: t for t in [
    Template("disk_free", "Free space on each drive",
             "Get-PSDrive -PSProvider FileSystem | Where-Object {$_.Used -ne $null} | ForEach-Object { '{0}: {1:N1} GB free of {2:N1} GB' -f $_.Name, ($_.Free/1GB), (($_.Used+$_.Free)/1GB) }"),
    Template("uptime", "How long the computer has been on",
             "$b = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime; $s = (Get-Date) - $b; 'Up for {0} days {1} hours {2} minutes' -f $s.Days, $s.Hours, $s.Minutes"),
    Template("startup_apps", "Programs that start with Windows",
             "Get-CimInstance Win32_StartupCommand | Select-Object -First 25 | ForEach-Object { '{0}: {1}' -f $_.Name, $_.Command }"),
    Template("network_adapters", "Network adapters that are up",
             "Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { '{0} ({1}) {2}' -f $_.Name, $_.InterfaceDescription, $_.LinkSpeed }"),
    Template("wifi_info", "The Wi-Fi network you are connected to", "netsh wlan show interfaces | Select-String 'SSID|Signal|State|Radio' | ForEach-Object { $_.Line.Trim() }"),
    Template("ping_host", "Check whether a computer or website answers",
             "Test-Connection -ComputerName $env:NEO_P_host -Count 2 -ErrorAction SilentlyContinue | ForEach-Object { '{0}: {1} ms' -f $_.Address, $_.ResponseTime }",
             {"host": rf"^{_HOST}$"}),
    Template("recent_app_crashes", "Programs that crashed recently",
             "Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000; StartTime=(Get-Date).AddDays([int]$env:NEO_P_days)} -MaxEvents 30 -ErrorAction SilentlyContinue | ForEach-Object { '{0:yyyy-MM-dd HH:mm} {1}' -f $_.TimeCreated, (($_.Message -split \"`n\")[0]) }",
             {"days": r"^-?[1-9][0-9]?$"}),
    Template("failed_logons", "Recent failed sign-in attempts (needs an administrator window; otherwise says so)",
             "try { Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4625; StartTime=(Get-Date).AddDays([int]$env:NEO_P_days)} -MaxEvents 20 -ErrorAction Stop | ForEach-Object { '{0:yyyy-MM-dd HH:mm} failed sign-in' -f $_.TimeCreated } } catch { 'I am not allowed to read the security log without administrator rights.' }",
             {"days": r"^-?[1-9][0-9]?$"}),
    Template("signed_in_events", "Recent successful sign-ins",
             "try { Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4624; StartTime=(Get-Date).AddDays([int]$env:NEO_P_days)} -MaxEvents 15 -ErrorAction Stop | ForEach-Object { '{0:yyyy-MM-dd HH:mm} sign-in' -f $_.TimeCreated } } catch { 'I am not allowed to read the security log without administrator rights.' }",
             {"days": r"^-?[1-9][0-9]?$"}),
    Template("file_signature", "Who signed a program file",
             "$s = Get-AuthenticodeSignature -LiteralPath $env:NEO_P_path; '{0}|{1}' -f $s.Status, $s.SignerCertificate.Subject",
             {"path": r"^[A-Za-z]:\\[^<>|\"?*\n]{1,240}$"}),
    Template("defender_status", "Whether Windows Defender is on and when it last scanned",
             "$s = Get-MpComputerStatus -ErrorAction SilentlyContinue; if ($s) { 'Antivirus on: {0}; real-time protection: {1}; signatures updated {2:yyyy-MM-dd}' -f $s.AntivirusEnabled, $s.RealTimeProtectionEnabled, $s.AntivirusSignatureLastUpdated } else { 'Defender status is not available.' }"),
    Template("firewall_status", "Whether the Windows firewall is on",
             "Get-NetFirewallProfile | ForEach-Object { '{0}: {1}' -f $_.Name, $_.Enabled }"),
    Template("listening_ports", "Programs listening for network connections",
             "Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Select-Object -First 40 | ForEach-Object { '{0}:{1} {2}' -f $_.LocalAddress, $_.LocalPort, (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName }"),
    Template("backup_status", "When Windows File History or a restore point last ran",
             "$r = Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -Last 1; if ($r) { 'Last restore point: {0}' -f $r.CreationTime } else { 'No restore point found.' }"),
    Template("flush_dns", "Clear the DNS cache", "Clear-DnsClientCache; 'DNS cache cleared.'", changes=True),
]}


def _check(template: Template, values: dict[str, str]) -> dict[str, str]:
    unknown = set(values) - set(template.params)
    if unknown:
        raise TemplateError(f"{template.name} does not take {', '.join(sorted(unknown))}")
    clean = {}
    for name, pattern in template.params.items():
        if name not in values:
            raise TemplateError(f"{template.name} needs {name}")
        value = str(values[name]).strip()
        if not re.fullmatch(pattern, value):
            raise TemplateError(f"'{value[:40]}' is not allowed as {name}")
        clean[name] = value
    return clean


class PowerShell:
    """Runs approved templates. `approvals_file` holds the fingerprints of the templates you approved."""

    def __init__(self, approvals_file: Path | None = None, runner: Callable[..., subprocess.CompletedProcess] | None = None,
                 audit=None):
        self.approvals_file = Path(approvals_file) if approvals_file else None
        self.runner = runner or subprocess.run
        self.audit = audit
        self._approved: set[str] = set()
        if self.approvals_file:
            try:
                self._approved = set(json.loads(self.approvals_file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                self._approved = set()

    # ------------------------------------------------------------------ approval
    def get(self, name: str) -> Template:
        template = TEMPLATES.get(name)
        if template is None:
            raise TemplateError(f"I have no approved PowerShell template called '{name}'")
        return template

    def is_approved(self, name: str) -> bool:
        return self.get(name).fingerprint in self._approved

    def approve(self, name: str) -> None:
        self._approved.add(self.get(name).fingerprint)
        if self.approvals_file:
            self.approvals_file.parent.mkdir(parents=True, exist_ok=True)
            self.approvals_file.write_text(json.dumps(sorted(self._approved)), encoding="utf-8")

    def needs(self, name: str) -> str:
        """What must happen before this template runs: "" (nothing), "approve" (first use), or "confirm" (it changes things)."""
        template = self.get(name)
        if template.changes:
            return "confirm"
        return "" if self.is_approved(name) else "approve"

    # ------------------------------------------------------------------ running
    def run(self, name: str, **values: str) -> str:
        template = self.get(name)
        params = _check(template, values)
        if not template.changes and not self.is_approved(name):
            raise TemplateError(f"the template {name} has not been approved yet")
        env = {**os.environ, **{f"NEO_P_{k}": v for k, v in params.items()}}
        if self.audit:
            self.audit.record("powershell_template", name=name, params=params, changes=template.changes)
        try:
            result = self.runner(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", template.script],
                                 env=env, capture_output=True, text=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            raise TemplateError(f"{name} took too long") from exc
        output = (result.stdout or "").strip()
        if result.returncode != 0 and not output and (result.stderr or "").strip():
            raise TemplateError(result.stderr.strip()[:200])
        # An event-log query that finds nothing exits with code 1 and prints nothing: that is "no results", not a failure.
        return output[:MAX_OUTPUT] if output else "(no output)"

    @staticmethod
    def catalogue() -> list[tuple[str, str, bool]]:
        return [(t.name, t.description, t.changes) for t in TEMPLATES.values()]
