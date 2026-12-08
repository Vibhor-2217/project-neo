"""Voice grammar for the personal-assistant abilities: diagnostics, briefing, memory, job hunt, clipboard.

Like the other skills these are instant rules. Questions about *you* ("who is my manager") only match
when NEO really remembers something relevant. Otherwise they fall through to the language model, so
"what do you know about Python" is still answered as general knowledge.
"""

import re

from neo.brain import Action, Decision
from neo.brain.text import clean_sentence
from neo.facts import FactStore
from neo.jobs import STATUSES
from neo.tools import Tool

I = re.IGNORECASE
_STATUS_WORDS = "|".join(STATUSES)

DIAGNOSTIC = re.compile(
    r"^(?:run\s+(?:a\s+)?(?:system\s+)?(?:diagnostics?|systems?\s+check|health\s+check)|(?:systems?|system|health)\s+check|"
    r"system\s+status|status\s+report|(?:check|report)\s+(?:on\s+)?(?:the\s+|my\s+)?(?:system|computer|laptop|pc)(?:\s+health)?|"
    r"how(?:'s| is| are)\s+(?:the\s+|my\s+)?(?:system|computer|laptop|pc|systems)(?:\s+doing)?|diagnostics?|"
    r"how are your systems|are you (?:ok|okay|healthy|running well)|what(?:'s| is) (?:the |my )?(?:status|situation)(?: now| right now)?)$", I)
RESOURCES = re.compile(
    r"^(?:how much (?:free |available )?(?:memory|ram|disk space|disk|storage|space)(?: (?:is|do i have|have i got|am i using|is left))?(?: (?:free|left|available|used|in use))?|"
    r"how (?:hot|warm) is (?:my |the )?(?:gpu|cpu|laptop|computer|pc|processor)|is (?:my |the )?(?:laptop|computer|pc|gpu|cpu) (?:running |getting )?(?:hot|warm|overheating)|how(?:'s| is) (?:my )?(?:memory|ram|disk|storage|cpu|gpu)(?: doing| usage)?)$", I)
SLOW = re.compile(
    r"^(?:is|why is) (?:my |the )?(?:computer|laptop|pc)(?: so| running| getting)? (?:slow|laggy|lagging|sluggish)(?: today| right now)?$|"
    r"^why (?:is|does) (?:my |the )?(?:computer|laptop|pc) (?:feel |run |seem )?(?:so )?(?:slow|laggy|sluggish)$", I)
BRIEFING = re.compile(
    r"^(?:(?:give me|read me|run|do)\s+(?:a\s+|my\s+|the\s+)?(?:daily\s+|morning\s+|evening\s+)?(?:briefing|brief|summary)|"
    r"(?:daily|morning|evening)\s+briefing|brief me|catch me up|what(?:'s| is)\s+(?:my day|the plan|on today)(?:\s+look(?:s)? like)?|"
    r"what did i miss|update me|bring me up to speed|"
    r"what (?:has |have )?(?:happened|changed|been going on)(?: here)? (?:since|while) (?:i|I) (?:was|were|have been) (?:not|n't )?(?:there|here|away|gone|out)|"
    r"what (?:has |have )?(?:happened|changed|been going on)(?: here)? (?:since|while) (?:i|I) (?:wasn't|was not|am not|left)(?: there| here)?)$", I)
ACTIVITY = re.compile(
    r"^(?:(?:i asked|i said|i mean|no)[, ]+)?(?:what\s+(?:did|have)\s+(?:you|it|neo)\s+(?:do|done|been doing)(?:\s+(?:today|yesterday))?(?:\s+(?:when|while)\s+(?:i|I)\s+(?:was(?:n't| not)?|wasn't)\s*(?:there|here|away|gone|out)?)?|"
    r"what\s+have\s+you\s+been\s+up\s+to|"
    r"(?:show|give)\s+me\s+(?:today'?s\s+|the\s+)?activity(?:\s+report)?|activity\s+(?:report|log)|daily\s+report|"
    r"what\s+(?:did|have)\s+you\s+(?:do|done|been doing)\s+(?:this|so far this)\s+(?:morning|afternoon|evening)|"
    r"what\s+(?:did|have)\s+you\s+(?:refuse|refused|block|blocked|turn down|turned down)(?:\s+(?:today|so far))?)$", I)
