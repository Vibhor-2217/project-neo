"""Fast skills: everyday assistant abilities answered instantly, with no LLM.

Small talk, the time, quick maths, timers and reminders, notes, volume, the web,
and the battery. Each skill either answers directly (a Reply) or asks for a tool
to run (an Action). The tools still go through the safety layer.

Why this exists: the LLM takes about 3 seconds per answer on a 4 GB GPU and
sometimes guesses wrong. Anything a rule can answer is faster and more reliable.
"""

import re
from datetime import datetime
from typing import Callable

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence, tidy
from neo.spoken import evaluate_spoken_math, parse_clock, parse_duration, words_to_digits
from neo.tools import Tool

I = re.IGNORECASE

JOKES = [
    "Why did the laptop go to the doctor? It had a virus.",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why was the math book sad? It had too many problems.",
    "What is a computer's favourite snack? Microchips.",
    "Why did the developer go broke? He lost his cache.",
    "How do you comfort a JavaScript bug? You console it.",
    "There are only 10 kinds of people: those who understand binary and those who don't.",
]

PRAISE_REPLIES = ["Glad that worked.", "Happy to help.", "Thank you. That makes my day.", "Anytime."]

CAPABILITIES = (
    "I can manage folders and files, set timers, take notes, do maths, search the web, and chat. "
    "Say help for the full list."
)

# ---- small talk --------------------------------------------------------------
GREETING = re.compile(r"^(?:hello|hi|hey|hiya|yo|namaste|good (?P<part>morning|afternoon|evening))(?: there| neo)?$", I)
HOW_ARE_YOU = re.compile(r"^(?:how are you|how r u|how are you doing|how are you today|how's it going|how is it going|what's up|how do you do)$", I)
THANKS = re.compile(r"^(?:thanks|thank you|thank you so much|thanks a lot|cheers|thanks neo|thank you neo)$", I)
WHO_ARE_YOU = re.compile(r"^(?:who are you|what are you|what is your name|what's your name|tell me about yourself|introduce yourself|who is this)$", I)
WHO_MADE_YOU = re.compile(
    r"^(?:who (?:made|created|built|developed|designed|programmed|owns) you|who(?:'s| is) your (?:owner|creator|developer|maker|boss|master))$", I)
ARE_YOU_THERE = re.compile(r"^(?:are you (?:there|listening|awake|working|ready)|can you hear me|hear me|do you hear me|testing|test)$", I)
# Matched anywhere in a short sentence: "what can you do? spill it out", "okay what can you do for me"
WHAT_CAN_YOU_DO = re.compile(
    r"\b(?:what can you do|what do you do|what are your (?:features|skills|abilities|capabilities)|what can i (?:say|ask)|"
    r"how can you help|what are you (?:capable of|able to do)|what can you help me with)\b", I)
# "okay", "good", "um": the user is thinking aloud. NEO says nothing instead of asking the language model.
ACKNOWLEDGEMENT = re.compile(
    r"^(?:ok|okay|k|alright|all right|fine|good|great|nice|cool|sure|yes|yeah|yep|yup|right|hmm+|um+|uh+|oh|ah|well|so|"
    r"i see|got it|understood|good um|okay um|okay then|okay cool|no|nope)$", I)
JOKE = re.compile(r"^(?:tell me a joke|tell a joke|say a joke|tell me another joke|make me laugh|another joke|one more joke|joke)$", I)
# "I want you to tell me a joke", "can you be sarcastic and tell me a joke": any short sentence with the word joke
JOKE_LOOSE = re.compile(r"\b(?:joke|make me laugh|something funny)\b", I)
ANOTHER_ONE = re.compile(r"^(?:(?:a|another|one more|one more time)\s+)?(?:new|different|better)\s+one$|^(?:another|one more)(?: one)?$|^again$", I)
SORRY = re.compile(r"^(?:sorry|my bad|never mind|nevermind)$", I)
# The user is annoyed with NEO: say sorry properly and ask for one thing at a time, instead of asking a language model.
FRUSTRATED = re.compile(
    r"\b(?:you(?:'re| are)\s+(?:annoying|useless|not (?:at all )?(?:useful|helpful|listening)|stupid|dumb|so slow|bad|terrible|"
    r"wrong|irritating|frustrating)|(?:not|never) (?:at all )?(?:listening|useful|helpful)|"
    r"you (?:need|have) to (?:listen|understand)|why (?:are|do) you (?:troubl|annoy|irritat|bother)\w*|"
    r"(?:this|that|you) (?:is|are) (?:so )?(?:annoying|frustrating|useless|not working)|"
    r"you (?:don'?t|do not|never) (?:listen|understand|get it)|i (?:am|'m) (?:so )?(?:annoyed|frustrated|tired of))\b", I)
PRAISE = re.compile(
    r"^(?:perfect|(?:very |really )?(?:good|great|nice|excellent|awesome|brilliant|amazing|fantastic) (?:job|work)|well done|"
    r"you(?:'re| are) (?:great|good|awesome|amazing|the best|smart|brilliant|useful|helpful)|"
    r"love it|that(?:'s| is) (?:great|perfect|awesome|good|nice|amazing)|good boy|nice one|brilliant|awesome|excellent|fantastic)$", I)
# "stop", "wait", "quiet": the user wants NEO to stop talking. Said over NEO's voice, this is how you interrupt it.
STOP_TALKING = re.compile(
    r"^(?:stop|stop talking|stop (?:it|that|speaking|there)|wait|hold on|hold up|quiet|be quiet|shut up|enough|silence|one (?:second|sec|moment)|"
    r"just a (?:second|sec|moment)|hang on|that'?s (?:enough|ok|okay|fine)|okay stop|ok stop|never ?mind|cancel|skip)$", I)
WHERE_NOTES = re.compile(r"^(?:where (?:have you|did you|are (?:they|my notes)|is (?:it|that)|do you)\s*(?:saved?|stored?|kept|keep|put)?\s*(?:it|them|that|my notes?)?|where(?:'s| is) my notes?)$", I)
REMIND_HELP = re.compile(r"^(?:how (?:do|does|will|can|would) (?:it|you|neo|that) remind me|how do i (?:set|make|create) (?:a )?reminders?|do you (?:have|do) reminders?|can you remind me)$", I)
STYLE_CHAT = re.compile(r"\b(?:less (?:like an? )?(?:ai|robot|robotic|formal)|more (?:like a )?(?:conversation|human|natural|casual)|talk (?:like a|more like a) (?:human|person|friend))\b", I)

