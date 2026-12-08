"""Voice NEO. Run with:

    python -m neo.audio_check                # once: finds the speakers you can hear and the best microphone
    python -m neo.voice_cli                  # hands-free: say "Hey NEO, ..."
    python -m neo.voice_cli --ptt            # push-to-talk: press Enter, then speak
    python -m neo.voice_cli --text-replies   # print replies instead of speaking them

Any time:
    say "goodbye" / "quit yourself"   stop NEO (or type q)
    press Enter                       listen now, without the wake word
    type a command                    skip the microphone
    Ctrl+C                            stop immediately

After a short pause NEO checks whether you have finished the sentence, so it answers
sooner than waiting for a long silence.
"""

import argparse
from datetime import datetime
import threading
import time

import webbrowser

from neo.assistant import Assistant, Deferred, Heard
from neo.cli import build_app
from neo.config import Settings
from neo.hud.feeds import build_info_provider
from neo.hud.server import HudServer
from neo.persona import startup_report
from neo.voice.audio_io import MicSource, Recorder, calibrate_threshold
from neo.voice.devices import default_is_cable, input_devices, output_devices, pick_live_microphone, resolve_saved
from neo.voice.earcons import Earcons
from neo.voice.factory import attach_voice_features, make_speaker, make_transcriber
from neo.voice.tts import AudioKeepAlive, looks_unspoken


def attach_meeting_audio(app, settings, transcriber) -> None:
    """Give the meeting recorder its own microphone stream, opened only while a consented recording runs and closed the moment it ends."""
    recorder = app.work.recorder
    state = {"source": None}
    shown = recorder.indicator

    def indicator(on: bool) -> None:
        if on and state["source"] is None:
            state["source"] = MicSource(settings.mic_device)
            state["source"].start()
        elif not on and state["source"] is not None:
            state["source"].stop()
            state["source"] = None
        shown(on)

    recorder.indicator = indicator
    recorder.frames = lambda: state["source"].read(0.1) if state["source"] is not None else None
    recorder.transcribe = transcriber.transcribe


def attach_phone_calls(app, assistant, transcriber, speaker, settings) -> None:
    """Real calls on the laptop (neo/live_call.py): "Hey NEO, take this call". Both sides are shown here as the call goes on, and the
    summary is filed and said on the main thread once it ends."""
    from neo.live_call import PhoneCalls

    def show(who: str, text: str) -> None:
        label = "Caller" if who == "caller" else "NEO to the caller"
        assistant.out(f"   [call] {label}: {text}")
        assistant.hub.log("system", f"{label}: {text}")

    app.orchestrator.phone = PhoneCalls(
        transcriber, speaker, settings, on_line=show, audit=app.orchestrator.audit, cancel_registry=app.orchestrator.cancel_registry,
        on_end=lambda outcome: assistant.events.put(Deferred(lambda: app.orchestrator.finish_phone_call(outcome))))