# "just woke up so tell me what all progress has been done so far": the question is inside a longer sentence, so it is searched for
ACTIVITY_LOOSE = re.compile(r"\bwhat\s+(?:all\s+)?(?:progress|work)\s+(?:has|have)\s+been\s+(?:done|made)\b|"
                            r"\bwhat\s+(?:all\s+)?(?:have|did)\s+you\s+(?:done|do)\s+(?:so far|today|since)\b", I)

REMEMBER = re.compile(r"^(?:remember|don'?t forget|keep in mind|make a mental note)\s+(?:that\s+)?"
                      r"(?!(?:to\s+)?(?:write|jot|put|note)\s+(?:it\s+)?(?:down\s+)?(?:in|into|on|to)\s+(?:your|my|the)\s+notes?)(?P<fact>.+)$", I)
RECALL_ALL = re.compile(r"^(?:what\s+do\s+you\s+(?:remember|know)|what\s+have\s+i\s+told\s+you|what\s+do\s+you\s+know\s+about\s+me)$", I)
RECALL_ABOUT = re.compile(
    r"^(?:what\s+do\s+you\s+(?:remember|know)\s+about|do\s+you\s+(?:remember|know)|tell\s+me\s+what\s+you\s+(?:remember|know)\s+about)\s+(?P<q>.+)$", I)
PERSONAL_QUESTION = re.compile(r"^(?:who|what|where|when|which)\s+(?:is|are|was)\s+(?P<q>my\s+.+)$", I)
FORGET = re.compile(r"^forget\s+(?:everything\s+)?(?:about\s+|that\s+|my\s+|what i (?:told you|said) about\s+(?:my\s+)?)(?P<q>.+)$", I)
# "clear your memory", "wipe everything you know about me", "forget everything": all of it, after a yes
FORGET_ALL = re.compile(r"^(?:clear|wipe|erase|reset|delete|empty|format)\s+(?:all\s+(?:of\s+)?)?(?:your|the|my)\s+(?:whole\s+|entire\s+)?memor(?:y|ies)$|"
                        r"^forget\s+(?:everything|all of it|all that|it all)(?:\s+(?:you know|you remember)(?:\s+about me)?)?$|"
                        r"^(?:clear|wipe|erase|delete)\s+everything\s+you\s+(?:know|remember)(?:\s+about me)?$", I)
ADDRESS = [
    re.compile(r"^(?:call me|address me as|refer to me as|you can call me)\s+(?P<name>.+)$", I),
    re.compile(r"^my name is\s+(?P<name>.+)$", I),
]