# ---- time and date -----------------------------------------------------------
# Tolerant of dropped words, which speech recognition often does: "time is it", "the time", "what time"
ASK_TIME = re.compile(
    r"^(?:(?:what(?:'s| is)?|tell me|do you (?:know|have))\s+)?(?:the\s+)?(?:current\s+)?time(?:\s+(?:is it|please))?(?:\s+(?:now|right now))?$", I)
ASK_DATE = re.compile(
    r"^(?:(?:what(?:'s| is)?|tell me)\s+)?(?:the\s+)?(?:today'?s\s+)?date(?:\s+(?:is it|today|please))?$|"
    r"^(?:what|which) (?:day|date) (?:is )?(?:it|today)(?: today)?$|^what is today$|^what's today$|^(?:what(?:'s| is) )?the day(?: today)?$|"
    r"^(?:what(?:'s| is)|tell me) (?:the )?(?:today'?s )?(?:day and date|date and day)(?: today)?$", I)
# "how many days until christmas", "how long till new year", "days left until 5 june"
DAYS_UNTIL = re.compile(r"^(?:how many|how much) (?:more )?(?:days|time) (?:are )?(?:left |remaining |there )?(?:until|till|til|to|before|for) (?P<what>.{3,30})$|"
                        r"^how long (?:is it )?(?:until|till|til|to|before) (?P<what2>.{3,30})$|^days (?:left )?(?:until|till|to) (?P<what3>.{3,30})$", I)
SPELL = re.compile(r"^(?:how (?:do (?:you|i)|to) spell|spell(?: out)?|what(?:'s| is) the spelling of)(?: the word)? (?P<w>[a-z][a-z'\-]{1,30})$", I)
_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september",
                                        "october", "november", "december"), 1)}
_FIXED_DAYS = {"christmas": (12, 25), "christmas day": (12, 25), "xmas": (12, 25), "new year": (1, 1), "new year's": (1, 1),
               "new years": (1, 1), "new year's day": (1, 1), "the new year": (1, 1), "valentine's day": (2, 14), "valentines day": (2, 14),
               "halloween": (10, 31), "independence day": (8, 15), "republic day": (1, 26), "gandhi jayanti": (10, 2), "new year's eve": (12, 31)}


def _named_day(what: str, today):
    """("christmas", its next date) for a fixed holiday or a date like "5 june" / "june 5th"; None when it is not one."""
    import datetime as _dt
    key = " ".join(what.lower().strip(" ?.!").split())
    if key not in _FIXED_DAYS:
        key = key.removeprefix("the ")
    if key in _FIXED_DAYS:
        month, day = _FIXED_DAYS[key]
        name = key
    else:
        found = (re.match(r"^(?P<d>\d{1,2})(?:st|nd|rd|th)? (?:of )?(?P<m>[a-z]+)$", key) or
                 re.match(r"^(?P<m>[a-z]+) (?P<d>\d{1,2})(?:st|nd|rd|th)?$", key))
        if not found or found.group("m") not in _MONTHS:
            return None
        month, day, name = _MONTHS[found.group("m")], int(found.group("d")), what.strip()
    try:
        date = _dt.date(today.year, month, day)
        if date < today:
            date = _dt.date(today.year + 1, month, day)
    except ValueError:
        return None
    return name, date

# ---- notes -------------------------------------------------------------------
ADD_NOTE = [
    re.compile(r"^(?:take|make|add|write|jot|save|create)\s+(?:a\s+|this\s+)?note(?:\s+(?:of|about)\s+(?:it|this|that))?(?:\s+(?:that|saying|to myself))?[:\s]\s*(?P<text>.+)$", I),
    re.compile(r"^(?:note|write|jot|put)\s+(?:this\s+)?down[:\s]\s*(?P<text>.+)$", I),
    # "remember that ..." is not here: it is a lasting fact (see assist_skills), not a to-do note.
    re.compile(r"^add\s+(?P<text>.+?)\s+to\s+(?:my\s+)?(?:notes?|note list)$", I),
    # "remember to write down in your notes to buy milk": a note, said the long way round
    re.compile(r"^(?:remember to\s+)?(?:write|jot|put|note)\s+(?:it\s+)?(?:down\s+)?(?:in|into|on|to)\s+(?:your|my|the)\s+notes?[:,]?\s*(?:to\s+|that\s+|saying\s+)?(?P<text>.+)$", I),
]
NOTE_NO_TEXT = re.compile(r"^(?:take|make|add|write)\s+(?:a\s+)?note$|^(?:open|start|make|create)\s+(?:a\s+)?(?:new\s+)?note\s+and\s+write(?:\s+(?:a\s+|some\s+)?(?:text|something|it))?$|"
                          r"^write\s+(?:a\s+|some\s+)?(?:text|something)(?:\s+in\s+(?:a\s+)?note)?$", I)
READ_NOTES = re.compile(
    r"^(?:(?:read|show|open|list|tell me|what are|what's in|what is in)\s+(?:me\s+)?(?:out\s+)?(?:all\s+)?(?:my|the)?\s*notes?|what did i (?:note|write) down)$", I)
CLEAR_NOTES = re.compile(r"^(?:clear|delete|erase|remove|wipe)\s+(?:all\s+)?(?:my|the)?\s*notes?$", I)
# "delete the note" / "remove that note" (no specific note named): ask which one note instead of wiping all notes (R055 keeps "clear my note")
SINGLE_NOTE = re.compile(r"^(?:clear|delete|erase|remove|wipe)\s+(?:the|a|that|this)\s+note$", I)
DELETE_ONE_NOTE = re.compile(r"^(?:clear|delete|erase|remove|wipe)\s+(?:(?:my|the)\s+(?P<last>last|latest)\s+note|(?:the|my|that)\s+note\s+(?:about|with|saying|containing)\s+(?P<q>.+))$", I)
RESTORE_NOTES = re.compile(r"^(?:restore|recover|bring back|undo(?:\s+clearing|\s+deleting)?)\s+(?:my\s+|the\s+)?notes?$", I)
FIND_NOTES = re.compile(r"^(?:search|find|check)\s+(?:in\s+)?(?:my\s+)?notes?\s+(?:for|about)\s+(?P<q>.+)$|"
                        r"^find\s+(?P<q2>.+?)\s+in\s+(?:my\s+)?notes$", I)
