"""Understanding spoken numbers, durations, clock times and arithmetic.

Speech recognition may write "five" or "5", "two and a half minutes" or "2.5 min".
Everything here is plain text processing: no model, no network, instant.
"""

import ast
import math
import re
from datetime import datetime, timedelta

# ---- number words -----------------------------------------------------------

UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
SCALES = {"thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "crore": 10_000_000, "crores": 10_000_000,
          "million": 1_000_000, "billion": 1_000_000_000}
NUMBER_TOKENS = set(UNITS) | set(TENS) | set(SCALES) | {"hundred"}


def _group_value(tokens: list[str]) -> int:
    total = current = 0
    for token in tokens:
        if token in UNITS:
            current += UNITS[token]
        elif token in TENS:
            current += TENS[token]
        elif token == "hundred":
            current = (current or 1) * 100
        elif token in SCALES:
            total += (current or 1) * SCALES[token]
            current = 0
    return total + current


def _joins(previous: str, token: str) -> bool:
    """Do these two number words belong to one number ("twenty five"), or are they two ("seven thirty")?"""
    if previous in TENS and token in UNITS and UNITS[token] < 10:
        return True
    if previous in UNITS or previous in TENS:
        return token == "hundred" or token in SCALES
    if previous == "hundred":
        return token in UNITS or token in TENS or token in SCALES
    if previous in SCALES:
        return token in UNITS or token in TENS or token == "hundred"
    return False


def words_to_digits(text: str) -> str:
    """"twenty five plus two hundred" -> "25 plus 200". Other words are left alone."""
    tokens = re.findall(r"[\w']+|[^\w\s]", text)
    out: list[str] = []
    group: list[str] = []

    def flush() -> None:
        if group:
            out.append(str(_group_value(group)))
            group.clear()

    index = 0
    while index < len(tokens):
        token = tokens[index].lower()
        if token in NUMBER_TOKENS:
            if group and not _joins(group[-1], token):
                flush()
            group.append(token)
        elif (token == "and" and group and group[-1] in ("hundred", *SCALES)
              and index + 1 < len(tokens) and tokens[index + 1].lower() in NUMBER_TOKENS):
            pass  # "one hundred AND twenty": the "and" belongs to the number
        else:
            flush()
            out.append(tokens[index])
        index += 1
    flush()
    return " ".join(out)


# ---- durations and clock times ----------------------------------------------

UNIT_SECONDS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}


def _unit_seconds(unit: str) -> int:
    return UNIT_SECONDS[unit.rstrip("s")] if unit.rstrip("s") in UNIT_SECONDS else UNIT_SECONDS[unit]


_UNIT = r"(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)"


def parse_duration(text: str) -> int | None:
    """"five minutes", "1 hour 30 minutes", "half an hour", "two and a half minutes" -> seconds."""
    t = words_to_digits(text.lower()).replace("-", " ")
    total = 0.0
    found = False

    def take(pattern: str, per_unit) -> None:
        nonlocal t, total, found
        for m in list(re.finditer(pattern, t)):
            total += per_unit(m) * _unit_seconds(m.group("u"))
            found = True
        t = re.sub(pattern, " ", t)

    take(rf"(?P<n>\d+(?:\.\d+)?)\s+(?:and\s+)?a\s+half\s+{_UNIT}\b", lambda m: float(m.group("n")) + 0.5)
    take(rf"\ban?\s+{_UNIT}\s+and\s+a\s+half\b", lambda m: 1.5)
    take(rf"\bhalf\s+(?:an?\s+)?{_UNIT}\b", lambda m: 0.5)
    t = re.sub(r"\band\b", " ", t)
    take(rf"(?P<n>\d+(?:\.\d+)?|an?)\s*{_UNIT}\b", lambda m: 1.0 if m.group("n") in ("a", "an") else float(m.group("n")))
    return int(total) if found and total >= 1 else None


