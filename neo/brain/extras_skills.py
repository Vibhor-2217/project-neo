"""Voice commands for the 29 Nov abilities: the weather (and the morning briefing), summarising the web page in front, reading a
document aloud in long parts, "remind me when I get back", and the weekly report from the journal.

Reads: nothing itself (the place saved for the weather, through `saved_place`). Writes: nothing. Each match is an ordinary tool call,
so the usual safety checks, confirmations and the audit log apply.
"""

import re
from typing import Callable

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.spoken import words_to_digits
from neo.tools import Tool

I = re.IGNORECASE
_PLACE = r"(?P<place>[a-z][a-z .'\-]{1,40}?)"
WEATHER = re.compile(r"^(?:what(?:'s| is)|how(?:'s| is)|tell me|give me|check)\s+(?:the\s+)?(?:weather|forecast|weather forecast)(?:\s+like)?"
                     rf"(?:\s+(?:today|now|right now|this morning|tonight|outside|near me|around here|here|locally|(?:in|with|for)\s+my\s+area))?"
                     rf"(?:\s+(?:in|at|for|and|of|near)\s+{_PLACE})?(?:\s+(?:today|now|right now))?$|"
                     rf"^(?:the\s+)?(?:weather|forecast|weather forecast)(?:\s+(?:today|now|near me|here))?(?:\s+(?:in|at|for|and|of)\s+{_PLACE.replace('place', 'place2')})?(?:\s+today)?$|"
                     rf"^(?:is it going to|will it|is it)\s+(?:rain|snow|be hot|be cold|be sunny)(?:\s+(?:today|tonight|later))?(?:\s+in\s+{_PLACE.replace('place', 'place3')})?$|"
                     r"^do i need an? (?:umbrella|jacket|raincoat)(?: today)?$|^how (?:hot|cold) is it(?: outside| today)?$", I)
_MY_AREA = re.compile(r"^(?:me|here|around here|my area|my location|this area|locally)$", I)
WEATHER_PLACE = re.compile(r"^(?:set|change|save|update)\s+(?:my\s+)?(?:weather\s+)?(?:city|location|place|town|home city)(?:\s+for\s+(?:the\s+)?weather)?\s+(?:to|as)\s+(?P<place>.+)$|"
                           r"^my\s+(?:weather\s+|home\s+|current\s+)?(?:city|location|town)\s+(?:for\s+(?:the\s+)?weather\s+)?is\s+(?P<place2>.+)$|"
                           r"^use\s+(?P<place3>.+?)\s+for\s+the\s+weather$|^i\s+(?:live|stay)\s+in\s+(?P<place4>[a-z][a-z .'\-]{1,40})$", I)
_TOMORROW = re.compile(r"\s*\b(?:for\s+)?(?:tomorrow(?:'s)?|tmrw)\b\s*", I)
LOCATION = re.compile(r"^(?:what(?:'s| is)\s+my\s+(?:live\s+|current\s+|exact\s+)?location|where\s+am\s+i(?:\s+(?:located|right now|now|at the moment))?|"
                      r"detect\s+my\s+location|find\s+my\s+location|which\s+city\s+am\s+i\s+in|what\s+city\s+am\s+i\s+in|"
                      r"(?:tell|give)\s+me\s+my\s+(?:current\s+)?location)$", I)
# "No, no, you got it wrong. I asked, what's my location?": the question at the end of a correction
LOCATION_TAIL = re.compile(r"\b(?:what(?:'s| is)\s+my\s+(?:current\s+)?location|where\s+am\s+i(?:\s+located)?)$", I)
BRIEFING = re.compile(r"^(?:(?:good morning|morning|hey|hi|ok|okay)[,]?\s+)?(?:neo[,]?\s+)?(?:give me |read me |start |get me |i want |i'd like )?(?:my |the |a |today'?s )?"
                      r"(?:good )?(?:(?:morning|daily|day'?s)\s+)?brief(?:ing)?(?: please)?$|^(?:good morning,?\s+)?brief me(?: for (?:the|today))?$", I)
PAGE = re.compile(r"^(?:can you\s+|please\s+)?(?:summari[sz]e|sum up|tl;?dr|give me (?:the gist|a summary) of|explain)\s+(?:this|the|my|the current)\s+"
                  r"(?:web\s?page|page|article|website|site|tab|blog(?:\s+post)?|post|news\s+article)(?:\s+(?:i'?m|i am)\s+(?:on|reading|looking at))?"
                  r"(?:\s+(?:in|on)\s+(?:chrome|edge|firefox|the browser|my browser))?$|"
                  r"^what(?:'s| is)\s+(?:this|the)\s+(?:web\s?page|page|article|website|site|tab)\s+(?:about|saying|say)$", I)
