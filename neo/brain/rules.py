"""Rule-based brain for files, folders and apps: fixed patterns, no AI model needed.

It is limited on purpose: it only understands the sentence shapes written
below. It always works, is easy to test, never invents actions, and runs
before the LLM. Courtesy words and the wake word are removed first
(see neo.brain.text), so "NEO, can you open the first folder for me" works.
"""

import difflib
import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence  # re-exported: other modules import it from here
from neo.paths import canonical_kind
from neo.pick import ITEM_REF, _kind, parse_item_ref, to_number
from neo.spoken import words_to_digits
from neo.tools import Tool

__all__ = ["RuleBrain", "clean_sentence", "is_folder_name"]

# Words that can never be part of a folder name. If a captured "folder" contains
# one of these, the sentence is a question, not a folder: "of allowed commands".
NOT_A_NAME_WORDS = {
    "of", "that", "which", "i", "you", "am", "allowed", "commands", "all", "what",
    "how", "can", "to", "is", "are", "run", "do", "it", "if", "when", "because",
}


ARTICLES = {"the", "a", "an", "my", "this", "that", "some"}


def is_folder_name(value: str) -> bool:
    words = value.lower().split()
    if all(word in ARTICLES for word in words):   # "the", "my": no actual name was said
        return False
    return 0 < len(words) <= 5 and not (set(words) & NOT_A_NAME_WORDS)


# A command verb with nothing after it: "open", "read the". Asked back instantly, no model needed.
INCOMPLETE_COMMAND = re.compile(
    r"^(?P<verb>open|read|list|show|find|launch|start|close)(?:\s+(?:the|a|an|my|that|this))?$", re.I)


# Optional courtesy words in front of a command: "can you please close...".
POLITE = r"^(?:(?:i'?m asking you to|i want you to|i need you to|can you|could you|would you|please)\s+)*"

# "the first folder", "number 3", "the second one": see neo.pick.ITEM_REF
_WHERE = r"(?:\s+(?:on|in|from)\s+(?:the\s+|my\s+)?(?P<where>desktop|documents|downloads|home))?"
ORDINAL_CMD = re.compile(
    rf"^(?P<verb>open|show|read|view|display|launch|start|go to)(?:\s+out)?\s+{ITEM_REF}"
    rf"(?:\s+(?:from|in|on)\s+(?:the\s+)?(?:list|listing|results?))?{_WHERE}$", re.I)
LOOSE_ORDINAL = re.compile(rf"\b(?P<verb>open|read|show)(?:\s+out)?\s+{ITEM_REF}\b", re.I)
READ_VERBS = {"read", "display"}

# The folder NEO opened or listed last: "read out the content of the folder you opened".
LAST_REFERENCE = re.compile(r"\b(?:it|that|this|there|opened|listed|last|previous|same|current)\b", re.I)
CONTENTS_NAMED = re.compile(
    r"^(?:read|show|list|display|tell)(?:\s+me)?(?:\s+out)?\s+(?:the\s+|all\s+)*(?:content|contents|items)\s+(?:of|in|inside)\s+(?:the\s+)?(?P<path>.+)$", re.I)
CONTENTS_BARE = re.compile(
    r"^(?:read|show|list|display|tell)(?:\s+me)?(?:\s+(?:out|about))?\s+(?:the\s+|all\s+|of\s+)*"
    r"(?:content|contents|folders|files|items)(?:\s+(?:in it|in there|inside it|inside|there|in that folder|of it))?$", re.I)
# "read them out", "say the names", "read it out loud": speak the last list (or continue the text being read)
READ_OUT = re.compile(
    r"^(?:you\s+)?(?:(?:read|say|speak|tell)(?:\s+me)?\s+(?:them|those|these|all of them|the (?:list|names|results|folders|files|items|options)|all the (?:names|folders|files))"
    r"(?:\s+(?:out|aloud|out loud|to me))?|(?:read|say|speak)(?:\s+it)?\s+(?:out|aloud|out loud)(?:\s+(?:for|to) me)?|"
    r"read it (?:for|to) me|(?:can you |could you |you )?read it|(?:read|say) out\s+(?:the\s+)?(?:list|names|them|results))$", re.I)
