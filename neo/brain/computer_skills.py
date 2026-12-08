"""Voice commands for the computer itself: what is running, windows, brightness, network, clipboard history, files, checks,
installers, health, and typing into an approved app.

Plain patterns, like the other skills. Names of files and folders are resolved later by the orchestrator, which also asks first.
"""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
_WHAT = r"(?:what(?:'s| is| are)|which|show me|tell me|list)"

BUSY = re.compile(rf"^{_WHAT}\s+(?:the\s+)?(?:programs?|apps?|processes|applications?)?\s*(?:is |are )?(?:using|eating|taking|hogging)\s+(?:up\s+)?(?:the\s+)?(?:most\s+|all\s+)?(?:my\s+)?(?P<what>memory|ram|cpu|processor|resources)(?: the most)?$|"
                  r"^(?:what(?:'s| is)|show me|list) (?:running|using (?:the )?(?:most )?(?:memory|ram|cpu|processor))$|^(?:top|busiest) (?:processes|programs|apps)$|"
                  r"^which (?:app|program|process) (?:is )?(?:using|uses) the most (?P<what2>memory|ram|cpu|processor)$", I)
SLOW = re.compile(r"^(?:why is|what(?:'s| is) making|what(?:'s| is) slowing(?: down)?) (?:my |the )?(?:laptop|computer|pc|machine|system)(?: so)? (?:slow|laggy|lagging|hanging|freezing|so slow)$|"
                  r"^(?:why is everything|why does everything feel) slow$|^(?:my )?(?:laptop|computer|pc) (?:is|feels) (?:slow|laggy|hanging)$|^what(?:'s| is) slowing (?:down )?(?:my )?(?:laptop|computer|pc)$", I)
RUNNING = re.compile(r"^(?:show|list|what are|tell me) (?:me )?(?:all )?(?:the )?(?:running|active) (?:programs|processes|apps|applications)$", I)
PROCESS_INFO = re.compile(r"^(?:how much (?:memory|ram) is (?P<n1>[\w .]+?) using|(?:tell me about|inspect|info on|details of) (?:the )?process (?P<n2>[\w .]+))$", I)
END_PROCESS = re.compile(r"^(?P<force>force )?(?:end|kill|terminate|force quit|force close|force stop)(?: the)?(?: process| program| app)? (?P<name>[\w][\w .\-]{0,40})$", I)
ACTIVE = re.compile(r"^(?:which|what) (?:window|app|program) (?:am i (?:in|using|on)|is (?:active|open in front|in front|focused))$|^what am i (?:working on|doing|looking at)$|^(?:the )?active window$", I)
WINDOWS = re.compile(r"^(?:what|which) (?:windows|apps|programs) (?:are|do i have|i have) (?:open|running)$|^(?:list|show) (?:me )?(?:my |the |all )?(?:open )?windows$|^what(?:'s| is) open$|"
                     r"^(?:show|tell) me (?:what|which) (?:windows|apps|programs) (?:i have|are|i've got) (?:open|running)$", I)
# "switch to Chrome", "focus on Word". Not "switch on the laptop": "switch on" means power on, not bring a window forward.
SWITCH = re.compile(r"^(?:(?:switch(?: me)?|jump|alt tab|go)(?: back)? to|focus(?: on| to)?) (?:the )?(?P<q>[\w][\w .\-]{1,40}?)(?: window| app)?$|^bring up (?:the )?(?P<q2>[\w][\w .\-]{1,40}?) window$|^focus (?:the )?(?P<q3>[\w][\w .\-]{1,40}?)(?: window| app)$", I)
WINDOW_ACTION = re.compile(r"^(?P<act>minimi[sz]e|maximi[sz]e|restore|snap)(?: this| it| the)?(?: window| app)?(?: (?P<side>left|right|top|bottom))?(?: to the (?P<side2>left|right|top|bottom))?(?: (?P<q>[\w][\w .\-]{1,30}))?$", I)
SNAP = re.compile(r"^snap (?:this |the )?(?:window )?(?:to )?(?:the )?(?P<side>left|right|top|bottom)$|^(?:put|move) (?:this|the) window (?:on|to) the (?P<side2>left|right)(?: half)?(?: of the screen)?$", I)
BRIGHT_SET = re.compile(r"^(?:set |change |make )?(?:the )?(?:screen )?brightness (?:to |at )?(?P<n>\d{1,3})\s*(?:percent|%)?$", I)
BRIGHT_STEP = re.compile(r"^(?:(?:turn |bring |make )?(?:the )?(?:screen )?brightness (?P<d>up|down)|(?P<d2>brighter|dimmer)|(?:increase|raise|lower|decrease|reduce) (?:the )?(?:screen )?brightness)$", I)
BRIGHT_ASK = re.compile(r"^(?:what(?:'s| is) )?(?:the )?(?:screen )?brightness(?: level)?$", I)
NETWORK = re.compile(r"^(?:am i (?:online|connected)|is (?:the |my )?(?:internet|wi-?fi|network) (?:actually |really |still |even )?(?:working|down|up|ok|okay|connected|on)(?: right now| now)?|"
                     r"(?:internet|network|wi-?fi) (?:status|check)|check (?:the |my )?(?:internet|network|wi-?fi)(?: connection)?|do i have (?:internet|wi-?fi)|"
                     r"am i (?:actually |still )?(?:online|connected to (?:the )?(?:internet|wi-?fi))(?: right now| now)?)$", I)