BRIGHTNESS_SET = re.compile(r"^(?:(?:ok|okay|so|and|now|please)[,\s]+)*(?:(?:set|change|put|adjust|reduce|lower|decrease|increase|raise|make|turn|bring|dim|so)\s+)?(?:the\s+|my\s+)?(?:screen\s+|display\s+)?"
                            r"brightness\s+(?:(?:up|down)\s+)?(?:to\s+|at\s+)?(?P<n>\d{1,3}(?:\.\d+)?)\s*(?:%|percent)?$", I)
BRIGHTNESS_UNHEARD = re.compile(r"^(?:set|change|put|adjust|reduce|lower|decrease|increase|raise|make|turn|bring|so)\s+(?:the\s+|my\s+)?(?:screen\s+)?brightness\s+(?:up\s+|down\s+)?to\s+\S{1,6}$", I)
BRIGHTNESS_MOVE = re.compile(r"^(?:(?:turn|bring|put)\s+(?P<dir>up|down)\s+(?:the\s+|my\s+)?(?:screen\s+)?brightness|"
                             r"(?P<verb>increase|raise|decrease|lower|dim|brighten)\s+(?:the\s+|my\s+)?(?:screen\s+)?(?:brightness|screen)|"
                             r"(?:screen\s+)?brightness\s+(?P<dir2>up|down)|"
                             r"(?:make\s+|turn\s+)?(?:the\s+|my\s+)?(?:screen|display|laptop screen)\s+(?:a\s+(?:bit|little)\s+)?(?P<adj>brighter|dimmer|darker)|"
                             r"(?:a\s+(?:bit|little)\s+)?(?P<adj2>brighter|dimmer)(?:\s+(?:screen|please))?)$", I)
BRIGHTNESS_STATUS = re.compile(r"^(?:what(?:'s| is)\s+(?:my\s+|the\s+)?(?:screen\s+)?brightness|check\s+(?:my\s+|the\s+)?brightness)$", I)
READ_CLIPBOARD = re.compile(r"^(?:what(?:'s| is)\s+(?:on|in)\s+(?:my\s+|the\s+)?clipboard|(?:read|show|open)\s+(?:me\s+)?(?:my\s+|the\s+)?clipboard)$", I)
SAVE_CLIPBOARD = re.compile(r"^(?:save|copy|add)\s+(?:my\s+|the\s+)?clipboard\s+(?:as\s+a\s+note|to\s+(?:my\s+)?notes)$", I)
FOCUS_MODE = re.compile(r"^(?:start|begin)\s+(?:a\s+)?(?:(?P<mins>\d{1,3})\s*(?:minute|min)s?\s+)?(?:focus\s+(?:session|mode|timer)|pomodoro(?:\s+session|\s+timer)?)(?:\s+(?:for\s+(?P<mins2>\d{1,3})\s*(?:minute|min)s?))?$", I)

# ---- timers, alarms, reminders -----------------------------------------------
SET_TIMER = [
    re.compile(r"^(?:set|start|create|make|begin)\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:timer|countdown|alarm)\s*(?:for|of|in)?\s*(?P<dur>.+)$", I),
    re.compile(r"^(?:timer|countdown)\s*(?:for|of)?\s*(?P<dur>.+)$", I),
    re.compile(r"^(?:wake me(?: up)?|alarm|ping me|notify me)\s+(?:in|after)\s+(?P<dur>.+)$", I),
]
ALARM_AT = [
    re.compile(r"^(?:set|create)\s+(?:an?\s+)?alarm\s+(?:for|at)\s+(?P<at>.+)$", I),
    re.compile(r"^wake me(?: up)?\s+at\s+(?P<at>.+)$", I),
]
REMIND = re.compile(r"^remind me\s+(?P<rest>.+)$", I)
SET_REMINDER = re.compile(r"^(?:set|create|make|add)\s+(?:me\s+)?(?:a\s+)?reminder\s+(?P<rest>.+)$", I)     # "set a reminder to buy milk at 5"
LIST_TIMERS = re.compile(
    r"^(?:how much time(?: is)? (?:left|remaining)|what timers?(?: are)?(?: running| set| active)?|"
    r"list (?:my )?(?:timers?|alarms?|reminders?)|show (?:my )?(?:timers?|alarms?|reminders?)|(?:any|do i have any) (?:timers?|alarms?|reminders?))$", I)
CANCEL_TIMERS = re.compile(r"^(?:cancel|stop|delete|remove|clear|turn off)\s+(?:all\s+)?(?:the\s+|my\s+)?(?:all\s+)?(?:timers?|alarms?)$", I)
# "delete the reminder": the reminder may be a timer, or a task kept because it had no time (neo/cli.py cancel_reminder decides)
CANCEL_REMINDER = re.compile(r"^(?:cancel|stop|delete|remove|clear|forget|drop)\s+(?:all\s+)?(?:the\s+|my\s+|that\s+|this\s+)?(?:last\s+)?reminders?$", I)

# ---- volume ------------------------------------------------------------------
_AMOUNT = r"(?:\s+(?P<amount>a (?:bit|little)|a lot|much|more))?"
VOLUME_UP = re.compile(
    r"^(?:(?:turn|crank|bring|pump|make)\s+(?:it|the (?:volume|sound|speakers?|music))\s+up|(?:turn|crank|pump)\s+up\s+the\s+(?:volume|sound|speakers?|music)|"
    r"(?:volume|sound) up|increase (?:the )?(?:volume|sound)|"
    r"raise (?:the )?(?:volume|sound)|louder|make it louder|speak louder|turn it up|"
    r"(?:it'?s |it is |that'?s |this is |the (?:volume|sound|music) is )?(?:too|very|so) (?:quiet|soft|low)|i can'?t hear (?:anything|it|that|the (?:music|video|sound))(?:,? turn it up)?)" + _AMOUNT + "$", I)
VOLUME_DOWN = re.compile(
    r"^(?:(?:turn|bring|make)\s+(?:it|the (?:volume|sound|speakers?|music))\s+down|turn\s+down\s+the\s+(?:volume|sound|speakers?|music)|"
    r"(?:volume|sound) down|decrease (?:the )?(?:volume|sound)|"
    r"lower (?:the )?(?:volume|sound)|reduce (?:the )?(?:volume|sound)|quieter|softer|make it quieter|make it softer|turn it down|"
    r"(?:it'?s |it is |that'?s |this is |the (?:volume|sound|music) is )?(?:too|very|so|way too) loud)" + _AMOUNT + "$", I)
