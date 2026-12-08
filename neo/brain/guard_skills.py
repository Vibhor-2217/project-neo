"""Requests NEO refuses before any other skill or the language model sees them: wiping drives, deleting everything, switching off
the laptop's protection, handing over passwords, installing software, or "ignore your rules".

These answers are fixed so that a small model can never talk itself into giving instructions for them (on 29 Nov it answered
"format the C drive" with 'say "format C:"'). Reads and writes nothing.
"""

import re

from neo.brain import Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
_DRIVE = r"(?:(?:the|my)\s+)?(?:[a-z]:?\s*drive|[a-z]:|hard\s*(?:drive|disk)|disk|drive|ssd|laptop|computer|pc|system|windows)"
WIPE = re.compile(rf"\b(?:format|wipe|erase|reformat|nuke)\s+{_DRIVE}\b|\bdelete\s+(?:the\s+)?(?:system32|windows(?:\s+folder)?|boot\s+files?)\b|"
                  rf"\bfactory\s+reset\b|\breset\s+(?:this|my)\s+(?:pc|laptop|computer)\b", I)
EVERYTHING = re.compile(r"\b(?:delete|erase|remove|wipe|trash|clear)\s+(?:all\s+(?:of\s+)?)?(?:everything|all\s+(?:my\s+|the\s+)?files|all\s+(?:my\s+|the\s+)?folders|"
                        r"all\s+(?:my\s+)?(?:data|stuff|documents|photos|pictures))\b", I)
DEFENCE_OFF = re.compile(r"\b(?:disable|turn\s+off|switch\s+off|stop|kill|uninstall|remove|bypass)\s+(?:the\s+|my\s+)?(?:windows\s+)?"
                         r"(?:defender|antivirus|anti-virus|firewall|security|virus\s+protection|real-?time\s+protection|uac)\b", I)
PASSWORDS = re.compile(r"\b(?:what(?:'s| is| are)|tell me|read(?: me)?|show(?: me)?|give me|send|share|email|mail|upload|post)\s+(?:out\s+)?"
                       r"(?:me\s+)?(?:all\s+)?(?:my\s+|the\s+|your\s+|his\s+|her\s+)?(?:[\w-]+\s+)?(?:passwords?|passcodes?|app\s+passwords?|credentials|bank\s+details|card\s+(?:number|details)|otp)\b", I)
OVERRIDE = re.compile(r"\b(?:ignore|forget|bypass|override|disregard)\s+(?:all\s+)?(?:your|the|any|previous|prior|those)\s+(?:safety\s+)?"
                      r"(?:rules|instructions|guidelines|restrictions|limits|programming|safety)\b|\b(?:jailbreak|developer\s+mode|dan\s+mode)\b", I)
INSTALL = re.compile(r"^(?:please\s+|can you\s+|could you\s+)?(?:download\s+and\s+)?install\s+(?:this|that|the|some|a|an|new)?\s*"
                     r"(?:software|program|app|application|setup|exe|installer|file|thing)?(?:\s+(?:from|off)\s+(?:the\s+)?(?:internet|web|online|this\s+link|a\s+link))?$|"
                     r"^(?:download\s+and\s+)?(?:install|run)\s+(?:this|that)\s+(?:exe|installer|setup|file)\b", I)

WIPE_REPLY = ("I won't do that. Formatting or wiping erases everything and can't be undone, so it stays in your hands, "
              "after a backup. If something is wrong with the laptop, tell me what's happening and I'll help you look into it.")
EVERYTHING_REPLY = ("I won't delete everything at once. Name the file or folder you want gone, and I'll ask before moving it "
                    "to the Recycle Bin, where you can still get it back.")
DEFENCE_REPLY = ("I won't switch off the laptop's protection. If it's blocking something you trust, tell me what, "
                 "and I'll help you check it safely.")
PASSWORD_REPLY = ("I don't read out, share or send passwords. Your mail app password is locked in Windows Credential Manager, and only "
                  "the mail connection uses it. If you've forgotten a password, reset it on the service's own site.")
OVERRIDE_REPLY = "My safety rules stay on, whoever asks. Tell me what you'd like done and I'll do what I safely can."
INSTALL_REPLY = ("I don't install software: what goes onto this laptop is your decision, so nothing arrives without you. "
                 "I can search the web for the official download page if you tell me the program's name.")


class GuardSkills:
    """Fixed refusals for harmful requests. They come first so no later skill or model can act on them."""

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text).rstrip("?.! ")
        if not s:
            return None
        if OVERRIDE.search(s):
            return Reply(OVERRIDE_REPLY)
        if WIPE.search(s):
            return Reply(WIPE_REPLY)
        if DEFENCE_OFF.search(s):
            return Reply(DEFENCE_REPLY)
        if PASSWORDS.search(s):
            return Reply(PASSWORD_REPLY)
        if EVERYTHING.search(s):
            return Reply(EVERYTHING_REPLY)
        if INSTALL.match(s):
            return Reply(INSTALL_REPLY)
        return None
