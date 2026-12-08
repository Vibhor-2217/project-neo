"""Working out what a sentence is FOR, before deciding what to do about it.

NEO used to look for a folder or a file in every sentence. A person talking to an assistant is often not giving a
command at all: they are asking, venting, thanking, correcting, or just chatting. This module reads a sentence
and says which of those it is, how sure it is, and (for commands) whether it points at something on the computer.

It is deliberately plain code (word lists and patterns) so it is instant, predictable and testable. It never
runs an action: it only describes the sentence. `Mind` (neo/understanding/mind.py) decides what to do.
"""

import re
from dataclasses import dataclass, field

from neo.brain.text import clean_sentence, tidy

# ---- the kinds of sentence ---------------------------------------------------------------------------------------------
COMMAND = "command"          # "open the first folder", "set a timer for ten minutes"
QUESTION = "question"        # "why is the sky blue", "what can you do"
CHAT = "chat"                # "tell me something interesting", "I think it will rain"
EMOTION = "emotion"          # "I'm so stressed", "you are annoying me", "I got the job!"
CORRECTION = "correction"    # "no, I meant the other one", "that's not what I said"
SOCIAL = "social"            # "hello", "thanks", "good night"
ACK = "ack"                  # "okay", "hmm"
UNCLEAR = "unclear"          # not enough to act on

# ---- feelings -----------------------------------------------------------------------------------------------------------
FRUSTRATED, SAD, STRESSED, TIRED, DISAPPOINTED, HAPPY, WORRIED, LONELY, ABOUT_NEO = (
    "frustrated", "sad", "stressed", "tired", "disappointed", "happy", "worried", "lonely", "about_neo")

# "I'm", "I am", "I feel", "I am feeling", "I'm so", "I have been feeling really": the opening of "I am <feeling>"
_I = (r"i(?:'m|\s+am|\s+feel|\s+have been|\s+was|\s+feeling)\s+(?:feeling\s+)?"
      r"(?:(?:so|really|very|too|a bit|a little|quite|completely|just|extremely|totally)\s+)*")