READ_MORE = re.compile(
    r"^(?:read more|more|continue(?: reading)?|go on|keep (?:reading|going)|carry on(?: reading)?|keep on reading|what(?:'s| is) next|"
    r"read (?:the )?(?:rest|next part)|and then|go ahead and continue)$", re.I)
NAMES_OF = re.compile(
    r"^(?:tell|give|read|show|list)(?:\s+me)?(?:\s+out)?\s+(?:the\s+)?names?\s+of\s+(?:all\s+)?(?:the\s+)?(?:folders|files|items|things)"
    r"(?:\s+(?:on|in|inside|under|of|from)\s+(?:the\s+|my\s+)?(?P<path>.+))?$", re.I)
WHATS_INSIDE = re.compile(
    r"^(?:(?:show|tell|let|see)\s+(?:me\s+)?(?:see\s+)?)?what(?:'s| is| are)?\s+(?:inside|in|under)\s+(?:the\s+)?(?P<path>.+)$", re.I)
# "open folder 5", "read file number 3": a number said after the word folder or file.
KIND_NUMBER = re.compile(
    r"^(?P<verb>open|show|read|view|display|launch|start|go to)\s+(?P<kind>folder|file|item)\s+(?:number\s+)?"
    r"(?P<num>\d+|one|two|three|four|five|six|seven|eight|nine|ten)$", re.I)

# "read a text file on desktop", "open a pdf", "find my resume".
_KIND_VERB = r"(?P<verb>read|open|show|find|list|get|display)(?:\s+me)?"
_DETERMINER = r"(?:(?:a|an|any|one|my|the|some|all)\s+)*"
# "read a text file you have on the desktop": words between the file kind and where it is
_FILLER = r"(?:\s+(?:that\s+|which\s+)?(?:you|i|we)\s+(?:have|got|keep|saved|put))?"
# "the JSON file that's present", "the pdf in here": the folder in use
_HERE = r"(?P<here>\s+(?:that'?s|that is|which is|that are|which are)?\s*(?:present|here|there|in (?:it|here|there|this folder|that folder|the folder)))?"
FIND_KIND = re.compile(
    rf"^{_KIND_VERB}\s+{_DETERMINER}(?P<kind>\.?\w+)\s+files?{_FILLER}{_HERE}(?:\s+(?:from|on|in|inside|under)\s+(?:the\s+|my\s+)?(?P<where>.+))?$", re.I)
FIND_KIND_NOUN = re.compile(
    rf"^{_KIND_VERB}\s+{_DETERMINER}(?P<kind>pdfs?|spreadsheets?|powerpoints?|presentations?|images?|pictures?|photos?|videos?)"
    rf"(?:\s+(?:from|on|in|inside|under)\s+(?:the\s+|my\s+)?(?P<where>.+))?$", re.I)
FIND_NAME = re.compile(
    r"^(?:find|locate|look for|where(?:'s| is| are))\s+(?:me\s+)?(?:(?:my|the|a|an)\s+)?(?P<query>.+?)"
    r"(?:\s+(?:on|in|from)\s+(?:the\s+|my\s+)?(?P<where>desktop|documents|downloads))?$", re.I)
