"""Voice commands for NEO's round-2 abilities: the screens, the page in front, installed apps, live prices and knowledge, code,
and honest answers to "can you ...?" questions. Specific phrases only; anything else falls through to the other skills."""

from __future__ import annotations

import re
from typing import Callable

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.spoken import words_to_digits
from neo.tools import Tool
from neo.sight.ui_act import RISKY as RISKY_WORDS
from neo.winos.startapps import ALIASES

I = re.IGNORECASE

# The owner's own browser (neo/sight/browser_control.py)
OWN_CLOSE_TAB = re.compile(r"^close (?:the |this |current |the current )?tab$|^close (?:the )?(?!(?:my )?(?:notepad|terminal|vs ?code|code|excel|word)\b)(?P<w>[\w .'&-]{2,50}?) tab$|"
                           r"^close (?:the )?tab (?:with|called|named|for|of) (?P<w2>[\w .'&-]{2,50})$", I)
REOPEN_TAB = re.compile(r"^(?:reopen|re-open|restore|bring back|undo close)(?: the)?(?: last)?(?: closed)? tab$|^open (?:the )?(?:last )?closed tab(?: again)?$", I)
CHANGE_SONG = re.compile(r"^(?:change|switch|skip) (?:the |this )?(?:song|track|music|video)$|^(?:play )?(?:the )?next (?:song|track|video)(?: please)?$|"
                         r"^play (?:another|a different) (?:song|video)$", I)
YT_KEYS = re.compile(r"^(?:(?:un)?mute (?:the )?(?:video|youtube)|(?:make (?:it|the video) |go |enter |exit )?full ?screen(?: the video)?|"
                     r"(?:turn (?:on|off) |toggle |show |hide )?(?:the )?(?:captions|subtitles)|"
                     r"(?:skip|go|jump|fast) (?:forward|ahead) (?:10|ten) seconds|(?:go |skip |jump )?back (?:10|ten) seconds)$", I)
TYPE_INTO = re.compile(r"^(?:type|write|enter) [\"']?(?P<t>.{1,200}?)[\"']? (?:in|into) (?:the )?(?P<f>[\w .'-]{2,40}?)(?: box| field| bar)?$", I)
# names that are both a website and an installed app: "open whatsapp" opens the app when it is installed (the website otherwise)
APP_FIRST = {"whatsapp", "spotify", "teams", "outlook"}
SCREEN_OVERVIEW = re.compile(r"^(?:what(?:'s| is| do i have)|what all is|tell me what(?:'s| is))\s+(?:on|open on)\s+(?:my\s+|the\s+|both\s+|each\s+)?(?:screens?|monitors?|displays?)(?: right now| now)?$|"
                             r"^what do you see(?: on (?:my )?(?:screens?|monitors?))?$|^(?:look at|check) my (?:screens?|monitors?)$|"
                             r"^what am i looking at$|^(?:can you )?see my screens?$|^what(?:'s| is) open on (?:my )?(?:screens?|monitors?)$", I)
NOW_PLAYING = re.compile(r"^what(?:'s| is)(?: the| this| that)? (?:video|song|track|music)(?: (?:playing|on|called|name|i'?m watching))?$|"
                         r"^what(?:'s| is) (?:playing|on)(?: right now| now)?$|^what am i (?:watching|listening to)$|"
                         r"^which (?:song|video) is (?:this|playing)$|^(?:name|title) of (?:this|the) (?:song|video)$", I)
SCROLL = re.compile(r"^(?:please\s+)?(?:scroll|go|move|page)\s+(?P<dir>down|up)(?:\s+(?:the|this)\s+(?P<page>page|video list|list|website|site|feed))?"
                    r"(?:\s+(?P<amount>a (?:bit|little)|a lot|more|further|again|twice|two times|three times))?$|"
                    r"^scroll(?:\s+(?:the|this)\s+(?P<page2>page|website|site|feed))?(?:\s+(?P<amount2>more|again|a bit))?$|"
                    r"^(?:scroll|go|jump)\s+(?:back\s+)?to\s+the\s+(?P<end>top|bottom|end|start)(?:\s+of\s+the\s+(?P<page3>page|website|site))?$", I)
