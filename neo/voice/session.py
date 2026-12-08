"""Small helpers shared by the voice interfaces."""

import re

# "stop" is deliberately not here: "stop the music" must not shut NEO down.
EXIT_WORDS = {"quit", "exit", "goodbye", "bye"}
# "quit yourself", "close yourself", "go to sleep", "turn yourself off": said inside long sentences too.
SELF_EXIT = re.compile(
    r"\b(?:quit|exit|close|shut\s*down|stop|end|leave)\s+(?:yourself|neo|the assistant|assistant|listening)\b"
    r"|\b(?:turn|switch|power)\s+(?:yourself|neo)\s+off\b|\b(?:turn|switch|power)\s+off\s+(?:yourself|neo)\b"
    r"|\bgo to sleep\b|\bgood\s?bye\b",
    re.I,
)


def is_exit_phrase(heard: str) -> bool:
    """True if the user asked NEO to stop.

    Short sentences containing an exit word count ("quit", "I said quit"), and so do
    clear requests like "quit yourself" anywhere in a sentence. A request about another
    program, such as "please quit the video editor", never shuts NEO down.
    """
    words = re.sub(r"[^a-z' ]", "", heard.lower()).split()
    if not words:
        return False
    if len(words) <= 4 and any(word in EXIT_WORDS for word in words):
        return True
    return bool(SELF_EXIT.search(heard))
