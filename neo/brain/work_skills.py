"""Voice commands for work and life admin: calendar, email (read-only), drafts, tasks, habits, goals, trips, summaries, meeting notes.

Everything here is a specific phrase, so ordinary talk is never mistaken for a command.
"""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence, tidy
from neo.tools import Tool

I = re.IGNORECASE
WHEN = r"(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next \w+|on \w+|at \d|in \d+ \w+|\d)"

AGENDA = re.compile(r"^(?:what(?:'s| is) on (?:my )?(?:calendar|schedule|agenda)(?: (?P<d>today|tomorrow|on .+|\w+day))?|"
                    r"what(?:'s| is) on (?P<d2>tomorrow|today)|(?:show|read|check) (?:me )?(?:my )?(?:calendar|schedule|agenda)(?: for (?P<d3>.+))?|"
                    r"what (?:meetings|events) do i have(?: (?P<d4>today|tomorrow|on .+))?|do i have (?:any )?(?:meetings|events)(?: (?P<d5>today|tomorrow|on .+))?|"
                    r"what do i have (?:on |planned |scheduled |going on )?(?:for )?(?P<d6>today|tomorrow|tonight|on .+|\w+day)|"
                    r"what(?:'s| is) my (?:schedule|calendar|agenda|plan) (?:for |like )?(?P<d7>today|tomorrow|on .+|\w+day)|"
                    r"(?:am i|are we) (?:free|busy|available) (?P<d8>today|tomorrow|tonight|on \w+|\w+day)(?: (?:morning|afternoon|evening|night))?|"
                    r"is my (?:day|calendar|schedule) (?:free|busy|full|clear)(?: (?P<d9>today|tomorrow))?)$", I)
NEXT_EVENT = re.compile(r"^(?:what(?:'s| is) (?:my )?next (?:meeting|event|appointment)|when(?:'s| is) my next (?:meeting|event|appointment)|what(?:'s| is) next on my calendar)$", I)
WEEK = re.compile(r"^(?:what(?:'s| is) (?:on )?(?:my )?(?:this |the )?week(?: ahead)?|show (?:me )?(?:my )?week(?: ahead)?|what do i have this week|my week ahead)$", I)
FREE = re.compile(r"^(?:when am i free|find (?:me )?(?:some )?free time|find (?:a )?(?:free )?(?:slot|gap)(?: of (?P<m>\d+) (?:minutes|mins?))?|when(?:'s| is) a good time(?: for (?:a )?(?P<m2>\d+) (?:minute|min)s? (?:meeting|call))?)$", I)
PROPOSE = re.compile(r"^(?:schedule|set up|arrange|plan|propose|suggest times for) (?:a )?(?:(?P<m>\d+)[- ](?:minute|min) )?(?P<t>meeting|call|catch ?up|sync|interview)(?: (?:with|about|for) (?P<w>.+))?$", I)
CREATE = re.compile(rf"^(?:create|add|put|book) (?:a |an )?(?:(?P<k>meeting|event|appointment|call)(?: called| named| titled)? )?(?P<title>.+?) (?:on|at|for) (?P<when>{WHEN}.*)$|"
                    rf"^(?:create|add|put|book) (?:a |an )?(?P<k2>meeting|event|appointment|call)(?: called| named| titled)? (?P<title2>.+?) (?P<when2>(?:today|tomorrow|tonight)\b.*)$", I)
EXPORT_CAL = re.compile(r"^export (?:my )?(?:neo )?calendar$", I)

MAIL_UNREAD = re.compile(r"^(?:(?:check|read|show|list|do i have(?: any)?|what(?:'s| is)) (?:me )?(?:my )?(?:new |unread )?(?:e-?mails?|inbox|mail|messages)(?: today)?|any (?:new )?(?:e-?mails?|mail)|unread (?:e-?mails?|mail|messages))$", I)
MAIL_SEARCH = re.compile(r"^(?:search|find|look for) (?:my )?(?:e-?mails?|mail|inbox) (?:for|about|from) (?P<q>.{2,80})$|^(?:find|any) (?:e-?mails?|mail) (?:from|about) (?P<q2>.{2,80})$", I)
MAIL_READ = re.compile(r"^read (?:e-?mail|message|mail) (?:number )?(?P<n>\d+)$|^read (?:the )?(?P<o>first|second|third|latest|newest) (?:e-?mail|message|mail)$", I)
MAIL_SUMMARY = re.compile(r"^summari[sz]e (?:e-?mail|message|mail) (?:number )?(?P<n>\d+)$|^summari[sz]e (?:the )?(?P<o>first|second|third|latest|newest) (?:e-?mail|message|mail)$", I)
ORDINAL = {"first": 1, "latest": 1, "newest": 1, "second": 2, "third": 3}

