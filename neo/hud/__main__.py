"""NEO with the dashboard and typing, but no microphone:   python -m neo.hud

The quickest way to see the HUD. Type commands into the page (or the terminal). Everything is the real
assistant: the same brain, tools, safety checks and stand-down switch. Confirmations ("Start notepad?")
are answered by typing yes or no into the page.
"""

import argparse
import webbrowser

from neo.assistant import Assistant, Heard
from neo.cli import build_app
from neo.config import Settings
from neo.hud.feeds import build_info_provider
from neo.hud.server import HudServer
from neo.voice.earcons import Earcons
from neo.voice.tts import PrintSpeaker


def main() -> None:
    parser = argparse.ArgumentParser(description="NEO with the dashboard, no microphone")
    parser.add_argument("--brain", choices=["rules", "ollama"], default="ollama")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = parser.parse_args()

    settings = Settings.load()
    app = build_app(settings, args.brain)
    app.warm_up_llm()
    assistant = Assistant(app.orchestrator, None, None, PrintSpeaker(), app.scheduler, settings,
                          Earcons(False), hands_free=False, monitor=app.monitor)
    server = HudServer(assistant.hub, lambda text: assistant.events.put(Heard("hud", text)),
                       build_info_provider(app.services), port=args.port, control=app.control, camera_preview=app.camera_preview)
    url = server.start()
    print(f"NEO dashboard: {url}   (Ctrl+C to stop)")
    print(f"Private dashboard login (do not share): neo / {server.pairing_password}")
    if not args.no_open:
        webbrowser.open(url)
    try:
        assistant.run()
    finally:
        server.stop()
        if app.camera_watch is not None:
            app.camera_watch.stop()


if __name__ == "__main__":
    main()