_DOC = r"(?:the\s+)?(?:file\s+|pdf\s+|document\s+|book\s+)?(?P<path>[\w][\w .,'()\-]{1,80}?)"
READ_ALOUD = [
    re.compile(rf"^(?:read|start reading)\s+(?:me\s+)?page\s+(?P<page>\d{{1,4}})\s+(?:of|from|in)\s+{_DOC}(?:\s+(?:aloud|out loud|to me))?$", I),
    re.compile(rf"^(?:read|start reading)\s+(?:me\s+)?{_DOC}\s+(?:aloud|out loud|to me)?\s*from\s+page\s+(?P<page>\d{{1,4}})$", I),
    re.compile(rf"^(?:read|start reading)\s+(?:me\s+)?{_DOC}\s+(?:aloud|out loud|to me|for me out loud)$", I),
    re.compile(rf"^read\s+(?:aloud|out loud)\s+{_DOC}$", I),
]
_NOT_A_DOC = re.compile(r"^(?:it|that|this|them|those|these|all|everything|the list|list|names|the names|the screen|screen|my screen|"
                        r"(?:my |the )?notes?|the text|text|the rest|more|the results|results|the page|this page|my clipboard|the clipboard)$", I)
WEEK = re.compile(r"^(?:what|which things)\s+(?:did|have)\s+(?:i|we)\s+(?:do|done|been doing|been up to|work on|worked on)\s+"
                  r"(?:this|last|the past|the last|in the last|in the past)\s+(?:week|seven days|7 days)$|"
                  r"^(?:my|the)\s+week\s+in\s+review$|^(?:weekly|week'?s)\s+(?:report|review)\s+from\s+(?:the|my)\s+journal$|"
                  r"^(?:summari[sz]e|review)\s+(?:my|this|the past)\s+week\s+from\s+(?:the|my)\s+journal$", I)
REMIND_BACK = re.compile(r"^remind me\s+(?:when|once|as soon as)\s+i(?:'m| am| get| come| return)(?:\s+(?:back|home|here))?(?:\s+(?:to|that|about))?[\s,]+(?P<t>.+)$|"
                         r"^remind me\s+(?:to\s+|about\s+|that\s+)?(?P<t2>.+?)\s+(?:when|once|as soon as)\s+i(?:'m| am| get| come)\s+(?:back|home)$|"
                         r"^remind me\s+(?:to\s+|about\s+|that\s+)?(?P<t3>.+?)\s+(?:when|once|as soon as)\s+i\s+return$|"
                         r"^when i(?:'m| am| get| come) back,?\s+remind me\s+(?:to\s+|about\s+|that\s+)?(?P<t4>.+)$", I)
# V2 personal assistant abilities: day planning, top priority, expenses, people dossier, instant research
PLAN_DAY = re.compile(r"^(?:help me\s+)?(?:plan|schedule|organi[sz]e)\s+my\s+(?:day|rest of the day|today)$|^make\s+(?:me\s+)?a\s+plan\s+for\s+today$", I)
LIST_DRAFTS = re.compile(r"^(?:list|show|what are)(?: me)? (?:all )?(?:the |my )?(?:neo )?drafts$", I)
DELETE_DRAFT = re.compile(r"^(?:(?:i meant|no,? i meant|please) )?(?:delete|remove|trash|discard) (?:the |that |this |my )?(?:last |latest )?draft$", I)
NEXT_PRIORITY = re.compile(r"^(?:what\s+should\s+i\s+(?:work on|do|focus on|tackle)\s+next|what(?:'s| is)\s+my\s+(?:top|next|highest)\s+priority)$", I)
EXPENSE_ADD = re.compile(
    r"^(?:i\s+(?:just\s+)?(?:spent|paid)|i'?ve\s+(?:spent|paid)|spent|paid|log\s+(?:an?\s+)?expense(?:\s+of)?|add\s+(?:an?\s+)?expense(?:\s+of)?)\s+"
    r"(?:rs\.?|inr|rupees?|dollars?|\$)?\s*(?P<amt>\d+(?:\.\d{1,2})?)\s*(?:rs\.?|inr|rupees?|dollars?)?\s+(?:on|for)\s+(?P<item>.+)$", I)
EXPENSE_SUMMARY = re.compile(
    r"^(?:how\s+much\s+(?:did|have)\s+i\s+spen[dt]\s+(?P<p>today|this week|last week|this month|lately)|"
    r"(?:my\s+)?(?:spending|expense|expenses)\s+(?:summary|report)(?:\s+(?:for\s+)?(?P<p2>today|this week|this month))?)$", I)