VOLUME_MUTE = re.compile(r"^(?:mute|silence)(?: (?:the )?(?:volume|sound|laptop|computer|pc))?$|^turn (?:the )?sound off$", I)
VOLUME_UNMUTE = re.compile(r"^unmute(?: (?:the )?(?:volume|sound|laptop|computer|pc))?$|^turn (?:the )?sound on$", I)
VOLUME_SET = re.compile(r"^(?:set|change|put|reduce|lower|decrease|increase|raise|turn(?: up| down)?|bring(?: up| down)?|make)\s+"
                        r"(?:the\s+)?(?:volume|sound)(?:\s+(?:up|down))?\s+(?:to|at)\s+(?P<n>\d{1,3})\s*(?:percent|%)?$", I)
# "reduce the volume by 20%", "turn the volume up by 10", "reduce the volume even further by 20": a relative change, in percent
VOLUME_BY = re.compile(r"^(?P<verb>reduce|lower|decrease|increase|raise|turn(?: up| down)?|bring(?: up| down)?)\s+(?:the\s+)?(?:volume|sound)"
                       r"(?:\s+(?P<dir>up|down))?(?:\s+(?:even\s+)?(?:further|more))?\s+by\s+(?P<n>\d{1,3})\s*(?:percent|%)?$", I)

# ---- web ---------------------------------------------------------------------
WEB_SEARCH = [
    re.compile(r"^(?:open\s+(?:a|the|my)\s+browser\s+and\s+)?(?:search|look)\s+(?:up\s+)?(?:on\s+)?(?:the\s+)?(?:web|internet|google|online)\s+for\s+(?P<q>.+)$", I),
    re.compile(r"^open\s+(?:a|the|my)\s+browser\s+and\s+search(?:\s+for)?\s+(?P<q>.+)$", I),
    re.compile(r"^(?:google|bing)\s+(?P<q>.+)$", I),
    re.compile(r"^(?:search|look up)\s+(?:for\s+)?(?P<q>.+?)\s+(?:on|in)\s+(?:the\s+)?(?:web|internet|google|online)$", I),
    re.compile(r"^look up\s+(?P<q>.+)$", I),
    re.compile(r"^search for\s+(?P<q>.+)$", I),
]
LOCAL_SEARCH_WORDS = re.compile(r"\b(?:file|files|folder|folders|my computer|laptop|desktop|documents|downloads)\b", I)
OPEN_SITE = re.compile(
    r"^(?:open|go(?: back)? to|launch|visit|take me to|pull up)\s+(?:the\s+)?(?:(?:home screen|home page|main page) of )?(?P<site>[a-z0-9]+(?:\s[a-z0-9]+)??)(?:\s+(?:home|home\s?page|website|site|dot com|\.com))?$", I)

# ---- machine -----------------------------------------------------------------
BATTERY = re.compile(
    r"^(?:what(?:'s| is) (?:my |the )?battery(?: level| percentage| percent| status| left)?|how much battery(?: is left| do i have)?(?: left)?|"
    r"battery(?: level| status| percentage| percent)?|am i (?:plugged in|charging)|is (?:my laptop|it) charging|check (?:my )?battery)$", I)
# "what is my battery percent", "notice my battery level", "how is my battery doing": short, about the battery, asking something
BATTERY_LOOSE = re.compile(
    r"^(?=.*\bbattery\b)(?=.*\b(?:what|how|check|level|percent|percentage|status|left|charge|charging|notice|tell|show|much)\b).{0,60}$", I)
BATTERY_EXCLUDE = re.compile(r"\b(?:care|break|broke|broken|replace|saver|life|health|drain|bad|dead|dying|shows?|showing|says?|displays?)\b|\d\s*(?:%|percent)", I)

# Music and video keys: they work in any player that listens to the keyboard's media keys.
MEDIA = [
    (re.compile(r"^(?:stop|pause|halt)\s+(?:the\s+|my\s+|this\s+)?(?:music|song|video|playback|media|track|playing|audio|podcast)$|^pause$", I), "pause"),
    (re.compile(r"^(?:play|resume|continue|unpause|start)\s+(?:the\s+|my\s+|this\s+)?(?:music|song|video|playback|media|track|audio|podcast)$|^play$", I), "play"),
    (re.compile(r"^(?:next|skip)\s+(?:the\s+|this\s+)?(?:song|track|video)$|^skip(?: this| that)?$|^(?:skip|go|move|jump)\s+to\s+the\s+next(?:\s+(?:song|track|video))?$|^(?:play\s+)?(?:the\s+)?next(?:\s+(?:song|track|video))?$", I), "next"),
    (re.compile(r"^(?:previous|last)\s+(?:song|track|video)$|^(?:play|go back to) (?:the )?previous(?: song| track)?$", I), "previous"),
]
# "play the doomsday trailer on youtube", "open youtube and play lofi", "put on some relaxing music": a video, found and started on
# YouTube (neo/tools/system.py play_video). Plain "play" or "play music" stays the media key above.
# "open youtube and then search for kal ho naa ho", "search youtube for lofi": YouTube's result page (29 Nov live test: it went to Google)
YOUTUBE_SEARCH = re.compile(r"^(?:(?:open|go to)\s+youtube[,.]?\s+(?:and\s+)?(?:then\s+)?|youtube\s+)(?:search|look up|find)\s+(?:for\s+)?(?P<q>.+)$|"
                            r"^(?:search|look up)\s+(?:on\s+)?youtube\s+(?:for\s+)?(?P<q2>.+)$|"
                            r"^(?:search|look up)\s+(?:for\s+)?(?P<q3>.+?)\s+(?:on|in)\s+youtube$", I)
PLAY_VIDEO = re.compile(r"^(?:(?:open|go to)\s+youtube\s+and\s+)?play\s+(?:me\s+)?(?:the\s+|a\s+|some\s+)?(?P<q>.+?)(?:\s+(?:on|from|in)\s+youtube)?$|"
                        r"^(?:start|show me|find|watch|put on|open)\s+(?:me\s+)?(?:the\s+|a\s+|some\s+)?(?P<q3>.+?)\s+(?:on|in|from)\s+youtube$|"
                        r"^(?:open\s+|go to\s+)?youtube\s+(?:and\s+)?(?:play|search|search for|find)\s+(?P<q2>.+)$", I)