def main() -> None:
    parser = argparse.ArgumentParser(description="NEO with voice")
    parser.add_argument("--brain", choices=["rules", "ollama"], default="ollama")
    parser.add_argument("--ptt", action="store_true", help="push-to-talk: press Enter to speak, no wake word")
    parser.add_argument("--text-replies", action="store_true", help="print replies instead of speaking them")
    parser.add_argument("--no-beeps", action="store_true", help="turn off the listening beeps")
    parser.add_argument("--hud", action="store_true", help="also serve the dashboard on this computer (localhost only)")
    parser.add_argument("--hud-port", type=int, default=8765)
    parser.add_argument("--briefing", action="store_true", help="give a personal briefing at startup instead of the short greeting")
    parser.add_argument("--daily-briefing", metavar="HH:MM", help="give the briefing daily at this local time while running")
    parser.add_argument("--no-open", action="store_true", help="with --hud: do not open the browser")
    args = parser.parse_args()
    briefing_time = None
    if args.daily_briefing is not None:
        try:
            briefing_time = datetime.strptime(args.daily_briefing, "%H:%M").time()
        except ValueError:
            parser.error("--daily-briefing needs a local 24-hour time such as 08:30")

    settings = Settings.load()                        # your choices from `python -m neo.audio_check` apply
    started = time.monotonic()
    keep_alive = None
    if not args.text_replies:
        settings.tts_output_device, note = resolve_saved(settings.tts_output_device, output_devices, "speaker")
        if note:
            print(f"SPEAKER: {note}")
    settings.mic_device, note = resolve_saved(settings.mic_device, input_devices, "microphone")
    if note:
        print(f"MICROPHONE: {note}")
    if settings.mic_device is None and default_is_cable("input"):
        parser.exit(1, "The default microphone is VB-CABLE. Choose a physical Windows input or select an explicit NEO microphone with python -m neo.audio_check.\n")
    if not args.text_replies and settings.tts_output_device is None and default_is_cable("output"):
        parser.exit(1, "The default speaker is VB-CABLE. Choose a physical output with python -m neo.audio_check, or use --text-replies.\n")
    app = build_app(settings, args.brain)
    app.warm_up_llm()
    speaker = make_speaker(settings, args.text_replies)
    if not args.text_replies:
        speaker.warm_up()
        keep_alive = AudioKeepAlive(settings.tts_output_hint, settings.tts_output_device)
        keep_alive.start()                            # stops the sound chip sleeping between replies

    # Windows often defaults to the headset jack, which records pure silence. Check, and switch to a live microphone.
    mic_device, mic_note = pick_live_microphone(settings.mic_device)
    if mic_note:
        print(f"MICROPHONE: {mic_note}")
    settings.mic_device = mic_device

    print("Measuring background noise: please stay quiet for one second...")
    threshold = settings.mic_threshold or calibrate_threshold(settings.mic_device)
    print(f"Speech threshold set to {threshold:.4f}")

    print(f"Loading speech model '{settings.whisper_model}' on {settings.whisper_device}...")
    transcriber = make_transcriber(settings)
    transcriber.warm_up()

    source = MicSource(settings.mic_device)
    source.start()
    recorder = Recorder(source, threshold, pause_ms=settings.mic_pause_ms,
                        end_ms=settings.mic_silence_ms, max_seconds=settings.mic_max_seconds)
    assistant = Assistant(app.orchestrator, transcriber, recorder, speaker, app.scheduler, settings,
                          Earcons(settings.earcons and not args.no_beeps), hands_free=not args.ptt,
                          monitor=app.monitor)
    attach_voice_features(assistant, app, settings)
    assistant.briefing_time = briefing_time
    if settings.wake_model and not args.ptt:
        def load_wake_model():                         # about 5 s: done in the background, the word check works meanwhile
            from neo.voice.wake_model import WakeModel
            assistant.wake_model = WakeModel.load()
            if assistant.wake_model is None:
                print("(Wake word: words only. To also wake on the sound of 'Hey NEO', run: python -m neo.voice.wake_train)")

        threading.Thread(target=load_wake_model, name="wake-model", daemon=True).start()
    print(f"Voice: {type(speaker).__name__.replace('Speaker', '')}" + (f" ({speaker.voice})" if hasattr(speaker, "voice") else ""))
    attach_meeting_audio(app, settings, transcriber)
    attach_phone_calls(app, assistant, transcriber, speaker, settings)
    hud = None
    if args.hud:
        hud = HudServer(assistant.hub, lambda text: assistant.events.put(Heard("hud", text)),
                        build_info_provider(app.services), port=args.hud_port, control=app.control, camera_preview=app.camera_preview)
        # Only ordinary yes/no prompts can move to the dashboard. Strict confirmations stay on voice or terminal input.
        if settings.hud_approvals:
            app.approvals.present = hud.present
            app.orchestrator.confirm = app.approvals.wrap(app.orchestrator.confirm)
        assistant.hub.on_alert = lambda text: app.notifications.add(text, "warning", "monitor")
        print(f"Dashboard: {hud.start()}")
        print(f"Private dashboard login (do not share): neo / {hud.pairing_password}")
        if not args.no_open:
            webbrowser.open(hud.url)

    print(f"Ready in {time.monotonic() - started:.1f}s.")
    if settings.camera_enabled and settings.camera_watch_on_start and app.camera_watch is not None:
        app.camera_watch.start()
        print("CAMERA: watching (camera_watch_on_start). The camera light stays on. Say 'stop watching' or 'pause the camera' any time.")
    if args.ptt:
        print("Push-to-talk: press Enter, wait for the beep, then speak. Say 'goodbye' or type q to quit.")
    else:
        print("Hands-free: say \"Hey NEO\" and then your command. After NEO answers you can reply without the wake word.")
        print("Press Enter to speak without the wake word. Say 'goodbye' or type q to quit.")

    # Coming online: a real systems check, spoken. It doubles as an audible self-test: if the sentence
    # "finished" too fast it was not really spoken.
    status = app.services.status()
    if args.briefing:
        brief = app.orchestrator.respond("morning briefing")
        print(brief.display)
        greeting = brief.speech
    else:
        greeting = startup_report(app.services.now(), app.services.address, status, hands_free=not args.ptt)
    assistant.hub.log("neo", greeting)
    print(f"NEO: {greeting}")
    speaker.speak(greeting)
    app.monitor.check()          # whatever the report just mentioned counts as announced: no second warning
    if not args.text_replies and looks_unspoken(greeting, speaker.last_seconds):
        print("WARNING: NEO's voice finished too quickly to have been spoken. Run: python -m neo.audio_check")
    elif not args.text_replies:
        where = settings.tts_output_device or settings.tts_output_hint or "the Windows default output"
        print(f"(Spoke through {where}; listening with {settings.mic_device or 'the Windows default microphone'}. "
              f"If you heard nothing, run: python -m neo.audio_check)")
    if not args.text_replies and not settings.audio_checked:
        print("TIP: you have not run the audio check yet. If you cannot hear NEO, run: python -m neo.audio_check")
    try:
        assistant.run()
    finally:
        source.stop()
        if app.camera_watch is not None:
            app.camera_watch.stop()
        if hud is not None:
            hud.stop()
        if keep_alive is not None:
            keep_alive.stop()
        print("NEO is off.")


if __name__ == "__main__":
    main()