PERSON_DOSSIER = re.compile(
    r"^(?:what\s+do\s+(?:i|you)\s+know\s+about|tell\s+me\s+(?:everything\s+)?about|dossier\s+(?:on|for))\s+(?P<who>[a-z][a-z .'\-]{1,35})$", I)
RESEARCH = re.compile(
    r"^(?:do\s+(?:a\s+|some\s+)research(?:\s+(?:about|on|into))?|give\s+me\s+a\s+research\s+brief\s+(?:on|about)|brief\s+me\s+on|look\s+up\s+a\s+summary\s+of|(?:make|write)\s+(?:me\s+)?a\s+(?:research\s+)?brief\s+(?:on|about))\s+(?P<topic>.+)$", I)
NEWS = re.compile(
    r"^(?:and\s+|so\s+)?(?:(?:give me|tell me|show me|read me|what(?:'s| is| are)|get)\s+(?:a\s+)?(?:summary of\s+)?(?:the\s+)?(?:latest|today'?s|top|breaking|recent)?\s*(?:news|headlines|updates)"
    r"(?:\s+(?:about|on|for|in|from|regarding)\s+(?P<topic>[\w .'\-]{2,40}?))?(?:\s+(?:in|from|over)\s+(?:the\s+)?(?:past|last)\s+.+?)?(?:\s+today)?|"
    r"(?:latest|today'?s|top)\s+news(?:\s+(?:about|on)\s+(?P<topic2>[\w .'\-]{2,40}))?|"
    r"(?:is there\s+)?any\s+(?:new\s+|latest\s+|fresh\s+)?(?:news|updates?|headlines)(?:\s+(?:about|on|from|regarding)\s+(?P<topic3>[\w .'\-]{2,40}))?(?:\s+today)?|"
    r"what(?:'s| is)\s+(?:the\s+)?(?:latest|new)\s+(?:with|on|in)\s+(?P<topic4>[\w .'\-]{2,40})|(?:news|headlines)(?:\s+(?:about|on)\s+(?P<topic5>[\w .'\-]{2,40}))?)$", I)
# Voice picker by voice
LIST_VOICES = re.compile(r"^(?:what|which)\s+voices\s+(?:do you have|can you use|are available)|^(?:list|show)\s+(?:me\s+)?(?:your\s+|all\s+)?voices$", I)
SET_VOICE = re.compile(
    r"^(?:change|switch|set)\s+(?:your\s+|the\s+)?voice\s+to\s+(?:a\s+|an\s+)?(?P<v>.+?)(?:\s+voice)?$|"
    r"^(?:switch|change|use|speak\s+(?:in|with))\s+(?:to\s+)?(?:a\s+|an\s+|the\s+)?(?P<v2>[a-z][a-z '\-]{1,30}?)(?:'s)?\s+voice$", I)
# Phase 1: Local Document RAG ("Second Brain")
RAG_INDEX = re.compile(r"^(?:index|reindex|refresh|update)\s+(?:my\s+|all\s+)?(?:documents|files|second brain|knowledge base)$", I)
RAG_ASK = re.compile(
    r"^(?:search|check|look\s+through)\s+(?:my\s+|all\s+my\s+)?(?:documents|files|second brain)\s+(?:for|about)\s+(?P<q>.+)$|"
    r"^what\s+do(?:es)?\s+(?:my\s+)?(?:documents|files|notes and files)\s+say\s+about\s+(?P<q2>.+)$|"
    r"^ask\s+my\s+(?:documents|files|second brain)\s+(?P<q3>.+)$", I)