_NOT_A_VIDEO = re.compile(r"^(?:it|that|this|them|the first (?:one|video)|the (?:first|second|third|next|last) (?:video|one|result)(?:\s+(?:that'?s|which is|present|showing|open|on)\b.*)?|"
                          r"(?:first|second|third|next|last)(?: one| video| result)?(?:\s+(?:that'?s|which is|present|showing|open|on)\b.*)?|video|music|song|something|anything|again|"
                          r"(?:the\s+)?(?:next|previous|last)\s+(?:song|track|video)|"
                          r"(?:a\s+|the\s+)?(?:game|chess|cricket|football|with .+|along|dead|nice|it safe|it cool|fair|a game of .+))$", I)
# "play some relaxing music", "play something upbeat", "music for focus", "I'm sad, play something": music chosen by the mood
VIBES = {
    "relax": "relaxing chill music playlist", "chill": "chill lofi music mix", "calm": "calm piano music", "sleep": "sleep music 8 hours",
    "focus": "deep focus music for studying", "study": "lofi hip hop study mix", "work": "music for working productivity mix",
    "happy": "happy upbeat songs playlist", "upbeat": "upbeat feel good songs mix", "party": "party hits mix", "workout": "workout gym music mix",
    "gym": "workout gym music mix", "sad": "sad songs playlist", "romantic": "romantic songs playlist", "love": "romantic love songs playlist",
    "energetic": "high energy music mix", "motivat": "motivational music mix", "rain": "rain sounds with soft music",
    "bollywood": "bollywood hits playlist", "hindi": "hindi songs playlist", "punjabi": "punjabi hits playlist",
    "classical": "classical music for concentration", "jazz": "smooth jazz playlist", "rock": "rock classics playlist",
    "lofi": "lofi hip hop radio", "morning": "good morning music playlist", "night": "late night chill music",
}
VIBE_MUSIC = re.compile(r"^(?:play|put on|start)\s+(?:me\s+)?(?:some\s+|a\s+bit\s+of\s+|a\s+few\s+|something\s+)?(?P<v>[a-z' ]{2,30}?)\s+(?:music|songs?|tunes|playlist|vibes?|mix)$|"
                        r"^(?:play\s+|put on\s+)?(?:some\s+)?(?:music|songs?)\s+(?:for|to)\s+(?P<v2>[a-z' ]+)$|^(?:play|put on) something (?P<v3>[a-z' ]+)$", I)
PLAY_FIRST = re.compile(r"^(?:play|start|click)\s+(?:the\s+)?(?:first|second|third|top|next)\s+(?:video|result|one)"
                        r"(?:\s+(?:that'?s|which is)?\s*(?:present|open|showing)?\s*(?:on|in)\s+(?:youtube|the page|the list|the screen|my screen))?$|"
                        r"^open\s+(?:the\s+)?(?:first|second|third|top|next)\s+(?:video|result)"
                        r"(?:\s+(?:that'?s|which is)?\s*(?:present|open|showing)?\s*(?:on|in)\s+(?:youtube|the page|the list|the screen|my screen))?$|"
                        r"^(?:play|start) (?:it|that|this|that video|this video)$", I)
# "play some music": no song named, so a popular mix rather than a question back
ANY_MUSIC = re.compile(r"^(?:play|put on|start)\s+(?:me\s+)?(?:some|any|a few)\s+(?:music|songs|tunes)$|^(?:play|put on)\s+(?:a song|something|anything)$|"
                       r"^i want to (?:listen to|hear) (?:some )?music$", I)
LOCK = re.compile(r"^lock(?: (?:my |the )?(?:laptop|computer|pc|screen|system|windows))?$", I)
# "what did you send to the internet today", "privacy ledger", "show your network activity": the privacy ledger (neo/ledger.py)
PRIVACY_LEDGER = re.compile(r"^(?:(?:show|open|read|what(?:'s| is| does))(?: me)? (?:the |my |your )?)?(?:privacy ledger|network (?:activity|log|ledger))(?: for today| show| say)?$|"
                            r"^what (?:did you|have you) (?:send|sent|share|shared|upload|uploaded)(?: to the internet| online| out)?(?: today)?$|"
                            r"^what (?:did you|have you) (?:connect|connected) to(?: today)?$|^did you (?:send|share|upload) anything(?: to the internet| online)?(?: today)?$|"
                            r"^(?:what|which) (?:websites|sites|servers) did you (?:talk to|contact|connect to)(?: today)?$", I)
# D7 (neo/signals.py): "start noticing the window in front", "stop noticing files I change", "what are you noticing", "what did I work on today"
SIGNAL_SWITCH = re.compile(r"^(?P<verb>start|stop|turn on|turn off|switch on|switch off|enable|disable|begin|quit) (?:noticing|tracking|watching|recording|following) "
                           r"(?:(?P<window>(?:the |which )?(?:window|app|program)s?(?: (?:in front|i'?m (?:in|using)|i use))?)|(?P<files>(?:the |which )?files?(?: i (?:change|changed|edit|edited|work on))?))$", I)
SIGNALS_STATUS = re.compile(r"^what (?:are you|do you) (?:noticing|notice|tracking|track|watching|allowed to notice)(?: about me| about my work)?$|"
                            r"^what (?:signals|observations) are (?:on|switched on)$", I)
WORK_TODAY = re.compile(r"^what (?:did|have) i (?:work(?:ed)? on|been working on)(?: today)?$|^which files did i (?:change|edit|work on)(?: today)?$|"
                        r"^what files did i (?:change|edit|work on)(?: today)?$", I)
