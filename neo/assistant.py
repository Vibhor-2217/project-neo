"""The voice assistant loop: listening, thinking, speaking, timers.

Three things happen at the same time:
  * a voice thread listens to the microphone and turns each sentence into text
  * a keyboard thread reads typed commands (and Enter = "listen now")
  * the main thread takes whatever arrives, runs it, speaks the answer, and fires timers

Two modes:
  * hands-free (default): say "Hey NEO, ..." any time. After NEO answers you can reply
    without the wake word for a few seconds.
  * push-to-talk: press Enter, speak, no wake word needed.

The decision logic (_dispatch, _turn, _confirm) is plain code you can test without a
microphone: tests put events into `assistant.events` and read what was said.
"""

import difflib
import inspect
from datetime import datetime
import queue
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from typing import Callable

from neo.brain.text import clean_sentence
from neo.events import EventHub
from neo.reminders import announce_due
from neo.voice.session import is_exit_phrase
from neo.voice import style as speaking_style
from neo.voice.dsp import denoise, estimate_snr_db
from neo.voice.hinglish import to_english_command
from neo.voice.vad import frame_rms
from neo.voice.wake import (GateResult, WakeGate, looks_complete, name_only, parse_confirmation, parse_phrase_and_passphrase,
                            parse_strict_confirmation)

CONFIRM_TIMEOUT_S = 15.0
PTT_IDLE_TIMEOUT_S = 8.0

# Interrupting NEO: while it speaks, the microphone listens for you talking over it.
BARGE_BASELINE_FRAMES = 12     # the first 0.36 s of NEO's own voice sets the "echo level" (a loudspeaker leaks into the mic)
BARGE_LOUD_FRAMES = 8          # 8 loud frames (0.24 s) within the last 14: a cough or a click does not count
BARGE_WINDOW_FRAMES = 14
BARGE_MIN_LEVEL = 0.006        # never trigger below this loudness (rms). Quiet speech on a headset is about 0.01 to 0.02
BARGE_ECHO_FACTOR = 2.5        # ...and you must be this much louder than NEO's own voice in the mic
ECHO_WINDOW_S = 6.0            # for this long after NEO stops, a matching sentence is treated as its own echo


STEADY_NOISE_MIN_CONFIDENCE = 0.55     # over a fan or hum, a sentence is kept only if the recogniser is this sure of it


def looks_like_command_speech(text: str) -> bool:
    """At least two real words: a lone "you" or "hmm" is what a recogniser invents out of a hum."""
    return len(re.findall(r"[A-Za-z']{2,}", text)) >= 2


def _plain_words(text: str) -> str:
    """Lower case, punctuation removed, single spaces: the form used to compare what was said with what NEO said."""
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())
BARGE_PREROLL_FRAMES = 12      # audio kept from just before you were noticed, so the first word is not lost


@dataclass
class Heard:
    source: str            # "voice", local "keyboard", or paired "hud"
    text: str
    listen_s: float = 0.0  # how long the microphone was open
    stt_s: float = 0.0     # how long speech-to-text took
    confidence: float = 1.0  # how sure speech-to-text was (typed text is always 1.0)
    overlapped: bool = False  # NEO was speaking while the microphone was open: this may be NEO's own voice
    audio: object = None      # the recording (a numpy array), kept so the voice can be recognised; never saved to disk
    language: str = "en"      # the language Whisper heard: "en", "hi" ...
    speaker: str = ""         # who is speaking, if voice profiles are on and the voice is recognised
    original: str = ""        # what was heard before Hindi or Hinglish was turned into an English command


class Talk:
    """The user pressed Enter on an empty line: listen now, without the wake word."""


@dataclass
class Deferred:
    """Work that finished on another thread and must be answered on the main one (a real phone call that has ended):
    `run()` gives the Response that is shown and spoken."""
    run: Callable[[], object]


# "Stand down" is the kill switch. It stops what NEO is doing, cancels any routine, and makes NEO ignore
# everything except "resume". It is the answer to "what if it goes wrong?": a way to stop it that always works.
STAND_DOWN = re.compile(
    r"^(?:(?:okay|ok|alright|all right|please|neo|hey neo|now|so|just|right)[, ]+)*"
    r"(?:stand ?down|stand ?by|go (?:to )?standby|standby(?: mode)?|emergency stop|abort(?: everything)?|"
    r"cancel everything|stop everything|that'?s enough|hold everything)"
    r"(?:[, ]+(?:for now|now|please|for a (?:while|bit|minute|moment)|neo|for|and (?:quit|exit|quote|stop)))*$", re.I)     # "for": what is left once "now" is cleaned off