LOG_APPLICATION = [
    re.compile(r"^(?:log|add|record|track|save|note)\s+(?:an?\s+)?(?:new\s+)?(?:job\s+)?application\s+(?:to|at|for|with)\s+"
               r"(?P<company>.+?)(?:\s+(?:for|as)\s+(?:an?\s+|the\s+)?(?P<role>.+))?$", I),
    re.compile(r"^i\s+(?:just\s+)?applied\s+(?:to|at|for|with)\s+(?P<company>.+?)(?:\s+(?:for|as)\s+(?:an?\s+|the\s+)?(?P<role>.+))?$", I),
]
# (pattern, fixed status or None to read it from the sentence)
UPDATE_APPLICATION = [
    (re.compile(rf"^(?:mark|set|update|move|change)\s+(?:my\s+)?(?P<company>.+?)(?:\s+application)?\s+(?:as|to)\s+(?P<status>{_STATUS_WORDS})$", I), None),
    (re.compile(r"^i\s+(?:got|have|landed|received)\s+(?:an?\s+)?(?P<status>interview|offer)\s+(?:at|from|with)\s+(?P<company>.+)$", I), None),
    (re.compile(r"^i\s+(?:got\s+)?(?:rejected|turned down)\s+(?:by|from|at)\s+(?P<company>.+)$", I), "rejected"),
    (re.compile(r"^i\s+(?:withdrew|pulled)\s+(?:my\s+)?(?:application\s+)?(?:from|to|at)\s+(?P<company>.+)$", I), "withdrawn"),
]
LIST_APPLICATIONS = re.compile(
    r"^(?:(?:list|show|read)(?:\s+me)?\s+(?:my\s+|all\s+)*(?:job\s+)?applications?|how many (?:job )?applications(?:\s+have i (?:sent|made))?|"
    r"application\s+(?:status|tracker)|(?:job\s+)?tracker|where do my applications stand|what(?:'s| is) the status of my applications|"
    r"(?:which|what)\s+(?:of my\s+)?(?:job\s+)?applications?\s+(?:need|needs|should i)\s+(?:a\s+)?follow(?:[- ]?up)?(?:\s+on)?|"
    r"(?:do i have\s+)?any\s+(?:job\s+)?follow[- ]?ups?(?:\s+due)?|who should i follow up with)$", I)
RESUME_MATCH = [
    re.compile(r"^(?:check|compare|match|score|test|analy[sz]e|evaluate|measure)\s+my\s+(?:resume|cv)\s+(?:against|with|to|for|and)\s+"
               r"(?:this|the|that)\s+(?:job|posting|description|role|position|ad|advert)(?:\s+description)?(?:\s+(?:on|from)\s+(?:my\s+|the\s+)?clipboard)?$", I),
    re.compile(r"^(?:how well|does)\s+(?:does\s+)?my\s+(?:resume|cv)\s+(?:match|fit)(?:\s+(?:this|the|that)\s+(?:job|posting|role|position)(?:\s+description)?)?$", I),
    re.compile(r"^(?:check|compare|match)\s+(?:the\s+)?(?:job\s+)?(?:description|posting)\s+(?:on\s+my\s+clipboard\s+)?(?:against|with|to)\s+my\s+(?:resume|cv)$", I),
]

READ_CLIPBOARD = re.compile(
    r"^(?:(?:read|show|say|tell me)(?:\s+me)?\s+(?:out\s+)?(?:what(?:'s| is) on\s+)?(?:my\s+|the\s+)?clipboard|"
    r"what\s+(?:did|have)\s+i\s+(?:just\s+)?(?:copy|copied)|"
    r"what(?:'s| is)\s+on\s+(?:my\s+|the\s+)?clipboard|read\s+(?:out\s+)?what\s+i\s+(?:just\s+)?(?:copy|copied))$", I)
SUMMARIZE_CLIPBOARD = re.compile(
    r"^(?:summari[sz]e|sum up|give me (?:a )?(?:summary|tldr) of|tldr)\s*(?:this|that|my|the)?\s*"
    r"(?:clipboard|copied text|text|article|page|what i copied|what i just copied)?$", I)
SUMMARIZE_FILE = re.compile(r"^(?:summari[sz]e|sum up|give me (?:a )?summary of)\s+(?:the\s+|my\s+)?(?P<name>.+?)$", I)
READ_SCREEN = re.compile(
    r"^(?:(?:read|show|tell me|say)(?:\s+me)?(?:\s+out)?\s+(?:the\s+)?(?:text\s+)?(?:on|from)\s+(?:my|the)\s+screen|"
    r"(?:read|ocr)\s+(?:out\s+)?(?:my|the)\s+screen|what\s+does\s+(?:my\s+|the\s+)?screen\s+say|"
    r"read\s+(?:out\s+)?what(?:'s| is)\s+on\s+(?:my|the)\s+screen|what(?:'s| is)\s+the\s+text\s+on\s+(?:my|the)\s+screen|"
    r"read\s+(?:this|that|the)\s+(?:error|message|warning|popup|pop up|dialog|dialogue))$", I)
