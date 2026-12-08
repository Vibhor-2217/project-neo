"""Offline phone-to-desktop handoff. No pairing, listener, synchronization or tool execution."""

from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import sys
import unicodedata
from pathlib import Path


def private_addresses() -> dict[str, list[str]]:
    """Return {'tailscale': [...], 'lan': [...]} private IPv4 addresses on this laptop."""
    tailscale, lan = [], []
    seen = set()
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        addr = info[4][0]
        if addr in seen or addr.startswith("127.") or addr.startswith("169.254."):
            continue
        seen.add(addr)
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            tailscale.append(addr)
        elif ip.is_private:
            lan.append(addr)
    return {"tailscale": tailscale, "lan": lan}


def review_draft(path: Path) -> str:
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("Select a JSON handoff file.")
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Handoff exceeds 4096 bytes.")

    def fields(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("Duplicate handoff fields.")
        return dict(pairs)

    item = json.loads(raw.decode("utf-8"), object_pairs_hook=fields)
    if (not isinstance(item, dict) or set(item) != {"version", "type", "title"}
            or type(item["version"]) is not int or item["version"] != 1 or item["type"] != "task-draft"):
        raise ValueError("Not a version 1 NEO task draft.")
    title = item["title"]
    if (not isinstance(title, str) or not title.strip() or len(title) > 200
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zp", "Zl"} for c in title)):
        raise ValueError("Title must be one line of plain text, 1 to 200 characters.")
    return title.strip()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--companion", type=Path, metavar="FILE.html", help="create the standalone offline phone page")
    group.add_argument("--review", type=Path, metavar="DRAFT.json", help="preview a draft; never run it or create a task")
    args = parser.parse_args(argv)
    try:
        if args.review:
            title = review_draft(args.review)
            print(f"Draft (not added or executed): {title}")
        elif args.companion:
            if args.companion.suffix.lower() != ".html":
                raise ValueError("Choose a new .html file.")
            content = Path(__file__).with_name("mobile_capture.html").read_bytes()
            with args.companion.open("xb") as out:
                out.write(content)
            print(f"Created {args.companion}. Transfer it to your phone and open it locally.")
        else:
            print("The desktop dashboard is laptop-only. Do not expose it on Wi-Fi.\n"
                  "1. python -m neo.phone --companion neo-pocket.html\n"
                  "2. Transfer the page to the phone. Open it in a browser and export a task draft.\n"
                  "3. Transfer the JSON back. Run: python -m neo.phone --review neo-task.json\n"
                  "This offline handoff is independent of Phone Link calls.")
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Phone handoff failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