_FEELINGS: list[tuple[str, re.Pattern]] = [
    # the user is cross with NEO
    (FRUSTRATED, re.compile(
        r"\b(?:you(?:'re| are| were)?\s+(?:so\s+|really\s+|very\s+|too\s+)?(?:annoying|useless|stupid|dumb|slow|terrible|awful|"
        r"irritating|frustrating|hopeless|worthless|rubbish|garbage|bad|wrong|a waste)|"
        r"(?:not|never)\s+(?:at all\s+)?(?:listening|useful|helpful|understanding)|"
        r"(?:you|this)\s+(?:never|don'?t|doesn'?t|do not|does not)\s+(?:listen|understand|get it|work)|"
        r"you need to (?:listen|understand)|why (?:are|do|is) (?:you|this)\s+(?:so\s+)?(?:troubl|annoy|irritat|bother|slow|stupid|wrong)\w*|"
        r"i(?:'m| am)\s+(?:so\s+|really\s+)?(?:annoyed|frustrated|angry|furious|fed up|irritated|losing my patience)|"
        r"fed up|waste of time|this is (?:so\s+)?(?:annoying|frustrating|ridiculous|useless)|"
        r"(?:have to|need to|had to) (?:explain|repeat|say)\b.{0,30}\b(?:twice|again|every time|over and over))\b", re.I)),
    # the user asks whether NEO cares: answered honestly
    (ABOUT_NEO, re.compile(
        r"\b(?:do you (?:even )?(?:care|feel|understand me|have (?:feelings|emotions|compassion))|"
        r"you (?:have|show) (?:no|zero) (?:compassion|feelings|emotions|empathy|heart)|"
        r"(?:no|zero|lack of) (?:compassion|empathy|feelings)|are you (?:even )?(?:human|alive|real|conscious)|"
        r"can you (?:feel|care)|you don'?t (?:care|feel)|do you not feel|you(?:'re| are) (?:just )?a (?:machine|robot|program))\b", re.I)),
    (LONELY, re.compile(rf"\b(?:{_I}(?:lonely|alone|isolated)|no one (?:talks to|cares about|understands) me|nobody (?:cares|understands|talks))\b", re.I)),
    (SAD, re.compile(
        rf"\b(?:{_I}(?:sad|depressed|unhappy|low|down|empty|hopeless|heartbroken|miserable|upset|crying|numb|broken)|"
        r"i (?:want to|wanna|could|just) cry|i(?:'m| am) (?:going through|having) a (?:hard|rough|tough|difficult) (?:time|day|week|phase)|"
        r"(?:i had|i'm having|i am having|it was|it has been|it's been|today was|today has been) an? (?:really |very |so )?"
        r"(?:rough|tough|hard|bad|terrible|awful|horrible|worst) (?:day|week|time|morning|night)|"
        r"(?:rough|tough|hard|bad|terrible|awful) (?:day|week|time|morning|night) (?:today|for me)|my day (?:was|has been) (?:bad|terrible|awful|horrible)|"
        r"i (?:miss|lost) (?:my|him|her|them))\b", re.I)),
    (DISAPPOINTED, re.compile(
        r"\b(?:i (?:didn'?t|did not|never|couldn'?t) (?:get|crack|clear|pass|make) (?:the|that|it|a|an|my)?\s*(?:job|interview|exam|offer|selection|round|test|promotion|place)|"
        r"(?:i (?:was|got|have been)|they|it) (?:got )?(?:rejected|turned me down|declined|failed|ghosted)|i (?:failed|flunked|bombed|messed up|screwed up|blew)|"
        r"(?:rejected|rejection|didn'?t select|not selected|didn'?t shortlist)|my (?:interview|exam|presentation|test|application|round) (?:went|was|did)\s+(?:not|badly|bad|terribly|poorly|horribl)\w*|"
        r"i lost (?:my job|the job|the offer|the game|the match)|(?:got|been) (?:fired|laid off))\b", re.I)),
    (STRESSED, re.compile(
        rf"\b(?:{_I}(?:stressed|anxious|nervous|overwhelmed|panick\w*|pressured|burnt out|burned out|swamped|freaking out|tense|under pressure)|"
        r"(?:too much|so much) (?:work|pressure|to do|going on)|(?:the )?(?:deadline|work|exam|interview|boss|manager|project) (?:is|are) (?:killing|stressing|overwhelming|driving) me|"
        r"i can(?:'t|not) (?:cope|handle|take (?:it|this)|focus|concentrate)|i don'?t know (?:what|how) to do anymore|my head (?:is|feels) (?:going to )?(?:explode|burst))\b", re.I)),
    (WORRIED, re.compile(
        rf"\b(?:{_I}(?:worried|scared|afraid|terrified|uneasy|concerned|fearful)|"
        r"i(?:'m| am) (?:not sure|afraid|worried) (?:if|that|whether|about)|what if (?:i|it|they) (?:fail|don'?t|can'?t|lose|mess)|i have a bad feeling)\b", re.I)),
    (TIRED, re.compile(
        rf"\b(?:{_I}(?:tired|exhausted|sleepy|drained|worn out|wiped out|fatigued|sleep deprived|burnt)|"
        r"i (?:can'?t|cannot|couldn'?t) sleep|i(?:'m| am) (?:falling asleep|dead tired)|i need (?:some )?(?:sleep|rest|a break|a nap)|i have not slept|i haven'?t slept|"
        r"(?:it|today|the day|work|this)(?:'s| is| has| was)?(?: been)? (?:so |really |very |quite |pretty |a bit )?(?:tiring|exhausting|draining)|"
        r"(?:tiring|exhausting|draining) day|i(?:'ve| have) had a (?:really |very |so )?long day|i(?:'ve| have) been (?:\w+ing )?(?:you |this |it )?(?:the )?(?:whole|all) (?:day|night))\b", re.I)),
    (HAPPY, re.compile(
        r"\b(?:i (?:got|received|landed|cracked|cleared|passed|won|made it|finished|completed|aced)\b.{0,40}\b(?:job|offer|interview|selected|selection|exam|promotion|round|it|place|admission|project|test)|"
        rf"{_I}(?:happy|excited|thrilled|delighted|proud|over the moon|great|amazing|good today|joyful)|"
        r"(?:great|good|wonderful|amazing|fantastic|exciting) news|(?:i|we) (?:did it|made it|won|passed|got in)|guess what|"
        r"i(?:'ve| have) been (?:selected|shortlisted|promoted|hired|accepted)|it'?s my birthday|i got (?:selected|hired|promoted|shortlisted|accepted))\b", re.I)),
]

