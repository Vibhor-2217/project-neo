"""Asking instead of guessing.

When NEO cannot tell what you want, it says what it did understand and asks one short question. It never invents a
folder, and it says plainly when something is beyond what it can do.
"""

import re

from neo.understanding.dialog import Clarification

_CANNOT = {
    "email": "I can't read or send mail from your account, but I can write a draft: say, draft an email to Priya about the meeting.",
    "mail": "I can't read or send mail from your account, but I can write a draft: say, draft an email to Priya about the meeting.",
    "message": "I can't send messages yet. I can open WhatsApp on the web for you, or draft the message: say, draft a message to Priya about dinner.",
    "text": "I can't send messages yet. I can open WhatsApp on the web for you.",
    "call": "I can't make calls yet.",
    "send": "I can't send things yet. I can open the website for you.",
    "write": "Tell me what to write and what it's about, like: write a poem about the monsoon, or: write a leave letter to my manager.",
    "draft": "Tell me what to draft, like: draft an email to Priya about the meeting, or: draft a speech for the farewell.",
    "play": "Tell me what to play, like: play some relaxing music, or: play the Doomsday trailer. I'll find it on YouTube and start it.",
    "buy": "I can't buy things or pay for you. I can help you choose, or keep it on your list: say, add a task buy a gift for mom.",
    "pay": "I can't make payments. I can remind you: say, remind me to pay the electricity bill tomorrow at 10.",
    "delete": "Tell me what to delete and where, like: delete report.pdf from downloads. It goes to the Recycle Bin, and I ask first.",
    "install": "Tell me the installer's file name, like: run setup.exe from downloads. I'll ask you to confirm first.",
    "download": "Open the web page first, then say download and the link's text. I'll ask before saving it.",
}


def clarifying_question(verb: str, obj: str, kind: str) -> tuple[str, Clarification | None]:
    """(what to say, the state to remember if an answer is expected)."""
    verb = (verb or "").lower()
    obj = (obj or "").strip()
    if verb in _CANNOT:
        return _CANNOT[verb], None
    if verb in ("open", "launch", "start", "go", "show", "read", "list", "close", "find", "get", "bring", "fetch") and obj:
        shown = re.sub(r"^(?:the|my|a|an)\s+", "", obj)
        if re.match(r"^[a-z]:\\", shown, re.I):          # a drive path that does not exist (an existing one goes to the tools)
            return f"I can't find {shown} on this laptop. Check the path, or say list the c drive to look around.", None
        return (f"I couldn't find anything called '{shown}'. Is it a file, a folder, an app or a website? "
                "Tell me which, or say its exact name.", Clarification(obj=shown, verb=verb))
    if verb and obj:
        return (f"I'm not sure how to {verb} that yet. Could you tell me what you're trying to get done? I might help another way.", None)
    if verb:
        return (f"{verb.capitalize()} what? Tell me the name, or tell me what you're trying to do.", None)
    return "I didn't quite get that. Could you say it another way, or tell me what you'd like to get done?", None


def answer_to_clarification(text: str, pending: Clarification) -> str | None:
    """The command to run for the user's answer ("a folder", "website"), or None if the answer was something else."""
    low = re.sub(r"[^a-z ]", " ", text.lower())
    low = " ".join(low.split())
    obj = pending.obj
    if re.search(r"\b(?:file|document|pdf|folder|directory)\b", low):
        return f"find {obj}"
    if re.search(r"\b(?:website|site|web|internet|online|google|search)\b", low):
        return f"search the web for {obj}"
    if re.search(r"\b(?:app|application|program)\b", low):
        return f"open {obj}"
    return None
