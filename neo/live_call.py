"""Answering a real phone call: NEO's call interview (neo/calls.py) over the phone line (neo/phone_line.py).

How a call goes
  Answer the call on the laptop in Phone Link, then say "Hey NEO, take this call". NEO greets the caller as your assistant, finds out
  who it is, what it is about and how urgent it is, says goodbye, and then tells you (and adds a call-back task when it can wait).
  You see both sides on screen while it talks. "I'll take it" hands the caller to you; "end the call" makes NEO wrap up politely;
  "who is it" tells you what it knows so far. NEO cannot hang up: press End call in Phone Link afterwards.

Safety
  The caller's words go only to the interview, never to NEO's commands. The caller's voice also comes out of the laptop speakers, so
  while a call is live NEO only obeys its own microphone after "Hey NEO" (neo/assistant.py) and only for the three call commands
  above (neo/orchestrator.py). "Stand down" stops NEO talking to the caller at once.
  Nothing is recorded. The transcript and summary go to data/calls.json, like every call NEO answers.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from neo.calls import CallReport, CallSession
from neo.phone_line import LineError, PhoneLine, find_call_endpoints
from neo.voice.vad import Ev, State, UtteranceSegmenter

# Words a caller is likely to say, so the recogniser expects them (instead of NEO's command words).
CALL_WORDS = ("urgent, emergency, call back, callback, number, today, tomorrow, morning, afternoon, evening, meeting, report, "
              "interview, doctor, hospital, office, delivery, appointment")
SPEECH_LEVEL = 0.008      # 30 ms frames louder than this (-42 dBFS) are speech; the line is digital silence between words
SILENCE_S = 12.0          # no word for this long after NEO has spoken: "Are you still there?", then goodbye
UNCLEAR_LIMIT = 3         # this many sentences in a row that could not be made out: NEO apologises and ends
END_MS = 1400             # a pause this long ends the caller's sentence (1.1 s cut "the best time is right now and..." in two, 1 Dec)
MORE_S = 2.5              # a sentence that stops on "and", "but", "the"... gets this long to go on before NEO answers
DANGLING = re.compile(r"\b(?:and|but|or|so|because|the|a|an|my|his|her|to|of|with|for|about|if)[\s,.]*$", re.I)


@dataclass
class CallOutcome:
    report: CallReport
    seconds: float
    error: str = ""


class LiveCall:
    """One call, run start to finish by `run()` on the calling thread. `take_over`, `end` and `abort` may come from any thread."""

    def __init__(self, session: CallSession, line, transcriber, voice, on_line: Callable[[str, str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, max_seconds: float = 240.0, silence_s: float = SILENCE_S,
                 threshold: float = SPEECH_LEVEL, hotwords: str = CALL_WORDS):
        self.session = session
        self.line = line
        self.transcriber = transcriber
        self.voice = voice
        self.on_line = on_line or (lambda who, text: None)
        self.clock = clock
        self.max_seconds = max_seconds
        self.silence_s = silence_s
        self.threshold = threshold
        self.hotwords = hotwords
        self._take_over = threading.Event()
        self._end = threading.Event()
        self._abort = threading.Event()

    # ---- the owner's controls -----------------------------------------------------------------------------------------
    def take_over(self) -> None:
        """You take the call: NEO stops mid-sentence and tells the caller you are coming on."""
        self._take_over.set()
        self.voice.stop()

    def end(self) -> None:
        """NEO finishes its sentence, then says goodbye."""
        self._end.set()

    def abort(self) -> None:
        """Stand down: NEO goes quiet at once."""
        self._abort.set()
        self.voice.stop()

    def _interrupted(self) -> bool:
        return self._take_over.is_set() or self._end.is_set() or self._abort.is_set()

    # ---- the call ---------------------------------------------------------------------------------------------------
    def run(self) -> CallOutcome:
        started = self.clock()
        session, report = self.session, self.session.report
        owner = session.owner
        error = ""
        try:
            self.line.open()
            self._say(session.opening())
            unclear, nudged = 0, False
            while not session.done:
                if self._abort.is_set():
                    report.ended = "stopped"
                    break
                if self._take_over.is_set():
                    self._say(session.wrap_up(f"One moment, I'm putting {owner} on now.", "owner"))
                    break
                if self._end.is_set():
                    self._say(session.wrap_up(f"Thank you. I'll make sure {owner} gets your message. Goodbye.", "you"))
                    break
                if self.line.closed:
                    if getattr(self.line, "hung_up", False):
                        report.ended = "hung_up"
                    else:
                        report.ended, error = "line", getattr(self.line, "error", "") or "the line closed"
                    break
                if self.clock() - started > self.max_seconds:
                    self._say(session.wrap_up(f"I'm sorry, I have to go now. I'll make sure {owner} gets your message. Goodbye.", "time"))
                    break
                audio = self._hear()
                if audio is None:
                    if self._interrupted() or self.line.closed:
                        continue
                    if not nudged:
                        nudged = True
                        self._say(session.say("Hello? Are you still there?"))
                        continue
                    self._say(session.wrap_up(f"I'll let {owner} know you called. Goodbye.", "quiet"))
                    break
                nudged = False
                text = self._transcribe(audio)
                while text and DANGLING.search(text) and not self._interrupted():
                    more = self._hear(MORE_S)                    # "the best time is right now and..." : let them finish
                    if more is None:
                        break
                    text = f"{text} {self._transcribe(more)}".strip()
                if not text:
                    unclear += 1
                    if unclear >= UNCLEAR_LIMIT:
                        self._say(session.wrap_up(f"I'm sorry, the line isn't clear. I'll tell {owner} you called. Goodbye.", "unclear"))
                        break
                    self._say(session.say("Sorry, I didn't catch that. Could you say it again?"))
                    continue
                unclear = 0
                self.on_line("caller", text)
                self._say(session.reply(text))
        except LineError as exc:
            report.ended, error = "line", str(exc)
        except Exception as exc:                         # never leave the line open or the owner without a summary
            report.ended, error = "line", f"{type(exc).__name__}: {exc}"
        finally:
            self.line.close()
        return CallOutcome(report, self.clock() - started, error)

    def _say(self, line: str) -> None:
        self.on_line("neo", line)
        if not self._abort.is_set():
            self.voice.say(line)

    def _hear(self, silence_s: float | None = None) -> np.ndarray | None:
        """The caller's next sentence, or None after `silence_s` without a word (or when the owner stepped in)."""
        segmenter = UtteranceSegmenter(self.threshold, pause_ms=700, end_ms=END_MS, max_seconds=20.0, preroll_ms=300, trail_ms=200)
        limit = self.silence_s if silence_s is None else silence_s
        waited = self.clock()
        while not self._interrupted() and not self.line.closed:
            frame = self.line.frame(0.2)
            if frame is not None and frame.size and segmenter.feed(frame) == Ev.END:
                return segmenter.audio()
            if segmenter.state == State.WAITING and self.clock() - waited > limit:
                return None
        return None

    def _transcribe(self, audio: np.ndarray) -> str:
        detailed = getattr(self.transcriber, "transcribe_detailed", None)
        heard = detailed(audio, hotwords=self.hotwords) if detailed is not None else self.transcriber.transcribe(audio)
        return " ".join(str(getattr(heard, "text", heard) or "").split())