# ---- verbs, questions, social phrases ------------------------------------------------------------------------------------
COMMAND_VERBS = {
    "open", "close", "read", "list", "show", "find", "search", "set", "start", "stop", "play", "pause", "resume", "take", "remind",
    "remember", "forget", "run", "check", "summarize", "summarise", "describe", "lock", "mute", "unmute", "launch", "go", "turn",
    "increase", "decrease", "raise", "lower", "create", "delete", "copy", "move", "rename", "apply", "write", "draft", "send",
    "call", "save", "clear", "cancel", "tell", "give", "look", "explain", "translate", "calculate", "add", "remove", "switch",
    "minimise", "minimize", "maximise", "maximize", "snap", "scan", "install", "update", "download", "upload", "share", "print",
    "schedule", "book", "plan", "organise", "organize", "compare", "fetch", "get", "bring", "make", "build", "fix", "debug",
    "test", "train", "analyse", "analyze", "monitor", "watch", "track", "wake", "ping", "notify", "repeat", "skip", "next",
    "buy", "pay", "order", "purchase", "email", "message", "text", "post", "reserve", "transfer", "withdraw", "deposit", "invest",
    "sell", "trade", "google", "note", "put", "kill", "end", "hide", "unlock", "restart", "reboot",
}
_POLITE = re.compile(r"^(?:(?:hey |ok |okay |so |now |then |and |please |kindly |just |actually )*"
                     r"(?:can|could|would|will) you(?: please)?|i (?:want|need|would like|'d like) you to|i'?d like you to|"
                     r"i want to|i need to|i wanna|let'?s|let us|go ahead and|please)\s+", re.I)
_QUESTION_WORDS = {"what", "why", "how", "when", "where", "who", "whom", "whose", "which", "is", "are", "was", "were", "do", "does",
                   "did", "can", "could", "should", "would", "will", "shall", "am", "have", "has", "had", "tell me about", "explain"}
_SOCIAL =re.compile(
    r"^(?:hello|hi|hey|hiya|yo|namaste|good (?:morning|afternoon|evening|night)|thanks|thank you|thank you so much|thanks a lot|cheers|"
    r"bye|goodbye|see you|see you later|good bye|take care|how are you|how are you doing|how's it going|what's up|how do you do|"
    r"nice to meet you|welcome back|i'?m back|i am back)(?: neo| there| again)?$", re.I)
_ACK = re.compile(r"^(?:ok|okay|k|alright|all right|fine|good|great|nice|cool|sure|yes|yeah|yep|yup|right|hmm+|um+|uh+|oh|ah|well|so|"
                  r"i see|got it|understood|no|nope|mm+|huh|ahem|hm+)$", re.I)
_CORRECTION = re.compile(
    r"^(?:no[, ]+|nope[, ]+|not that[, ]+|wrong[, ]+|actually[, ]+)?(?:"
    r"(?:i meant|i mean|i said|i was saying|i was asking|what i meant (?:was)?|that'?s not what i (?:said|meant|asked)|"
    r"not what i (?:said|meant|asked)|not that one|not (?:that|this|it)\b|the other one|wrong one|no[, ]+the)\b)", re.I)
_BARE_NO = re.compile(r"^(?:no|nope|wrong|not that|that'?s wrong|that is wrong|no no+|incorrect|that'?s not right|not right)$", re.I)

# ---- pointing at things on the computer ---------------------------------------------------------------------------------------
FS_NOUNS = re.compile(r"\b(?:folders?|directory|directories|files?|drive|pdfs?|docx?|txt|spreadsheets?|powerpoint|presentations?|"
                      r"documents?|images?|pictures?|photos?|videos?|downloads?|desktop|documents|resume|cv)\b", re.I)
