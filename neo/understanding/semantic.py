"""Understanding requests by meaning, not only by the exact words NEO was taught.

The instant skills and rules know thousands of phrasings, but people say things their own way: "how is my calendar looking",
"any updates in my mail or calendar", "do you know anything about my routine". Each intent below has a canonical command that
the instant skills already understand, and example sentences. A request is compared by meaning (a small sentence-embedding
model on the CPU, about 6 ms) with every example; a close, clear match runs the canonical command through the normal rules,
tools and safety checks. Nothing here can do more than the canonical command itself.

Only commands that read or show something, or change one easily reversed setting, are listed: a sentence is never turned into
a deletion, a message or a purchase by similarity.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import numpy as np

# "have you checked my email today": a question about what NEO did, not a request to do it now
ABOUT_NEO_PAST = re.compile(r"^(?:have|did|had) you\b|\byou (?:already |just )?(?:checked|did|done|read|opened|looked)\b", re.I)

# (canonical command, examples). "A && B" runs A and then B.
INTENTS: list[tuple[str, list[str]]] = [
    ("what's on my calendar today", [
        "how is my calendar looking", "what does my day look like", "anything on my schedule today", "do I have meetings today",
        "am I busy today", "what's my schedule", "what's planned for today", "how does my schedule look", "is my day packed",
        "what's on the agenda today", "do I have anything today", "check my calendar"]),
    ("what's on my calendar tomorrow", [
        "how does tomorrow look", "what's planned for tomorrow", "am I busy tomorrow", "anything on my calendar tomorrow",
        "what's my schedule tomorrow", "do I have meetings tomorrow"]),
    ("check my email", [
        "any new mail", "did anyone email me", "have I got mail", "anything in my inbox", "check my messages", "any new emails today",
        "is there any mail for me", "did I get any emails", "what's in my inbox", "has anyone written to me"]),
    ("summarise my inbox", [
        "any important emails", "which mails need my attention", "is anything urgent in my mail", "what mail should I answer first",
        "sort my emails by priority", "flag the important mails"]),
    ("check my email && what's on my calendar today", [
        "any updates in my calendar or my mail", "anything new in my mail or calendar", "check my mail and my calendar",
        "updates on my email and schedule", "what's new in my inbox and calendar"]),
    ("give me my morning briefing", [
        "catch me up", "what did I miss", "brief me on my day", "give me a rundown of today", "fill me in on today",
        "what's my day like overall", "summary of my day"]),
    ("what's the latest news", [
        "what's happening in the world", "anything new in the world", "what's going on today", "tell me what's in the headlines",
        "any big news today", "what are people talking about today", "what's trending"]),
    ("what's my location", [
        "where am I right now", "which city am I in", "where are we", "what's my current location", "find where I am"]),
    ("what's the weather like", [
        "is it cold outside", "how's it outside", "should I wear a jacket", "is it hot today", "what's the temperature outside",
        "is it raining", "how's the weather looking"]),
    ("list my routines", [
        "do you know anything about my routine", "what routines do I have", "what automations have I set up", "show my automations",
        "what are my saved routines", "my routines"]),
    ("list my timers", [
        "do I have any reminders", "any alarms set", "is there a reminder running", "do you have any reminders for me",
        "what reminders are set", "do you have anything in memory or any reminder", "are any timers running", "what alarms do I have"]),
    ("what do you know about me", [
        "what do you remember about me", "what's in your memory", "what have I told you about myself", "what do you know of me",
        "tell me what you remember"]),
    ("what's on my to do list", [
        "what do I have to do", "what's pending", "show my tasks", "what's left on my list", "what's on my plate",
        "what are my open tasks"]),
    ("how much battery do I have", [
        "am I running low on power", "how's my battery", "is my battery low", "how long will my battery last", "do I need to charge"]),
    ("run a system check", [
        "is my laptop okay", "is something wrong with my computer", "why is my computer lagging", "my laptop is slow",
        "check my computer's health", "is everything fine with my pc", "how is my system doing"]),
    ("is my internet working", [
        "am I online", "is the wifi working", "am I connected to the internet", "is my connection okay", "is the internet down"]),
    ("what windows are open", [
        "what apps are running", "which programs are open", "what do I have open", "show my open apps"]),
    ("what's playing", [
        "what's the video", "what song is this", "what am I watching", "what's this video", "what's playing right now",
        "which song is playing", "name of this song", "what video is open"]),
    ("what is on my screen", [
        "look at my screen", "what do you see", "can you see my screen", "what's on my monitors", "describe my screen",
        "what am I looking at", "take a look at my screen", "what's open on my screens"]),
    ("show the privacy ledger", [
        "what have you sent online", "what did you send to the internet", "what data left my laptop", "show network activity"]),
    ("what can you do", [
        "what are your abilities", "what are you capable of", "what can you help me with", "what all can you do", "what are your features",
        "how can you help me"]),
    ("show my habits", ["how are my habits going", "what habits am I tracking", "my streaks"]),
    ("how much did I spend this week", ["what have I spent", "my expenses this week", "how much money did I spend"]),
    ("plan my day", ["help me organise today", "make a plan for my day", "how should I plan today"]),
    ("what should I work on next", ["what's my top priority", "what should I do now", "what's most important right now"]),
]


class SemanticRouter:
    """Nearest example by meaning. `embedder` has .embed(list[str]) -> unit vectors, and .ready."""

    def __init__(self, embedder, threshold: float = 0.86, margin: float = 0.02):
        self.embedder = embedder
        self.threshold = threshold        # measured on 29 Nov: paraphrases 0.87-0.98, unrelated chat and questions at most 0.82
        self.margin = margin              # the best intent must beat the next one by this much, or nothing is chosen
        self._commands: list[str] = []
        self._matrix: np.ndarray | None = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return bool(getattr(self.embedder, "ready", False))

    def _build(self) -> None:
        with self._lock:
            if self._matrix is not None:
                return
            sentences, commands = [], []
            for command, examples in INTENTS:
                for sentence in examples:
                    sentences.append(sentence)
                    commands.append(command)
            self._matrix = np.asarray(self.embedder.embed(sentences), dtype=np.float32)
            self._commands = commands

    def scores(self, text: str) -> list[tuple[str, float]]:
        """Best score per canonical command, highest first."""
        self._build()
        vector = np.asarray(self.embedder.embed([text.lower()]), dtype=np.float32)[0]
        sims = self._matrix @ vector
        best: dict[str, float] = {}
        for command, score in zip(self._commands, sims):
            best[command] = max(best.get(command, -1.0), float(score))
        return sorted(best.items(), key=lambda item: item[1], reverse=True)

    def route(self, text: str) -> tuple[str, float] | None:
        """(canonical command, score) for a clear match, or None. Never raises: no model means no match."""
        words = text.split()
        if not self.ready or not 2 <= len(words) <= 18 or ABOUT_NEO_PAST.search(text):
            return None
        try:
            ranked = self.scores(text)
        except Exception:
            return None
        if not ranked or ranked[0][1] < self.threshold:
            return None
        if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < self.margin:
            return None
        return ranked[0]


_shared: SemanticRouter | None = None
_shared_lock = threading.Lock()


def shared_router(cache_dir: Path) -> SemanticRouter:
    """One router per process (the model takes about 1 s to load from disk): loaded in the background, used once ready."""
    global _shared
    with _shared_lock:
        if _shared is None:
            from neo.mem.embed import FastEmbedEmbedder
            embedder = FastEmbedEmbedder(cache_dir)
            _shared = SemanticRouter(embedder)

            def load():
                embedder.warm_up()
                if embedder.ready:
                    try:
                        _shared._build()
                    except Exception:
                        pass
            threading.Thread(target=load, name="semantic-router", daemon=True).start()
        return _shared
