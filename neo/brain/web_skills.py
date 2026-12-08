"""Voice commands for the web: research, open, read, follow, tabs, downloads, forms, hand-offs, watches and APIs."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence, tidy
from neo.tools import Tool

I = re.IGNORECASE
URL = r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s]*)?"
RESEARCH = re.compile(r"^(?:research|investigate|look into|find out(?: about| whether| if| why| how)?|what do (?:the )?sources say about|do some research on|look online for|look up online) (?P<q>.{4,200})$", I)
VISIT = re.compile(rf"^(?:browse to|visit|navigate to|go to|open (?:the )?(?:website|site|page|link)) (?P<u>{URL})$", I)
READ_PAGE = re.compile(r"^(?:read|show) (?:me )?(?:this|the|current|open) (?:web ?)?page$|^what does (?:this|the) (?:web ?)?page say$", I)
SUMMARISE = re.compile(r"^(?:summari[sz]e|sum up|give me the gist of) (?:this|the|current|open) (?:web ?)?(?:page|site|article)$|^(?:summari[sz]e|sum up)(?: the)? (?:page|article) (?P<u>" + URL + r")$", I)
FOLLOW = re.compile(r"^(?:click|follow|open) (?:the )?(?:link|button) (?:called |named |that says )?[\"']?(?P<t>[\w .\-]{2,50})[\"']?$|^click (?:on )?[\"']?(?P<t2>[\w .\-]{2,50})[\"']?$", I)
TABS_LIST = re.compile(r"^(?:list|show|what are) (?:my |the )?(?:browser )?tabs$|^what tabs (?:are|do i have)(?: open)?$", I)
NEW_TAB = re.compile(rf"^(?:open |make )?(?:a )?new (?:browser )?tab(?: (?:with|for|at) (?P<u>{URL}))?$", I)
SWITCH_TAB = re.compile(r"^(?:switch|go) to (?:browser )?tab (?:number )?(?P<n>\d+)$", I)
CLOSE_TAB = re.compile(r"^close (?:browser )?tab(?: (?:number )?(?P<n>\d+))?$|^close (?:this|the current) tab$", I)
CLOSE_BROWSER = re.compile(r"^(?:close|quit|shut|stop) (?:the )?(?:web )?browser$", I)
DONE = re.compile(r"^(?:i(?:'m| am| have)? (?:done|finished|logged in|signed in|through|solved it|entered it)|(?:i'?ve|i have) (?:logged in|signed in|finished|done it|entered (?:it|the code))|done|finished|continue|go on|carry on)$", I)
DOWNLOAD = re.compile(r"^download (?:the )?(?:file |link )?(?:called |named )?[\"']?(?P<l>[\w .\-()]{2,60})[\"']?$", I)
FORM_FILL = re.compile(r"^(?:fill(?: in| out)?|complete) (?:the |this )?form (?:with|using|as) (?P<f>.+)$", I)
FORM_SUBMIT = re.compile(r"^(?:submit|send|press submit on) (?:the |this )?form$|^submit it$", I)
WATCH_PRICE = re.compile(rf"^(?:watch|monitor|track) (?P<u>{URL}) for (?:a )?price (?:drops?|changes?)(?: (?:below|under) (?P<b>[\d,.]+))?$", I)
WATCH_STOCK = re.compile(rf"^(?:tell me when|watch|monitor|let me know when) (?P<u>{URL}) (?:is |comes? )?(?:back )?in stock$|^(?:watch|monitor) (?P<u2>{URL}) for (?:stock|availability)$", I)
WATCH_CHANGE = re.compile(rf"^(?:watch|monitor|track) (?P<u>{URL})(?: for (?:any )?changes?)?$", I)
WATCH_LIST = re.compile(r"^(?:list|show|what are) (?:my )?(?:watches|watched pages|monitors)$|^what am i watching$", I)
WATCH_REMOVE = re.compile(r"^(?:stop watching|unwatch|remove (?:the )?watch(?: on| for)?) (?P<k>.+)$", I)
WATCH_CHECK = re.compile(r"^(?:check|run) (?:my )?(?:watches|watched pages|monitors)$|^has anything changed on (?:my )?watched pages$", I)
API_CALL = re.compile(r"^(?:call|ask|query|use) the (?P<n>[\w-]+) (?:api|service)(?: (?:for|at) (?P<p>/[\w/.\-]*))?$", I)


class WebSkills:
    def __init__(self, session=None):
        self.session = session                                     # to know whether a hand-off is pending

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if self.session is not None and getattr(self.session, "pending_handoff", None) and DONE.match(s):
            return Action("web_continue")
        found = RESEARCH.match(s)
        if found:
            return Action("web_research", {"question": found.group("q").strip()})
        found = SUMMARISE.match(s)
        if found:
            return Action("web_summarise", {"url": found.groupdict().get("u") or ""})
        if READ_PAGE.match(s):
            return Action("web_read")
        found = VISIT.match(s)
        if found:
            return Action("web_open", {"url": found.group("u")})
        found = NEW_TAB.match(s)
        if found:
            return Action("web_new_tab", {"url": found.group("u") or ""})
        if TABS_LIST.match(s):
            return Action("web_tabs")
        found = SWITCH_TAB.match(s)
        if found:
            return Action("web_switch_tab", {"number": int(found.group("n"))})
        found = CLOSE_TAB.match(s)
        if found:
            return Action("web_close_tab", {"number": int(found.group("n") or 0)})
        if CLOSE_BROWSER.match(s):
            return Action("web_close")
        if self._browser_open() and (found := FOLLOW.match(s)):
            return Action("web_follow", {"text": (found.group("t") or found.group("t2")).strip()})
        if self._browser_open() and (found := DOWNLOAD.match(s)):
            return Action("web_download", {"link": found.group("l").strip()})
        found = FORM_FILL.match(s)
        if found:
            return Action("web_form_fill", {"fields": self._fields(tidy(text), found.group("f"))})
        if FORM_SUBMIT.match(s):
            return Action("web_form_submit")
        found = WATCH_PRICE.match(s)
        if found:
            below = float(found.group("b").replace(",", "")) if found.group("b") else 0
            return Action("watch_add", {"url": found.group("u"), "kind": "price", "below": below})
        found = WATCH_STOCK.match(s)
        if found:
            return Action("watch_add", {"url": found.group("u") or found.group("u2"), "kind": "availability"})
        found = WATCH_CHANGE.match(s)
        if found:
            return Action("watch_add", {"url": found.group("u"), "kind": "change"})
        if WATCH_LIST.match(s):
            return Action("watch_list")
        found = WATCH_REMOVE.match(s)
        if found:
            return Action("watch_remove", {"key": found.group("k").strip()})
        if WATCH_CHECK.match(s):
            return Action("watch_check")
        found = API_CALL.match(s)
        if found:
            return Action("api_get", {"name": found.group("n"), "path": found.group("p") or "/"})
        return None

    def _browser_open(self) -> bool:
        return self.session is not None and getattr(self.session, "running", False)

    @staticmethod
    def _fields(raw: str, matched: str) -> str:
        """"name Asha Rao and email asha@x.com" or "name is Asha, email is asha@x.com" -> "name=Asha Rao; email=asha@x.com"."""
        parts = re.split(r"\s*(?:,|;|\band\b)\s*(?=[a-z][\w ]{1,20}\s+(?:is |=|:|\w))", matched, flags=I)
        pairs = []
        for part in parts:
            found = re.match(r"^(?P<k>[a-z][\w ]{0,20}?)\s*(?:is|=|:)\s*(?P<v>.+)$", part.strip(), I) or re.match(r"^(?P<k>[a-z]\w{1,15})\s+(?P<v>.+)$", part.strip(), I)
            if found:
                pairs.append(f"{found.group('k').strip()}={found.group('v').strip()}")
        return "; ".join(pairs)