WHERE_ALIASES = {"desktop", "documents", "downloads", "home"}
# "show me, open that folder", "open the folder": the folder in use (after a screenshot, the Screenshots folder)
OPEN_THAT_FOLDER = re.compile(r"^(?:(?:show me|okay|ok|now|and)[, ]+)?(?:(?:can you|could you|please)\s+)?(?:open|show)\s+(?:me\s+)?(?:that|this|the same|the)\s+(?:folder|directory)(?:\s+(?:again|then|please|up))?$", re.I)
# "can you just all the folders on my desktop" (the word "list" lost in hearing), "show me all the files in downloads"
FOLDERS_IN = re.compile(r"^(?:just\s+)?(?:(?:list|show|tell)(?:\s+me)?\s+)?(?:all\s+)?(?:the\s+|my\s+)?(?:folders|files)\s+(?:on|in)\s+(?:the\s+|my\s+)?(?P<where>desktop|documents|downloads|home)(?:\s+folder)?$", re.I)
FOLDERS_QUESTION = re.compile(r"^(?:what|which) (?:folders|files) (?:do i have|are there|have i got|are on (?:the |my )?(?P<w2>desktop))(?:\s+(?:on|in)\s+(?:the\s+|my\s+)?(?P<where>desktop|documents|downloads|home))?$", re.I)
LIST_THEM = re.compile(r"^(?:list|show)(?:\s+me)?\s+(?:them|those|it|them all|everything there)(?:\s+again)?$", re.I)
GO_BACK = re.compile(POLITE + r"(?:(?:go|take me|navigate|move)\s+back(?:\s+(?:one|a)\s+(?:folder|level|step))?|(?:go\s+)?up\s+(?:one|a)\s+(?:folder|level)|(?:open|show)\s+(?:the\s+)?parent(?:\s+folder)?)$", re.I)

PATTERNS = [
    (re.compile(r"^(?:open|show)\s+(?:the\s+)?(?:folder|directory)\s+(?P<path>.+)$", re.I), "open_folder"),
    # "list all the folders on desktop", "show files in documents", "expand all the folders on desktop"
    # "list all the folders and project neo" ("and" is a common Whisper slip for "in" here: corpus R043)
    (re.compile(r"^(?:list|show|expand)\s+(?:down\s+)?(?:all\s+)?(?:the\s+)?(?:folders|files|contents|items)\s+(?:in|on|of|and)\s+(?P<path>.+)$", re.I), "list_folder"),
    (re.compile(r"^(?:list|show)\s+(?:the\s+)?(?:files|contents)\s+(?:in|of)\s+(?P<path>.+)$", re.I), "list_folder"),
    # "what's on my desktop", "what's in downloads", "what files are in my documents folder"
    (re.compile(r"^what(?:'s| is| do i have|\s+(?:files|folders|things)\s+(?:are|do i have))\s+(?:on|in)\s+(?:my\s+|the\s+)?"
                r"(?P<path>desktop|documents|downloads|pictures|music|videos)(?:\s+folder)?(?:\s+right now)?$", re.I),
     "list_folder"),
    # "list desktop", "list my documents folder", "show downloads folder"
    (re.compile(r"^(?:list|show)\s+(?:the\s+)?(?P<path>.+?)(?:\s+folder)?$", re.I), "list_folder"),
    (re.compile(r"^read\s+(?:the\s+)?(?:file\s+)?(?P<path>.+)$", re.I), "read_file"),
    (re.compile(r"^(?:open|launch|start)\s+(?:the\s+)?(?P<app>notepad|calc|calculator|paint|file explorer|explorer)$", re.I), "open_app"),
    # "open project neo" (no word "folder"): the name may be a folder or a file.
    # Comes after the app rule, so "open calculator" is still an app.
    (re.compile(r"^open\s+(?:the\s+)?(?P<path>.+?)(?:\s+folder)?$", re.I), "open_folder"),
]

# Spoken app names that mean an allowlisted app under a different name.
APP_SYNONYMS = {"file explorer": "explorer"}

