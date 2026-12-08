"""Tidying spoken sentences before any rule looks at them.

Speech-to-text output is messy: "NEO, I said, read the first one for me, please."
`tidy` only removes punctuation. `clean_sentence` also strips the polite
padding at the start and end, so the rules see just the command.
"""

import re

from neo.names import mend_final_name

_LEAD_WORDS = [
    "i'm asking you to", "i am asking you to", "i asked you to", "i want you to", "i need you to",
    "i would like you to", "i'd like you to", "i want to", "i wanna", "i need to", "i'd like to",
    "i said", "i mean", "you know", "go ahead and", "go ahead", "let's say", "let us say", "let's", "let us", "let me",
    "can you", "could you", "would you", "will you", "can i", "may i",
    "hey", "okay", "ok", "all right", "alright", "please", "yes", "yeah", "yep", "yup", "right",
    "so", "and", "then", "now", "well", "um", "uh", "hmm", "oh", "ah", "like", "just", "actually",
    "basically", "neo", "yo",
]
LEADING = re.compile(r"^(?:(?:" + "|".join(re.escape(w) for w in _LEAD_WORDS) + r")\b[\s,]*)+", re.I)
# "neo" is deliberately NOT here: it ends real folder names such as "Project NEO".
TRAILING = re.compile(r"(?:\s+(?:please|for me|right now|now|will you|ok|okay))+$", re.I)
TRAILING_EXPLORER = re.compile(r"\s+(?:in|on|with|using)\s+(?:the\s+)?(?:windows\s+|file\s+)?explorer$", re.I)


def tidy(text: str) -> str:
    """Remove quotes, commas and end punctuation; collapse spaces."""
    sentence = text.strip().strip('"').replace(",", " ")
    sentence = re.sub(r"\s+", " ", sentence).strip()
    return sentence.rstrip(".!?").strip()


# Speech recognition often writes the start of "what's the time" as "once the time" (an Indian-English "what's").
_ONCE = re.compile(r"^(?:neo[ ,]+)?once(?=\s+(?:the|inside|in|my|is|are|a|that|this|your)\b)", re.I)
_STUTTER = re.compile(r"\b([a-z][\w']*)(?:[\s,]+\1\b)+", re.I)


def collapse_repeats(text: str) -> str:
    """"open, open SBI" -> "open SBI"; "ok, ok, ok" -> "ok". People restart and repeat while thinking aloud."""
    return _STUTTER.sub(r"\1", text)


_GLUED_VERB = re.compile(r"(?<![A-Za-z])((?:open|close|launch|start))(?=[A-Z]{2,})|(?i:^((?:open|close))(?=[a-z] colon\b))"
                         r"|(?i:^((?:open|start|run|launch))(?!ing\b|s\b|ed\b)(?=(?!ai\.)[a-z0-9_-]{3,}\.[a-z]{2,4}\b))")      # "openproject.nu", "opensetup.exe"
_RUN_TOGETHER = re.compile(r"^(read|open|find|show|list)(my|the)([a-z]{3,})$", re.I)      # "readmyresume" -> "read my resume"
_DRIVE_SPOKEN =re.compile(r"\b([a-z]) colon\s*(?:backslash|slash)?\s*", re.I)
_SPOKEN_SLASH = re.compile(r"\s*\b(?:back\s?slash)\b\s*", re.I)
_NOTE_BY = re.compile(
    r"\b((?:take|make|add|write)\s+(?:down\s+)?a\s+note)\s+by\s+(?!\d|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"tomorrow|tonight|noon|midnight|the\b|end\b|next\b|this\b|today)", re.I)
_DIAGNOSTIC = re.compile(r"\b(?:run\s+(?:it|at|in|the|my|a)|runnit|ronit|run-it)\s+diagnostics?\b", re.I)
_BREATHE_ME = re.compile(r"^(?:neo[ ,]+)?breathe\s+me\W*$", re.I)
# "Open Project Neal", "open project NEA": the project's own name, misheard
_PROJECT_NEO = re.compile(r"\bproject\s+(?:neal|neil|nea|nia|nio|niyo|knee-?o|meon|mion|mio|neyo)\b", re.I)
_OPEN_FOLD = re.compile(r"^(open|close|show)\s?fold(?:er)?\b", re.I)            # "OpenFold Project Neon" -> "open folder Project Neon"
# 29 Nov evening live session: "weather in Gurugram" misheard 5 times, "farewell" heard as "fair will"
_WEATHER_MISHEARD = re.compile(r"^(?:whether|wedd|weather)\s+(?:in|and|at|for)\s+", re.I)
_GURUGRAM = re.compile(r"\b(?:gururga|guru\s*graham|guru\s*grav|gurgao|guru\s*gram|geo\s*graham|good\s*go)\b", re.I)
_FAREWELL = re.compile(r"\b(?:the\s+)?fair\s+will\b", re.I)
# "Opensetup.exe. EXE.": the verb glued to a file name, and its extension said twice
_GLUED_FILE = re.compile(r"^(open|read|close|run|start)(?=[\w\-]+\.[a-z0-9]{2,4}\b)", re.I)
_EXTENSION_TWICE = re.compile(r"(\.([a-z0-9]{2,4}))[.\s]+\2\W*$", re.I)