DRAFT_EMAIL = re.compile(
    r"^(?:draft|write|compose|prepare|create|make) (?:me )?(?:an? |the )?(?:new )?"
    r"(?:(?:thank[- ]?you|thanks|quick|short|brief|formal|polite|friendly|follow[- ]up|leave|sick leave|apology|reminder|welcome|"
    r"congratulations|congratulatory|resignation|complaint|request|professional|casual) )?(?:e-?mail|mail|meal|male|message|reply)"
    r"(?: (?:to|for) (?P<to>myself|me|my friend|my boss|my manager|[\w.@+\-]+(?: [\w.@+\-]+){0,3}?))?"
    r"(?:[,.]?\s+(?:about|for|saying|that says|telling (?:them|him|her)|to say|to ask(?: (?:them|him|her))?|asking(?: (?:them|him|her))?(?: to| about| if| whether)?|to remind(?: me)?(?: about| of| for)?|to,?\s+as a reminder,?\s*(?:for|about|of)?|as a reminder(?: for| about| of)?|regarding) (?P<p>.+))?$", I)
LIST_DRAFTS = re.compile(r"^(?:list|show|what are)(?: me)? (?:all )?(?:the |my )?(?:neo )?drafts$", I)
DELETE_DRAFT = re.compile(r"^(?:(?:i meant|no,? i meant|please) )?(?:delete|remove|trash|discard) (?:the |that |this |my )?(?:last |latest )?draft$", I)
# "write a poem about the rain", "write me a short speech for my sister's wedding", "draft a leave letter to my manager"
_DOC_KINDS = (r"(?:short |long |funny |formal |simple |small |nice |sweet |quick )?(?:poem|haiku|limerick|story|short story|essay|letter|leave letter|"
              r"application|speech|toast|blog post|article|paragraph|summary|caption|tweet|linkedin post|post|bio|birthday wish|wish|"
              r"invitation|apology|thank you note|song|lyrics|rap|report|description|product description|script)")
WRITE_DOC = re.compile(rf"^(?:(?:help me|can you help me|please|could you) )?(?:write|compose|draft|create|make|prepare) (?:me |us )?(?:an? |some |the )?(?P<kind>{_DOC_KINDS})"
                       r"(?: (?P<topic>(?:about|on|for|to|regarding|describing|thanking|inviting|celebrating) .+))?$", I)
DRAFT_COVER = re.compile(r"^(?:draft|write|compose|prepare|make) (?:me )?(?:a |my )?cover letter(?: for (?P<c>.{2,60}))?$", I)
SHOW_DRAFT = re.compile(r"^(?:show|read|display|what(?:'s| is)) (?:me )?(?:the |my )?(?:latest |last )?draft$", I)
OPEN_DRAFT = re.compile(r"^(?:open|send) (?:the |my )?(?:latest |last )?(?:draft|e-?mail)(?: in (?:my )?(?:mail|e-?mail)(?: app| program| client)?)?$", I)
DELETE_DRAFT = re.compile(r"^(?:delete|discard|throw away|scrap) (?:the |my )?(?:latest |last )?draft$", I)

TASK_ADD = re.compile(r"^(?:add|create|new) (?:a )?(?:task|to[- ]?do)(?: to| called| named|:)? (?P<t>.+?)(?: (?:by|due|for|on) (?P<w>(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next \w+|in \d+ \w+|\d.*)))?$|"
                      r"^(?:add|put) (?P<t2>.+?) (?:to|on) my (?:to[- ]?do|task) list$", I)
TASK_LIST = re.compile(r"^(?:what(?:'s| is| are) (?:on )?my (?:to[- ]?do|tasks?)(?: list)?|(?:show|read|list) (?:me )?(?:my )?(?:to[- ]?do|tasks?)(?: list)?|what (?:do i|should i) (?:need to )?do(?: today)?|my tasks)$", I)
TASK_DONE = re.compile(r"^(?:mark|tick|check|cross)(?: off)? (?:the )?(?:task )?(?P<k>.{2,80}?)(?: (?:as )?(?:done|complete|completed|finished))$|^(?:i (?:finished|completed|did)|finished|completed) (?:the )?task (?P<k2>.{2,80})$|^task (?P<k3>.{2,80}) (?:is )?(?:done|complete)$", I)
TASK_OVERDUE = re.compile(r"^(?:what(?:'s| is| are)|show|list|any) (?:my )?(?:overdue|late)(?: tasks?)?(?:\?)?$|^what am i (?:late|behind) on$", I)