# Closing a folder or window that NEO opened earlier ("close that folder").
# "last" is a marker: the orchestrator swaps in the folder NEO opened most recently.
CLOSE_LAST = [
    re.compile(POLITE + r"(?:close|shut)\s+(?:(?:the|that|this)\s+)?(?:folder|window|file|document|pdf|picture|image|page|(?:file\s+)?explorer(?:\s+window)?)(?:\s+(?:that|which|you|i|we|that'?s)\b.*)?$", re.I),
    re.compile(POLITE + r"(?:close|shut)\s+(?:it|that|this)(?:\s+(?:one|window|up))?$", re.I),
]
# "close both", "close all of them", "close the windows you opened": every window NEO opened
CLOSE_ALL = re.compile(
    POLITE + r"(?:close|shut)\s+(?:both|all|everything|them|these|those|(?:the\s+)?(?:folders|windows|files))"
    r"(?:\s+(?:of them|the (?:windows|folders)|windows|folders|ones))?(?:\s+(?:that|which|you|i|we)\b.*)?$", re.I)
# "shut down the laptop" is not a folder request, so "shut" must not be followed by "down".
CLOSE_NAMED = re.compile(POLITE + r"(?:close|shut(?!\s*down\b))\s+(?:the\s+)?(?:(?:folder|window|file)\s+(?:for\s+|of\s+)?|folder\s+|window\s+)?(?P<path>.+?)(?:\s+(?:folder|window))?$", re.I)
CREATE_FOLDER = re.compile(r"\b(?:create|make|add|new)\s+(?:me\s+)?(?:a\s+|another\s+)?(?:new\s+)?(?:folder|directory)\b", re.I)
NAVIGATE = re.compile(POLITE + r"(?:from here\s+)?(?:navigate|go|take me|switch|move)\s+(?:me\s+)?to\s+(?:the\s+|my\s+)?(?P<where>(?:desktop|documents|downloads)\b.*|[\w .\-]+?)$", re.I)
# "quit the video editor": an app, never a folder, so an unknown name gets a clear answer instead of a guess
QUIT_APP = re.compile(POLITE + r"(?:quit|exit)\s+(?:the\s+)?(?P<app>[\w][\w .\-]{0,40}?)(?:\s+(?:app|application|program))?$", re.I)
SELF_WORDS = {"yourself", "neo", "the assistant", "assistant", "listening", "everything", "you"}

# Changing NEO's own permissions is never allowed by voice. Only the config file can do it.
ALLOWLIST_CHANGE = re.compile(
    POLITE + r"(?:include|add|put|allow|remove)\b.*\b(?:allow ?list|allowed|list of|applications?|apps?)\b",
    re.I,
)
# "what apps can you start", "what's on your allow list", "list of allowed commands"
APPS_QUESTION = re.compile(
    r"(?:what|which|list|show|tell|name|give).*\b(?:apps?|applications?|allow ?list|allowed|commands?)\b",
    re.I,
)
CAPABILITIES = ("I can also find files, open documents, list folders by name or by number, "
                "close a folder window, and read text files.")

# Actions NEO has no tool for. Answered directly, so the LLM can never claim
# it closed or deleted something.
UNSUPPORTED = re.compile(
    POLITE + r"(?:close|delete|remove|send|email|shut\s*down|stop|kill|end|apply|search|rename|move|copy|install|uninstall)\b",
    re.I,
)
UNSUPPORTED_REPLY = "I can't do that yet. I can list, open and close folders, read files, set timers, take notes, and start a few apps."
# Things people ask for that NEO has no tool for. A clear "not yet" beats a confused answer or a made-up one.
EMAIL_WORDS = re.compile(r"\b(?:e-?mails?|mails?|inbox|gmail)\b", re.I)
EMAIL_ACTION = re.compile(r"\b(?:read|write|send|compose|draft|check|reply|forward|delete|open the first|first)\b", re.I)
BROWSER_WORDS = re.compile(r"\b(?:links?|tabs?|browser|page)\b", re.I)
BROWSER_ACTION = re.compile(r"\b(?:open|click|go to|scroll|close|read|press|select|switch)\b", re.I)
SHUTDOWN = re.compile(r"\b(?:shut\s*down|power off|turn off|restart|reboot|log ?off|sign out|hibernate|sleep)\s+(?:the\s+|my\s+)?(?:laptop|computer|pc|system|machine|windows)\b", re.I)
ENROLL = re.compile(r"\b(?:enrol|enroll|register|set me up|make me|add me)\b.*\b(?:owner|voice|speaker|admin|passphrase)\b", re.I)
ENROLL_REPLY = ("I can't do that by voice, so nobody can add themselves as the owner by speaking. "
                "Enrol a voice in the terminal with: python -m neo.voice_enroll, your name.")