EXPLAIN_SCREEN = re.compile(
    r"^(?:(?:explain|what does)\s+(?:this|that|the)\s+(?:error|message|warning|popup|pop up|dialog|dialogue|screen|page|window)"
    r"(?:\s+message)?(?:\s+(?:mean|say))?|what(?:'s| is)\s+(?:this|that)\s+error|what(?:'s| is)\s+wrong(?:\s+here)?|"
    r"(?:help me\s+)?(?:understand|figure out)\s+this\s+(?:error|message)|why\s+(?:am i getting|did i get)\s+this\s+(?:error|message))$", I)
READ_IMAGE_TEXT = [
    re.compile(r"^(?:read|extract|get)\s+(?:the\s+)?text\s+(?:in|from|on|of)\s+(?:the\s+|my\s+|this\s+)?(?:image|picture|photo|screenshot)?\s*(?P<name>.+)$", I),
    re.compile(r"^ocr\s+(?:the\s+|my\s+)?(?P<name>.+)$", I),
    re.compile(r"^what does\s+(?P<name>.+\.(?:png|jpe?g|bmp|gif|webp|tiff?))\s+say$", I),
]
# "look at the second screen that's open", "what's on my other monitor": one monitor by its place, 1 = leftmost (29 Nov live test)
LOOK_AT_NTH_SCREEN = re.compile(
    r"^(?:look at|describe|check|see|scan|what(?:'s| is) on|what do you see on)\s+(?:my\s+|the\s+)?"
    r"(?P<n>first|second|third|other|left|right|1st|2nd|3rd|[1-4])\s+(?:screen|monitor|display)\b(?!.*\b(?:click|press|type|close|delete)\b).{0,40}$", I)
LOOK_AT_SCREEN = re.compile(
    r"^(?:what(?:'s| is| am i)\s+(?:on\s+(?:my|the)\s+screen|looking at)(?:\s+(?:right\s+)?now)?|(?:look at|describe|check|scan|see)\s+(?:my\s+|the\s+)?screen|"
    r"what do you see(?:\s+on\s+(?:my|the)\s+screen)?|what(?:'s| is)\s+(?:currently\s+)?(?:open|showing)(?:\s+on\s+(?:my|the)\s+screen)?)$|"
    # "what do you see on my screen which has YouTube": the screen, with a word about what is on it
    r"^(?:what\s+do\s+you\s+see|what(?:'s| is)|describe what(?:'s| is))\s+on\s+(?:my|the)\s+screen\b(?!.*\b(?:click|press|type|close|delete)\b).{0,60}$", I)
DESCRIBE_IMAGE = re.compile(
    r"^(?:describe|what(?:'s| is) in|what do you see in|look at)\s+(?:the\s+|my\s+|this\s+)?(?:image|picture|photo|pic)?\s*(?P<name>.+)$", I)
_NOT_A_FILE = {"this", "that", "it", "clipboard", "text", "article", "page", "everything", "the day", "my day"}