class _WindowsVoiceOnLine:
    """The classic Windows voice, drawn into samples and sent down the line (when Kokoro is not in use or fails)."""

    is_speaking = False

    def __init__(self, line, rate: int = 2, voice_hint: str | None = None):
        self.line, self.rate, self.voice_hint = line, rate, voice_hint
        self._speaker = None

    def speak(self, text: str, mood: str = "") -> None:
        if self._speaker is None:
            try:
                import comtypes
                comtypes.CoInitialize()                  # the call runs on its own thread
            except Exception:
                pass
            from neo.voice.tts import WindowsSpeaker
            self._speaker = WindowsSpeaker(self.rate, self.voice_hint)
        samples, rate = self._speaker.render(text)
        self.line.play(samples, rate)

    def stop(self) -> None:
        self.line.stop_speaking()


class LineVoice:
    """NEO's own voice, sent to the caller instead of the laptop speakers. A little slower than usual: it is a phone line."""

    def __init__(self, line, speaker=None, settings=None):
        from neo.voice.factory import say_names_as_words

        self.line = line
        self._words = say_names_as_words
        rate = getattr(settings, "tts_rate", None)
        rate = min(2 if rate is None else int(rate), 2)
        windows = _WindowsVoiceOnLine(line, rate, getattr(settings, "tts_voice_hint", None))
        self._voice = windows
        if type(speaker).__name__ == "KokoroSpeaker":
            from neo.voice.kokoro_speaker import KokoroSpeaker
            self._voice = KokoroSpeaker(rate, speaker.voice, language=speaker.language, engine=speaker._load(), player=line.play,
                                        fallback=windows)

    def say(self, text: str) -> None:
        self._voice.speak(self._words(text))

    def stop(self) -> None:
        self._voice.stop()
        self.line.stop_speaking()