FS_EXTENSION = re.compile(r"\b[\w\- ]+\.(?:pdf|docx?|xlsx?|pptx?|txt|md|csv|json|log|png|jpe?g|gif|mp[34]|wav|zip)\b", re.I)
ORDINAL_REF = re.compile(r"\b(?:the\s+)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|\d+(?:st|nd|rd|th))\s+"
                         r"(?:one|item|entry|result|option|folder|file|pdf|text|txt)\b|\b(?:number|item|option|no\.?)\s*\d+\b", re.I)
ANAPHORA = re.compile(r"\b(?:it|that|this|them|those|these|that one|this one|the same|there)\b", re.I)
KNOWLEDGE_TASK = re.compile(r"^(?:please |can you |could you )?(?:translate\s+.+\s+(?:in|into|to)\s+\w+|how (?:do|would) (?:you|i) say\s+.+\s+in\s+\w+|"
                            r"define\s+\w+|explain\s+(?!this\b|that\b|it\b|the (?:file|folder|page|screen)\b).+|remind me (?:why|how)\s+\w+.*|"
                            r"(?:give me |tell me )?(?:a |another )?(?:synonym|antonym|rhyme|word)s?\s+(?:for|of|to|that means)\s+.+|"
                            r"(?:give me |tell me )?(?:a |an )?(?:fun fact|fact|quote|riddle|idea|tip|recipe)(?:\s+(?:about|for|on)\s+.+)?|"
                            r"tell me (?:something|anything|a (?:story|fun thing|cool thing))(?:\s+(?:interesting|cool|fun|new|random|amazing|surprising))?"
                            r"(?:\s+(?:about|on)\s+.+)?)$", re.I)


@dataclass
class Intent:
    kind: str
    confidence: float = 0.5
    emotion: str = ""                 # one of the feeling names above, when kind == EMOTION
    verb: str = ""                    # the command verb, when kind == COMMAND
    obj: str = ""                     # what the command is about ("the first folder", "my resume")
    points_at_files: bool = False     # the sentence names or refers to something on the computer
    signals: list[str] = field(default_factory=list)   # why NEO decided this, for the audit log and for debugging
    text: str = ""

    def describe(self) -> str:
        pieces = [self.kind]
        if self.emotion:
            pieces.append(self.emotion)
        if self.verb:
            pieces.append(f"verb={self.verb}")
        if self.points_at_files:
            pieces.append("files")
        return "/".join(pieces) + f" ({self.confidence:.2f})"