CONTINUE = re.compile(r"^(?:continue|go on|carry on|keep going|go ahead|resume|please continue|please go on|as you were|sorry go on)$", re.I)
RESUME = re.compile(r"^(?:resume|wake up|back online|come back|carry on|i'?m back|stand up|reactivate|online)$", re.I)
# "I can't hear you", "I can't hear your voice", "your voice stopped": NEO's sound is not reaching the owner. Handled before anything
# else, because every other answer would also be silent.
CANT_HEAR = re.compile(r"\b(?:i )?(?:can'?t|cannot|can not|couldn'?t|don'?t) (?:listen (?:and|or) )?(?:hear|listen to) (?:you|your voice|anything|what you(?:'re| are) saying)\b|"
                       r"\b(?:your|the) (?:voice|sound|audio) (?:stopped|is gone|went off|is not working|isn'?t working)\b|"
                       r"\bwhy (?:are|can'?t) (?:you|i) (?:not )?(?:speaking|talking|hear you)\b", re.I)
PAUSED_LISTEN_S = 1.6          # after a possible interruption, wait this long for real words before carrying on with the sentence
CALL_FOLLOW_S = 8.0            # during a phone call, "Hey NEO" ... "Yes?" accepts the next sentence for this long without the wake word
FALSE_BARGE_LIMIT = 3          # this many interruptions in a row that turned out to be nothing (or NEO's own echo): barge-in goes off