HABIT_ADD = re.compile(r"^(?:track|start tracking|add|new|build) (?:a |my |the )?habit(?: of| called| named)? (?P<h>.{2,60}?)(?: (?P<c>daily|weekly|every day|every week))?$|"
                       r"^(?:track|start tracking|help me track) (?:my |how often i )?(?P<h2>.{2,40}?) (?:as a habit|habit)(?: (?P<c2>daily|weekly|every day|every week))?$", I)
HABIT_DONE = re.compile(r"^i (?:just )?(?:did|completed|finished|practised|practiced|went for|had|went to|did some|went) (?:my |a |the |some )?(?P<h>.{2,50}?)(?: today| this morning| this evening| just now)?$", I)
HABIT_STATUS = re.compile(r"^(?:how(?:'s| are) my habits(?: going)?|show (?:me )?my habits|habit (?:status|streaks?)|what(?:'s| is) my streak)$", I)

GOAL_ADD = re.compile(r"^(?:set|add|create|new) (?:a |my )?goal(?: to| of| called| named|:)? (?P<g>.+?)(?: (?:target|of|to reach) (?P<n>[\d.]+)(?: (?P<u>[a-z]+))?)?(?: by (?P<w>.+))?$", I)
GOAL_PROGRESS = re.compile(r"^(?:update|log|add|record) (?:progress|(?P<n0>[\d.]+) (?:more )?(?P<u0>[a-z]+)?) (?:on|to|towards|for) (?:my )?(?:goal )?(?P<g>.+?)(?: (?:by|of|with|plus) (?P<n>[\d.]+))?$|"
                           r"^(?:i )?(?:did|completed|made|added|logged) (?P<n2>[\d.]+) (?:more )?(?:[a-z]+ )?(?:towards|toward|on|for) (?:my )?(?:goal )?(?P<g2>.+)$", I)
GOAL_STATUS = re.compile(r"^(?:how(?:'s| are) my goals?(?: going)?|show (?:me )?my goals?|goal (?:status|progress)|what are my goals)$", I)

FOLLOWUP = re.compile(r"^(?:remind me to follow up|follow up) (?:with |on )?(?P<w>.{2,60}?)(?: in (?P<d>\d+) days?)?$", I)
TRIP = re.compile(r"^(?:plan|outline|prepare|organi[sz]e) (?:me )?(?:a |my )?(?:(?P<d>\d+)[- ]day )?(?:trip|holiday|vacation|visit)(?: for (?P<d2>\d+) days)? (?:to|in) (?P<p>[A-Za-z][\w ,.'-]{1,60}?)(?: for (?P<d3>\d+) days)?(?: (?:starting|from|on|in) (?P<w>.+?))?$", I)
WEEKLY = re.compile(r"^(?:give me |read me |run )?(?:my |the )?weekly (?:summary|review|report)|^how was my week$|^summari[sz]e my week$", I)
REC_START = re.compile(r"^(?:start|begin) (?:recording|transcribing|taking notes(?: for| in| of| on)?)(?: (?:the |this |my |a )?(?:meeting|call|lecture|session|interview)(?: (?:about|called|named|with) (?P<t>.+))?)?$|^record (?:the |this |my )?(?:meeting|call|lecture|session)(?: (?:about|called|named|with) (?P<t2>.+))?$", I)
REC_STOP = re.compile(r"^(?:stop|end|finish) (?:the )?(?:recording|transcribing|transcription|meeting(?: notes)?)$", I)