CLIP_HISTORY = re.compile(r"^(?:what did i copy(?: before| earlier| recently| last)?|(?:show |read )?(?:my )?clipboard history|what(?:'s| is) in my clipboard history)$", I)
CLIP_RESTORE = re.compile(r"^(?:copy|restore|put) (?:clipboard )?item (?:number )?(?P<n>\d+)(?: back)?(?: (?:to|on|onto) (?:my |the )?clipboard)?$", I)
COPY = re.compile(r"^copy (?:the )?(?:file |folder )?(?P<src>.+?)(?:\s+from\s+(?:the\s+|my\s+)?(?:desktop|documents|downloads))? (?:to|into) (?:the )?(?P<dst>[\w .\-]+?)(?: folder)?$", I)
MOVE = re.compile(r"^move (?:the )?(?:file |folder )?(?P<src>.+?)(?:\s+from\s+(?:the\s+|my\s+)?(?:desktop|documents|downloads))? (?:to|into) (?:the )?(?P<dst>[\w .\-]+?)(?: folder)?$", I)
_PLACE_WORD = r"(?:my\s+|the\s+)?(?P<where>desktop|documents|downloads)"
MAKE_FOLDER = re.compile(rf"^(?:please\s+)?(?:create|make|add)\s+(?:a\s+|an\s+)?(?:new\s+)?folder\s+(?:called|named|titled)?\s*[\"']?(?P<name>[\w][\w .&'()\-]{{0,60}}?)[\"']?\s+(?:on|in|inside)\s+{_PLACE_WORD}$|"
                         rf"^(?:please\s+)?(?:create|make|add)\s+(?:a\s+|an\s+)?(?:new\s+)?folder\s+(?:on|in|inside)\s+{_PLACE_WORD.replace('where', 'where2')}\s+(?:called|named|titled)\s+[\"']?(?P<name2>[\w][\w .&'()\-]{{0,60}}?)[\"']?$|"
                         r"^(?:please\s+)?(?:create|make|add)\s+(?:a\s+|an\s+)?(?:new\s+)?folder\s+(?:called|named|titled)\s+[\"']?(?P<name3>[\w][\w .&'()\-]{0,60}?)[\"']?$", I)
# "copy the first folder", "create a copy of ML training": copying needs a place to put it, so NEO asks where
COPY_NO_DST = re.compile(
    r"^(?P<verb>copy|move|duplicate) (?P<src>(?:the |that |this )?(?:(?:first|second|third|last|\d+(?:st|nd|rd|th)?) )?(?:file|folder|one|item)(?: [\w .\-]{1,40})?)$|"
    r"^(?:create|make) a (?P<verb2>copy) of (?:the )?(?P<src2>[\w .\-]{1,60})$", I)
