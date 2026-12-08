"""Voice commands for seeing: objects in a picture, comparing pictures, controls on the window, documents, charts, video, watching, the camera."""

import re
from typing import Callable

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
OBJECTS = re.compile(r"^(?:what|which)(?: objects| things| items)? (?:objects |things |items )?(?:are|is) (?:there )?(?:in|on) (?:the )?(?:picture |photo |image )?(?P<p>[\w .\-()]+?)$|"
                     r"^(?:detect|find|list|count) (?:the )?(?:objects|things|items|people) (?:in|on) (?:the )?(?:picture |photo |image )?(?P<p2>[\w .\-()]+?)$", I)
COMPARE = re.compile(r"^(?:compare|diff) (?:the )?(?:pictures?|photos?|images?)?\s*(?P<a>[\w .\-()]+?) (?:and|with|to|against) (?:the )?(?P<b>[\w .\-()]+?)$|"
                     r"^how (?:different|similar|alike) (?:are|is) (?P<a2>[\w .\-()]+?) (?:and|from|to) (?P<b2>[\w .\-()]+?)$|^(?:are|is) (?P<a3>[\w .\-()]+?) and (?P<b3>[\w .\-()]+?) the same(?: picture| image| photo)?$", I)
CONTROLS = re.compile(r"^(?:what|which) (?:buttons|controls|options|boxes|fields|menus) (?:are|is) (?:there )?(?:on|in) (?:this|the) (?:window|screen|app|page)$|^(?:list|show) (?:the )?(?:buttons|controls)(?: on (?:this|the) (?:window|screen))?$", I)
FIND_CONTROL = re.compile(r"^(?:where is|where's|find|locate|show me|point to) (?:the )?(?P<q>[\w .\-]{2,40}?) (?:button|box|field|link|menu|tab|option|icon)(?: on (?:this|the) (?:window|screen))?$", I)
DOC_KIND = re.compile(r"^(?:what (?:kind|type|sort) of (?:document|file) is (?:the )?(?P<p>[\w .\-()]+?)|(?:understand|analy[sz]e|classify|check) (?:the )?(?:document |file )?(?P<p2>[\w .\-()]+\.(?:pdf|docx?|png|jpe?g|txt)))$", I)
CHART = re.compile(r"^(?:read|explain|describe|analy[sz]e|what does) (?:the )?chart (?:in |on |of )?(?P<p>[\w .\-()]+?)(?: say| show)?$|^(?:read|explain) (?P<p2>[\w .\-()]+?) chart$", I)
WATCH = re.compile(r"^(?:watch|monitor) (?:the |my )?screen(?: for (?P<n>\d+) (?P<u>seconds?|minutes?))?$|^(?:tell me|let me know|alert me|notify me) when (?:the |my )?screen changes(?: within (?P<n2>\d+) (?P<u2>seconds?|minutes?))?$", I)
WATCH_TEXT = re.compile(r"^(?:tell me|let me know|alert me|notify me|watch for|wait for) (?:when )?[\"']?(?P<t>[\w .:\-]{2,40}?)[\"']? (?:appears|shows up|is on (?:the )?screen|comes up)(?: on (?:the )?screen)?(?: (?:for|within) (?P<n>\d+) (?P<u>seconds?|minutes?))?$|^watch (?:the )?screen for [\"']?(?P<t2>[\w .:\-]{2,40}?)[\"']?$", I)
VIDEO = re.compile(r"^(?:summari[sz]e|what happens in|what(?:'s| is) in|describe|explain) (?:the )?(?:video )?(?P<p>[\w .\-()]+\.(?:mp4|mkv|mov|avi|webm))$|^(?:summari[sz]e|what happens in) (?:the )?video (?P<p2>[\w .\-()]+)$", I)
CAMERA = re.compile(r"^(?:look (?:through|with|at) (?:the |my )?camera|what(?:'s| does) (?:the )?camera (?:see|show)|take a look with (?:the |my )?camera|use (?:the |my )?camera|what(?:'s| is) in front of (?:the |my )?camera|"
                    r"(?:open|start|turn on) (?:the |my )?(?:camera|webcam)(?: app)?(?: and (?:click|take|snap) (?:a |one )?(?:picture|photo|pic|selfie))?|"
                    r"(?:click|take|snap) (?:a |one )?(?:picture|photo|pic|selfie)(?: (?:with|from|using) (?:the |my )?(?:camera|webcam))?)$", I)

