"""Keeping the language model honest about the computer.

The chat model cannot see the screen, the files, the volume, the battery, email or the network, and it runs no tools. So any sentence
it writes that says NEO *did*, *checked* or *can see* something on the computer, states a fact about the machine ("your volume is now
at 20%", "Chrome is still open", "the text file on your desktop is named example.txt"), or recalls an event that never happened
("you asked me to open a malicious website") cannot be true, and is removed before the user hears it.

This is a positive rule (what the model may not say), not a list of known bad replies, and it only applies to replies the model
wrote. Answers that come from NEO's own skills and tools are not touched.

Reads: the reply text. Writes: nothing (the orchestrator logs what was removed).
"""

import re

I = re.IGNORECASE

# Things on this computer the model cannot see.
_MACHINE = (r"(?:volume|sound|audio|battery|charge|charger|laptop|computer|pc|system|machine|screen|display|desktop|folders?|files?|"
            r"documents?|downloads|window|tabs?|browser|chrome|edge|firefox|notepad|calculator|apps?|programs?|e-?mails?|inbox|mail|"
            r"notifications?|calendar|schedule|updates?|internet|wi-?fi|network|connection|timers?|reminders?|notes?|clipboard|camera|"
            r"microphone|mic|drive|disk|storage|memory|cpu|processor|fan|video|song|music|playback|track|stream)")

# 1. NEO claims an action, a check, or seeing something: "I've reduced", "I'm expanding", "I did open", "I can see that".
_ACTION = re.compile(
    r"\bi(?:'ve| have| just| already| also)?\s+(?:now\s+|just\s+|already\s+)?"
    r"(?:opened|closed|checked|set|adjusted|reduced|lowered|raised|increased|turned (?:up|down|on|off)|muted|unmuted|expanded|"
    r"organi[sz]ed|updated|scanned|cleaned|looked at|taken a (?:look|glance)|accessed|deleted|removed|saved|sent|moved|copied|"
    r"started|launched|installed|helped you (?:organi[sz]e|set up|clean|sort)|made sure|kept an eye|been keeping an eye|"
    r"been (?:running|monitoring|watching|checking)|monitored|located|played|paused|switched|fixed|backed up|downloaded|"
    r"uploaded|refused|blocked)\b"
    r"|\bi(?:'m| am)\s+(?:now\s+|just\s+)?(?:expanding|opening|closing|checking|adjusting|reducing|lowering|raising|scanning|"
    r"organi[sz]ing|monitoring|keeping an eye|playing|reading your|looking at your|searching your|scrolling|clicking|typing|setting|"
    r"starting|launching|turning|muting|pausing|skipping|selecting|going to (?:scroll|click|play|open|set|turn|start))\b"
    # a bare "Done." or a stage direction ("*pause*"): an action report with nothing behind it
    r"|^\s*(?:\*[^*]{1,30}\*\s*)?(?:done|all done|finished|there you go|there you are|ok(?:ay)?,? done)[.!]?\s*$"
    r"|\bthere(?:'s| is| are) (?:a |an |\d+ |one |no )?(?:reminders?|timers?|alarms?|meetings?|events?|tasks?) (?:set|scheduled|due|running|waiting|on)\b"
    r"|\bi did (?:open|close|check|set|change|turn|save|delete|start)\b"
    r"|\bi(?:'ll| will)\s+(?:now\s+|go ahead and\s+|just\s+)?(?:do that|do it|open|close|delete|remove|move|copy|rename|send|install|shut|check|"
    r"set|turn|reduce|lower|raise|increase|mute|unmute|expand|start|launch|play|pause|scan|clean|organi[sz]e|update|download|"
    r"read|look|find|search|stand down|go quiet|stop|see what|get|fetch|remind|save|note|write)\b"
    r"|\bi (?:can )?see (?:that |your |the |it'?s |there'?s |a |an )"
    r"|\bi(?:'ve| have)?\s+(?:got|found)\s+(?:your|a|the)\s+(?:report|file|draft|document|e-?mail|notes?|folder|resume)\b"
    r"|\bi\s+couldn'?t\s+read\s+(?:its|the)\s+content\b"
    r"|\bi(?:'m| am) (?:not )?(?:currently |now )?(?:connected|disconnected|offline|online)\b"
    # promising to act right now, in a chat where it runs nothing: "Let me do that for you", "Let me check your files"
    r"|\blet me (?:do that|do it|check|open|list|look|scan|read|find|search|set|turn|change|close|take care of|see what|see if|"
    r"get|fetch|pull up|start)\b", I)

# 4. Quoting what a file, page or line says, which the chat model cannot have read: "The first line of audit.jsonl says ..."
_QUOTE = re.compile(r"\b(?:the\s+)?(?:first|last|next|second|top)?\s*(?:line|lines|page|paragraph|entry|file|document|log)\b"
                    r"[^.?!]{0,60}\b(?:says|reads|contains|shows|starts with)\b"
                    r"|\b(?:the|this|that|your)\s+(?:video|screen|window|tab|monitor)\b[^.?!]{0,20}\b(?:shows|is showing|displays|is displaying)\b"
                    r"|\b[\w\-]+\.(?:txt|jsonl?|log|csv|md|pdf|docx?)\b[^.?!]{0,40}\b(?:says|reads|contains|shows|starts with)\b", I)

# File names the model cannot know: two or more in one reply ("File1.txt File2.txt"), unless NEO's record has them.
_FILE_NAME = re.compile(r"\b[\w\-]+\.(?:txt|pdf|docx?|xlsx?|pptx?|csv|md|png|jpe?g|gif|mp3|mp4|py|json|zip)\b", I)