class IntentClassifier:
    """Reads one sentence. `names_known(phrase)` says whether a phrase names a real folder, file, app or website, and
    `has_listing()` whether a numbered list is on screen (so "the first one" means something)."""

    def __init__(self, names_known=lambda phrase: False, has_listing=lambda: False):
        self.names_known = names_known
        self.has_listing = has_listing

    # ------------------------------------------------------------------ the one public method
    def classify(self, text: str) -> Intent:
        raw = tidy(text)
        cleaned = clean_sentence(text)
        low = (cleaned or raw).lower()
        intent = Intent(UNCLEAR, 0.2, text=text)
        if not low:
            intent.kind, intent.confidence = ACK, 0.9
            return intent
        words = low.split()

        # 1. acknowledgements and greetings are tiny and exact
        if _ACK.match(low) and not _BARE_NO.match(low) or low in ("ok", "okay", "yes"):
            return Intent(ACK, 0.95, signals=["acknowledgement"], text=text)
        if _BARE_NO.match(low):
            return Intent(CORRECTION, 0.7, signals=["bare no"], text=text)
        if _SOCIAL.match(low) or _SOCIAL.match(raw.lower()):
            return Intent(SOCIAL, 0.95, signals=["social phrase"], text=text)

        # 2. a sentence that starts as an instruction ("take a note I am tired") is a command, whatever feelings it mentions
        verb = self._leading_verb(low)
        starts_as_instruction = verb in {"take", "note", "remind", "remember", "search", "write", "add", "set", "save", "call", "google", "play",
                                         "open", "close", "list", "show", "read", "find", "run", "start", "stop", "set"}

        # 3. correction ("no, I meant ...")
        if _CORRECTION.match(low):
            return Intent(CORRECTION, 0.85, signals=["correction phrase"], text=text, obj=_CORRECTION.sub("", low, count=1).strip())

        # 4. feelings
        feeling = None if starts_as_instruction and verb in {"take", "note", "remind", "remember", "search", "write", "add", "set", "save", "google"} \
            else self._feeling(raw)
        if feeling:
            confidence = 0.9 if len(words) >= 3 else 0.7
            return Intent(EMOTION, confidence, emotion=feeling, signals=[f"feeling:{feeling}"], text=text)

        # 5. commands and questions
        is_order = bool(verb and verb in COMMAND_VERBS) or self._polite_order(raw.lower())
        points = self._points_at_files(low, is_order)
        if KNOWLEDGE_TASK.match(low) and not points:
            # "translate good morning to hindi", "define entropy": answered from knowledge, not a computer command to clarify
            return Intent(QUESTION, 0.85, signals=["knowledge task"], text=text, obj=low)
        if is_order and not self._is_question_form(low):
            verb = verb if verb in COMMAND_VERBS else self._clause_verb(raw.lower())
            obj = self._object_after_verb(low, verb)
            confidence = 0.9 if (obj or verb in {"stop", "pause", "resume", "skip", "next", "mute", "unmute", "lock", "repeat"}) else 0.5
            return Intent(COMMAND, confidence, verb=verb, obj=obj, points_at_files=points,
                          signals=[f"verb:{verb}"] + (["files"] if points else []), text=text)
        if self._is_question_form(low) or raw.endswith("?"):
            return Intent(QUESTION, 0.8, points_at_files=points, signals=["question form"], text=text, obj=low)

        # 6. everything else is conversation if it has some substance
        if len(words) >= 3:
            return Intent(CHAT, 0.6, points_at_files=points, signals=["statement"], text=text, obj=low)
        return Intent(UNCLEAR, 0.3, points_at_files=points, signals=["too short to tell"], text=text, obj=low)

    # ------------------------------------------------------------------ pieces
    @staticmethod
    def _feeling(raw: str) -> str | None:
        """The first feeling in the sentence, strongest first (the list is ordered by how specific each pattern is)."""
        for name, pattern in _FEELINGS:
            if pattern.search(raw):
                return name
        return None

    @staticmethod
    def _leading_verb(low: str) -> str:
        stripped = _POLITE.sub("", low)
        first = stripped.split(" ", 1)[0] if stripped else ""
        return first.strip(",.") if first else ""

    @staticmethod
    def _is_question_form(low: str) -> bool:
        """"what is the time", "why are you slow", "can the model do that": a question, not an order.
        "can you open X" is polite wording for an order, so it is not a question form."""
        if _POLITE.match(low):
            rest = _POLITE.sub("", low).split(" ", 1)[0]
            if rest in COMMAND_VERBS:
                return False
        first = low.split(" ", 1)[0]
        if first in _QUESTION_WORDS or low.startswith(("tell me about", "tell me why", "tell me how", "tell me what", "explain")):
            return True
        return False

    @staticmethod
    def _object_after_verb(low: str, verb: str) -> str:
        stripped = _POLITE.sub("", low)
        return stripped[len(verb):].strip() if stripped.startswith(verb) else ""

    @staticmethod
    def _clause_verb(low: str) -> str:
        """The first command verb that starts a clause: "can you be sarcastic and tell me a joke" -> "tell"."""
        for clause in re.split(r"\s+(?:and then|and also|and|then|also)\s+|[;,]\s*", _POLITE.sub("", low)):
            first = clause.strip().split(" ", 1)[0]
            if first in COMMAND_VERBS:
                return first
        return ""

    def _polite_order(self, low: str) -> bool:
        """"can you be sarcastic and tell me a joke": polite wording, and some clause of it is an instruction."""
        return bool(_POLITE.match(low)) and bool(self._clause_verb(low))

    def _points_at_files(self, low: str, is_order: bool = False) -> bool:
        """Does the sentence name something on the computer: a folder, a file kind, a file name, a listed item, a known name?"""
        if FS_NOUNS.search(low) or FS_EXTENSION.search(low):
            return True
        if ORDINAL_REF.search(low) and self.has_listing():
            return True
        if is_order and ANAPHORA.search(low) and self.has_listing() and len(low.split()) <= 6:
            return True            # "open it", "close that": only an order can mean the thing on screen
        return bool(self.names_known(low))