# NEO's eyes with a purpose (neo/sight/eyes.py). Phrases that could mean the screen ("look at this", "how do I fix this") only use the
# camera when they name it or a physical thing, so "explain this error" stays a screen request.
_CAM = r"(?:\s+(?:with|through|on|using|in front of|via)\s+(?:the |my )?(?:camera|webcam))"
_CAM_OPT = _CAM + "?"
_THING = r"(?:thing|object|device|machine|appliance|gadget|item|part|tool|plug|cable|charger|fan|toy|bike|bicycle|lamp|router|printer|tap|switch)"
EYES = [
    (re.compile(rf"^what (?:can|could|should) i (?:cook|make|eat|prepare)(?: for (?:dinner|lunch|breakfast|a snack))?(?: (?:with|from|using) (?:this|these|what i(?:'ve| have)(?: got)?(?: here)?|my fridge|the fridge)){_CAM_OPT}$|"
                rf"^what (?:can|could|should) i (?:cook|make|eat|prepare)(?: for (?:dinner|lunch|breakfast|a snack))?{_CAM}$|^(?:suggest|give me) (?:a )?(?:recipes?|dish(?:es)?|meal ideas?) (?:with|from|for) (?:this|these|what i have){_CAM_OPT}$", I), "cook"),
    (re.compile(rf"^(?:how (?:do|can|should|would) i (?:fix|repair)|what(?:'s| is) wrong with|help me (?:fix|repair)|diagnose) (?:this|my|the) {_THING}{_CAM_OPT}$|"
                rf"^(?:how (?:do|can|should) i fix|what(?:'s| is) wrong with|help me fix) (?:this|it){_CAM}$", I), "fix"),
    (re.compile(rf"^(?:read|what does) (?:this|the|my) (?:paper|letter|label|note|sign|card|notice|medicine label|prescription|form|book page|page i(?:'m| am) holding|document i(?:'m| am) holding)(?: say| for me)?{_CAM_OPT}$|"
                rf"^read (?:this|what i(?:'m| am) holding){_CAM}$|^read what i(?:'m| am) holding$", I), "read"),
    (re.compile(rf"^(?:what is|what's|explain|teach me about|tell me about|how does) this (?:diagram|problem|question|equation|circuit|plant part|{_THING})(?: work)?{_CAM_OPT}$|"
                rf"^help me (?:with|understand|solve) this (?:homework|problem|question|equation|diagram){_CAM_OPT}$|^what am i holding(?: up)?{_CAM_OPT}$", I), "learn"),
    (re.compile(r"^(?:help me |how (?:do|can|should) i |suggest how to )?(?:organi[sz]e|tidy(?: up)?|declutter|clean up|arrange) (?:this|my|the) "
                r"(?:desk|room|shelf|shelves|table|drawer|cupboard|wardrobe|closet|space|workspace|bookshelf|kitchen counter)" + _CAM_OPT + "$", I), "organise"),
    (re.compile(rf"^(?:scan|read|check|log) (?:this|the|my) (?:receipt|bill|invoice){_CAM_OPT}$", I), "receipt"),
    (re.compile(rf"^(?:what(?:'s| is) wrong with|what plant is|which plant is|how (?:do|should) i (?:care for|look after|water)|check(?: on)?) (?:this|my|the) plant{_CAM_OPT}$|^what plant is this{_CAM_OPT}$", I), "plant"),
    (re.compile(rf"^(?:check|review|rate|improve|assess) (?:my |this )?(?:desk(?: setup)?|workspace|work ?station|desk ergonomics|ergonomics|setup){_CAM_OPT}$", I), "setup"),
    (re.compile(rf"^(?:what can i (?:do|make|build|create) with (?:this|these|it)|give me ideas (?:for|about|with) (?:this|these)|"
                rf"(?:look at|see) (?:this|these|what i(?:'m| am) holding) and (?:suggest|tell me|give me ideas)(?: (?:something|what (?:i can|to) do))?){_CAM_OPT}$|"
                rf"^(?:look at|see|check out) (?:this|these|what i(?:'m| am) holding){_CAM}$", I), "general"),
]
_PIC = r"(?P<p>[\w .\-()]+\.(?:png|jpe?g))"

# The full-time camera (neo/tools/camera_tools.py)
WATCH_START = re.compile(r"^(?:start|begin|turn on|keep) (?:watching|an eye out|camera watch(?:ing)?)(?: (?:with|through) (?:the |my )?camera)?$|"
                         r"^(?:watch|keep watching|keep an eye) (?:with|through) (?:the |my )?camera$|^(?:turn on|start) (?:full[- ]time|continuous) camera$", I)
