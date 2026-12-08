"""Helping with installing software, without ever installing anything by itself.

NEO finds installers you downloaded, shows what each one is and who signed it, and only starts one after you say "I confirm".
It never downloads anything, never runs an installer silently, and refuses installers outside the Downloads folder.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from neo.winos.templates import PowerShell, TemplateError

INSTALLER_SUFFIXES = {".exe", ".msi", ".msix", ".appx"}


class InstallerError(Exception):
    """An installer was refused or could not be described."""


@dataclass
class Installer:
    path: Path
    size_mb: float
    modified: float
    signature: str = "unknown"      # "valid", "unsigned", "invalid", or "unknown" when it could not be checked
    signer: str = ""

    def describe(self) -> str:
        who = {"valid": f"signed by {self.signer}" if self.signer else "signed", "unsigned": "NOT signed by anyone",
               "invalid": "has an INVALID signature, which means it was changed", "unknown": "signature not checked"}[self.signature]
        return f"{self.path.name}, {self.size_mb:.0f} MB, {who}"


def find_installers(downloads: Path, limit: int = 10) -> list[Installer]:
    """Installers in a folder (not subfolders), newest first. Read-only."""
    found = []
    try:
        for item in downloads.iterdir():
            if item.is_file() and item.suffix.lower() in INSTALLER_SUFFIXES:
                stat = item.stat()
                found.append(Installer(item, stat.st_size / 1_048_576, stat.st_mtime))
    except OSError:
        return []
    return sorted(found, key=lambda i: -i.modified)[:limit]


def check_signature(installer: Installer, powershell: PowerShell | None) -> Installer:
    """Fill in who signed it, using the approved PowerShell template (read-only)."""
    if powershell is None:
        return installer
    try:
        out = powershell.run("file_signature", path=str(installer.path))
    except TemplateError:
        return installer
    status, _, subject = out.partition("|")
    status = status.strip().lower()
    if status == "valid":
        installer.signature = "valid"
        installer.signer = next((p.split("=", 1)[1] for p in subject.split(",") if p.strip().startswith("CN=")), subject.strip())
    elif status == "notsigned":
        installer.signature = "unsigned"
    elif status:
        installer.signature = "invalid"
    return installer


def start_installer(path: Path, downloads: Path, starter=os.startfile) -> None:
    """Start an installer you chose. Only from the Downloads folder, only real installer types. The caller has already
    asked for "I confirm"; this is the last check."""
    resolved = path.resolve()
    if downloads.resolve() not in resolved.parents:
        raise InstallerError("I only start installers that are in your Downloads folder")
    if resolved.suffix.lower() not in INSTALLER_SUFFIXES or not resolved.is_file():
        raise InstallerError("that is not an installer file")
    starter(str(resolved))