# Phase 2: natural live-email phrasings (index 0 so they run before legacy EMAIL_REPLY / APPS_QUESTION)
_MAIL_WORD = r"(?:e-?mails?|mails?|meals?|messages?)"
_ORD_MAP = {"first": 1, "1st": 1, "latest": 1, "newest": 1, "last": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
MAIL_UNREAD_EX = re.compile(
    rf"^(?:(?:are there|do i have|have i got)\s+(?:any\s+)?(?:new|unread|unred)\s+{_MAIL_WORD}|"
    rf"(?:check|read|show|list)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:new|unread|unred)\s+{_MAIL_WORD}|"
    r"(?:check|open|show|read)\s+(?:me\s+)?(?:my\s+)?inbox)$", I)
MAIL_READ_EX = re.compile(
    rf"^(?:what(?:'s| is)\s+(?:the\s+)?(?P<o1>first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|latest|newest)\s+{_MAIL_WORD}\s+about\b.*|"
    rf"(?:read|open|show)\s+(?:me\s+)?(?:the\s+)?(?P<o2>first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|latest|newest)\s+{_MAIL_WORD}(?:\s+(?:out\s+(?:loud|allowed)|aloud|to me|for me))?|"
    rf"(?:read|open|show)\s+(?:me\s+)?{_MAIL_WORD}\s+(?:number\s+)?(?P<n>\d+)(?:\s+(?:out\s+(?:loud|allowed)|aloud|to me|for me))?|"
    rf"(?:summari[sz]e|sum up|give me the gist of)\s+(?:the\s+)?(?P<o3>first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|latest|newest|last)\s+{_MAIL_WORD})$", I)
MAIL_DIGEST = re.compile(
    r"^(?:(?:give me|show me|read me)\s+(?:an?\s+|my\s+)?(?:e-?mail|inbox)\s+(?:digest|summary|overview)|"
    r"(?:summari[sz]e|triage|digest|prioriti[sz]e|sort|classify|categori[sz]e|rank)\s+(?:my\s+|the\s+)?(?:unread\s+)?(?:e-?mails?|mails?|inbox)(?:\s+by\s+(?:priority|importance))?|"
    r"what(?:'s| is)\s+important\s+in\s+my\s+(?:inbox|e-?mails?)|"
    r"(?:which|what)\s+(?:e-?mails?|mails?)\s+(?:are|is)\s+(?:important|urgent)|(?:are there\s+|do i have\s+)?any\s+(?:important|urgent)\s+(?:e-?mails?|mails?)|"
    r"(?:flag|show)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:important|urgent)\s+(?:e-?mails?|mails?)|(?:e-?mails?|mails?)\s+by\s+priority)$", I)
DEEP_THINK = re.compile(
    r"^(?:deep\s+think(?:\s+(?:about|on))?|ask\s+(?:the\s+)?cloud(?:\s+(?:about|to))?|use\s+deep\s+reasoning\s+(?:for|on|about))\s+(?P<q>.+)$", I)
# "send an email to john saying I'll be late": NEO never sends mail, so it says so and gives the words for a draft
SEND_MAIL = re.compile(r"^(?:please\s+)?(?:send|shoot|fire off)\s+(?:an?\s+|the\s+)?(?:quick\s+)?(?:e-?mail|mail|message|text|note)\s+to\s+"
                       r"(?P<to>[\w.@+\-]+(?:\s+[\w.@+\-]+){0,2}?)(?:\s+(?:saying|that|about|telling (?:him|her|them)|to say)\s+(?P<p>.+))?$", I)


class ExtrasSkills:
    def __init__(self, saved_place: Callable[[], dict | None] = lambda: None, names: Callable[[str], bool] = lambda name: True,
                 knows: Callable[[str], bool] = lambda name: True):
        self.saved_place = saved_place      # the city saved for the weather, if any
        self.names = names                  # does a phrase name a real file? ("read the news aloud" is not a file)
        self.knows = knows                  # does NEO hold anything about this person (facts, notes)?

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text).rstrip("?.! ")
        if not s:
            return None
        found = REMIND_BACK.match(s)
        if found:
            what = next(g for g in (found.group("t"), found.group("t2"), found.group("t3"), found.group("t4")) if g)
            return Action("away_remind", {"text": re.sub(r"^(?:to|that|about)\s+", "", what.strip(), flags=I)})
        if BRIEFING.match(s):
            return Action("briefing")
        if LOCATION.match(s) or LOCATION_TAIL.search(s):
            return Action("my_location")
        found = WEATHER_PLACE.match(s)
        if found:
            place = next(g for g in (found.group(k) for k in ("place", "place2", "place3", "place4")) if g)
            return Action("weather", {"place": place.strip(), "save": "1"})
        # "will it rain tomorrow", "tomorrow's weather in Pune": the same phrases as today, with the day taken out
        later = bool(_TOMORROW.search(s))
        found = WEATHER.match(" ".join(_TOMORROW.sub(" ", s).split()) if later else s)
        if found:
            place = next((g for g in (found.groupdict().get(k) for k in ("place", "place2", "place3")) if g), "") or ""
            place = "" if _MY_AREA.match(place.strip()) else place.strip()
            if not place and self.saved_place() is None:      # no city yet: ask, rather than guessing from the network unasked
                return Reply("Which city? Say, for example: my city is Gurugram. I'll remember it, and each check is one request to open-meteo.com.")
            return Action("weather", {"place": place, "day": "tomorrow"} if later else {"place": place})
        if re.fullmatch(r"what (?:was|is) the (?:latest|recent) .{1,60} (?:scandal|allegation|controversy)", s, I):
            return Reply("I can't verify that allegation from the question alone. Ask for the latest headlines on the topic, or open a source and say 'read this page'.")
        news = NEWS.match(s)
        if news and not re.search(r"\b(?:my|your)\s+(?:calendar|mail|e-?mails?|inbox|tasks?|schedule|notes?|reminders?)\b", s, I):
            topic = next((news.group(k) for k in ("topic", "topic2", "topic3", "topic4", "topic5") if news.group(k)), "").strip()
            topic = re.sub(r"^(?:the|in the|in)\s+", "", topic, flags=I)
            if re.match(r"^(?:past|last)\b", topic, I):           # "news in the past two hours": a time, not a topic
                topic = ""
            topic = re.sub(r"\s+(?:world|space|industry|sector|field|involved|scene|domain)$", "", topic, flags=I).strip()
            return Action("latest_news", {"topic": topic})
        if PAGE.match(s):
            return Action("summarise_page")
        if WEEK.match(s):
            return Action("week_report")
        if LIST_DRAFTS.match(s):
            return Action("list_drafts")
        if DELETE_DRAFT.match(s):
            return Action("delete_draft")
        if PLAN_DAY.match(s):
            return Action("plan_day")
        if NEXT_PRIORITY.match(s) or s.lower() == "what needs my attention":
            return Action("next_priority")
        exp = EXPENSE_ADD.match(words_to_digits(s))
        if exp:
            return Action("expense_add", {"amount": float(exp.group("amt")), "item": exp.group("item").strip()})
        esum = EXPENSE_SUMMARY.match(s)
        if esum:
            raw_p = (esum.group("p") or esum.group("p2") or "week").lower()
            period = "today" if "today" in raw_p else "month" if "month" in raw_p else "week"
            return Action("expense_summary", {"period": period})
        who = PERSON_DOSSIER.match(s)
        if who and who.group("who").strip().lower() not in ("me", "myself", "my day", "today", "the weather", "my laptop", "my computer", "neo", "yourself"):
            name = who.group("who").strip()
            # "tell me about the James Webb telescope" is a topic, not a person: the dossier is only for people NEO has notes on
            if not s.lower().startswith("tell me") or (not re.match(r"^(?:the|a|an|my|your|our|his|her|their)\s", name, I) and self.knows(name)):
                return Action("person_dossier", {"name": name})
        res = RESEARCH.match(s)
        if res:
            return Action("research_topic", {"topic": res.group("topic").strip()})
        if LIST_VOICES.match(s):
            return Action("list_voices")
        if MAIL_DIGEST.match(s):
            return Action("mail_digest")
        sm = SEND_MAIL.match(s)
        if sm:
            to, points = sm.group("to").strip(), (sm.group("p") or "").strip()
            example = f"draft an email to {to}" + (f" saying {points}" if points else " about the meeting")
            return Reply(f"I can't send mail myself, so nothing goes out without you. I can write it as a draft for you to send: say, {example}.")
        dt = DEEP_THINK.match(s)
        if dt:
            return Action("deep_think", {"question": dt.group("q").strip()})
        if MAIL_UNREAD_EX.match(s):
            return Action("mail_unread")
        mr = MAIL_READ_EX.match(s)
        if mr:
            ord_word = (mr.group("o1") or mr.group("o2") or mr.group("o3") or "").lower()
            num = int(mr.group("n")) if mr.group("n") else _ORD_MAP.get(ord_word, 1)
            return Action("mail_summarise" if mr.group("o3") else "mail_read", {"number": num})
        sv = SET_VOICE.match(s)
        if sv:
            return Action("set_voice", {"voice": (sv.group("v") or sv.group("v2") or "").strip()})
        if RAG_INDEX.match(s):
            return Action("index_documents")
        rq = RAG_ASK.match(s)
        if rq:
            return Action("ask_documents", {"query": (rq.group("q") or rq.group("q2") or rq.group("q3") or "").strip()})
        spoken = words_to_digits(s)
        for pattern in READ_ALOUD:
            found = pattern.match(spoken)
            if not found:
                continue
            name = found.group("path").strip().strip(",.")
            if re.fullmatch(r"(?:my |the )?notes?", name, I):
                return Action("read_notes")
            if _NOT_A_DOC.match(name) or not self.names(name):
                return None
            page = (found.groupdict().get("page") or "").strip()
            return Action("read_file", {"path": name, "_aloud": "1", "_page": page})
        return None