class AssistSkills:
    def __init__(self, facts: FactStore | None = None):
        self.facts = facts

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        for step in (self._awareness, self._memory, self._jobs, self._clipboard):
            decision = step(s)
            if decision is not None:
                return decision
        return None

    def _awareness(self, s: str) -> Decision | None:
        if re.fullmatch(r"(?:run (?:a )?)?(?:self[- ]check|readiness check)", s, I):
            return Action("readiness_check")
        if re.fullmatch(r"(?:export|sync|save) (?:my )?expenses to excel", s, I):
            return Action("expense_export")
        if re.fullmatch(r"(?:world news|world headlines|what is going on in the world)", s, I):
            return Action("latest_news", {"world": True})
        idea = re.fullmatch(r"(?:brainstorm|design an experiment for) (.{1,300})", s, I)
        if idea:
            return Action("idea_lab", {"topic": idea.group(1)})
        if DIAGNOSTIC.match(s) or RESOURCES.match(s):
            return Action("system_status")
        if SLOW.match(s):
            return Action("diagnose", {"area": "slow"})
        if BRIEFING.match(s):
            return Action("briefing")
        if ACTIVITY.match(s) or (len(s.split()) <= 18 and ACTIVITY_LOOSE.search(s)):
            return Action("activity_report")
        return None

    def _memory(self, s: str) -> Decision | None:
        found = REMEMBER.match(s)
        if found:
            return Action("remember", {"fact": found.group("fact").strip()})
        if RECALL_ALL.match(s):
            return Action("recall", {"query": ""})
        about = RECALL_ABOUT.match(s)
        if about:
            query = about.group("q").strip()
            # "what do you REMEMBER about X" always asks memory; "what do you KNOW about X" may be general knowledge.
            asks_memory = re.match(r"^(?:what\s+do\s+you\s+remember|tell\s+me\s+what\s+you\s+remember)", s, I)
            if asks_memory or (self.facts is not None and self.facts.search(query)):
                return Action("recall", {"query": query})
            return None
        personal = PERSONAL_QUESTION.match(s)
        if personal and self.facts is not None and self.facts.search(personal.group("q")):
            return Action("recall", {"query": personal.group("q")})   # "who is my manager" answered from memory
        if FORGET_ALL.match(s):
            return Action("forget_all")
        forget = FORGET.match(s)
        if forget:
            return Action("forget", {"query": forget.group("q").strip()})
        for pattern in ADDRESS:
            found = pattern.match(s)
            if found:
                return Action("set_address", {"name": found.group("name").strip()})
        return None

    def _jobs(self, s: str) -> Decision | None:
        if re.fullmatch(r"(?:(?:improve|review) my (?:resume|cv)|suggest (?:jobs|roles) (?:based on|from) my (?:resume|cv))", s, I):
            return Action("career_review")
        for pattern in LOG_APPLICATION:
            found = pattern.match(s)
            if found:
                return Action("log_application", {"company": found.group("company").strip(),
                                                   "role": (found.groupdict().get("role") or "").strip()})
        for pattern, fixed_status in UPDATE_APPLICATION:
            found = pattern.match(s)
            if found:
                status = fixed_status or found.group("status").lower()
                return Action("update_application", {"company": found.group("company").strip(), "status": status})
        if LIST_APPLICATIONS.match(s):
            return Action("list_applications")
        if any(pattern.match(s) for pattern in RESUME_MATCH):
            return Action("resume_match")
        return None

    def _clipboard(self, s: str) -> Decision | None:
        if READ_SCREEN.match(s):
            return Action("read_screen_text")
        if EXPLAIN_SCREEN.match(s):
            return Action("explain_screen")
        for pattern in READ_IMAGE_TEXT:
            found = pattern.match(s)
            if found:
                return Action("read_image_text", {"path": found.group("name").strip()})
        nth = LOOK_AT_NTH_SCREEN.match(s)
        if nth:
            word = nth.group("n").lower()
            number = {"first": 1, "1st": 1, "left": 1, "second": 2, "2nd": 2, "other": 2, "right": 2, "third": 3, "3rd": 3}.get(word, word)
            return Action("describe_screen", {"screen": str(number)})
        if LOOK_AT_SCREEN.match(s):
            return Action("describe_screen")
        picture = DESCRIBE_IMAGE.match(s)
        if picture and re.search(r"\.(?:png|jpe?g|gif|bmp|webp)$|\b(?:image|picture|photo)\b", s, I):
            return Action("describe_image", {"path": picture.group("name").strip()})
        if READ_CLIPBOARD.match(s):
            return Action("read_clipboard")
        if SUMMARIZE_CLIPBOARD.match(s):
            return Action("summarize")
        found = SUMMARIZE_FILE.match(s)
        if found and found.group("name").lower() not in _NOT_A_FILE:
            return Action("summarize", {"path": found.group("name").strip()})
        return None