WATCH_STOP = re.compile(r"^(?:stop|end|turn off) (?:watching|camera watch(?:ing)?|the camera watch|looking)(?: (?:with|through) (?:the |my )?camera)?$|"
                        r"^(?:turn|switch) (?:the |my )?camera off$|^close (?:the |my )?camera$", I)
WATCH_PAUSE = re.compile(r"^pause (?:the |my )?(?:camera|watching)(?: for (?P<n>\d+|an?|one|half an) ?(?P<u>minutes?|hours?|hour|min)?)?$", I)
WATCH_RESUME = re.compile(r"^(?:resume|continue|restart) (?:watching|the camera)$", I)
WATCH_STATUS = re.compile(r"^(?:is (?:the |my )?camera (?:on|watching|recording)|are you (?:watching|recording|looking)(?: me)?|camera status)$", I)
WHERE_IS = re.compile(r"^(?:where(?:'s| is| are) my|where did i (?:leave|put|keep) my|have you seen my|did you see my) (?P<t>[\w ]{2,30})$", I)
WHO_HERE = re.compile(r"^(?:who(?:'s| is) (?:here|in the room|around|with me|in front of (?:the |my )?camera)|who (?:do|can) you see|is anyone (?:here|there|around))$", I)
ENROL = re.compile(r"^(?:remember|learn|recogni[sz]e|enrol|enroll|save) (?:the face of |(?P<n>[A-Za-z][\w'-]{1,30})'s face|my face as (?P<n2>[A-Za-z][\w'-]{1,30})|(?P<n3>[A-Za-z][\w'-]{1,30}) by (?:their|his|her) face)$", I)
FORGET_FACE = re.compile(r"^(?:forget|delete|remove|erase) (?P<n>[A-Za-z][\w'-]{1,30})'s face(?: data)?$", I)
LIST_FACES = re.compile(r"^(?:who (?:do you|can you) recogni[sz]e|whose faces do you know|list (?:the )?(?:known |enrolled )?faces)$", I)
CAMERA_FORGET = re.compile(r"^(?:forget|erase|delete|wipe) (?:everything )?(?:the camera (?:saw|remembers|knows)|(?:your )?camera memory|what the camera (?:saw|remembers))$", I)
CAMERA_PRIVACY = re.compile(r"^(?:what does the camera (?:know|keep|remember)|camera privacy(?: report)?|what are you keeping from the camera|what do you store from the camera)$", I)
CAMERA_SHOW = re.compile(r"^(?:show me|where is|let me see) (?:the |that )?(?:picture|photo|image|pic|snapshot) (?:you )?(?:took|taken|clicked)?$|^show me what you saw$|^(?:show|let me see) (?:the )?(?:last|camera) (?:picture|photo)$", I)
_PHYSICAL = {"keys", "key", "wallet", "glasses", "specs", "charger", "earphones", "headphones", "phone", "mobile", "remote", "bottle", "cup",
             "mug", "bag", "laptop", "book", "umbrella", "scissors", "watch", "pen", "notebook", "backpack", "handbag", "purse"}
EYES_FILE = [
    (re.compile(rf"^what (?:can|could|should) i (?:cook|make) (?:with|from) (?:the |what(?:'s| is) in )?{_PIC}$", I), "cook"),
    (re.compile(rf"^(?:scan|read|check) (?:the )?(?:receipt|bill|invoice) (?:in |from |called )?{_PIC}$", I), "receipt"),
    (re.compile(rf"^(?:give me ideas|suggest (?:ideas|things to do)|what can i do) (?:from|with|for|about) (?:the )?{_PIC}$", I), "general"),
    (re.compile(rf"^(?:how (?:do|can) i fix|what(?:'s| is) wrong) (?:in |with )?(?:the )?{_PIC}$", I), "fix"),
]


def _seconds(n: str | None, unit: str | None, default: int = 60) -> int:
    if not n:
        return default
    return int(n) * (60 if unit and unit.lower().startswith("min") else 1)