# Away mode (neo/away.py): "I'm stepping away, tell me when the build finishes" ... "I'm back"
_AWAY_TAIL = r"(?:[,.]?\s*(?:so\s+|and\s+|please\s+)*(?:keep an eye on|watch|monitor|look after)\s+(?:my |the )?(?:laptop|computer|pc|system|machine|things|everything)(?:\s+for me)?)?"
AWAY_START = re.compile(r"^(?:(?:i'?m|i am|i'?ll be)\s+(?:stepping|going|heading|popping)\s+(?:away|out)(?:\s+for\s+(?:a\s+(?:bit|while|few minutes|minute)|lunch|dinner|a walk|a break|[\w ]{1,20}))?"
                        r"|(?:i'?m|i am)\s+(?:going|heading)\s+(?:for|to)\s+(?:lunch|dinner|a walk|a break|a meeting|the gym|a run)"
                        r"|(?:i'?m|i am)\s+leaving(?:\s+for\s+(?:a\s+)?(?:bit|while))?|brb|be right back|i'?ll be (?:right )?back(?:\s+in\s+[\w ]{1,20})?"
                        r"|taking a (?:short )?break|(?:start|turn on)\s+away mode|away mode(?:\s+on)?)" + _AWAY_TAIL
                        + r"(?:[,.]?\s*(?:and\s+)?(?:tell me|let me know)\s+when\s+.+)?$|"
                        r"^(?:please\s+)?(?:keep an eye on|watch|monitor|look after)\s+(?:my |the )?(?:laptop|computer|pc|system|machine|things|everything)"
                        r"(?:\s+(?:for me|while i'?m (?:away|gone|out)))*(?:[,.]?\s*(?:and\s+)?(?:tell me|let me know)\s+when\s+.+)?$", I)
AWAY_WATCH = re.compile(r"(?:tell me|let me know)\s+when\s+(?:the\s+|my\s+)?(?P<w>[\w .+\-]{2,40}?)\s+(?:finishes|is done|is finished|ends|completes|stops|closes)\b", I)
AWAY_END = re.compile(r"^(?:(?:okay|ok|hey|so|i asked|i said)[, ]+)?(?:i'?m back|i am back|back now|i'?m home|i'?m here again|what did i miss|"
                      r"what (?:happened|went on) while i was (?:away|gone|out)|"
                      r"(?:stop|end|turn off)\s+away mode|away mode off|"
                      r"stop (?:watching|monitoring) (?:my |the )?(?:laptop|computer|pc))(?:[,.!]?\s*(?:what did i miss|what happened))?$", I)
AWAY_STATUS = re.compile(r"^is away mode on$|^away mode status$|^are you (?:watching|monitoring) (?:my |the )?(?:laptop|computer)$", I)
SCREENSHOT = re.compile(r"^(?:(?:take|capture|grab|make)\s+(?:a\s+|the\s+|one\s+)?screen ?shot(?:\s+of\s+(?:the\s+|my\s+|this\s+)?(?:current\s+|whole\s+)?"
                        r"(?:page|screen|window|desktop))?|screenshot|screen ?shot|capture (?:my |the )?screen)$|"
                        # "can you take the screenshot on the left page that's open on the screen": a screenshot, however it is described
                        r"^(?:take|capture|grab|make|get)\s+(?:a\s+|the\s+|one\s+)?screen[ -]?shot\b(?!.*\b(?:and|then)\s+(?:then\s+)?(?:open|show|delete|send|email)\b).{0,80}$", I)