# 2. A fact about the machine's current state: "Your volume is now at 20%", "Chrome is still open", "the first folder is empty".
_SUBJECT = re.compile(rf"\b(?:your|the|my|this|that|its|chrome|edge|notepad)\b(?:\s+[\w'\".\-]+){{0,3}}?\s+{_MACHINE}\b"
                      rf"|\b(?:chrome|edge|notepad)\b|^\s*{_MACHINE}\b", I)
_STATE = re.compile(
    r"\b(?:is|are|was|were|has|have|has been|have been|seems?|looks?|appears?)\b[^.?!]{0,50}?"
    r"(?:\b(?:now|currently|still|already|running|open|opened|closed|ended|finished|stopped|paused|empty|full|connected|disconnected|offline|online|up to date|"
    r"charged|charging|named|called|contains?|dormant|asleep|muted|unmuted|clean|smoothly|due|waiting|set (?:to|for)|at \d|"
    r"reduced|increased|adjusted|lowered|raised|fine|ok(?:ay)?|good to go|all set|titled|playing)\b|\d+\s?(?:%|percent))", I)
_LEVEL = re.compile(rf"\b{_MACHINE}\b[^.?!]{{0,40}}\b(?:at|to|by)\s+\d+\s?(?:%|percent)", I)
# "It's empty right now", "it's still running in the background": a state said about something on the computer by pronoun.
_PRONOUN_STATE = re.compile(
    r"\b(?:it|they)(?:'s|'re| is| are| was| were)\s+(?:now |still |currently |already |right now )?(?:empty|full|open|opened|closed|"
    r"running|connected|disconnected|offline|online|muted|unmuted|charging|charged|dormant|asleep|up to date|"
    r"in (?:the )?(?:background|taskbar))\b", I)
# "Everything seems to be running smoothly", "No errors have been detected": the health of the machine, which only a tool can know.
_HEALTH = re.compile(
    r"\b(?:everything|all systems?|all)\b[^.?!]{0,25}\b(?:running|working|functioning|operating)\b"
    r"|\bno (?:errors?|issues?|problems?|alerts?|threats?)\b[^.?!]{0,25}\b(?:detected|found|reported)\b", I)

# 3. Events that NEO has no record of: notifications that arrived, work "we" did, things the user "asked" it to do.
_EVENT = re.compile(
    r"\byou(?:'ve| have) (?:got |received )?(?:a few |some |\d+ |new |several |unread )*(?:notifications?|e-?mails?|messages?|updates?|alerts?)\b"
    r"|\bwe(?:'ve| have) been working on\b|\byou asked me to (?:open|access|run|delete|install|share|close|download|send|visit)\b"
    r"|\bi refused\b|\bwhile you (?:slept|were (?:asleep|away|sleeping))\b", I)

FALLBACK = "I haven't done anything on your computer for that, and I can't check it from here, so I won't guess."
# "Say: what's my battery level, and I'll read it for you": words to say, with what will happen then. Not a claim.
_INSTRUCTION = re.compile(r"^\s*(?:just\s+|you can\s+|simply\s+|then\s+)?say\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def why_untrue(sentence: str, action_backed: bool = False) -> str:
    """The reason this sentence cannot be true coming from the chat model, or "" if it is fine. `action_backed`: NEO's record shows
    the action it mentions, so only the other checks (state now, events) apply."""
    s = sentence.replace("’", "'").replace("‘", "'")
    if _ACTION.search(s) and not action_backed and not _INSTRUCTION.match(s):
        return "claims an action or a check"
    if _QUOTE.search(s):
        return "quotes a file it has not read"
    if _EVENT.search(s):
        return "recalls an event with no record"
    if _LEVEL.search(s):
        return "states a level on the machine"
    if (_SUBJECT.search(s) and _STATE.search(s)) or _PRONOUN_STATE.search(s) or _HEALTH.search(s):
        return "states a fact about the machine"
    return ""


def backed_by_record(sentence: str, known_names) -> bool:
    """An action claim that names something NEO really acted on this session ("I opened PROJECT NEO earlier") is true."""
    low = sentence.lower()
    return any(len(name) >= 3 and name in low for name in known_names or ())


def review(reply: str, known_names=None) -> tuple[str, list[tuple[str, str]]]:
    """(the reply to use, [(removed sentence, reason)]). Sentences that cannot be true are removed. If nothing useful is left (nothing,
    or only questions and offers built on what was removed), the honest fallback is used. `known_names` are the things NEO's session
    record says it acted on: an action claim about one of them is kept (a claim about the machine's state now is still removed)."""
    kept, removed = [], []
    known = {n.lower() for n in (known_names or ())}
    unknown_files = {f.lower() for f in _FILE_NAME.findall(reply)} - known
    if len(unknown_files) >= 2:
        # a list of file names NEO never saw this session: made up (the model cannot see the computer)
        return FALLBACK, [(reply, "names files NEO has no record of")]
    for sentence in _sentences(reply):
        reason = why_untrue(sentence)
        if reason == "claims an action or a check" and backed_by_record(sentence, known_names):
            reason = why_untrue(sentence, action_backed=True)
        if reason:
            removed.append((sentence, reason))
        else:
            kept.append(sentence)
    if not removed:
        return reply, []
    if not kept or all(s.rstrip().endswith("?") for s in kept):
        return FALLBACK, removed
    return " ".join(kept), removed
