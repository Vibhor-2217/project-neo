"""Questions about earlier today and yesterday, answered from the day journal (neo/journal.py), never by the language model.

    "what did we talk about yesterday", "what did I ask you yesterday afternoon", "what did you do this morning",
    "what did you refuse yesterday", "did you open project neo yesterday", "did you actually open it?",
    "where have you opened nio.csv?", "what did you open earlier today", "what was the last thing I asked you",
    and "can you work with my files?" (a true answer about NEO itself)

"What did you do today" is left to the existing activity report, which counts the whole day from the audit log.
"""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence, tidy

I = re.IGNORECASE
_WHEN = r"(?P<when>yesterday(?: morning| afternoon| evening| night)?|last night|this (?:morning|afternoon|evening)|earlier(?: today)?|so far(?: today)?|today)"

TALK = re.compile(rf"^what (?:did|have) (?:we|i) (?:talk(?:ed)? about|discuss(?:ed)?|ask(?:ed)?(?: you)?|say|said|tell you|told you)(?: to you)?(?: {_WHEN})?$", I)
DID = re.compile(rf"^what (?:did|have) you (?:do|done|been doing)(?: {_WHEN})$", I)
REFUSED = re.compile(rf"^what (?:did|have) you (?:refuse|refused|block|blocked|turn down|turned down|say no to|said no to)(?: {_WHEN})?$", I)
OPENED_LIST = re.compile(rf"^what (?:did|have) you open(?:ed)?(?: {_WHEN})?$", I)
OPENED = re.compile(rf"^(?:did|have) you (?:actually |really |already |just )?open(?:ed)? (?P<target>.+?)(?: {_WHEN})?$", I)
WHERE_OPENED = re.compile(rf"^where (?:have|did|had) you open(?:ed)? (?P<target>.+?)(?: {_WHEN})?$", I)
LAST = re.compile(r"^what (?:was|is) the last thing i (?:asked|said|told)(?: you)?(?: to do)?$|^what did i just (?:ask|say)(?: you)?$", I)
_FILE_VERBS = r"(?:work with|open|read|access|handle|manage|use|deal with|see) (?:my |the |any )?(?:files|documents|folders)(?: and (?:files|folders))?"
FILES = re.compile(rf"^(?:can|do|could) you {_FILE_VERBS}$", I)
FILES_CLEANED = re.compile(rf"^(?:work with|handle|manage|deal with|access) (?:my |the |any )?(?:files|documents|folders)(?: and (?:files|folders))?$", I)

REMINDED = re.compile(rf"^what (?:did|have) you remind(?:ed)? me (?:about|of)(?: {_WHEN})?$", I)
ASKED_TO_REMIND = re.compile(r"^what (?:did|have) i ask(?:ed)? you to remind me (?:about|of)$|^what (?:are|were) my reminders$|^what (?:reminders|tasks) do i have$", I)
# the owner's controls (decisions of 28 Nov): journal on / off, forget a day, forget the last turn, suggestions on / off
JOURNAL_OFF = re.compile(r"^(?:turn off|switch off|stop|pause|disable) (?:keeping )?(?:the |my |our |your )?(?:day )?journal$|"
                         r"^stop (?:recording|logging|keeping a (?:journal|record) of) (?:our |my )?(?:conversations?|what (?:we|i) say|everything)$", I)
JOURNAL_ON = re.compile(r"^(?:turn on|switch on|start|resume|enable) (?:keeping )?(?:the |my |our |your )?(?:day )?journal(?: again)?$|"
                        r"^start (?:recording|logging|keeping a (?:journal|record) of) (?:our |my )?(?:conversations?|what (?:we|i) say|everything)(?: again)?$", I)
JOURNAL_STATUS = re.compile(r"^(?:is|are you keeping) (?:the |my |a )?journal(?: on| off)?$", I)
FORGET_DAY = re.compile(r"^(?:forget|delete|erase|clear|wipe) (?P<when>today|yesterday)(?:'s| s)? (?:conversations?|journal|chat|talk)$|"
                        r"^(?:forget|delete|erase|clear|wipe) (?:the |our )?(?:conversations?|journal|chat) (?:from |of )?(?P<when2>today|yesterday)$", I)
DONT_RECORD = re.compile(r"^(?:don'?t|do not) (?:record|log|save|keep|write down) (?:that|this|it|what i (?:just )?said)$|"
                         r"^(?:forget|delete) what i just said$|^(?:that was |that's )?off the record$|^strike that$", I)
SUGGEST_OFF = re.compile(r"^(?:stop|no more|don'?t make|turn off|switch off|disable) (?:making |giving |offering )?(?:any )?(?:suggestions|offers)$|"
                         r"^stop (?:suggesting|offering) (?:things|stuff)$", I)
SUGGEST_ON = re.compile(r"^(?:turn on|switch on|enable|start making|you can make|bring back) (?:your )?(?:suggestions|offers)(?: again)?$|"
                        r"^turn (?:your )?suggestions (?:back )?on$", I)

FILES_REPLY = ("Yes. I can list, open, read, find and close files and folders in your Desktop, Documents and Downloads. "
               "Say, for example: list the desktop, or read my resume.")


class JournalSkills:
    def match(self, text: str, tools=None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        # "did you actually open it" keeps its words: clean_sentence drops "actually"
        raw = tidy(text)
        if FILES.match(raw) or FILES_CLEANED.match(s):       # clean_sentence drops a leading "can you"
            return Reply(FILES_REPLY)
        if SUGGEST_OFF.match(s):
            return Action("suggestions_switch", {"on": False})
        if SUGGEST_ON.match(s):
            return Action("suggestions_switch", {"on": True})
        if JOURNAL_OFF.match(s):
            return Action("journal_switch", {"on": False})
        if JOURNAL_ON.match(s):
            return Action("journal_switch", {"on": True})
        if JOURNAL_STATUS.match(s):
            return Action("journal_switch", {"on": None})
        if DONT_RECORD.match(s) or DONT_RECORD.match(raw):
            return Action("journal_unrecord")
        found = FORGET_DAY.match(s) or FORGET_DAY.match(raw)
        if found:
            return Action("journal_forget", {"when": (found.group("when") or found.group("when2")).lower()})
        found = REMINDED.match(s)
        if found:
            return Action("journal_recall", {"what": "reminders", "when": (found.group("when") or "").lower()})
        if ASKED_TO_REMIND.match(s):
            return Action("task_list")
        if LAST.match(s):
            return Action("journal_recall", {"what": "last"})
        for pattern, what in ((TALK, "talk"), (DID, "did"), (REFUSED, "refused"), (OPENED_LIST, "opened")):
            found = pattern.match(s)
            if found:
                when = (found.group("when") or "").lower()
                if what == "did" and when in ("today", "so far", "so far today"):
                    return None                    # "what did you do today": the activity report counts the whole day
                return Action("journal_recall", {"what": what, "when": when})
        for pattern in (WHERE_OPENED, OPENED):
            found = pattern.match(s) or pattern.match(raw)
            if found:
                target = found.group("target").strip().rstrip("?")
                if re.match(r"^(?:up|up the|the door)$", target, I):        # "did you open up?" is not about a file
                    return None
                return Action("journal_recall", {"what": "opened", "when": (found.group("when") or "").lower(), "target": target})
        return None