class WorkSkills:
    def __init__(self, habit_names=lambda: []):
        self.habit_names = habit_names                           # "I did my meditation" counts only for a habit that exists

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        found = AGENDA.match(s)
        if found:
            day = next((found.group(k) for k in ("d", "d2", "d3", "d4", "d5", "d6", "d7", "d8", "d9") if found.group(k)), "today")
            day = "today" if day.lower() == "tonight" else day
            return Action("agenda", {"day": re.sub(r"^on ", "", day.strip())})
        if NEXT_EVENT.match(s):
            return Action("next_event")
        if WEEK.match(s):
            return Action("week_ahead")
        found = FREE.match(s)
        if found:
            return Action("find_free_time", {"minutes": int(found.group("m") or found.group("m2") or 30)})
        found = PROPOSE.match(s)
        if found:
            title = (found.group("w") and f"{found.group('t')} with {found.group('w')}") or found.group("t")
            return Action("propose_meeting", {"title": title, "minutes": int(found.group("m") or 30), "attendees": (found.group("w") or "")})
        found = CREATE.match(s)
        if found:
            title = (found.group("title") or found.group("title2") or "").strip()
            kind = found.group("k") or found.group("k2")
            when = (found.group("when") or found.group("when2")).strip()
            day = re.match(r"^(?P<t>.+?)\s+(?P<d>today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", title, I)
            if day:                                              # "standup tomorrow at 3 pm": the day belongs to the time
                title, when = day.group("t"), f"{day.group('d')} {when}"
            return Action("create_event", {"title": title or (kind or "event"), "when": when})
        if EXPORT_CAL.match(s):
            return Action("export_calendar")
        if MAIL_UNREAD.match(s):
            return Action("mail_unread")
        found = MAIL_SEARCH.match(s)
        if found:
            return Action("mail_search", {"words": (found.group("q") or found.group("q2")).strip()})
        for pattern, name in ((MAIL_READ, "mail_read"), (MAIL_SUMMARY, "mail_summarise")):
            found = pattern.match(s)
            if found:
                return Action(name, {"number": int(found.group("n")) if found.group("n") else ORDINAL[found.group("o").lower()]})
        found = DRAFT_COVER.match(s)
        if found:
            return Action("draft_cover_letter", {"company": (found.group("c") or "").strip()})
        if LIST_DRAFTS.match(s):
            return Action("list_drafts")
        if DELETE_DRAFT.match(s):
            return Action("delete_draft")
        found = DRAFT_EMAIL.match(s)
        if found:
            return Action("draft_email", {"to": (found.group("to") or "").strip(), "points": (found.group("p") or "").strip()})
        found = WRITE_DOC.match(s)
        if found:
            kind, topic = found.group("kind").lower(), (found.group("topic") or "").strip()
            if not topic:
                return Reply(f"What should the {kind} be about? Say it in one go, like: write a {kind} about the monsoon.")
            return Action("write_document", {"kind": kind, "topic": topic})
        if SHOW_DRAFT.match(s):
            return Action("show_draft")
        if OPEN_DRAFT.match(s):
            return Action("open_draft_in_mail")
        if DELETE_DRAFT.match(s):
            return Action("delete_draft")
        if TASK_OVERDUE.match(s):
            return Action("task_overdue")
        if TASK_LIST.match(s):
            return Action("task_list")
        found = TASK_DONE.match(s)
        if found:
            return Action("task_done", {"key": (found.group("k") or found.group("k2") or found.group("k3")).strip()})
        found = TASK_ADD.match(s)
        if found:
            title, when = (found.group("t") or found.group("t2") or "").strip(), (found.group("w") or "").strip()
            day = re.match(r"^(?P<t>.+?)\s+(?P<d>today|tomorrow|tonight)$", title, I)
            if day and not when:                                 # "add a task buy milk tomorrow"
                title, when = day.group("t"), day.group("d")
            return Action("task_add", {"title": title, "when": when})
        found = HABIT_ADD.match(s)
        if found:
            cadence = "weekly" if "week" in (found.group("c") or found.group("c2") or "") else "daily"
            return Action("habit_add", {"name": (found.group("h") or found.group("h2")).strip(), "cadence": cadence})
        if HABIT_STATUS.match(s):
            return Action("habit_status")
        found = GOAL_ADD.match(s)
        if found:
            title = found.group("g").strip()
            quantity = re.search(r"\b(\d+)\s+(books?|pages?|miles?|kilometres?|sessions?|lessons?)$", title, I)
            number, unit = found.group("n"), found.group("u")
            if quantity and not number:
                number, unit = quantity.groups()
            return Action("goal_add", {"title": title, "target": float(number or 100), "unit": unit or "percent", "by": (found.group("w") or "").strip()})
        found = GOAL_PROGRESS.match(s)
        if found:
            amount = found.group("n") or found.group("n0") or found.group("n2")
            if amount:
                return Action("goal_progress", {"key": (found.group("g") or found.group("g2")).strip(), "amount": float(amount)})
        if GOAL_STATUS.match(s):
            return Action("goal_status")
        found = FOLLOWUP.match(s)
        if found:
            return Action("followup", {"who": found.group("w").strip(), "days": int(found.group("d") or 3)})
        found = TRIP.match(s)
        if found:
            days = found.group("d") or found.group("d2") or found.group("d3") or 3
            return Action("plan_trip", {"destination": found.group("p").strip(" ,."), "days": int(days), "when": (found.group("w") or "").strip()})
        if WEEKLY.match(s):
            return Action("weekly_summary")
        found = REC_START.match(s)
        if found:
            return Action("meeting_record", {"title": (found.group("t") or found.group("t2") or "meeting").strip()})
        if REC_STOP.match(s):
            return Action("meeting_stop")
        return self.habit_match(s, list(self.habit_names()))

    def habit_match(self, text: str, known: list[str]) -> Decision | None:
        """"I did my meditation" only counts when a habit called that exists, so ordinary chat is never taken as a check-in."""
        found = HABIT_DONE.match(clean_sentence(text))
        if found:
            name = found.group("h").strip().lower()
            for habit in known:
                if habit.lower() in name or name in habit.lower():
                    return Action("habit_checkin", {"name": habit})
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