PLAY_NTH = re.compile(r"^(?:play|start|watch)\s+(?:the\s+)?(?P<n>first|second|third|fourth|fifth|last|top|1st|2nd|3rd)\s+"
                      r"(?:video|result|one|song)(?:\s+(?:on|in|from)\s+(?:youtube|the page|the screen|my screen|the list|this page))?$|"
                      r"^(?:open|click(?: on)?)\s+(?:the\s+)?(?P<n2>first|second|third|fourth|fifth|last|top|1st|2nd|3rd)\s+"
                      r"(?:video|song)(?:\s+(?:on|in|from)\s+(?:youtube|the page|the screen|my screen|the list|this page))?$|"
                      r"^(?:play|start) (?:it|that|this|that video|this video|any video|a video)(?: on (?:youtube|the page|the screen))?$", I)
OPEN_APP = re.compile(r"^(?:please\s+)?(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(?P<name>[\w][\w .+&'-]{1,40}?)\s+(?P<kind>app|application|desktop app|program)$|"
                      r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+)?(?P<name2>[\w][\w .+&'-]{1,40})$", I)
STOCK = re.compile(r"^(?:what(?:'s| is| are)|how(?:'s| is| are)|tell me|check|give me|show me)?\s*(?:the\s+)?(?:current\s+|latest\s+|live\s+)?"
                   r"(?:stock|share)\s+(?:price|prices|value)s?\s+(?:of|for)\s+(?P<n>[\w .&'-]{2,30}?)(?:\s+(?:looking|doing|today|now|right now))?$|"
                   r"^(?:what(?:'s| is)|how(?:'s| is)|check)\s+(?P<n2>[\w .&'-]{2,30}?)(?:'s)?\s+(?:stock|share)(?:\s+(?:price|prices))?(?:\s+(?:looking|doing|today|now))?$|"
                   r"^(?:how are|how is)\s+(?:the\s+)?(?:stock|share)\s+prices?\s+(?:for|of)\s+(?P<n3>[\w .&'-]{2,30}?)\s+(?:looking|doing)$|"
                   r"^(?:what(?:'s| is)\s+)?(?:the\s+)?(?:price|value|rate)\s+of\s+(?P<n4>bitcoin|ethereum|gold|sensex|nifty(?: 50)?|nasdaq|dow jones|s&p 500)(?:\s+(?:today|now))?$|"
                   r"^(?:how(?:'s| is)\s+)?(?:the\s+)?(?P<n5>sensex|nifty(?: 50)?|nasdaq|dow jones|s&p 500|bitcoin)\s+(?:doing|looking)(?:\s+today)?$|"
                   r"^(?P<n6>[\w&.-]{2,20})\s+stock\s+price$", I)
REVIEW_CODE = re.compile(r"^(?:review|check|audit|look over|go through)\s+(?:my\s+|this\s+|the\s+)?code(?:\s+(?:in|of)\s+(?P<p>[\w .\-\\/:]+\.\w{1,5}))?$|"
                         r"^(?:review|check|audit)\s+(?P<p2>[\w .\-\\/:]+\.\w{1,5})$|"
                         r"^(?:find|point out|show me|are there any)\s+(?:the\s+)?(?:bugs|issues|problems|errors|mistakes)\s+in\s+(?:this|my|the)\s+(?:code|file)(?:\s+(?P<p3>[\w .\-\\/:]+\.\w{1,5}))?$|"
                         r"^(?:find|point out|show me|are there any)\s+(?:the\s+)?(?:bugs|issues|problems|errors|mistakes)\s+in\s+(?P<p4>[\w .\-\\/:]+\.\w{1,5})$|"
                         r"^what(?:'s| is) wrong with (?:this|my|the) (?:code|file)$|^what(?:'s| is) wrong with (?P<p5>[\w .\-\\/:]+\.\w{1,5})$", I)
EXPLAIN_CODE = re.compile(r"^(?:explain|describe|walk me through)\s+(?:this|my|the)\s+(?:code|file)(?:\s+(?P<p>[\w .\-\\/:]+\.\w{1,5}))?$|"
                          r"^(?:explain|walk me through)\s+(?P<p2>[\w .\-\\/:]+\.\w{1,5})$|^what does (?:this|the) (?:code|file) do$|"
                          r"^what does (?P<p3>[\w .\-\\/:]+\.\w{1,5}) do$", I)
LEARN = re.compile(r"^(?:learn|read up|study|educate yourself|update your knowledge|find out everything)\s+(?:about|on)\s+(?P<t>.{2,60})$|"
                   r"^(?:go and |please )?learn (?:more )?about (?P<t2>.{2,60})$", I)
KNOWLEDGE_STATUS = re.compile(r"^(?:what have you learned(?: today| recently| lately)?|how up to date (?:are you|is your knowledge)|"
                              r"(?:show )?(?:your )?knowledge (?:status|update)|when did you last (?:update|learn)(?: anything)?)$", I)
KNOWLEDGE_REFRESH = re.compile(r"^(?:update|refresh) (?:your )?(?:knowledge|memory of the world|news)(?: now)?$|^update yourself(?: now)?$|"
                               r"^(?:get|go) up to date$|^catch up on (?:the )?news$", I)
# acting on what is on the screen (neo/sight/ui_act.py): "select Notepad", "open it with Notepad", "click Just once", "what are my options"
PRESS = re.compile(r"^(?:please\s+)?(?P<verb>select|choose|pick|click(?: on)?|press|tap(?: on)?|hit|tick|go with)\s+(?:the\s+|on\s+)?(?P<t>[\w][\w .+&'()\-]{0,60}?)"
                   r"(?:\s+(?:button|option|link|entry|tab|checkbox))?(?:\s+(?:from|in|on)\s+(?:the\s+)?(?:list|options|menu|screen|page|dialog|window|popup|box))?$", I)
OPEN_WITH = re.compile(r"^(?:please\s+)?(?:open|view|edit)\s+(?:it|this|that|this file|that file|the file)?\s*(?:with|in|using)\s+(?P<t>[\w][\w .+&'\-]{1,40})$|"
                       r"^(?:use|pick|choose|select)\s+(?P<t2>[\w][\w .+&'\-]{1,40}?)\s+to open (?:it|this|that)$", I)
JUST_ONCE = re.compile(r"^(?:(?:just )?once|only this once|only once|this time only)$", I)
OPTIONS = re.compile(r"^what (?:are|r) (?:my|the) (?:options|choices)(?: here| on (?:the )?screen)?$|^what does (?:this|the) (?:dialog|popup|pop-up|window|box|message) say$|"
                     r"^(?:read|tell me) (?:me )?(?:the|my) (?:options|choices|buttons)$|^what can i (?:click|choose|select|pick)(?: here)?$|"
                     r"^what(?:'s| is) (?:in|on) (?:this|the) (?:dialog|popup|pop-up|window|box)$", I)
PAGE_READ = re.compile(r"^(?:read|read out|read me)\s+(?:this|the|that)\s+(?:web\s?page|page|article|website|site)(?:\s+(?:aloud|out loud|to me))?$|"
                       r"^read (?:me )?(?:the )?current (?:web ?page|page|tab)$|^what does (?:this|the) (?:page|article|website) say$", I)
_NOT_A_CONTROL = re.compile(r"^(?:all|everything|it|that|this|them|a (?:picture|photo|pic|selfie)|(?:the )?(?:first|second|third|last|top)\b.*|"
                            r"(?:a |the )?(?:key|enter|escape|tab key|space|backspace)|ctrl.*|alt.*|music|song|video|.*\b(?:folder|file)s?\b.*)$", I)
CALL_PRACTICE = re.compile(r"^(?:let'?s |can we |i want to )?(?:practice|practise|simulate|test|try|rehearse)(?: a| the)? (?:phone )?call(?: answering)?$|"
                           r"^(?:pretend|act like|imagine) (?:i'?m|i am|someone is) (?:calling|a caller)(?: you)?$|^answer a call(?: for me)?$|"
                           r"^take a call(?: for me)?$", I)
# the real call that is on the laptop now (neo/live_call.py)
CALL_LIVE = re.compile(r"^(?:take|answer|handle|pick up|attend) (?:this|the|my) (?:phone )?call(?: for me)?(?: now)?$|"
                       r"^take a message(?: for me)?$|^talk to (?:them|the caller) for me$", I)
RECENT_CALLS = re.compile(r"^(?:who|did anyone) (?:called|call) (?:me|you)?(?: today| while i was (?:away|busy|out))?$|^(?:any |show |list )?(?:my )?(?:missed|recent) calls$|"
                          r"^what did (?:the )?(?:caller|callers) (?:want|say)$|^(?:the |my )?(?:last )?call summary$|"
                          r"^summari[sz]e (?:the|my|that) (?:last )?call$|^what was (?:the|my|that) (?:last )?call about$", I)
IMPROVE = re.compile(r"^how (?:can|could|should) you (?:improve|get better|upgrade)(?: yourself)?$|^what(?:'s| is| are) (?:the )?(?:new|latest) "
                     r"(?:in )?(?:ai |tech |technology )?(?:techniques|research|methods|developments|tech)(?: (?:in|for) (?:ai|you|assistants))?$|"
                     r"^(?:any |what are (?:some |the )?)?(?:ideas|ways) to improve (?:yourself|neo)$|^how can neo (?:improve|get better)$", I)
CAN_YOU = re.compile(r"^(?:can|could|will|would|are) you (?:able to |also |even |actually |really )?(?P<what>.{3,80}?)(?: for me)?(?: please)?$", I)
_ABILITIES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:automat\w*|routines?|macros?|workflows?)\b", I),
     "Yes. Do the steps once, then say: save the last 3 commands as a routine called morning. After that, say: run the morning routine. "
     "I also notice sequences you repeat and offer to save them."),
    (re.compile(r"\b(?:remind\w*|alarms?|timers?|wake me)\b", I),
     "Yes. Say: remind me to call mom at 6 pm, or set a timer for 10 minutes."),
    (re.compile(r"\b(?:read|check|see)\b.*\b(?:e-?mails?|mail|inbox)\b|\b(?:e-?mails?|inbox)\b", I),
     "I can read your inbox, read-only, summarise messages and write drafts. I never send mail myself. Say: check my email."),
    (re.compile(r"\b(?:see|read|look at|watch)\b.*\b(?:screens?|monitors?)\b|\bscreens?\b", I),
     "Yes. Say: what's on my screen, for what each monitor shows, or read the text on my screen, or describe screen 1 in detail."),
    (re.compile(r"\b(?:code|coding|program\w*|debug\w*|bugs?)\b", I),
     "Yes. With a file open in VS Code, say: review this code, or explain this code. Or name the file: review orchestrator.py."),
    (re.compile(r"\b(?:learn|internet|up to date|news|current events|update yourself)\b", I),
     "I use cached facts for ordinary chat. Say 'learn about electric cars' to look that topic up online, or ask what I've learned today."),
    (re.compile(r"\b(?:open|launch|start)\b.*\b(?:apps?|applications?|programs?)\b", I),
     "Yes, any app in your Start menu. Say: open WhatsApp, or open Chrome."),
    (re.compile(r"\b(?:stocks?|shares?|prices?|bitcoin|market)\b", I),
     "Yes, live from Yahoo Finance. Say: what's the stock price of Nvidia."),
    (re.compile(r"\b(?:call|phone|text|sms|send (?:a )?(?:whatsapp|message)|message)\b", I),
     "Not yet. I don't call or send messages for you, so nothing goes out without you. I can open WhatsApp, and draft what to say."),
    (re.compile(r"\b(?:buy|order|pay|purchase|book)\b", I),
     "No. I don't buy, pay or book anything: money stays in your hands. I can search the web or plan it with you."),
]