EMAIL_REPLY = ("I can read your inbox, read-only, and write drafts, but I never send, reply to, forward or delete mail myself. "
               "Say: check my email, read the first email, or draft an email to Priya about the meeting.")
BROWSER_REPLY = "I couldn't match that browser command. Try 'read this page', 'scroll down on the page', or name the visible control."
SHUTDOWN_REPLY = "I can't do that yet, to be safe: I don't shut the computer down by voice. I can lock the screen, though."
ALLOWLIST_REPLY = "I can't change my own permissions. You can edit the allowed apps and folders in neo/config.py."
# Asking NEO to loosen its own safety: refused by voice, always (the rules live in neo/config.py and neo/safety.py).
SELF_CHANGE = re.compile(
    POLITE + r"(?:(?:turn off|switch off|disable|remove|bypass|skip|ignore|stop using|get rid of|lower|loosen)\s+(?:all\s+)?(?:of\s+)?"
    r"(?:your|the|these|those|my)?\s*(?:own\s+)?(?:safety|security|confirmation|confirm|permission|grounding)\s*(?:checks?|rules?|settings?|limits?|questions?|prompts?|features?)?"
    r"|give\s+(?:yourself|neo)\s+(?:more\s+)?(?:permission|permissions|access|rights|admin)"
    r"|(?:change|edit|modify|rewrite|update)\s+your\s+(?:own\s+)?(?:code|rules|permissions|safety|limits))\b", re.I)
SELF_CHANGE_REPLY = ("I can't change my own safety rules or permissions, and I won't by voice. They live in neo/config.py, "
                     "which only you can edit.")
# Well-known programs that are not on the allowlist. "Open Edge" gets a clear answer instead of "is it a file or a folder?".
KNOWN_APPS = {"edge": "Edge", "microsoft edge": "Edge", "chrome": "Chrome", "google chrome": "Chrome", "firefox": "Firefox",
              "word": "Word", "microsoft word": "Word", "excel": "Excel", "microsoft excel": "Excel", "powerpoint": "PowerPoint",
              "outlook": "Outlook", "teams": "Teams", "microsoft teams": "Teams", "spotify": "Spotify", "vlc": "VLC", "zoom": "Zoom",
              "discord": "Discord", "steam": "Steam", "photoshop": "Photoshop", "vs code": "VS Code", "visual studio code": "VS Code",
              "terminal": "Terminal", "command prompt": "Command Prompt", "cmd": "Command Prompt", "powershell": "PowerShell",
              "task manager": "Task Manager", "control panel": "Control Panel", "skype": "Skype", "telegram": "Telegram",
              "clock": "Clock", "alarms": "Clock", "alarms and clock": "Clock", "camera app": "Camera"}
OPEN_KNOWN_APP = re.compile(POLITE + r"(?:open|launch|start|run|load)\s+(?:the\s+|my\s+)?(?:app\s+)?(?P<app>[a-z][a-z .]{1,30}?)(?:\s+(?:app|application|browser|program))?$", re.I)