# Slips seen in real use on the laptop microphone, each safe to correct because the wrong form is not a sentence anyone says.
_STAND_DOWN = re.compile(r"^(?:(?:view|you|neo|hey)[ ,]+)?stand[\s-]+(?:on|done|town|down)\W*$", re.I)           # "stand on" -> "stand down"
_KEEP_NOTE = re.compile(r"^(?:keeper|keep on|keep a|keep|take on)\s+(?:a\s+)?note\b", re.I)                    # "keeper note" -> "take a note"
_SET_A_REMINDER = re.compile(r"\bset(?:red|\s+red|\s+it|\s+a)?\s+reminder\b", re.I)                            # "setred reminder"
_ORDINAL_PROFILE = re.compile(r"\b(\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|last)\s+profile\b", re.I)  # "the 18th profile" = "file"
_EXPLORE_WINDOW = re.compile(r"\b(?:explore\s+windows?|fine\s+explorer)\b", re.I)
_STRAY_OPEN = re.compile(r"^open[ ,]+(?=(?:list|show|read|close|find|tell|what|set|take)\b)", re.I)             # "open, list all the folders"
_CALLED = re.compile(r"\b(folder|file|document|directory)\s+(?:called|named)\s+", re.I)                        # "the folder called X" = "the folder X"
_FAKE_EXTENSION = re.compile(
    r"^(open\s+)?([a-z]{3,})\.(nu|neo|new|nio|nue|niu|nee)\b(?![./\-])", re.I)       # only the endings "NEO" is misheard as
_GLUED_KNOWN = re.compile(r"^(open|close)(?=(?:project|folder|file|desktop|documents|downloads|notepad|calculator|explorer)\b)", re.I)
_WHATSUP = re.compile(r"^whats\s?up\b", re.I)
_PRIVACY_LEDGER = re.compile(r"\bprivacy\s+(?:leisure|ledgers?|leger|letter|legend|lever|leisures)\b", re.I)     # seen 29 Nov: "privacy leisure"
# "Neo, Neo, you got it wrong", "New stand down", "Neil, list the folders": NEO's name (or how it is misheard) said at the start of a
# reply inside the conversation window. Removed only before a comma or a command word, so "new folder" or "Neil called" stay.
_ADDRESS_WORD = r"(?:neo|neil|nio|niyo|nayo|neu|nu|inio|myo|neel|new)"
_COMMAND_START = (r"(?:stand|list|quit|open|close|resume|show|read|play|set|take|what|tell|can|could|clear|delete|go|stop|search|draft|"
                  r"write|find|bye|goodbye|you|i|is|are|do|did|make|remind|start|turn|pause|skip|minimi[sz]e|maximi[sz]e|copy|move|look|how|why|where|when)\b")
_ADDRESS = re.compile(rf"^(?:(?:hey|hi|ok|okay)[\s,]+)?(?:{_ADDRESS_WORD}(?:[\s]*[,.!]+[\s]*|\s+(?={_COMMAND_START})))+", re.I)


def repair_hearing(text: str) -> str:
    """Fix mistakes speech recognition makes on this accent that are safe to correct."""
    text = _ONCE.sub("what's", text.strip(), count=1)
    text = _ADDRESS.sub("", text, count=1) or text
    text = _STAND_DOWN.sub("stand down", text)
    text = _KEEP_NOTE.sub("take a note", text)
    text = _SET_A_REMINDER.sub("set a reminder", text)
    text = _ORDINAL_PROFILE.sub(r"\1 file", text)
    text = _EXPLORE_WINDOW.sub("explorer window", text)
    text = _STRAY_OPEN.sub("", text)
    text = _WHATSUP.sub("what's up", text)
    text = _PRIVACY_LEDGER.sub("privacy ledger", text)
    text = _OPEN_FOLD.sub(lambda m: m.group(1).lower() + " folder", text)
    text = _WEATHER_MISHEARD.sub("weather in ", text)
    text = _GURUGRAM.sub("Gurugram", text)
    text = _FAREWELL.sub("the farewell", text)
    text = _GLUED_VERB.sub(lambda m: (m.group(1) or m.group(2) or m.group(3)) + " ", text)    # "openSBI" -> "open SBI"
    text = _GLUED_KNOWN.sub(r"\1 ", text)                # "openproject neo" -> "open project neo"
    text = _FAKE_EXTENSION.sub(lambda m: f"{m.group(1) or ''}{m.group(2)} {m.group(3)}", text)     # "open project.nu" = "project neo"
    text = _RUN_TOGETHER.sub(r"\1 \2 \3", text)
    text = _DRIVE_SPOKEN.sub(lambda m: m.group(1).upper() + ":\\", text)        # "c colon backslash windows" -> "C:\windows"
    text = _SPOKEN_SLASH.sub(r"\\", text)
    text = _NOTE_BY.sub(r"\1 buy ", text)                         # "take a note by milk" -> "take a note buy milk"
    text = _DIAGNOSTIC.sub("run a diagnostic", text)              # "run it diagnostic" -> "run a diagnostic"
    text = _BREATHE_ME.sub("brief me", text)                      # "breathe me" -> "brief me"
    text = _PROJECT_NEO.sub("project neo", text)                  # "open project neal" -> "open project neo"
    if _EXTENSION_TWICE.search(text):                             # "opensetup.exe. exe." -> "open setup.exe" (never "openai.com")
        text = _EXTENSION_TWICE.sub(r"\1", _GLUED_FILE.sub(r"\1 ", text))
    return mend_final_name(text)                                  # "my manager is prea" -> "my manager is Priya"


def clean_sentence(text: str) -> str:
    """Tidy a spoken or typed sentence and strip courtesy words, the wake word and filler."""
    sentence = LEADING.sub("", collapse_repeats(tidy(repair_hearing(text))), count=1)
    sentence = TRAILING.sub("", sentence)               # "... for me, please" -> "..."
    sentence = TRAILING_EXPLORER.sub("", sentence)       # "... in file explorer" -> "..."
    return sentence.strip()