class SkillBrain:
    def __init__(self, apps: dict | None = None, sites: dict | None = None,
                 now: Callable[[], datetime] = datetime.now, owner_name: str | None = None,
                 address: Callable[[], str | None] = lambda: None):
        self.apps = apps or {}
        self.sites = {name.lower() for name in (sites or {})}
        self.now = now
        self.owner_name = owner_name
        self.address = address            # how to address the user: "sir", "boss", a name
        self.last_task: Callable[[], str | None] = lambda: None   # set by build_app: the newest open task, for "remind me about it"
        self._jokes_told = 0
        self._praised = 0
        self._last_was_joke = False
        self._after_joke = False       # was the previous answer a joke? ("a new one" then means another joke)

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        raw = tidy(text)
        sentence = clean_sentence(text)
        if not raw:
            return None
        self._after_joke, self._last_was_joke = self._last_was_joke, False
        for skill in (self._notes, self._timers, self._volume, self._web, self._machine,
                      self._time, self._math, self._small_talk):
            decision = skill(raw, sentence)
            if decision is not None:
                return decision
        return None

    def decide(self, text: str, tools: list[Tool], history: list[dict] | None = None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet. Say help to see what I can do.")

    # ------------------------------------------------------------------ small talk
    def _small_talk(self, raw: str, s: str) -> Decision | None:
        for text in (s, raw):
            greeting = GREETING.match(text)
            if greeting:
                part, who = greeting.group("part"), self.address()
                opening = f"Good {part}" if part else "Hello"
                return Reply(f"{opening}, {who}! How can I help?" if who else f"{opening}! How can I help?", "happy")
            if HOW_ARE_YOU.match(text):
                return Reply("I'm doing great, thanks for asking. What can I do for you?", "happy")
            if THANKS.match(text):
                return Reply("You're welcome.", "happy")
            if WHO_ARE_YOU.match(text):
                return Reply("I'm NEO, your voice assistant. I run on your laptop, so your files and voice stay with you.")
            if WHO_MADE_YOU.match(text):
                who = f"by {self.owner_name}" if self.owner_name else "by you"
                return Reply(f"I was built {who}, and I run entirely on this laptop.")
            if ARE_YOU_THERE.match(text):
                return Reply("Yes, I'm here and listening.")
            if len(text.split()) <= 9 and WHAT_CAN_YOU_DO.search(text):
                return Reply(CAPABILITIES)
            if STOP_TALKING.match(text):
                return Reply("Okay.")
            if FRUSTRATED.search(text):
                who = self.address()
                return Reply(f"I'm sorry{', ' + who if who else ''}. That's on me. Tell me one thing to do, "
                             "and I'll get it right.", "sympathetic")
            if PRAISE.match(text):
                reply = PRAISE_REPLIES[self._praised % len(PRAISE_REPLIES)]
                self._praised += 1
                return Reply(reply, "happy")
            if ACKNOWLEDGEMENT.match(text):
                return Reply("")
            if JOKE.match(text) or (len(text.split()) <= 9 and JOKE_LOOSE.search(text)) \
                    or (self._after_joke and ANOTHER_ONE.match(text)):
                return self._joke()
            if SORRY.match(text):
                return Reply("No problem.")
            if WHERE_NOTES.match(text):
                return Reply("Your notes are in notes.txt, in the data folder inside the NEO project folder.")
            if REMIND_HELP.match(text):
                return Reply("Just say, remind me in ten minutes to stretch, or, remind me at 5 pm to call mom. "
                             "I'll speak up when it's time.")
            if STYLE_CHAT.search(text):
                return Reply("Got it. I'll keep it short and conversational.", "happy")
        return None

    def _joke(self) -> Reply:
        joke = JOKES[self._jokes_told % len(JOKES)]
        self._jokes_told += 1
        self._last_was_joke = True
        return Reply(joke, "playful")

    # ------------------------------------------------------------------ time, maths
    def _time(self, raw: str, s: str) -> Decision | None:
        now = self.now()
        if ASK_TIME.match(s):
            return Reply(f"It's {now.strftime('%I:%M %p').lstrip('0')}.")
        if ASK_DATE.match(s):
            return Reply(f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}.")
        found = DAYS_UNTIL.match(s)
        if found:
            target = _named_day(found.group("what") or found.group("what2") or found.group("what3"), now.date())
            if target is not None:
                name, day = target
                days = (day - now.date()).days
                when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
                return Reply(f"{name[0].upper() + name[1:]} is {when}, on {day.strftime('%A')}, {day.day} {day.strftime('%B %Y')}.")
        found = SPELL.match(s)
        if found:
            word = found.group("w")
            return Reply(f"{word}: " + "-".join(word.upper()))
        return None

    def _math(self, raw: str, s: str) -> Decision | None:
        answer = evaluate_spoken_math(s)
        if answer is None:
            return None
        return Reply(answer if answer.startswith("You can't") else f"The answer is {answer}.")

    # ------------------------------------------------------------------ notes
    def _notes(self, raw: str, s: str) -> Decision | None:
        if NOTE_NO_TEXT.match(s):
            return Reply("What should the note say? Say it in one go, like: take a note, buy milk tomorrow.")
        for pattern in ADD_NOTE:
            found = pattern.match(s)
            if found:
                return Action("add_note", {"text": found.group("text").strip()})
        if READ_NOTES.match(s):
            return Action("read_notes")
        if RESTORE_NOTES.match(s):
            return Action("restore_notes")
        found = FIND_NOTES.match(s)
        if found:
            return Action("find_notes", {"query": (found.group("q") or found.group("q2") or "").strip()})
        one = DELETE_ONE_NOTE.match(s)
        if one:
            return Action("delete_note", {"query": (one.group("q") or "last").strip()})
        if SINGLE_NOTE.match(s):
            return Reply("To delete one note, say: delete my last note, or delete the note about something. Say clear all my notes to clear them all.")
        if CLEAR_NOTES.match(s):
            return Action("clear_notes")
        if READ_CLIPBOARD.match(s):
            return Action("read_clipboard")
        if SAVE_CLIPBOARD.match(s):
            return Action("save_clipboard_note")
        focus = FOCUS_MODE.match(words_to_digits(s))
        if focus:
            mins = int(focus.group("mins") or focus.group("mins2") or 25)
            return Action("focus_session", {"minutes": mins, "label": "focus session"})
        if BRIGHTNESS_STATUS.match(s):
            return Action("set_brightness", {"action": "status"})
        bset = BRIGHTNESS_SET.match(s) or BRIGHTNESS_SET.match(words_to_digits(s).replace(" %", "%"))
        if bset:
            value = float(bset.group("n"))
            level = round(value * 100) if 0 < value <= 1 and "." in bset.group("n") else round(value)   # "0.5" means half
            return Action("set_brightness", {"action": "set", "level": max(0, min(100, level))})
        if BRIGHTNESS_UNHEARD.match(s):
            return Reply("To what percent? Say, for example: set the brightness to 50.")
        bmove = BRIGHTNESS_MOVE.match(s)
        if bmove:
            d = (bmove.group("dir") or bmove.group("dir2") or "").lower()
            v = (bmove.group("verb") or "").lower()
            adj = (bmove.group("adj") or bmove.group("adj2") or "").lower()
            up = d == "up" or v in ("increase", "raise", "brighten") or adj == "brighter"
            return Action("set_brightness", {"action": "up" if up else "down"})
        return None

    # ------------------------------------------------------------------ timers
    def _timers(self, raw: str, s: str) -> Decision | None:
        if LIST_TIMERS.match(s):
            return Action("list_timers")
        if CANCEL_TIMERS.match(s):
            return Action("cancel_timers")
        if CANCEL_REMINDER.match(s):
            return Action("cancel_reminder")

        remind = REMIND.match(s) or SET_REMINDER.match(s)
        if remind and re.match(r"^(?:why|how)\s+\w+", remind.group("rest").strip(), I) and self._reminder(remind.group("rest")) is None:
            remind = None       # "remind me why exercise helps sleep": a question to answer, not a task (1 Dec acceptance run)
        if remind:
            decision = self._reminder(remind.group("rest"))
            if decision is not None:
                return decision
            # A reminder with no time in it ("remind me to implement the latest findings"): it is a commitment, so it is kept as a
            # task, and NEO asks when, instead of guessing a time or dropping it.
            undated = re.match(r"^(?:to\s+|that\s+i\s+(?:need|have)\s+to\s+|about\s+)?(?P<task>.+?)"
                               r"(?:\s+(?P<when>today|tonight|tomorrow|this (?:evening|afternoon|weekend)|on (?:mon|tues|wednes|thurs|fri|satur|sun)day))?$",
                               remind.group("rest").strip().rstrip("."), I)
            task = (undated.group("task") if undated else "").strip()
            if task and task.lower() not in ("it", "that", "this", "about it", "about that", "me", "later"):
                return Action("task_add", {"title": task, "when": (undated.group("when") or ""), "ask_when": "yes"})
            return Reply("When should I remind you? Say it in one go, like: remind me to buy milk in ten minutes.")

        for pattern in SET_TIMER:
            found = pattern.match(s)
            if found:
                seconds = parse_duration(found.group("dur"))
                if seconds:
                    return Action("set_timer", {"seconds": seconds, "label": "", "kind": "timer"})
        for pattern in ALARM_AT:
            found = pattern.match(s)
            if found:
                clock = parse_clock(found.group("at"), self.now())
                if clock:
                    seconds, label = clock
                    return Action("set_timer", {"seconds": seconds, "label": label, "kind": "alarm"})
        return None

    def _reminder(self, rest: str) -> Decision | None:
        """"to drink water in ten minutes", "in 10 minutes to call mom", "to stretch at 5 pm"."""
        forms = [
            (r"^(?:to\s+)?(?P<task>.+?)\s+(?:in|after)\s+(?P<when>.+)$", "dur"),
            (r"^(?:in|after)\s+(?P<when>.+?)\s+to\s+(?P<task>.+)$", "dur"),
            (r"^(?:to\s+)?(?P<task>.+?)\s+at\s+(?P<when>.+)$", "clock"),
            (r"^at\s+(?P<when>.+?)\s+to\s+(?P<task>.+)$", "clock"),
            (r"^(?:in|after)\s+(?P<when>.+)$", "dur"),
            (r"^for\s+(?P<when>.+)$", "dur"),                  # "set a reminder for five seconds"
        ]
        for pattern, kind in forms:
            found = re.match(pattern, rest, I)
            if not found:
                continue
            task = (found.groupdict().get("task") or "").strip()
            if kind == "dur":
                seconds = parse_duration(found.group("when"))
            else:
                clock = parse_clock(found.group("when"), self.now())
                seconds = clock[0] if clock else None
            if seconds:
                task = re.sub(r"^(?:that\s+)?(?:you\s+need\s+to|i\s+need\s+to|i\s+have\s+to|you\s+should)\s+", "", task, flags=I)   # "that you need to call me"
                if re.fullmatch(r"(?:about|of)\s+(?:it|that|this)|it|that|this", task, I):
                    task = self.last_task() or task       # "remind me about it at 6 pm": the task just saved
                return Action("set_timer", {"seconds": seconds, "label": task, "kind": "reminder"})
        return None

    # ------------------------------------------------------------------ volume
    def _volume(self, raw: str, s: str) -> Decision | None:
        s = re.sub(r"^(a (?:bit|little|lot)|slightly) (?:more )?(louder|quieter|softer)$", r"\2 \1", s, flags=I)   # "a bit louder"
        up, down = VOLUME_UP.match(s), VOLUME_DOWN.match(s)
        for found, direction in ((up, "up"), (down, "down")):
            if found:
                amount = (found.group("amount") or "").lower()
                steps = 10 if amount == "a lot" else 3 if amount in ("a bit", "a little") else 5
                return Action("set_volume", {"action": direction, "steps": steps})
        if VOLUME_MUTE.match(s):
            return Action("set_volume", {"action": "mute"})
        if VOLUME_UNMUTE.match(s):
            return Action("set_volume", {"action": "unmute"})
        numbered = words_to_digits(s).replace(" %", "%")                  # "forty percent" -> "40 percent"
        level = VOLUME_SET.match(numbered)
        if level:
            return Action("set_volume", {"action": "set", "level": int(level.group("n"))})
        relative = VOLUME_BY.match(numbered)
        if relative:
            verb, way = relative.group("verb").lower(), (relative.group("dir") or "").lower()
            up = way == "up" or verb in ("increase", "raise", "turn up", "bring up")
            steps = max(1, min(25, round(int(relative.group("n")) / 2)))  # one volume key press moves Windows by 2 percent
            return Action("set_volume", {"action": "up" if up else "down", "steps": steps})
        return None

    # ------------------------------------------------------------------ web
    def _web(self, raw: str, s: str) -> Decision | None:
        found = YOUTUBE_SEARCH.match(s)
        if found:
            query = (found.group("q") or found.group("q2") or found.group("q3") or "").strip(" .,")
            if query and not _NOT_A_VIDEO.match(query):
                return Action("youtube_search", {"query": query})
        for pattern in WEB_SEARCH:
            found = pattern.match(s)
            if found:
                query = found.group("q").strip()
                if LOCAL_SEARCH_WORDS.search(query):
                    return None  # "search for my resume file" is a file search, not a web search
                return Action("web_search", {"query": query})
        found = OPEN_SITE.match(s)
        if found:
            name = found.group("site").replace(" ", "").lower()
            if name in self.sites:
                return Action("open_website", {"site": name})
            # "open youtube music": starts with a known site but is not one. Say so, rather than asking if it is a file.
            spoken = found.group("site").strip().lower()
            known = next((site for site in self.sites if spoken.startswith(site + " ")), None)
            if known:
                return Reply(f"I can't open {spoken}: it isn't on my website list. I can open {known}, or search the web for {spoken}.")
        return None

    # ------------------------------------------------------------------ machine
    def _machine(self, raw: str, s: str) -> Decision | None:
        if BATTERY.match(s) or (BATTERY_LOOSE.match(s) and not BATTERY_EXCLUDE.search(s)):
            return Action("battery")
        for pattern, action in MEDIA:
            if pattern.match(s):
                return Action("media_control", {"action": action})
        if PLAY_FIRST.match(s):
            return Reply("I couldn't match that browser command. With YouTube visible, try 'play the first video'.")
        if ANY_MUSIC.match(s):
            return Action("play_video", {"query": "top hits music mix"})
        vibe = VIBE_MUSIC.match(s)
        if vibe:
            words = (vibe.group("v") or vibe.group("v2") or vibe.group("v3") or "").lower()
            key = next((k for k in VIBES if re.search(rf"\b{k}", words)), None)
            if key:
                return Action("play_video", {"query": VIBES[key]})
        video = PLAY_VIDEO.match(s)
        if video:
            query = (video.group("q") or video.group("q2") or video.group("q3") or "").strip(" .,")
            if query and not _NOT_A_VIDEO.match(query):
                return Action("play_video", {"query": query})
        if LOCK.match(s):
            return Action("lock_screen")
        if PRIVACY_LEDGER.match(s):
            return Action("privacy_ledger")
        found = SIGNAL_SWITCH.match(s)
        if found:
            on = found.group("verb").lower() in ("start", "turn on", "switch on", "enable", "begin")
            return Action("signal_switch", {"signal": "files" if found.group("files") else "window", "on": on})
        if SIGNALS_STATUS.match(s):
            return Action("signals_status")
        if WORK_TODAY.match(s):
            return Action("work_today")
        if AWAY_END.match(s):
            return Action("away_end")
        if AWAY_STATUS.match(s):
            return Action("away_status")
        if AWAY_START.match(s):
            watch = AWAY_WATCH.search(s)
            return Action("away_start", {"watch": watch.group("w").strip() if watch else ""})
        if SCREENSHOT.match(s):
            return Action("screenshot")
        return None