class Assistant:
    def __init__(self, orchestrator, transcriber, recorder, speaker, scheduler, settings, earcons,
                 hands_free: bool = True, clock: Callable[[], float] = time.monotonic,
                 out: Callable[[str], None] = print, gate: WakeGate | None = None, monitor=None,
                 hub: EventHub | None = None):
        self.monitor = monitor                  # proactive health alerts (optional)
        self.hub = hub or EventHub()            # the live feed the dashboard reads
        self.standby = False
        self.orchestrator = orchestrator
        self.transcriber = transcriber
        self.recorder = recorder
        self.speaker = speaker
        self.scheduler = scheduler
        self.settings = settings
        self.earcons = earcons
        self.hands_free = hands_free
        self.clock = clock
        self.out = out
        self.gate = gate or WakeGate(settings.wake_words, settings.conversation_window_s, clock)
        self.events: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._busy = threading.Event()   # set while NEO is working on an answer: the mic stays closed
        self._speak_lock = threading.RLock()   # one sentence at a time: an alert waits for the answer being spoken, never talks over it
        self._echo_factor = BARGE_ECHO_FACTOR  # rises after an interruption that was only NEO's own voice (loudspeakers, a loud room)
        self._false_barges = 0                 # interruptions in a row that were nothing
        self._barge_off = False                # switched off for this session after FALSE_BARGE_LIMIT false interruptions
        self.listening: Counter = Counter()    # V1.1 counts: woke, woke_alone, ignored, echo, unclear, heard, false_barge
        self.wake_model = None                 # V1.2 acoustic "Hey NEO" detector (neo/voice/wake_model.py), set by voice_cli
        self._talk = threading.Event()   # push-to-talk: set when the user wants to speak now
        self._preroll: list = []         # audio from the moment the user interrupted NEO, handed to the next listen
        self._speech_count = 0           # how many times NEO has spoken: tells whether it spoke while the mic was open
        self._last_spoken = ""           # the sentence NEO is saying, or last said (for recognising its own voice)
        self._spoke_done_at = float("-inf")   # when NEO last finished a sentence (time.monotonic)
        self._call_wake_until = float("-inf") # during a phone call: a bare "Hey NEO" lets the next sentence through until then
        self._speak_takes_mood = "mood" in inspect.signature(speaker.speak).parameters
        self._speak_takes_style = "style" in inspect.signature(speaker.speak).parameters
        self.vocabulary = None           # ContextVocabulary: words the recogniser should expect right now
        self.pronunciation = None        # PronunciationAdapter: your own corrections
        self.speakers = None             # SpeakerProfiles: who is speaking
        self.now = datetime.now
        self.briefing_time = None
        self._briefed_on = None
        self.orchestrator.confirm = self._confirm
        self.orchestrator.confirm_strict = self._confirm_strict

    # ------------------------------------------------------------------ lifecycle
    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        threading.Thread(target=self._voice_loop, name="voice", daemon=True).start()
        threading.Thread(target=self._keyboard_loop, name="keyboard", daemon=True).start()
        # P13: reminders and health alerts have their own thread, so a long answer or a 15 s yes/no wait never delays them
        threading.Thread(target=self._alert_loop, name="alerts", daemon=True).start()
        self.hub.set_state("idle")
        try:
            while not self._stop.is_set():
                self._check_daily_briefing()
                self._check_nudge()
                try:
                    event = self.events.get(timeout=0.2)
                except queue.Empty:
                    continue
                self._dispatch(event)
        except KeyboardInterrupt:
            self.out("\nStopped.")
        finally:
            self._stop.set()
            self._record_listening()

    def _check_daily_briefing(self) -> None:
        if self.briefing_time is None or self.standby or self._busy.is_set() or self.speaker.is_speaking or self.gate.is_open():
            return
        now = self.now()
        scheduled = now.replace(hour=self.briefing_time.hour, minute=self.briefing_time.minute, second=0, microsecond=0)
        if self._briefed_on == now.date() or not 0 <= (now - scheduled).total_seconds() < 300:
            return
        self._briefed_on = now.date()
        brief = self.orchestrator.respond("morning briefing")
        self.out(brief.display)
        self._say_alert(brief.speech)
        self.gate.touch()

    def _record_listening(self) -> None:
        """V1.1: how the listening went this session (wakes, sentences ignored, echoes, false interruptions), in the audit log, so
        the wake word and the turn-taking can be judged from real use instead of guessed."""
        stats = {k: v for k, v in self.listening.items() if v}
        audit = getattr(self.orchestrator, "audit", None)
        if stats and audit is not None:
            audit.record("listening_stats", **stats, barge_in_off=self._barge_off)

    def _alert_loop(self) -> None:
        while not self._stop.wait(0.25):
            try:
                self._announce_due_timers()
                self._check_health()
                self._announce_live_updates()
            except Exception as exc:               # a broken sensor or speaker must never stop reminders for good
                self.out(f"(alert problem: {exc})")

    def _announce_live_updates(self) -> None:
        """New mail and meetings about to start (neo/live_updates.py), said when NEO is free; kept for later in standby or mid-answer.
        While someone the camera does not recognise is in view, the content stays private: only that an update is waiting is said."""
        updates = getattr(self.orchestrator, "live_updates", None)
        if updates is None or self.standby or self._busy.is_set() or getattr(self.speaker, "is_speaking", False):
            return
        lines = updates.pending()
        bystander = getattr(self.orchestrator, "bystanders_present", None)
        if lines and bystander is not None and bystander():
            for line in lines:
                updates.updates.put(line)                   # kept for when the owner is alone or asks
            if self.clock() - getattr(self, "_private_noted", float("-inf")) > 300:
                self._private_noted = self.clock()
                with self._speak_lock:
                    self._say_alert("You have a private update. I'll keep it until you're alone, or check your screen.")
            return
        for line in lines:
            with self._speak_lock:
                self.earcons.timer()
                self._say_alert(line)
            self.gate.touch()                       # "check my email" may follow without the wake word

    # ------------------------------------------------------------------ input threads
    def _keyboard_loop(self) -> None:
        while not self._stop.is_set():
            try:
                line = input()
            except (EOFError, OSError):
                return
            line = line.replace("﻿", "").strip()          # piped input can start with an invisible byte-order mark
            if STAND_DOWN.match(clean_sentence(line)) and self._busy.is_set():
                self.orchestrator.cancel()                  # typed while NEO is busy: stop it right now
            if line.lower() in ("q", "quit", "exit"):
                self.events.put(Heard("keyboard", "quit"))
            elif line:
                self.events.put(Heard("keyboard", line))
            else:
                self.events.put(Talk())

    def _voice_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.speaker.is_speaking and getattr(self.speaker, "paused", False):
                    self._listen_while_paused()                  # NEO stopped mid-sentence because you started talking
                    continue
                if self.speaker.is_speaking and self.hands_free and getattr(self.settings, "barge_in", True) and not self._barge_off:
                    self._watch_for_interrupt()
                    continue
                if self._busy.is_set() or self.speaker.is_speaking:
                    time.sleep(0.05)
                    continue
                if not self.hands_free:
                    if not self._talk.wait(0.1):
                        continue
                    self._talk.clear()
                    self.earcons.listening()       # a beep means: speak now
                if not self.standby:
                    self.hub.set_state("listening")
                heard = self._listen_once()
                if not self._busy.is_set() and not self.standby:
                    self.hub.set_state("idle")
                if heard is not None:
                    self.events.put(heard)
            except Exception as exc:               # a hiccup must not silence the assistant
                self.out(f"(microphone problem: {exc})")
                time.sleep(0.5)

    def _watch_for_interrupt(self) -> None:
        """While NEO speaks, listen for the user talking over it. If they do, cut NEO off and keep their audio.

        The first moments of NEO's voice set the echo level (with loudspeakers some of it reaches the microphone);
        the user counts as speaking only when clearly louder than that, for a quarter of a second.
        """
        source = getattr(self.recorder, "source", None)
        if source is None:
            time.sleep(0.05)
            return
        threshold = getattr(self.recorder, "settings", {}).get("threshold", 0.002)
        source.drain()
        recent: deque = deque(maxlen=BARGE_PREROLL_FRAMES)
        window: deque = deque(maxlen=BARGE_WINDOW_FRAMES)       # which of the last frames were loud
        baseline: list[float] = []
        while self.speaker.is_speaking and not self._stop.is_set():
            try:
                frame = source.read(0.05)
            except EOFError:
                return
            if frame is None:
                continue
            recent.append(frame)
            level = frame_rms(frame)
            if len(baseline) < BARGE_BASELINE_FRAMES:
                baseline.append(level)
                continue
            echo = sum(baseline) / len(baseline)
            trigger = max(BARGE_MIN_LEVEL, threshold * 5, echo * self._echo_factor)
            window.append(level >= trigger)
            # Speech flickers between syllables, so count the loud frames in a short window instead of demanding a run.
            if sum(window) >= BARGE_LOUD_FRAMES:
                self._preroll = list(recent)
                self.gate.open_window()          # what you say next is for NEO: no need to say "Hey NEO" again
                if getattr(self.speaker, "can_pause", False):
                    self.speaker.pause()         # hold the sentence: if it was only a cough, NEO carries on from the same word
                else:
                    self.speaker.stop()
                self.out("   (interrupted)")
                time.sleep(0.05)
                return

    def _listen_while_paused(self) -> None:
        """NEO is holding a sentence. Listen to what you say: "go on" resumes it, a noise resumes it, anything else replaces it.

        It waits only PAUSED_LISTEN_S for words to start, and NEO's own sentence coming back through the microphone counts as a noise:
        otherwise a loudspeaker echo could hold every sentence paused, and NEO would go silent (seen live on 29 Nov)."""
        heard = self._listen_once(idle=PAUSED_LISTEN_S)
        if heard is None or not heard.text.strip() or self._is_echo(heard.text, overlapped=True):
            self._false_barge()
            self.speaker.resume()                                  # nothing was said, or it was NEO itself
            return
        self._false_barges = 0
        if CONTINUE.match(clean_sentence(heard.text)):
            self.speaker.resume()
            return
        self.speaker.stop()                                        # a real interruption: drop the old sentence
        self.events.put(heard)

    def _false_barge(self) -> None:
        """An interruption that was nothing: be harder to interrupt from now on, and stop listening over NEO if it keeps happening."""
        self._false_barges += 1
        self.listening["false_barge"] += 1
        self._echo_factor = min(self._echo_factor * 1.6, 12.0)
        if self._false_barges >= FALSE_BARGE_LIMIT and not self._barge_off:
            self._barge_off = True
            self.out("   (talking over me is off for now: my own voice from the speakers kept sounding like you. A headset fixes this.)")
            audit = getattr(self.orchestrator, "audit", None)
            if audit is not None:
                audit.record("barge_in_off", reason="false interruptions", count=self._false_barges)

    def _is_echo(self, text: str, overlapped: bool = False) -> bool:
        """True if the "speech" heard is NEO's own sentence coming back through the microphone.

        While NEO is talking (overlapped), a long enough match counts. Just after it stops, the
        microphone can still pick up the end of its own sentence, so the check runs for a short
        window too. There, only an exact or word-for-word match counts, so a real command such as
        "open youtube" after NEO says "Opening youtube." is still heard."""
        heard = _plain_words(text)
        spoken = _plain_words(self._last_spoken or str(getattr(self.speaker, "last_text", "") or ""))
        n = len(heard.split())
        if not heard or not spoken:
            return False
        # NEO just suggested a command ("Say, open the first folder"). The user saying exactly that, once NEO has been
        # quiet for a moment, is an answer to the hint, not an echo of it. (An echo comes while NEO talks or right after.)
        if not getattr(self.speaker, "is_speaking", False) and time.monotonic() - self._spoke_done_at > 1.5:
            for suggestion in re.findall(r"\b(?:say|saying)\b[,:]?\s+(.+?)(?:[,.?!]|$)", self._last_spoken or "", re.I):
                if _plain_words(suggestion) == heard:
                    return False
        if overlapped:
            if n < 3:
                return False
            return heard in spoken or difflib.SequenceMatcher(None, heard, spoken[: len(heard) + 20]).ratio() > 0.8
        if time.monotonic() - self._spoke_done_at > ECHO_WINDOW_S:
            return False
        if n >= 2 and f" {heard} " in f" {spoken} ":
            return True
        return n >= 4 and difflib.SequenceMatcher(None, heard, spoken).ratio() > 0.9

    def _speak(self, text: str, mood: str = "") -> None:
        """Say it, in the voice that fits: quiet at night, soft when you are upset, brisk when you are busy."""
        with self._speak_lock:
            self._speak_unlocked(text, mood)

    def _speak_unlocked(self, text: str, mood: str = "") -> None:
        self._speech_count += 1
        self._last_spoken = text                   # set before speaking, so an overlapping echo can be recognised
        try:
            if not self._speak_takes_mood:
                self.speaker.speak(text)
                return
            kwargs = {"mood": mood} if mood else {}
            if self._speak_takes_style:
                chosen = speaking_style.choose(self.now(), mood, forced=getattr(self.settings, "speaking_style", None))
                if chosen is not speaking_style.NORMAL:
                    kwargs["style"] = chosen
            self.speaker.speak(text, **kwargs)
        finally:
            self._spoke_done_at = time.monotonic()

    def _listen_once(self, idle: float | None = None) -> Heard | None:
        cache: dict = {}

        def on_pause(utterance) -> bool:
            # Short silence: transcribe what we have. If it reads like a finished
            # sentence, stop listening now instead of waiting for the full silence.
            started = time.monotonic()
            text, confidence, language = self._transcribe_full(utterance.audio)
            cache.update(key=utterance.last_loud, text=text, confidence=confidence, language=language, stt=time.monotonic() - started)
            return looks_complete(text)

        started = time.monotonic()
        spoken_before = self._speech_count
        idle = idle if idle is not None else (None if self.hands_free else PTT_IDLE_TIMEOUT_S)
        extra = {}
        if self._preroll:                          # the user interrupted NEO: their first words are already recorded
            extra["preroll"], self._preroll = self._preroll, []
        utterance = self.recorder.listen(on_pause=on_pause, idle_timeout=idle, stop=self._stop, **extra)
        if utterance is None:
            return None
        listen_s = time.monotonic() - started
        if cache.get("key") == utterance.last_loud:
            text, confidence, stt_s = cache["text"], cache["confidence"], cache["stt"]   # nothing new: reuse
            language = cache.get("language", "en")
        else:
            began = time.monotonic()
            text, confidence, language = self._transcribe_full(utterance.audio)
            stt_s = time.monotonic() - began
        text = text.strip()
        if not text:
            return None
        if getattr(utterance, "steady", False) and (confidence < STEADY_NOISE_MIN_CONFIDENCE or not looks_like_command_speech(text)):
            return None                            # a fan or hum that the recogniser could not read as real words
        original = text
        if len(getattr(self.settings, "stt_languages", ("en",))) > 1 or language != "en":
            text, language = to_english_command(text)           # Hindi and Hinglish become the English command NEO understands
        overlapped = self._speech_count != spoken_before or self.speaker.is_speaking
        return Heard("voice", text, listen_s, stt_s, confidence, overlapped, utterance.audio, language,
                     self._who_is_speaking(utterance.audio), original)

    def _who_is_speaking(self, audio) -> str:
        if self.speakers is None or not getattr(self.settings, "voice_profiles", False):
            return ""
        try:
            return self.speakers.identify(audio).name or ""
        except Exception:
            return ""

    def _transcribe_full(self, audio) -> tuple[str, float, str]:
        """(text, confidence, language). The text has been through noise suppression (if enabled), the words that matter right now
        were offered to the recogniser, and your own earlier corrections were applied."""
        detailed = getattr(self.transcriber, "transcribe_detailed", None)
        if detailed is None:
            return self.transcriber.transcribe(audio), 1.0, "en"
        mode = getattr(self.settings, "noise_suppression", "off")
        if mode == "on" or (mode == "auto" and estimate_snr_db(audio) < 8.0):
            audio = denoise(audio)
        kwargs = {}
        if self.vocabulary is not None:
            kwargs["hotwords"] = self.vocabulary.hotwords()
        result = detailed(audio, **kwargs) if kwargs else detailed(audio)
        text = result.text
        if self.pronunciation is not None:
            text = self.pronunciation.apply(text)
        return text, result.confidence, getattr(result, "language", "en")

    # ------------------------------------------------------------------ handling events
    def _dispatch(self, event) -> None:
        if isinstance(event, Talk):
            self.gate.open_window()
            self._talk.set()
            return
        if isinstance(event, Deferred):
            self._deferred(event)
            return

        if event.source in ("keyboard", "hud"):
            self.hub.log("you", event.text)
            self._turn(event.text, event)
            return

        text = event.text
        if self._is_echo(text, event.overlapped):           # NEO's own voice, picked up by the microphone
            self.listening["echo"] += 1
            self.out(f"   (ignored: that was my own voice: {text!r})")
            return
        if self.hands_free and event.confidence < getattr(self.settings, "stt_noise_confidence", 0.0):
            self.listening["unclear"] += 1
            self.out(f"   (ignored: too unclear to be speech, confidence {event.confidence:.2f})")    # room noise: no reply
            return
        if self.hands_free:
            closed = not self.gate.is_open()
            result = self.gate.hear(event.text)
            acoustic, score = self._acoustic_wake(event) if closed else (False, 0.0)
            if closed and self.wake_model is not None:
                self.listening["wake_both" if (result.woke and acoustic) else "wake_words_only" if result.woke
                               else "wake_sound_only" if (acoustic and name_only(event.text))
                               else "wake_sound_long_ignored" if acoustic else "wake_neither"] += 1
            if result.command is None and acoustic and name_only(event.text):
                # the sound was "Hey NEO" and Whisper wrote only a word or two ("Anya."): NEO answers "Yes?" and listens
                self.gate.touch()
                result = GateResult(command="", woke=True)
                self.out(f"   (woke on the sound of my name, {score:.2f}: heard as {event.text!r})")
            if result.command is None:
                self.listening["ignored"] += 1
                self.out(f"   (ignored: {event.text!r} - say \"Hey NEO\" first)")
                self.hub.log("you", event.text, "ignored")
                return
            if not result.woke and self._on_live_call() and self.clock() > self._call_wake_until:
                # the caller's voice comes out of the laptop speakers too: during a call the owner is "Hey NEO, ...", or the sentence
                # right after a bare "Hey NEO" ("Yes?")
                self.listening["ignored_call"] += 1
                self.out(f"   (ignored during the call: {event.text!r} - say \"Hey NEO\" first)")
                return
            self.listening["woke" if result.woke else "in_conversation"] += 1
            text = result.command
            if not text:                                    # only "Hey NEO"
                self._call_wake_until = self.clock() + CALL_FOLLOW_S
                self.listening["woke_alone"] += 1
                reply = "I'm on standby. Say resume, and I'm back." if self.standby else "Yes?"
                self.out(f"You said: {event.text}")
                self.out(f"NEO: {reply}")
                self.hub.log("you", event.text)
                self.hub.log("neo", reply)
                self._speak(reply, "happy" if not self.standby else "")
                self.gate.touch()
                return
        heard_as = event.original if event.original and event.original != event.text else ""
        self.out(f"You said: {heard_as or event.text}" + (f"   (understood as: {event.text})" if heard_as else ""))
        self.hub.log("you", event.text)
        self._turn(text, event)

    def _acoustic_wake(self, event) -> tuple[bool, float]:
        """V1.2: did the sound of the sentence start with "Hey NEO"? (False when the detector is off, missing or fails.)"""
        audio = getattr(event, "audio", None)
        if self.wake_model is None or audio is None or getattr(event, "source", "") != "voice":
            return False, 0.0
        try:
            return self.wake_model.heard(audio)
        except Exception:
            return False, 0.0

    def _say(self, text: str, who: str = "neo", kind: str = "chat", mood: str = "") -> None:
        """Show it, log it for the dashboard, and speak it."""
        self.out(f"NEO: {text}")
        self.hub.log(who, text, kind)
        self.hub.set_state("speaking")
        self._speak(text, mood)
        self.hub.set_state("standby" if self.standby else "idle")

    def _on_live_call(self) -> bool:
        phone = getattr(self.orchestrator, "phone", None)
        return bool(phone is not None and getattr(phone, "active", False))

    def _deferred(self, event: Deferred) -> None:
        """Show and say what another thread finished (a call summary), here on the main thread like any answer. Shown only, in standby."""
        self._busy.set()
        try:
            response = event.run()
            if response is None or response.silent:
                return
            self.out(f"NEO: {response.display}")
            self.hub.log("neo", response.display)
            if self.standby:
                return
            self.earcons.timer()
            self.hub.set_state("speaking")
            self._speak(response.speech, response.mood)
            self.hub.set_state("idle")
            self.gate.touch()                       # "who called?" or "add that to my tasks" may follow without the wake word
        except Exception as exc:                    # a broken summary must not stop the assistant
            self.out(f"(problem finishing that: {exc})")
        finally:
            self._busy.clear()

    def _standby_command(self, text: str) -> bool:
        """Handle "stand down" and "resume". Returns True if the sentence was one of them, or was ignored."""
        cleaned = clean_sentence(text)
        if self.standby:
            if RESUME.match(cleaned):
                self.standby = False
                resume = getattr(self.orchestrator, "resume", None)
                if resume is not None:
                    resume()
                self._say("Back online. How can I help?", mood="happy")
            else:
                self._say("I'm on standby. Say resume, and I'm back.")
            return True
        if STAND_DOWN.match(cleaned):
            self.orchestrator.cancel()
            self.standby = True
            self._say("Standing by. Everything is stopped. Say Hey NEO, resume, when you need me.")
            self.hub.set_state("standby")
            return True
        return False

    def _turn(self, text: str, event: Heard) -> None:
        self._busy.set()
        try:
            if is_exit_phrase(text):
                self._say("Goodbye.")
                self._stop.set()
                return
            if self._standby_command(text):
                return
            if CANT_HEAR.search(text):
                # "I can't hear you. Read it out loud for me": the voice is reset, then the rest of the sentence is still done
                rest = re.sub(r"^[\s,.!?]*(?:(?:and|so|but|now|no|okay|ok)\b[\s,.!?]*)*", "", CANT_HEAR.sub(" ", text)).strip(" ,.!?")
                self._recover_voice(brief=len(rest.split()) >= 2)
                if len(rest.split()) < 2:
                    return
                text = rest
            self.orchestrator.cancel_requested = False
            self._set_speaker(event)
            self.hub.set_state("thinking")
            began = self.clock()
            confident = event.confidence >= self.settings.stt_min_confidence
            # Instant rules still work for a single uncertain word; chat may not invent a meaning for it. large-v3-turbo reports lower
            # confidence than distil-large-v3 for the same audio (median 0.72 vs 0.83 on the accent benchmark), so its bar is lower.
            one_word_bar = 0.55 if "turbo" in str(getattr(self.settings, "whisper_model", "")) else 0.63
            if event.source == "voice" and event.confidence < one_word_bar and len(text.strip().split()) == 1:
                confident = False
            try:
                response = self.orchestrator.respond(text, confident=confident)
            except Exception as exc:                        # never let one bad command end the session
                self.orchestrator.audit.record("crash", error=repr(exc), text=text)
                self.earcons.problem()
                self.out(f"NEO: Sorry, something went wrong ({exc}).")
                self.hub.log("neo", f"Sorry, something went wrong ({exc}).", "alert")
                self._speak("Sorry, something went wrong.", "apologetic")
                self.hub.set_state("idle")
                return
            think_s = self.clock() - began
            if response.silent:                             # "okay", "um": nothing to say
                self.hub.set_state("idle")
                self.gate.touch()
                return
            if response.title:
                self.out(f"NEO: {response.title}")
                self.out(response.display)
            else:
                self.out(f"NEO: {response.display}")
            self.hub.log("neo", (response.title + "\n" if response.title else "") + response.display)
            spoke = self.clock()
            self.hub.set_state("speaking")
            self._speak(response.speech, response.mood)
            self.hub.set_state("idle")
            if self.settings.show_timings:
                self.out(f"   [heard with confidence {event.confidence:.2f} | speech-to-text {event.stt_s:.2f}s | "
                         f"thinking {think_s:.2f}s | speaking {self.clock() - spoke:.1f}s]")
            self.gate.touch()
        finally:
            self._busy.clear()

    def _recover_voice(self, brief: bool = False) -> None:
        """The owner can't hear NEO: release any held sentence, rebuild the voice, stop listening over it, and say so (on screen too)."""
        if hasattr(self.speaker, "stop"):
            self.speaker.stop()
        if hasattr(self.speaker, "resume"):
            self.speaker.resume()
        if hasattr(self.speaker, "reset"):
            self.speaker.reset()                          # the natural voice: its model is built afresh too
        if hasattr(self.speaker, "_voice"):
            self.speaker._voice = None                    # the Windows voice object is created afresh for the next sentence
        self._barge_off, self._false_barges, self._echo_factor = True, 0, BARGE_ECHO_FACTOR
        audit = getattr(self.orchestrator, "audit", None)
        if audit is not None:
            audit.record("voice_recovered", reason="owner could not hear")
        if brief:                                          # a command follows in the same breath: say little, then do it
            self._say("Sorry, I've reset my voice.", mood="apologetic")
            return
        self._say("Sorry about that. I've reset my voice and stopped listening while I talk. Can you hear me now? "
                  "If not, check the volume, or run python -m neo.audio_check.", mood="apologetic")

    def _set_speaker(self, event) -> None:
        """Address the person who is actually speaking (their own name or "boss"), when their voice is recognised."""
        name = getattr(event, "speaker", "")
        profile = self.speakers.profiles.get(name.lower()) if (self.speakers is not None and name) else None
        self.orchestrator.speaker_address = (profile.address or profile.name) if profile else None

    def _confirm_strict(self, question: str) -> bool:
        """High-risk actions: only the exact phrase "I confirm" counts. "Yes" does not, and neither does silence.

        With `voice_auth` on, a spoken confirmation must also be in the owner's voice and include the passphrase ("I confirm,
        blue falcon"). A typed confirmation is accepted: whoever is at the keyboard is physically here."""
        if getattr(self.settings, "voice_auth", False):
            owner = self.speakers.owner() if self.speakers is not None else None
            if owner is None:
                return self._confirm(question + " Owner voice profile unavailable. Type I confirm at the terminal.",
                                     parse=parse_strict_confirmation, hint="terminal only",
                                     authorise=lambda event: event.source == "keyboard")
            self._auth_failed = False

            def check(event) -> bool:
                if event.source != "voice":
                    return event.source == "keyboard"
                if event.audio is not None and self.speakers.authenticate(owner.name, event.audio, event.original or event.text):
                    return True
                self._auth_failed = True
                return False

            answer = self._confirm(question + " Say I confirm, then your passphrase.", parse=parse_phrase_and_passphrase,
                                   hint="say I confirm and your passphrase", authorise=check)
            if self._auth_failed:
                self._say("I couldn't verify your voice and passphrase, so I won't do that.", mood="apologetic")
            return answer
        return self._confirm(question, parse=parse_strict_confirmation, hint="confirm by voice or at the terminal, not the dashboard",
                             authorise=lambda event: event.source in ("keyboard", "voice"))

    def _confirm(self, question: str, parse=parse_confirmation, hint: str = "say yes or no, or type y or n", authorise=None) -> bool:
        """Ask a yes/no question and wait for a spoken or typed answer. No answer means no."""
        plain = question.replace("[y/N]", "").strip()
        self.out(f"NEO: {plain} ({hint})")
        self._speak(plain)
        self._busy.clear()                                  # reopen the microphone for the answer
        self._talk.set()
        deadline = self.clock() + CONFIRM_TIMEOUT_S
        try:
            while self.clock() < deadline and not self._stop.is_set():
                try:
                    event = self.events.get(timeout=0.2)
                except queue.Empty:
                    continue
                if isinstance(event, Talk):
                    continue
                if event.source == "voice" and not self.settings.voice_confirm:
                    continue
                if event.source == "voice":
                    # P7: never let NEO's own voice or a low-confidence mumble approve a consequential action
                    if self._is_echo(event.text, getattr(event, "overlapped", False)):
                        continue
                    if getattr(event, "confidence", 1.0) < getattr(self.settings, "stt_noise_confidence", 0.0):
                        continue
                answer = parse(event.text)
                if answer is not None:
                    if parse is not parse_phrase_and_passphrase:
                        self.out(f"You said: {event.text}")
                    if answer is True and authorise is not None and not authorise(event):
                        return False
                    return answer
            return False
        finally:
            self._busy.set()

    def _say_alert(self, text: str, who: str = "system") -> None:
        """An alert from the alert thread: waits for any sentence being spoken, then returns the dashboard to what NEO was doing."""
        with self._speak_lock:
            before = self.hub.state
            self.out(f"NEO: {text}")
            self.hub.log(who, text, "alert")
            self.hub.set_state("speaking")
            self._speak(text)
            self.hub.set_state(before if before == "thinking" else "standby" if self.standby else "idle")

    def _announce_due_timers(self) -> None:
        if self.scheduler is None:
            return
        # the wording and the journal record are shared with the scenario tests (neo/reminders.py)
        for message in announce_due(self.scheduler, getattr(self.orchestrator, "day_journal", None)):
            with self._speak_lock:
                self.earcons.timer()
                self._say_alert(message)
            self.gate.touch()

    def _check_nudge(self) -> None:
        """Open tasks, spoken while you are not using NEO, on your schedule (neo/nudges.py). Never in standby or while NEO talks."""
        nudge = getattr(self.orchestrator, "idle_nudge", None)
        if nudge is None or self.standby or self._busy.is_set() or getattr(self.speaker, "is_speaking", False):
            return
        now = self.clock()
        if now - getattr(self, "_nudge_checked", float("-inf")) < 30:        # the rule is in minutes: look twice a minute
            return
        self._nudge_checked = now
        response = nudge()
        if response is not None:
            self._say(response.speech, "neo", "alert")
            self.gate.touch()                       # "yes" or "not now" may follow without the wake word

    def _check_health(self) -> None:
        """Speak up when the machine needs attention (low battery, full disk...). Quiet in standby."""
        if self.monitor is None or self.standby or not self.monitor.due():
            return
        status = None
        for issue in self.monitor.check():
            with self._speak_lock:
                self.earcons.problem()
                self._say_alert(f"Attention: {issue}.")
        status = self.monitor.last_status
        if status is not None:
            self.hub.set_info("status", {k: v for k, v in status.__dict__.items() if k != "issues"} | {"issues": status.issues})
        if self.scheduler is not None:
            self.hub.set_info("timers", [{"label": t.label or t.kind, "seconds_left": max(0, int(t.due - self.scheduler.clock()))}
                                         for t in self.scheduler.pending()])