class SightSkills:
    def __init__(self, camera_on: Callable[[], bool] = lambda: True):
        self.camera_on = camera_on          # camera_enabled in settings: when it is off, say so instead of asking a question that can only fail

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        found = COMPARE.match(s)
        if found:
            a = found.group("a") or found.group("a2") or found.group("a3")
            b = found.group("b") or found.group("b2") or found.group("b3")
            if re.search(r"\.(?:png|jpe?g|bmp|gif|webp)\b|picture|photo|image", s, I) or re.search(r"\.(?:png|jpe?g)", a + b, I):
                return Action("compare_images", {"src": a.strip(), "dst": b.strip()})
        found = OBJECTS.match(s)
        if found and re.search(r"\.(?:png|jpe?g|bmp|gif|webp)\b|picture|photo|image", s, I):
            return Action("detect_objects", {"path": (found.group("p") or found.group("p2")).strip()})
        if CONTROLS.match(s):
            return Action("ui_elements", {})
        found = FIND_CONTROL.match(s)
        if found:
            return Action("ui_elements", {"query": found.group("q").strip()})
        found = DOC_KIND.match(s)
        if found:
            return Action("understand_document", {"path": (found.group("p") or found.group("p2")).strip()})
        found = CHART.match(s)
        if found:
            return Action("read_chart", {"path": (found.group("p") or found.group("p2")).strip()})
        found = WATCH_TEXT.match(s)
        if found:
            return Action("watch_for_text", {"text": (found.group("t") or found.group("t2")).strip(), "seconds": _seconds(found.groupdict().get("n"), found.groupdict().get("u"))})
        found = WATCH.match(s)
        if found:
            return Action("watch_screen", {"seconds": _seconds(found.group("n") or found.group("n2"), found.group("u") or found.group("u2"))})
        found = VIDEO.match(s)
        if found:
            return Action("summarise_video", {"path": (found.group("p") or found.group("p2")).strip()})
        for pattern, lens in EYES_FILE:
            found = pattern.match(s)
            if found:
                return Action("image_assist", {"path": found.group("p").strip(), "lens": lens})
        decision = _full_time(self, s)
        if decision is not None:
            return decision
        for pattern, lens in EYES:
            if pattern.match(s):
                if not self.camera_on():
                    return Reply(CAMERA_OFF)
                return Action("camera_assist", {"lens": lens})
        if CAMERA.match(s):
            if not self.camera_on():
                return Reply(CAMERA_OFF)
            return Action("camera_look", {})
        return None


CAMERA_OFF = ("The camera is turned off in my settings, so I can't use it. To allow it, set camera_enabled to true in "
              "data/settings.json and restart me. Even then I ask before every picture, and I never keep it.")


def _minutes(n: str | None, unit: str | None) -> int:
    if not n:
        return 30
    value = {"a": 1, "an": 1, "one": 1, "half an": 0.5}.get(n.lower(), None)
    value = float(n) if value is None else value
    return max(1, int(value * (60 if unit and unit.lower().startswith("h") else 1)))


def _full_time(self, s: str) -> Decision | None:
    camera_needed = None
    if WATCH_START.match(s):
        camera_needed = Action("camera_watch_start", {})
    elif WATCH_STOP.match(s):
        return Action("camera_watch", {"action": "stop"})
    elif (found := WATCH_PAUSE.match(s)):
        return Action("camera_watch", {"action": "pause", "minutes": _minutes(found.group("n"), found.group("u"))})
    elif WATCH_RESUME.match(s):
        return Action("camera_watch", {"action": "resume"})
    elif WATCH_STATUS.match(s):
        return Action("camera_watch", {"action": "status"})
    elif (found := WHERE_IS.match(s)) and found.group("t").lower().split()[-1] in _PHYSICAL:
        return Action("where_is", {"thing": found.group("t").strip()})
    elif WHO_HERE.match(s):
        return Action("who_is_here", {})
    elif (found := FORGET_FACE.match(s)):
        return Action("forget_person", {"name": found.group("n")})
    elif LIST_FACES.match(s):
        return Action("list_people", {})
    elif CAMERA_FORGET.match(s):
        return Action("camera_forget_all", {})
    elif CAMERA_PRIVACY.match(s):
        return Action("camera_privacy_report", {})
    elif CAMERA_SHOW.match(s):
        return Action("camera_show", {})
    elif re.fullmatch(r"(?:remember|learn|recogni[sz]e|save) my face", s, I):
        return Reply("Say: remember my face as, and your name. I'll take five quick pictures; only the numbers are kept, encrypted.")
    elif (found := ENROL.match(s)):
        name = found.group("n") or found.group("n2") or found.group("n3")
        if not name or name.lower() in ("my", "this", "that", "the", "your"):
            return Reply("Whose face should I remember? Say, for example: remember Asha's face. They need to be in front of the camera and agree.")
        camera_needed = Action("enrol_person", {"name": name})
    if camera_needed is not None and not self.camera_on():
        return Reply(CAMERA_OFF)
    return camera_needed