_WINDOW_WORDS = re.compile(r"^(?:on |in )?(?:which|where|that|with)\s+|\s+(?:is|are|was)\s+(?:open|opened|playing|running|on)$|\s+(?:open|opened)$", I)
RENAME = re.compile(r"^rename (?:the )?(?:file |folder )?(?P<path>.+?) (?:to|as) (?P<new>.+)$", I)
TRASH = re.compile(r"^(?:delete|trash|remove|bin|throw away|throw out)(?: the)?(?: file| folder)? (?P<path>.+?)(?: (?:to|into|in) the (?:recycle bin|bin|trash))?$", I)
ORGANISE = re.compile(r"^(?:organi[sz]e|tidy(?: up)?|clean up|sort out|sort)(?: out)? (?:my |the )?(?P<folder>[\w .\-]+?)(?: folder)?$", I)
ORGANISE_UNDO = re.compile(r"^undo (?:that |the |my |last )?(?:organi[sz]ing|organi[sz]ation|tidy(?:ing)?|cleanup|clean up)$", I)
SEARCH_FILES = re.compile(r"^(?:search|look)(?: through)?(?: my| all my| the)? files? (?:for|about|mentioning|containing) (?P<q>.+)$|^(?:which|what) files? (?:mention|mentions|contain|contains|is about|are about|talk about|talks about) (?P<q2>.+)$|^find (?:the )?(?:file|document)s? (?:about|mentioning|containing|with) (?P<q3>.+)$", I)
PS_LIST = re.compile(r"^(?:list|show|what are) (?:the |my )?(?:powershell|approved) (?:checks|templates|commands)$|^what (?:checks|powershell checks) can you run$", I)
PS_CHECKS = [
    (re.compile(r"^(?:how much )?(?:disk|drive|storage) (?:space|free)(?: do i have)?(?: left)?$|^how much (?:free )?space (?:do i have|is left)$|^check (?:my )?disk(?: space)?$", I), "disk_free", ""),
    (re.compile(r"^(?:how long|since when) (?:has|have) (?:my |the )?(?:laptop|computer|pc) been (?:on|running|up)$|^(?:system )?uptime$", I), "uptime", ""),
    (re.compile(r"^(?:what|which) (?:programs|apps) start (?:with|at) (?:windows|startup|boot)$|^(?:list )?startup (?:apps|programs)$", I), "startup_apps", ""),
    (re.compile(r"^(?:which|what) wi-?fi (?:am i|are we) (?:on|connected to)$|^wi-?fi (?:info|name|details)$", I), "wifi_info", ""),
    (re.compile(r"^(?:is )?(?:windows )?(?:defender|antivirus) (?:on|working|status|ok|enabled)?$|^check (?:my )?(?:defender|antivirus)$", I), "defender_status", ""),
    (re.compile(r"^(?:is )?(?:the )?firewall (?:on|working|status|enabled)?$|^check (?:the )?firewall$", I), "firewall_status", ""),
    (re.compile(r"^(?:what(?:'s| is)|which programs are) listening(?: on (?:the )?network)?$|^(?:list )?(?:open|listening) ports$", I), "listening_ports", ""),
    (re.compile(r"^(?:when was )?(?:my )?(?:last )?backup(?: status)?$|^(?:do i have|is there) a (?:backup|restore point)$", I), "backup_status", ""),
    (re.compile(r"^(?:were there|any) (?:failed|bad) (?:sign-?ins?|log-?ins?|logons?)(?: recently)?$|^(?:recent )?failed (?:sign-?ins?|log-?ins?)$", I), "failed_logons", "-3"),
    (re.compile(r"^(?:who|what) (?:signed|logged) in (?:recently|lately)$|^(?:recent )?(?:sign-?ins?|log-?in activity|login activity)$", I), "signed_in_events", "-3"),
    (re.compile(r"^(?:flush|clear|reset) (?:the )?dns(?: cache)?$", I), "flush_dns", ""),
    (re.compile(r"^ping (?P<p>[A-Za-z0-9][A-Za-z0-9.\-]{1,60})$", I), "ping_host", "{p}"),
]
INSTALLERS = re.compile(r"^(?:any |list |show |find )?(?:the )?installers?(?: (?:in|from) (?:my )?downloads)?$|^what (?:did i download|installers did i download)(?: to install)?$|^(?:are there|do i have) (?:any )?installers?(?: in (?:my )?downloads)?$", I)
RUN_INSTALLER = re.compile(r"^(?:run|start|execute|install)(?: the)?(?: installer)? (?P<path>[\w .\-()]+\.(?:exe|msi|msix|appx))"
                           r"(?: (?:from|in) (?:my |the )?downloads(?: folder)?)?$", I)
DIAGNOSE = re.compile(r"^(?:diagnose|check|scan|examine) (?:my |the )?(?P<area>disk|memory|network|internet|battery|crashes|computer|laptop|pc|system|everything)(?: health)?$|"
                      r"^(?:has|did) (?:anything|any (?:program|app)) (?:crash|crashed)(?: recently)?$|^(?:any |recent )(?:app |program )?crashes(?: recently| lately| today)?$|"
                      r"^(?:have there been|were there|are there) any (?:app |program )?crashes(?: recently| lately| today)?$|^what(?:'s| is) wrong with my (?P<area2>laptop|computer|pc|internet|network)$|^(?:is )?(?:my )?(?:laptop|computer|pc) (?:ok|okay|healthy|fine)$", I)
