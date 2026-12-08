"""Opt-in private LAN chat for NEO Mobile. Never starts the HUD or an owner-command orchestrator."""

import argparse
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import secrets
import ssl
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from neo.brain import BrainError
from neo.brain.ollama import OllamaBrain
from neo.config import Settings
from neo.phone import private_addresses

MAX_BODY = 32768
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def _handler(brain, session_code, expires, laptop_tasks):
    class Chat(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # no prompt, reply, pairing code or client address in logs

        def respond(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/v1/chat":
                return self.respond(404, {"error": "No such operation."})
            supplied = self.headers.get("Authorization", "").encode("latin-1")
            if time.monotonic() >= expires or not secrets.compare_digest(supplied, b"Bearer " + session_code.encode()):
                return self.respond(403, {"error": "Laptop pairing expired or incorrect."})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if (not 0 < length <= MAX_BODY or self.headers.get("Transfer-Encoding")
                        or self.headers.get_content_type() != "application/json"):
                    raise ValueError
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict) or set(data) != {"question", "history"}:
                    raise ValueError
                question, history = data["question"], data["history"]
                if not isinstance(question, str) or not question.strip() or len(question) > 500:
                    raise ValueError
                if not isinstance(history, list) or len(history) not in (0, 2, 4):
                    raise ValueError
                for index, turn in enumerate(history):
                    if (not isinstance(turn, dict) or set(turn) != {"role", "content"}
                            or turn["role"] != ("user" if index % 2 == 0 else "assistant")
                            or not isinstance(turn["content"], str) or len(turn["content"]) > 1600):
                        raise ValueError
            except (UnicodeError, RecursionError, ValueError):
                return self.respond(400, {"error": "Invalid chat message."})
            try:
                command = question.strip().lower().rstrip("?.!")
                if command == "laptop status":
                    from neo.system_info import collect_status
                    status = collect_status()
                    answer = ("Laptop is reachable. "
                              + (f"Memory: {status.memory_percent:.0f}% in use. " if status.memory_percent is not None else "")
                              + (f"Disk: {status.disk_free_gb:.1f} GB free." if status.disk_free_gb is not None else ""))
                elif command == "list laptop tasks":
                    answer = laptop_tasks() if laptop_tasks else "Your laptop has not enabled task sharing for this session."
                else:
                    answer = brain.chat(question, history, max_tokens=280,
                                        context="Phone chat only: answer questions and follow-ups. No desktop control or file access.")
            except (BrainError, ValueError, OSError):
                return self.respond(503, {"error": "The laptop language model did not answer."})
            return self.respond(200, {"answer": answer[:6000]})
    return Chat


class _Server(HTTPServer):
    allow_reuse_address = False

    def get_request(self):
        raw, address = super().get_request()
        try:
            raw.settimeout(8)
            return self.tls.wrap_socket(raw, server_side=True), address
        except OSError:
            raw.close()
            raise


@contextlib.contextmanager
def bridge(bind, port, brain, laptop_tasks=None):
    ip = ipaddress.IPv4Address(bind)
    if not (ip.is_loopback or any(ip in block for block in LAN)):
        raise ValueError("Select the laptop's specific private Wi-Fi IPv4 address, not a public or wildcard address.")
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NEO session")])
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=8)).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), False)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "identity.pem"
        path.write_bytes(pem + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
        tls.load_cert_chain(path)
    code = secrets.token_hex(12)
    with _Server((str(ip), port), _handler(brain, code, time.monotonic() + 8 * 3600, laptop_tasks)) as server:
        server.tls = tls
        yield server, {"host": str(ip), "port": server.server_port, "certificate": pem.decode("ascii")}, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", help="your private Wi-Fi IPv4 address (otherwise select from local interfaces)")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--pair-file", type=Path, help="new file for the public session certificate (default: a unique file here)")
    parser.add_argument("--share-tasks", action="store_true", help="allow 'list laptop tasks' to show up to 20 open desktop task titles")
    args = parser.parse_args(argv)
    if not args.bind:
        addresses = [a for a in private_addresses()["lan"] if any(ipaddress.IPv4Address(a) in block for block in LAN)]
        if not addresses:
            parser.exit(1, "No private LAN address found. Connect the laptop to trusted Wi-Fi, or pass --bind with its Wi-Fi IPv4.\n")
        if len(addresses) == 1:
            args.bind = addresses[0]
        else:
            print("Choose the Wi-Fi address shared with your phone (see ipconfig):")
            for i, addr in enumerate(addresses, 1):
                print(f"{i}. {addr}")
            try:
                choice = int(input("Number: "))
                if not 1 <= choice <= len(addresses):
                    raise ValueError
                args.bind = addresses[choice - 1]
            except (ValueError, EOFError):
                parser.exit(1, "No valid address selected; nothing was started.\n")
    if args.pair_file is None:
        args.pair_file = Path(f"neo-laptop-{secrets.token_hex(3)}.json")
    settings = Settings.load()
    brain = OllamaBrain(settings.ollama_url, settings.ollama_model, timeout_s=90)
    try:
        def titles():
            from neo.work.todo import TaskList
            items = TaskList(settings.data_dir / "todo.json").open()[:20]
            return ("Open laptop tasks:\n" + "\n".join(f"- {item.title[:200]}" for item in items)
                    if items else "No open laptop tasks found.")

        with bridge(args.bind, args.port, brain, titles if args.share_tasks else None) as (server, info, code):
            with args.pair_file.open("x", encoding="utf-8") as f:
                json.dump(info, f)
            der = ssl.PEM_cert_to_DER_cert(info["certificate"])
            print(f"Transfer {args.pair_file} directly to your phone. Certificate ID: {hashlib.sha256(der).hexdigest()[:16]}")
            print(f"Private session code (enter on phone only): {code}", flush=True)
            print(f"Chat and status only; task sharing {'ON' if args.share_tasks else 'OFF'}. "
                  "No desktop actions. Ctrl+C revokes access. Code expires in eight hours.")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Could not start NEO laptop chat: {exc}\n")


if __name__ == "__main__":
    main()
