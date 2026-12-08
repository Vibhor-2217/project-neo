"""Voice commands for maths, units, circuits and control basics. Only clear forms are matched; plain arithmetic is handled by the older calculator skill."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.science.calc import unit_key
from neo.spoken import words_to_digits
from neo.tools import Tool

I = re.IGNORECASE
NUM = r"-?\d+(?:\.\d+)?(?:e-?\d+)?"
CALC = re.compile(r"^(?:calculate|compute|evaluate|simplify) (?P<e>.{2,150})$", I)
SOLVE = re.compile(r"^solve (?P<e>[^=]{1,80}=[^=]{1,80})(?: for (?P<v>[a-z]))?$", I)
DERIVE = re.compile(r"^(?:differentiate|derivative of|derive) (?P<e>.{2,100})(?: with respect to (?P<v>[a-z]))?$", I)
INTEGRATE = re.compile(r"^(?:integrate|integral of) (?P<e>.{2,100})(?: with respect to (?P<v>[a-z]))?$", I)
CONVERT = re.compile(rf"^convert (?P<n>{NUM}) (?P<a>[a-z]{{1,9}}) (?:to|into) (?P<b>[a-z]{{1,9}})$", I)
# "convert 5 kilometres to miles", "what is 30 degrees celsius in fahrenheit", "how many grams in 2 pounds", "10 km in miles"
_U = r"[a-z°/][a-z°/ ]{0,24}?"
CONVERT_LOOSE = [
    re.compile(rf"^(?:convert|change) (?P<n>{NUM}) ?(?P<a>{_U}) (?:to|into|in) (?P<b>{_U})$", I),
    re.compile(rf"^(?:what(?:'s| is| are)|how much is|how many is|how much are) (?P<n>{NUM}) ?(?P<a>{_U}) (?:in|to|into|as) (?P<b>{_U})$", I),
    re.compile(rf"^how (?:many|much) (?P<b>{_U}) (?:are |is )?(?:there )?(?:in|is|are) (?P<n>{NUM}) ?(?P<a>{_U})$", I),
    re.compile(rf"^(?P<n>{NUM}) ?(?P<a>{_U}) (?:in|to|into) (?P<b>{_U})$", I),
]
RESISTORS = re.compile(rf"^(?:total )?resistance of (?P<v>(?:{NUM}(?:,? (?:and )?)?)+?)\s*(?:ohms? )?(?:resistors )?in (?P<m>series|parallel)$", I)
DIVIDER = re.compile(rf"^voltage divider (?:with )?(?P<vin>{NUM}) volts? (?:and )?(?P<r1>{NUM}) (?:and )?(?P<r2>{NUM}) ohms?$", I)
RC = re.compile(rf"^rc (?:circuit )?(?:with )?(?P<r>{NUM}) ohms? (?:and )?(?P<c>{NUM}) farads?$", I)
OHM = re.compile(rf"^ohm'?s law (?:for )?(?P<a>{NUM}) (?P<au>volts?|amps?|ohms?) (?:and )?(?P<b>{NUM}) (?P<bu>volts?|amps?|ohms?)$", I)
POLES = re.compile(rf"^(?:poles|stability) of (?:the )?(?:transfer function )?(?P<n>(?:{NUM} ?)+) over (?P<d>(?:{NUM} ?)+)$", I)
STEP = re.compile(rf"^step response of (?:the )?(?:transfer function )?(?P<n>(?:{NUM} ?)+) over (?P<d>(?:{NUM} ?)+)$", I)


def _formula(text: str) -> bool:
    """Looks like maths, not like a sentence."""
    return bool(re.search(r"[\d^*/+()]|\b[a-z]\b", text.lower())) and not re.search(r"[a-z]{4,}\s+[a-z]{4,}", text.lower())


class ScienceSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        raw = re.sub(r"\s+", " ", text.strip()).rstrip(".!?")
        s = clean_sentence(text)
        if not s:
            return None
        f = SOLVE.match(raw)
        if f:
            return Action("sci_solve", {"equation": f.group("e"), "variable": f.group("v") or ""})
        for pattern, tool in ((DERIVE, "sci_derive"), (INTEGRATE, "sci_integrate")):
            f = pattern.match(raw)
            if f and _formula(f.group("e")):
                return Action(tool, {"expression": f.group("e").strip(), "variable": f.group("v") or "x"})
        f = CONVERT.match(s)
        if f:
            return Action("sci_convert", {"value": float(f.group("n")), "from_unit": f.group("a"), "to_unit": f.group("b")})
        spoken = words_to_digits(s.lower().rstrip("?"))
        for pattern in CONVERT_LOOSE:
            f = pattern.match(spoken)
            if f and unit_key(f.group("a")) and unit_key(f.group("b")):        # both must be units NEO knows, or it is not a conversion
                return Action("sci_convert", {"value": float(f.group("n")), "from_unit": f.group("a").strip(), "to_unit": f.group("b").strip()})
        f = RESISTORS.match(s.replace(" and ", " "))
        if f:
            return Action("circuit_resistors", {"values": f.group("v"), "mode": f.group("m").lower()})
        f = DIVIDER.match(s)
        if f:
            return Action("circuit_divider", {"vin": float(f.group("vin")), "r1": float(f.group("r1")), "r2": float(f.group("r2"))})
        f = RC.match(s)
        if f:
            return Action("circuit_rc", {"r": float(f.group("r")), "c": float(f.group("c"))})
        f = OHM.match(s)
        if f:
            args = {}
            for n, unit in ((f.group("a"), f.group("au")), (f.group("b"), f.group("bu"))):
                args[{"v": "volts", "a": "amps", "o": "ohms"}[unit[0].lower()]] = float(n)
            return Action("circuit_ohm", args) if len(args) == 2 else None
        for pattern, tool in ((STEP, "control_step"), (POLES, "control_poles")):
            f = pattern.match(s)
            if f:
                return Action(tool, {"num": f.group("n").strip(), "den": f.group("d").strip()})
        f = CALC.match(raw)
        if f and re.search(r"[\d()^*/+x]", f.group("e")) and not re.search(r"[a-z]{4,}\s+[a-z]{4,}", f.group("e").lower()):
            return Action("sci_calc", {"expression": f.group("e").strip()})
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