def parse_clock(text: str, now: datetime) -> tuple[int, str] | None:
    """"7 am", "7:30 pm", "19:00", "noon" -> (seconds until the next time it happens, label)."""
    t = re.sub(r"\s*:\s*", ":", words_to_digits(text.lower()).strip())  # "7 : 30" -> "7:30"
    t = re.sub(r"^(?:at\s+)?(\d{1,2})(\d{2})\b(?!\s*(?:minutes?|hours?|seconds?))", r"\1:\2", t)   # "1050", "730": said as a clock, written glued
    if "midnight" in t:
        hour, minute, meridiem = 0, 0, "24"
    elif "noon" in t:
        hour, minute, meridiem = 12, 0, "24"
    else:
        m = re.search(r"\b(\d{1,2})(?::(\d{2})|\s+(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?!\d)", t)
        if not m:
            return None
        hour = int(m.group(1))
        minute = int(m.group(2) or m.group(3) or 0)
        meridiem = (m.group(4) or "").replace(".", "")
        if minute > 59 or hour > 24:
            return None
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0

    def next_delta(h: int) -> float:
        target = now.replace(hour=h % 24, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds()

    if meridiem in ("am", "pm", "24") or hour >= 13 or hour == 0:
        seconds = next_delta(hour)
        shown = hour
    else:
        # "7" with no am/pm: take whichever of 7 am / 7 pm comes next.
        seconds, shown = min((next_delta(hour), hour), (next_delta(hour + 12), hour + 12))
    shown_dt = now.replace(hour=shown % 24, minute=minute)
    label = shown_dt.strftime("%I:%M %p").lstrip("0")
    return int(seconds), label


# ---- spoken arithmetic -------------------------------------------------------

_MATH_PREFIX = re.compile(r"^(?:(?:what(?:'s|s| is| are)|calculate|compute|work out|how much is|tell me|solve|find|the answer to)\s+)+")
_OP_WORDS = (r"\b(?:plus|minus|times|multiplied by|divided by|over|into|power|percent of|squared|cubed|"
             r"square root|modulo|mod)\b")


class _MathError(Exception):
    pass


def _eval(node: ast.AST) -> float:
    """Evaluate only numbers, + - * / ** %, unary minus and sqrt(). Anything else is refused."""
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _eval(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            if abs(right) > 100 or abs(left) > 1e12:
                raise _MathError("too big")
            return float(left) ** right if isinstance(right, float) or right < 0 else left ** int(right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sqrt"
            and len(node.args) == 1 and not node.keywords):
        value = _eval(node.args[0])
        if value < 0:
            raise _MathError("negative root")
        return math.sqrt(value)
    raise _MathError("unsupported")


def format_number(value: float) -> str:
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        value = int(value)
    if isinstance(value, int):
        return f"{value:,}" if abs(value) >= 10_000 else str(value)
    return f"{value:.6f}".rstrip("0").rstrip(".")


def evaluate_spoken_math(text: str) -> str | None:
    """Answer "what is 12 times 7" with "84". Returns None if the sentence is not arithmetic."""
    t = text.lower().strip().rstrip("?.!").strip()
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)                 # "15% of 200", as speech recognition writes it
    t = _MATH_PREFIX.sub("", t)
    t = re.sub(r"\b(?:equals?|equal to|is)\s*$", "", t).strip()
    t = words_to_digits(t)
    if not re.search(r"\d", t):
        return None
    if not (re.search(_OP_WORDS, t) or re.search(r"(?<=\d)\s*[+\-*/^x]\s*(?=\d)", t)):
        return None

    expr = t
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*percent of\s*(\d+(?:\.\d+)?)", r"(\1/100*\2)", expr)
    expr = re.sub(r"square root of\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", expr)
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*squared", r"(\1**2)", expr)
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*cubed", r"(\1**3)", expr)
    for pattern, symbol in (
        (r"\bto the power of\b|\braised to\b|\bpower\b|\^", "**"),
        (r"\bmultiplied by\b|\btimes\b|\binto\b|(?<=\d)\s*x\s*(?=\d)", "*"),
        (r"\bdivided by\b|\bover\b", "/"),
        (r"\bplus\b", "+"),
        (r"\bminus\b", "-"),
        (r"\bmodulo\b|\bmod\b", "%"),
    ):
        expr = re.sub(pattern, f" {symbol} ", expr)
    expr = expr.replace(",", "")
    if re.search(r"[a-z]", expr.replace("sqrt", "")):
        return None  # leftover words: this is not a clean calculation
    try:
        value = _eval(ast.parse(expr.strip(), mode="eval"))
    except ZeroDivisionError:
        return "You can't divide by zero."
    except (SyntaxError, _MathError, OverflowError, ValueError, RecursionError):
        return None
    return format_number(value)
