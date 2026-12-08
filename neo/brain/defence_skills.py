"""Voice commands for security and defence. Specific phrases only."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
URL = r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s]*)?"
PROCESSES = re.compile(r"^(?:scan|check|look) (?:for |my |the )?(?:suspicious|dangerous|malicious|bad) (?:processes|programs|apps|software)(?: (?:on|in) (?:my )?(?:computer|laptop|pc))?$|^(?:is|are) (?:there )?(?:any )?(?:malware|a virus|viruses|something suspicious) (?:running|on my (?:computer|laptop|pc))$|^security (?:check|scan)$", I)
NETWORK = re.compile(r"^(?:check|scan|look at|analy[sz]e) (?:my |the )?(?:network|internet) (?:connections|activity|traffic)(?: for anything (?:odd|unusual|suspicious))?$|^(?:is|are) (?:there )?(?:anything|something) (?:odd|unusual|suspicious) (?:on|in) my network$|^who is my computer talking to$", I)
NETWORK_LEARN = re.compile(r"^(?:learn|remember|treat) (?:what(?:'s| is) |this as )?normal (?:on|for) my network$|^learn what is normal on my network$", I)
INTEGRITY = re.compile(r"^(?:check|verify|scan) (?:the )?(?:file )?integrity$|^(?:has|have) (?:any|my) (?:of my )?(?:files|neo files|neo's files) (?:changed|been changed|been tampered with)$|^check (?:if )?(?:neo|my files) (?:was|were|has been) tampered(?: with)?$", I)
INTEGRITY_BASELINE = re.compile(r"^(?:take|make|set|create|reset) (?:an? |the )?(?:file )?integrity baseline$", I)
URL_CHECK = re.compile(rf"^is (?:this |the )?(?:link|url|website|site|address) (?:safe|legit|a scam|phishing) (?P<u4>{URL})$|^(?:is|check) (?:this |the )?(?:link |url |website |site |address )?(?P<u>{URL}) (?:safe|a scam|phishing|legit|legitimate|dangerous)(?: to open)?$|^(?:is|check) (?:this |the )?(?:link|url|website|site|address) (?P<u2>{URL})(?: safe| a scam| phishing| legit)?$|^(?:check|scan) (?:the )?(?:link|url) (?P<u3>{URL}) for phishing$", I)
MESSAGE = re.compile(r"^(?:is|check) (?:the |this )?(?:e-?mail|message|text|sms|dm)(?: (?:on|in) my clipboard| i (?:just )?copied)? (?:a )?(?:phishing|scam|spam|safe|legit|suspicious|fake)(?: attempt| message)?$|^check (?:the |this )?(?:e-?mail|message)(?: (?:on|in) my clipboard)? for (?:phishing|scams?)$|^is (?:this|that) (?:a )?(?:phishing|scam)(?: attempt)?$", I)
LOGINS = re.compile(r"^(?:check|show|list|review) (?:my |the |recent )?(?:login|sign-?in|logon|session) (?:activity|history|events)(?: (?:for|over|in) (?:the )?(?:last|past) (?P<d>\d+) days?)?$|^who (?:has )?(?:logged|signed) in(?: recently)?$|^(?:has )?anyone (?:else )?(?:logged|signed) in(?: to my (?:computer|laptop|pc))?(?: recently)?$", I)
BACKUPS = re.compile(r"^(?:check|show|what(?:'s| is)) (?:my |the )?backups?(?: status)?$|^(?:am i|are my files) (?:backed up|safe)$|^when (?:was|did) (?:my )?(?:last )?(?:backup|i last back up)$|^how fresh are my backups$", I)
REVIEW = re.compile(r"^(?:review|show|list|what are) (?:your |neo's |my )?(?:permissions|powers|limits)$|^what are you (?:allowed|able) to do$|^what (?:permissions|access) do you have$|^(?:show|review) (?:your )?(?:access|security settings)$", I)
MEMORY = re.compile(r"^is my (?:memory|neo memory|data) encrypted$|^(?:check|show) (?:memory |data )?encryption(?: status)?$", I)
MEMORY_ENCRYPT = re.compile(r"^(?:encrypt|protect|lock) (?:my |neo's |your )?(?:memory|data)(?: files)?(?: at rest)?$|^turn on (?:memory )?encryption$", I)


class DefenceSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if PROCESSES.match(s):
            return Action("sec_processes")
        if NETWORK_LEARN.match(s):
            return Action("sec_network_baseline")
        if NETWORK.match(s):
            return Action("sec_network")
        if INTEGRITY_BASELINE.match(s):
            return Action("sec_integrity_baseline")
        if INTEGRITY.match(s):
            return Action("sec_integrity_check")
        found = URL_CHECK.match(s)
        if found:
            return Action("sec_url_check", {"url": found.group("u") or found.group("u2") or found.group("u3") or found.group("u4")})
        if MESSAGE.match(s):
            return Action("sec_message_check")
        found = LOGINS.match(s)
        if found:
            return Action("sec_logins", {"days": int(found.groupdict().get("d") or 3)})
        if BACKUPS.match(s):
            return Action("sec_backups")
        if REVIEW.match(s):
            return Action("sec_review")
        if MEMORY_ENCRYPT.match(s):
            return Action("sec_memory_encrypt")
        if MEMORY.match(s):
            return Action("sec_memory")
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