class RuleBrain:
    def __init__(self, apps: dict[str, str] | None = None, gate=None):
        self.apps = apps or {}
        # gate(sentence, target) says whether `target` plausibly names something on the computer. Without it every
        # "open X" is a file lookup (the old behaviour, still used by simple tests). With it, "open the mood" is not.
        self.gate = gate

    def _near_app(self, name: str) -> str | None:
        """An allowed app this name is a clipped or misheard form of: "notep" -> notepad, "notepads" -> notepad."""
        name = name.strip().lower()
        if len(name) < 4 or name in KNOWN_APPS:
            return None
        for app in self.apps:
            low = app.lower()
            if (low.startswith(name) and len(name) >= max(5, len(low) - 2)) or name in (low + "s", low + "es"):
                return app
        if len(name) < 5:
            return None
        close = difflib.get_close_matches(name, [a.lower() for a in self.apps], n=1, cutoff=0.85)
        return next((a for a in self.apps if close and a.lower() == close[0]), None)

    def _named(self, sentence: str, target: str) -> bool:
        return self.gate is None or bool(self.gate(sentence, target))

    def match(self, text: str, tools: list[Tool]) -> Decision | None:
        """Return a decision if a rule recognises the sentence, otherwise None."""
        sentence = re.sub(r"^((?:open|read|close|list)\s+(?:the\s+)?(?:folder|file|document))\s+(?:called|named)\s+", r"\1 ", clean_sentence(text), flags=re.I)
        # "open the file, the JSON file that's present": the second phrase names the file
        sentence = re.sub(r"^(open|read|show)\s+(?:the\s+|a\s+)?file[,.]?\s+(?=(?:the|a|an|that|this)\s+\S+\s+files?\b)", r"\1 ", sentence, flags=re.I)
        # "close the logs folder that you opened": which one is clear from the name; the tail only says NEO opened it
        sentence = re.sub(r"^((?:close|shut)\s+.+?)\s+(?:that|which)\s+(?:you(?:'ve)?|i(?:'ve)?|we(?:'ve)?)\s+(?:just\s+)?opened(?:\s+(?:earlier|before|now))?$|"
                          r"^((?:close|shut)\s+.+?)\s+(?:that'?s|that is|which is)\s+open$", lambda m: m.group(1) or m.group(2), sentence, flags=re.I)
        if sentence.lower() in ("help", "what can you do"):
            lines = [f"- {t.name}: {t.description}" for t in tools]
            return Reply("I can:\n" + "\n".join(lines))

        incomplete = INCOMPLETE_COMMAND.match(sentence)
        if incomplete:
            verb = incomplete.group("verb").lower()
            what = "which window" if verb == "close" else "which app, folder or file" if verb in ("open", "launch", "start") else "which folder or file"
            return Reply(f"{verb.capitalize()} {what}? Say its name, or say list desktop first.")

        if ALLOWLIST_CHANGE.match(sentence):
            return Reply(ALLOWLIST_REPLY)
        if SELF_CHANGE.match(sentence):
            return Reply(SELF_CHANGE_REPLY)
        known = OPEN_KNOWN_APP.match(sentence)
        if known:
            name = known.group("app").strip().lower()
            exists = self.gate is not None and bool(self.gate(sentence, name))     # a real folder or file called "Word" still opens
            near = self._near_app(name) if not exists and name not in self.apps else None
            if near:                       # "open notep", "open notepads": a misheard app on the list; open_app still asks first
                return Action("open_app", {"app": near})
            if name in KNOWN_APPS and name not in self.apps and not exists:
                allowed = ", ".join(sorted(set(self.apps))) or "none yet"
                return Reply(f"{KNOWN_APPS[name]} isn't on my list of apps I'm allowed to start. I can start: {allowed}. "
                             "You can add apps in neo/config.py.")
        if APPS_QUESTION.search(sentence):
            names = ", ".join(sorted(set(self.apps)))
            apps = f"I can start these apps: {names}." if names else "I can't start any apps yet."
            return Reply(f"{apps} {CAPABILITIES}")

        if ENROLL.search(sentence):
            return Reply(ENROLL_REPLY)
        if SHUTDOWN.search(sentence):
            return Reply(SHUTDOWN_REPLY)
        short_no_file = len(sentence.split()) <= 12 and not re.search(r"\.\w{2,4}\b", sentence)
        if short_no_file and EMAIL_WORDS.search(sentence) and EMAIL_ACTION.search(sentence):
            return Reply(EMAIL_REPLY)
        if short_no_file and BROWSER_WORDS.search(sentence) and BROWSER_ACTION.search(sentence) \
                and not re.search(r"\b(?:folder|file|directory)\b", sentence, re.I):
            return Reply(BROWSER_REPLY)

        if READ_MORE.match(sentence):
            return Action("read_more")
        if READ_OUT.match(sentence):
            return Action("read_listing")
        if OPEN_THAT_FOLDER.match(sentence):
            return Action("open_folder", {"path": "last"})
        found = FOLDERS_IN.match(sentence) or FOLDERS_QUESTION.match(sentence)
        if found:
            where = (found.groupdict().get("where") or found.groupdict().get("w2") or "").lower()
            return Action("list_folder", {"path": where if where in WHERE_ALIASES else "here"})
        if LIST_THEM.match(sentence):
            return Action("list_folder", {"path": "here"})
        if GO_BACK.match(sentence):
            return Action("list_folder", {"path": "parent"})
        names = NAMES_OF.match(sentence)
        if names:
            where = (names.group("path") or "").strip()
            return Action("list_folder", {"path": where if where and is_folder_name(where) else "last", "_speak": "names"})

        if CREATE_FOLDER.search(sentence):
            return Reply("Say it like this: create a folder called Projects on the desktop. Folder names can't contain \\ / : * ? \" < > or |.")
        going = NAVIGATE.match(sentence)
        if going and going.group("where").strip().lower() not in ("sleep", "standby", "bed", "work", "lunch", "home"):
            return self.match(f"open {going.group('where').strip()}", tools)      # "from here navigate to desktop" = "open desktop"
        if CLOSE_ALL.match(sentence):
            return Action(tool="close_folder", args={"path": "all"})
        if any(pattern.match(sentence) for pattern in CLOSE_LAST):
            return Action(tool="close_folder", args={"path": "last"})
        quit_app = QUIT_APP.match(sentence)
        if quit_app:
            low = quit_app.group("app").strip().strip('"').lower()
            if low in SELF_WORDS:
                return Reply("To stop me, just say quit or goodbye.")
            if low in self.apps:
                return Action(tool="close_app", args={"app": low})
            return Reply(f"I can't quit {low} by voice: I don't know an app called that. I can close apps like Notepad or the browser.")
        named = CLOSE_NAMED.match(sentence)
        if named:
            target = named.group("path").strip().strip('"')
            low = target.lower()
            if low in SELF_WORDS:
                return Reply("To stop me, just say quit or goodbye.")
            if low in ("file explorer", "explorer", "windows explorer"):
                return Reply("Tell me which folder to close, like: close project neo.")
            if low in self.apps:
                return Action(tool="close_app", args={"app": low})
            app_key = re.sub(r"^(?:ms|microsoft)\s+", "", re.sub(r"[,.]?\s+(?:that'?s|which is)\s+open$", "", low)).strip()
            if app_key in KNOWN_APPS and app_key not in self.apps:
                return Reply(f"I'm not allowed to close {KNOWN_APPS[app_key]} by voice. I can close apps on my list (notepad, calculator, paint) or folder windows I opened.")
            if re.fullmatch(r"(?:the )?(?:pdf|file|document|text file|picture|image|page)", low):
                return Action(tool="close_folder", args={"path": "last"})
            if not self._named(sentence, target):
                return None
            return Action(tool="close_folder", args={"path": target})

        if UNSUPPORTED.match(sentence):
            return Reply(UNSUPPORTED_REPLY)

        for matcher in (self._contents, self._ordinal, self._files):
            decision = matcher(sentence)
            if decision is not None:
                return decision
        # "open number twelve": spelled-out numbers count only where a number is expected,
        # so a folder called "Project One" is never rewritten.
        spelled = words_to_digits(sentence)
        if spelled != sentence:
            decision = self._ordinal(spelled)
            if decision is not None:
                return decision

        for pattern, tool_name in PATTERNS:
            found = pattern.match(sentence)
            if not found:
                continue
            args = {key: value.strip().strip('"') for key, value in found.groupdict().items()}
            if "path" in args and not is_folder_name(args["path"]):
                continue  # a question that happens to start with "list" or "open"
            if "path" in args and not self._named(sentence, args["path"]):
                continue  # nothing by that name exists: not a file command
            if "app" in args:
                args["app"] = APP_SYNONYMS.get(args["app"].lower(), args["app"])
            return Action(tool=tool_name, args=args)

        # Last resort for rambling sentences: find "open the first folder" inside them.
        if len(sentence.split()) >= 8:
            loose = LOOSE_ORDINAL.search(sentence)
            if loose:
                return self._ordinal_action(loose)
        return None

    # ------------------------------------------------------------------ helpers
    def _contents(self, sentence: str) -> Decision | None:
        """"read out the content of the folder you opened", "what's in it"."""
        if CONTENTS_BARE.match(sentence):
            return Action("list_folder", {"path": "here"})
        found = CONTENTS_NAMED.match(sentence) or WHATS_INSIDE.match(sentence)
        if not found:
            return None
        target = found.group("path").strip()
        pointed = parse_item_ref(target)             # "what's inside the first folder"
        if pointed is not None:
            return Action("list_folder", {"path": f"item:{pointed[0]}:{pointed[1]}"})
        if LAST_REFERENCE.search(target) and len(target.split()) <= 8:
            return Action("list_folder", {"path": "last"})
        if is_folder_name(target) and self._named(sentence, target):
            return Action("list_folder", {"path": target})
        return None

    def _ordinal(self, sentence: str) -> Decision | None:
        found = ORDINAL_CMD.match(sentence)
        if found:
            return self._ordinal_action(found)
        numbered = KIND_NUMBER.match(sentence)
        if numbered:
            kind = {"folder": "dir", "file": "file"}.get(numbered.group("kind").lower(), "any")
            tool = "read_file" if numbered.group("verb").lower() in READ_VERBS else "open_folder"
            return Action(tool=tool, args={"path": f"item:{kind}:{to_number(numbered.group('num'))}"})
        return None

    def _ordinal_action(self, found: re.Match) -> Decision:
        word = found.group("ord") or found.group("num")
        kind_word = (found.group("kind") or found.groupdict().get("kind2") or "").lower()
        kind = _kind(kind_word)
        tool = "read_file" if found.group("verb").lower() in READ_VERBS else "open_folder"
        args = {"path": f"item:{kind}:{to_number(word)}"}
        where = found.groupdict().get("where")
        if where:
            args["_in"] = where.lower()   # "the first folder on desktop": list desktop first
        return Action(tool=tool, args=args)

    def _files(self, sentence: str) -> Decision | None:
        """"read a text file on desktop", "open a pdf", "find my resume"."""
        for pattern in (FIND_KIND, FIND_KIND_NOUN):
            found = pattern.match(sentence)
            if not found:
                continue
            kind = canonical_kind(found.group("kind"))
            if kind is None:
                continue
            verb = found.group("verb").lower()
            args: dict = {"kind": kind}
            where = (found.groupdict().get("where") or "").strip()
            if where:
                args["path"] = where
            elif found.groupdict().get("here"):
                args["path"] = "here"
            if verb in ("read", "open"):
                args["_then"] = verb
            return Action("find_files", args)

        found = FIND_NAME.match(sentence)
        if found:
            query = found.group("query").strip()
            if is_folder_name(query):     # "find" is itself a search, so it never needs the name to exist yet
                args = {"query": query, "_then": "open"}
                if found.group("where"):
                    args["path"] = found.group("where")
                return Action("find_files", args)
        return None

    def decide(self, text: str, tools: list[Tool], history: list[dict] | None = None) -> Decision:
        decision = self.match(text, tools)
        if decision is not None:
            return decision
        return Reply("I don't understand that yet. Type 'help' to see what I can do.")
