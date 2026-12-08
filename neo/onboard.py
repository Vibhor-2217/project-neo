"""First-run onboarding wizard for NEO customers (`python -m neo.onboard`).

Guides a new user in under 2 minutes:
1. Runs `neo.doctor` system readiness check.
2. Saves your name / how NEO should address you and your city (for weather & morning briefings).
3. Optionally connects read-only Email & Calendar securely in Windows Credential Manager.
4. Optionally creates a Desktop shortcut and/or Windows Startup entry.
"""

from __future__ import annotations

import sys

from neo.config import Settings
from neo.doctor import main as doctor_main
from neo.setup_accounts import interactive as setup_accounts_interactive
from neo.tray import create_desktop_shortcut, set_startup


def main() -> int:
    print("\n" + "=" * 54)
    print("  Welcome to NEO — Local Personal Assistant Setup")
    print("=" * 54 + "\n")

    print("Step 1/4: Checking your computer...")
    doctor_main([])

    print("\nStep 2/4: Personalising NEO (press Enter to skip any item)")
    name = input("Your name: ").strip()
    address = input("How should NEO address you? (e.g. boss, sir, your name) [boss]: ").strip() or "boss"
    overrides = {"address_as": address}
    if name:
        overrides["owner_name"] = name
    Settings.load().save_overrides(**overrides)
    print(f"Saved! NEO will address you as '{address}'.")

    print("\nStep 3/4: Read-only Email & Calendar (optional, stored in Windows Credential Manager)")
    if input("Connect Email or Calendar now? [y/N]: ").strip().lower() == "y":
        setup_accounts_interactive()

    print("\nStep 4/4: Desktop integration")
    if input("Create a 'NEO' shortcut on your Desktop? [y/N]: ").strip().lower() == "y":
        print(create_desktop_shortcut())
    if input("Start NEO automatically when Windows signs in? [y/N]: ").strip().lower() == "y":
        print(set_startup(True))

    print("\nAll set! Double-click NEO.bat (or run: python -m neo.tray) to launch NEO.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