class PhoneCalls:
    """At most one live call at a time, each on its own thread. Built by voice_cli; the orchestrator starts and steers it."""

    def __init__(self, transcriber, speaker=None, settings=None, on_line: Callable[[str, str], None] | None = None,
                 on_end: Callable[[CallOutcome], None] | None = None, find=find_call_endpoints, make_line=None, make_voice=None,
                 audit=None, cancel_registry=None):
        self.transcriber = transcriber
        self.settings = settings
        self.on_line = on_line or (lambda who, text: None)
        self.on_end = on_end or (lambda outcome: None)
        self.find = find
        self.make_line = make_line or (lambda endpoints: PhoneLine(endpoints, getattr(settings, "call_room_tone_db", -58.0)))
        self.make_voice = make_voice or (lambda line: LineVoice(line, speaker, settings))
        self.audit = audit
        self.cancel_registry = cancel_registry      # "stand down" silences NEO on the call (registered only while a call runs)
        self.call: LiveCall | None = None
        self.phone = ""
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self.call is not None

    def owner_name(self) -> str:
        """Whose phone it is ("Asha's Phone" -> "Asha"), for the greeting when the settings have no owner_name."""
        endpoints = self.find(getattr(self.settings, "phone_name", "") or "")
        found = re.match(r"^([A-Z][\w-]+)['\u2019]s\b", endpoints.phone) if endpoints else None
        return found.group(1) if found else ""

    def start(self, session: CallSession) -> str:
        """Start answering the call that is on the laptop. Returns "" once started, or why it could not start."""
        with self._lock:
            if self.call is not None:
                return "I'm already on a call."
            endpoints = self.find(getattr(self.settings, "phone_name", "") or "")
            if endpoints is None:
                return ("I can't find your phone's call line. Check that the phone is connected in Phone Link, answer the call on "
                        "the laptop, then ask me again.")
            line = self.make_line(endpoints)
            try:
                line.open()                         # here, not on the call's thread: "there's no call" is said straight away
            except LineError as exc:
                return str(exc)
            call = LiveCall(session, line, self.transcriber, self.make_voice(line), on_line=self.on_line,
                            max_seconds=float(getattr(self.settings, "call_max_seconds", 240.0) or 240.0))
            self.call, self.phone = call, endpoints.phone
            if self.cancel_registry is not None:
                self.cancel_registry.add_hook("phone call", call.abort)
            threading.Thread(target=self._run, args=(call,), name="phone-call", daemon=True).start()
            return ""

    def _run(self, call: LiveCall) -> None:
        try:
            outcome = call.run()
        finally:
            with self._lock:
                self.call = None
            if self.cancel_registry is not None:
                self.cancel_registry.remove_hook("phone call")
        if self.audit is not None:
            self.audit.record("phone_call_ended", ended=outcome.report.ended or "finished", seconds=round(outcome.seconds, 1),
                              error=outcome.error[:160])
        self.on_end(outcome)

    def take_over(self) -> None:
        call = self.call
        if call is not None:
            call.take_over()

    def end(self) -> None:
        call = self.call
        if call is not None:
            call.end()

    def abort(self) -> None:
        call = self.call
        if call is not None:
            call.abort()

    def status(self) -> str:
        """What NEO knows about the caller so far."""
        call = self.call
        if call is None:
            return "There's no call right now."
        report = call.session.report
        who = report.caller + (f", your {report.relation}" if report.relation and report.caller else "")
        about = f" about {report.purpose}" if report.purpose else ""
        urgent = " It sounds urgent." if report.urgency == "now" else ""
        if not who and not about:
            return "I'm still finding out who it is."
        return f"It's {who or 'someone'}{about}.{urgent}"