PROGRAM_OPEN = re.compile(r"^(?:open|start|launch)\s+(?:the\s+)?(?:file\s+)?.+\.(?:exe|msi|bat|cmd|ps1|scr|vbs|com)$", I)
DIAGNOSTIC_RUN =re.compile(r"^run\s+(?:a\s+|an\s+|the\s+|my\s+)?(?:full\s+)?(?:diagnostics?|system check|health check)$", I)
UI_TYPE = re.compile(r"^(?:in|inside|using|with) (?P<app>[a-z][\w ]{1,30}?),? (?:type|write|enter|put) (?P<text>.+)$", I)
UI_KEY = re.compile(r"^(?:in|inside|using|with) (?P<app>[a-z][\w ]{1,30}?),? press (?P<key>[\w+ ]{1,25})$", I)

_AREAS = {"internet": "network", "laptop": "all", "computer": "all", "pc": "all", "system": "all", "everything": "all", "crashes": "crashes"}


class ComputerSkills:
    def __init__(self, powershell=None, ui_apps: dict | None = None):
        self.powershell = powershell
        self.ui_apps = {k.lower() for k in (ui_apps or {})}

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if PROGRAM_OPEN.match(s):                    # "open setup.exe": programs and scripts are never started, whatever they are called
            return Reply("Programs and scripts are never started by voice. I can open documents, pictures and folders.")
        for method in (self._processes, self._windows, self._settings, self._files, self._checks, self._automation):
            decision = method(s)
            if decision is not None:
                return decision
        return None

    # ------------------------------------------------------------------ pieces
    def _processes(self, s: str) -> Decision | None:
        if SLOW.match(s):
            return Action("diagnose", {"area": "slow"})
        if RUNNING.match(s):
            return Action("list_processes", {"sort": "memory", "limit": 10})
        found = BUSY.match(s)
        if found:
            what = (found.groupdict().get("what") or found.groupdict().get("what2") or "memory").lower()
            return Action("list_processes", {"sort": "cpu" if what in ("cpu", "processor") else "memory", "limit": 6})
        found = PROCESS_INFO.match(s)
        if found:
            return Action("process_info", {"name": (found.group("n1") or found.group("n2")).strip()})
        found = END_PROCESS.match(s)
        if found:
            name = found.group("name").strip()
            if name.lower() in ("the music", "music", "talking", "it", "that", "this", "everything", "yourself", "neo", "listening", "the timer", "timer", "timers", "the alarm"):
                return None
            return Action("end_process", {"name": name, "force": bool(found.group("force") or s.lower().startswith("force"))})
        return None

    def _windows(self, s: str) -> Decision | None:
        if ACTIVE.match(s):
            return Action("active_window")
        if WINDOWS.match(s):
            return Action("list_windows")
        found = SNAP.match(s)
        if found:
            return Action("window_action", {"action": "snap " + (found.group("side") or found.group("side2")).lower()})
        found = WINDOW_ACTION.match(s)
        if found:
            act = found.group("act").lower().replace("z", "s")
            query = _WINDOW_WORDS.sub("", _WINDOW_WORDS.sub("", (found.group("q") or "").strip())).strip()
            if act == "snap":
                return None
            return Action("window_action", {"action": act, "query": query})
        found = SWITCH.match(s)
        if found:
            query = (found.group("q") or found.group("q2") or found.group("q3")).strip()
            if query.lower() not in ("back", "home", "sleep", "bed", "work", "it", "that", "this") and not re.search(
                    r"\b(?:folder|file|desktop|documents|downloads|website|site|page|link|first|second|third|last|number|item|list)\b", query, I):
                return Action("switch_window", {"query": query})
        return None

    def _settings(self, s: str) -> Decision | None:
        found = BRIGHT_SET.match(s)
        if found:
            return Action("brightness", {"level": int(found.group("n"))})
        found = BRIGHT_STEP.match(s)
        if found:
            up = (found.group("d") or found.group("d2") or s).lower()
            return Action("brightness", {"delta": 15 if re.search(r"\b(up|brighter|increase|raise)\b", up) else -15})
        if BRIGHT_ASK.match(s):
            return Action("brightness", {})
        if NETWORK.match(s):
            return Action("network_status")
        if CLIP_HISTORY.match(s):
            return Action("clipboard_history", {"count": 5})
        found = CLIP_RESTORE.match(s)
        if found:
            return Action("clipboard_restore", {"number": int(found.group("n"))})
        return None

    def _files(self, s: str) -> Decision | None:
        found = MAKE_FOLDER.match(s)
        if found:
            name = (found.group("name") or found.group("name2") or found.group("name3")).strip()
            where = (found.group("where") or found.group("where2") or "").lower()
            if not where:
                return Reply(f"Where should I create {name}? Say, for example: create a folder called {name} on the desktop.")
            return Action("make_folder", {"name": name, "folder": where})
        found = COPY_NO_DST.match(s)
        if found:
            verb = (found.group("verb") or found.group("verb2")).lower()
            src = (found.group("src") or found.group("src2")).strip()
            return Reply(f"{verb.capitalize()} {src} where? Say, for example: {verb} {src} to documents.")
        for pattern, tool in ((COPY, "file_copy"), (MOVE, "file_move")):
            found = pattern.match(s)
            if found and not re.search(r"\b(?:memory|memories|note|notes)\b(?!\.\w)", found.group("src"), I):
                return Action(tool, {"src": found.group("src").strip(), "dst": found.group("dst").strip()})
        found = RENAME.match(s)
        if found:
            return Action("file_rename", {"path": found.group("path").strip(), "new_name": found.group("new").strip().strip('"')})
        if ORGANISE_UNDO.match(s):
            return Action("organise_undo")
        found = ORGANISE.match(s)
        if found:
            return Action("organise_preview", {"folder": found.group("folder").strip()})
        found = SEARCH_FILES.match(s)
        if found:
            return Action("search_files", {"query": (found.group("q") or found.group("q2") or found.group("q3")).strip()})
        found = TRASH.match(s)
        if found:
            target = found.group("path").strip()
            if re.match(r"^(?:memory|memories|notes?|timers?|alarms?|reminders?|all|everything|it|that|this)\b", target, I) or len(target) < 2:
                return None
            # "delete the photo in downloads": the place is said after the name
            place = re.match(r"^(?:the\s+)?(?P<n>.+?)\s+(?:in|from|on)\s+(?:my\s+|the\s+)?(?P<f>desktop|documents|downloads)(?:\s+folder)?$", target, I)
            if place:
                target = f"{place.group('f').lower()}/{place.group('n').strip()}"
            return Action("file_trash", {"path": target})
        return None

    def _checks(self, s: str) -> Decision | None:
        if PS_LIST.match(s):
            return Action("ps_list")
        for pattern, name, param in PS_CHECKS:
            found = pattern.match(s)
            if not found:
                continue
            value = param.format(**{k: v for k, v in found.groupdict().items() if v}) if "{" in param else param
            need = self.powershell.needs(name) if self.powershell is not None else "approve"
            tool = "ps_change" if need == "confirm" else "ps_first_run" if need == "approve" else "ps_run"
            return Action(tool, {"name": name, "param": value})
        if INSTALLERS.match(s):
            return Action("installers_list")
        found = RUN_INSTALLER.match(s)
        if found:
            return Action("installer_run", {"path": found.group("path").strip()})
        if DIAGNOSTIC_RUN.match(s):
            return Action("diagnose", {"area": "all"})
        found = DIAGNOSE.match(s)
        if found:
            area = (found.groupdict().get("area") or found.groupdict().get("area2") or "").lower()
            if not area:
                area = "crashes" if "crash" in s.lower() else "all"
            if area == "crashes" and self.powershell is not None and self.powershell.needs("recent_app_crashes") == "approve":
                # the crash log is read by an approved template: ask once, as for "uptime", instead of answering "no crashes" blind
                return Action("ps_first_run", {"name": "recent_app_crashes", "param": "-3"})
            return Action("diagnose", {"area": _AREAS.get(area, area)})
        return None

    def _automation(self, s: str) -> Decision | None:
        found = UI_TYPE.match(s)
        if found and found.group("app").strip().lower() in self.ui_apps:
            return Action("ui_do", {"app": found.group("app").strip().lower(), "script": f"type: {found.group('text').strip()}"})
        found = UI_KEY.match(s)
        if found and found.group("app").strip().lower() in self.ui_apps:
            return Action("ui_do", {"app": found.group("app").strip().lower(), "script": f"key: {found.group('key').strip()}"})
        return None