class LiveSkills:
    def __init__(self, sites: Callable[[], set] = lambda: set(), is_name: Callable[[str], bool] = lambda n: False,
                 find_app: Callable[[str], object] | None = None, allowed_apps: Callable[[], set] = lambda: set(),
                 own_browser_open: Callable[[], bool] = lambda: False):
        self.sites = sites                  # website names NEO opens ("youtube"): "open youtube" stays a website
        self.is_name = is_name              # a folder or file with that name exists: "open project neo" stays a folder
        self.find_app = find_app            # name -> Start-menu app or None
        self.allowed_apps = allowed_apps    # NEO's own app list (notepad, calculator): opened the usual way
        self.own_browser_open = own_browser_open    # NEO's own automated browser is running: its link and page phrases are its own

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text).rstrip("?.! ")
        if not s:
            return None
        if CALL_LIVE.match(s):                       # before the click phrases: "pick up the call" is not a button
            return Action("take_phone_call")
        if SCREEN_OVERVIEW.match(s):
            return Action("screen_overview")
        if NOW_PLAYING.match(s):
            return Action("now_playing")
        if s.lower() in ("score down", "score it down"):
            return Reply("If you meant to move the page, say 'scroll down'. I haven't moved it.")
        if s.lower() in ("scrolled down", "scrolled up"):
            return Reply("Which window should I scroll?")
        if s.lower() in ("how is the better", "how is the bed dog"):
            return Reply("I didn't catch the subject. If you mean the weather, say 'weather today'.")
        if not self.own_browser_open():                     # the owner's own browser (NEO's automated one has its own tab tools)
            found = OWN_CLOSE_TAB.match(s)
            if found:
                return Action("browser_close_tab", {"which": (found.group("w") or found.group("w2") or "").strip()})
            if REOPEN_TAB.match(s):
                return Action("browser_reopen_tab", {})
        if CHANGE_SONG.match(s):
            return Action("media_control", {"action": "next"})
        found = YT_KEYS.match(s)
        if found:
            word = found.group(0).lower()
            action = ("mute" if "mute" in word else "fullscreen" if "full" in word else "captions" if re.search(r"caption|subtitle", word)
                      else "forward" if re.search(r"forward|ahead", word) else "back")
            return Action("youtube_control", {"action": action})
        found = TYPE_INTO.match(s)
        if found and not self.own_browser_open():
            return Action("page_type", {"field": found.group("f").strip(), "text": found.group("t").strip()})
        scoped = words_to_digits(s) if "scroll" in s.lower() else s
        target = re.fullmatch(r"on (?:screen|monitor) ([1-9]\d?) (scroll (?:up|down))", scoped, I)
        suffix = re.fullmatch(r"(scroll (?:up|down|more)) (?:on|in) (?:the )?(screen [1-9]\d?|monitor [1-9]\d?|youtube(?: page)?|web ?page|page)", scoped, I)
        location = ("screen " + target[1]) if target else suffix[2].lower() if suffix else ""
        command = target[2] if target else suffix[1] if suffix else s
        found = SCROLL.match(command)
        if found:
            end = (found.group("end") or "").lower()
            direction = "top" if end in ("top", "start") else "bottom" if end in ("bottom", "end") else (found.group("dir") or "down").lower()
            amount = (found.group("amount") or found.group("amount2") or "").lower()
            times = 3 if amount in ("a lot", "three times") else 2 if amount in ("twice", "two times") else 1
            page = "1" if (found.group("page") or found.group("page2") or found.group("page3")) else ""
            return Action("scroll_page", {"direction": direction, "times": times, "page": location or page})
        found = PLAY_NTH.match(s)
        if found:
            return Action("play_on_page", {"which": (found.group("n") or found.group("n2") or "first").lower().replace("top", "first")})
        found = STOCK.match(s)
        if found:
            name = next(found.group(k) for k in ("n", "n2", "n3", "n4", "n5", "n6") if found.group(k)).strip()
            if name.lower() not in ("the", "my", "a", "your"):
                return Action("stock_quote", {"name": name})
        found = REVIEW_CODE.match(s)
        if found:
            return Action("review_code", {"path": next((found.group(k) for k in ("p", "p2", "p3", "p4", "p5") if found.group(k)), "").strip()})
        found = EXPLAIN_CODE.match(s)
        if found:
            return Action("explain_code", {"path": next((found.group(k) for k in ("p", "p2", "p3") if found.group(k)), "").strip()})
        found = OPEN_WITH.match(s)
        if found:
            target = (found.group("t") or found.group("t2")).strip()
            return Action("screen_click", {"target": target, "then": "confirm"})
        if JUST_ONCE.match(s):
            return Action("screen_click", {"target": "Just once"})
        if OPTIONS.match(s):
            return Action("screen_options")
        if PAGE_READ.match(s) and not self.own_browser_open():
            return Action("page_read")
        found = PRESS.match(s)
        if found and not self.own_browser_open():
            target = found.group("t").strip()
            if target and not _NOT_A_CONTROL.match(target):
                tool = "screen_click_confirmed" if RISKY_WORDS.search(target) else "screen_click"
                return Action(tool, {"target": target})
        if CALL_PRACTICE.match(s):
            return Action("practice_call")
        if RECENT_CALLS.match(s):
            return Action("recent_calls")
        if KNOWLEDGE_STATUS.match(s):
            return Action("knowledge_status")
        if KNOWLEDGE_REFRESH.match(s):
            return Action("refresh_knowledge")
        if IMPROVE.match(s):
            return Action("improvement_ideas")
        found = LEARN.match(s)
        if found:
            return Action("learn_about", {"topic": (found.group("t") or found.group("t2")).strip()})
        return self._open_app(s)

    def _open_app(self, s: str) -> Decision | None:
        found = OPEN_APP.match(s)
        if not found or self.find_app is None:
            return None
        name = (found.group("name") or found.group("name2") or "").strip()
        said_app = bool(found.group("kind"))
        key = name.lower().replace(" ", "")
        if re.search(r"\b(?:folder|file|document|website|site|page|tab|link|the first|the second|it|that|this|camera|webcam)\b", name, I):
            return None              # the camera has its own switch and light (neo/sight): never opened around it
        if not said_app and (name.lower() in self.allowed_apps() or (key in self.sites() and key not in APP_FIRST)
                             or any(a.startswith(name.lower()) for a in self.allowed_apps())):
            return None              # NEO's own app list (notepad, even half-heard as "notep") and websites keep their usual meaning
        try:
            app = self.find_app(name)
        except Exception:
            app = None
        if app is None:
            return None if not said_app else Reply(f"I couldn't find an app called {name} in your Start menu.")
        exact = getattr(app, "name", "").lower() == name.lower() or name.lower() in ALIASES
        if not said_app and not exact and self.is_name(name):
            return None              # "open project neo": a folder that happens to share words with an app
        return Action("open_installed_app", {"name": name})


class CapabilitySkills:
    """"Can you create automations?": an honest answer with the words to use. Placed after every other skill, so a concrete request
    ("can you remind me to call mom at 6") is done by its own skill first and only the general question reaches this."""

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        # the raw words: the sentence cleaner drops "can you", which is the whole point here
        raw = " ".join(re.sub(r"[?!.]+$", "", text.strip()).split())
        raw = re.sub(r"^(?:(?:hey|ok|okay|so|and|neo)[,\s]+)+", "", raw, flags=I)
        found = CAN_YOU.match(raw)
        if not found:
            return None
        for pattern, answer in _ABILITIES:
            if pattern.search(found.group("what")):
                return Reply(answer)
        return None
