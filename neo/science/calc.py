"""Maths, units, circuits and control basics. Expressions are parsed by a restricted parser (an allow-list of names, no attribute access, no
huge powers, a time limit), because sympy's usual parsing would run whatever Python text it is given."""

import math
import re
import threading

import numpy as np
import sympy as sp
from sympy.parsing.sympy_parser import convert_xor, implicit_multiplication_application, parse_expr, standard_transformations
from sympy.physics import units as u

MAX_LEN = 200
TIME_LIMIT_S = 6.0
FUNCTIONS = {"sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
             "exp": sp.exp, "log": sp.log, "ln": sp.log, "sqrt": sp.sqrt, "abs": sp.Abs, "factorial": sp.factorial, "floor": sp.floor, "ceiling": sp.ceiling}
CONSTANTS = {"pi": sp.pi, "e": sp.E, "oo": sp.oo, "inf": sp.oo}
TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)


class ScienceError(Exception):
    """A readable reason a calculation was refused or failed."""


def _run_limited(fn):
    box: dict = {}

    def work():
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(TIME_LIMIT_S)
    if t.is_alive():
        raise ScienceError("that took too long, so I stopped")
    if "error" in box:
        if isinstance(box["error"], ScienceError):
            raise box["error"]
        raise ScienceError(f"I couldn't work that out ({str(box['error'])[:80]})")
    return box["value"]


def parse(text: str):
    text = (text or "").strip().replace("×", "*").replace("÷", "/").replace("²", "**2").replace("³", "**3")
    if not text or len(text) > MAX_LEN:
        raise ScienceError("give me an expression up to 200 characters")
    if re.search(r"[\[\]{}_;:'\"`\\@#$&|~!=<>]|__|\.\s*[A-Za-z_]", text.replace("==", "")):
        raise ScienceError("that contains characters I do not accept in a formula")
    powered = text.replace("^", "**")
    if (re.search(r"\*\*\s*\(?\s*-?\d{4,}", powered) or len(re.findall(r"\*\*", powered)) > 4 or re.search(r"\*\*\s*\(?[^+\-*/]*\*\*", powered)
            or re.search(r"\d{4,}\s*\*\*", powered) or ("factorial" in powered and re.search(r"\d{4,}", powered))):
        raise ScienceError("those powers or numbers are too large")
    names = set(re.findall(r"[A-Za-z_]\w*", text))
    bad = [n for n in names if n not in FUNCTIONS and n not in CONSTANTS and len(n) > 2]
    if bad:
        raise ScienceError(f"I do not know the word {bad[0]}")
    local = {**FUNCTIONS, **CONSTANTS, **{n: sp.Symbol(n) for n in names if n not in FUNCTIONS and n not in CONSTANTS}}
    return _run_limited(lambda: parse_expr(text.replace("^", "**"), local_dict=local, global_dict={"Integer": sp.Integer, "Float": sp.Float, "Rational": sp.Rational, "Symbol": sp.Symbol},
                                           transformations=TRANSFORMS, evaluate=True))


def _fmt(value) -> str:
    try:
        if value.free_symbols:
            return str(sp.simplify(value))
        exact, approx = sp.nsimplify(value) if value.is_number else value, sp.N(value, 8)
        return f"{exact}" if (str(exact) == str(approx) or exact.is_Integer) else f"{exact} (about {approx})"
    except Exception:
        return str(value)


def calc(expression: str) -> str:
    return _fmt(_run_limited(lambda: parse(expression)))


def solve(equation: str, variable: str = "") -> str:
    left, _, right = equation.partition("=")
    expr = parse(left) - (parse(right) if right else 0)
    symbols = sorted(expr.free_symbols, key=str)
    if not symbols:
        raise ScienceError("there is no unknown to solve for")
    var = next((s for s in symbols if str(s) == variable), None) if variable else symbols[0]
    if var is None:
        raise ScienceError(f"there is no {variable} in that equation")
    answers = _run_limited(lambda: sp.solve(expr, var))
    return f"{var} = " + (", ".join(_fmt(a) for a in answers) if answers else "no solution")


def derive(expression: str, variable: str = "x") -> str:
    return _fmt(_run_limited(lambda: sp.diff(parse(expression), sp.Symbol(variable))))


def integrate(expression: str, variable: str = "x") -> str:
    return _fmt(_run_limited(lambda: sp.integrate(parse(expression), sp.Symbol(variable)))) + " + C"


# ---- units --------------------------------------------------------------------------------------------------------------------------------

UNIT_NAMES = {"m": u.meter, "meter": u.meter, "metre": u.meter, "km": 1000 * u.meter, "cm": u.meter / 100, "mm": u.meter / 1000, "mile": u.mile, "miles": u.mile, "ft": u.foot, "feet": u.foot,
              "inch": u.inch, "inches": u.inch, "kg": 1000 * u.gram, "g": u.gram, "lb": u.pound, "pounds": u.pound, "s": u.second, "sec": u.second, "min": u.minute, "minutes": u.minute,
              "h": u.hour, "hour": u.hour, "hours": u.hour, "ms": u.second / 1000, "hz": u.hertz, "khz": 1000 * u.hertz, "mhz": 10**6 * u.hertz, "ghz": 10**9 * u.hertz, "n": u.newton, "newton": u.newton,
              "j": u.joule, "joule": u.joule, "kj": 1000 * u.joule, "w": u.watt, "watt": u.watt, "kw": 1000 * u.watt, "pa": u.pascal, "kpa": 1000 * u.pascal, "bar": u.bar, "v": u.volt, "volt": u.volt,
              "mv": u.volt / 1000, "a": u.ampere, "amp": u.ampere, "ma": u.ampere / 1000, "ohm": u.ohm, "kohm": 1000 * u.ohm, "f": u.farad, "uf": u.farad / 10**6, "nf": u.farad / 10**9, "pf": u.farad / 10**12,
              "l": u.liter, "ml": u.liter / 1000, "kmh": 1000 * u.meter / u.hour, "mph": u.mile / u.hour, "ms-1": u.meter / u.second}
# Spoken names for the same units, and a few everyday ones ("how many cups...", "a stone"), so "convert 5 kilometres to miles" works.
_US_GALLON = 3.785411784 * u.liter
UNIT_NAMES.update({
    "meters": u.meter, "metres": u.meter, "kilometer": 1000 * u.meter, "kilometers": 1000 * u.meter, "kilometre": 1000 * u.meter,
    "kilometres": 1000 * u.meter, "centimeter": u.meter / 100, "centimeters": u.meter / 100, "centimetre": u.meter / 100,
    "centimetres": u.meter / 100, "millimeter": u.meter / 1000, "millimeters": u.meter / 1000, "millimetre": u.meter / 1000,
    "millimetres": u.meter / 1000, "foot": u.foot, "yard": u.yard, "yards": u.yard, "yd": u.yard, "mi": u.mile,
    "gram": u.gram, "grams": u.gram, "kilogram": 1000 * u.gram, "kilograms": 1000 * u.gram, "kilo": 1000 * u.gram, "kilos": 1000 * u.gram,
    "pound": u.pound, "lbs": u.pound, "ounce": u.pound / 16, "ounces": u.pound / 16, "oz": u.pound / 16, "stone": 14 * u.pound,
    "tonne": 10**6 * u.gram, "tonnes": 10**6 * u.gram, "ton": 10**6 * u.gram, "tons": 10**6 * u.gram,
    "liter": u.liter, "liters": u.liter, "litre": u.liter, "litres": u.liter, "milliliter": u.liter / 1000, "milliliters": u.liter / 1000,
    "millilitre": u.liter / 1000, "millilitres": u.liter / 1000, "gallon": _US_GALLON, "gallons": _US_GALLON, "cup": u.liter * 0.2365882365,
    "cups": u.liter * 0.2365882365, "teaspoon": u.liter * 0.00492892159375, "teaspoons": u.liter * 0.00492892159375,
    "tablespoon": u.liter * 0.01478676478125, "tablespoons": u.liter * 0.01478676478125,
    "second": u.second, "seconds": u.second, "minute": u.minute, "mins": u.minute, "hr": u.hour, "hrs": u.hour,
    "day": 24 * u.hour, "days": 24 * u.hour, "week": 168 * u.hour, "weeks": 168 * u.hour,
    "kph": 1000 * u.meter / u.hour, "kmph": 1000 * u.meter / u.hour, "km/h": 1000 * u.meter / u.hour, "m/s": u.meter / u.second,
    "knot": 1852 * u.meter / u.hour, "knots": 1852 * u.meter / u.hour,
    "acre": 4046.8564224 * u.meter ** 2, "acres": 4046.8564224 * u.meter ** 2, "hectare": 10**4 * u.meter ** 2, "hectares": 10**4 * u.meter ** 2,
    "watts": u.watt, "kilowatt": 1000 * u.watt, "kilowatts": 1000 * u.watt, "joules": u.joule, "calorie": 4.184 * u.joule,
    "calories": 4.184 * u.joule, "kcal": 4184 * u.joule, "kilocalories": 4184 * u.joule,
})
# Multi-word names, said or written: "kilometres per hour", "square metres", "fluid ounces" (resolved before the lookup)
UNIT_PHRASES = {"kilometers per hour": "kmh", "kilometres per hour": "kmh", "km per hour": "kmh", "miles per hour": "mph",
                "meters per second": "m/s", "metres per second": "m/s", "square meters": "sqm", "square metres": "sqm",
                "square meter": "sqm", "square metre": "sqm", "square feet": "sqft", "square foot": "sqft"}
UNIT_NAMES.update({"sqm": u.meter ** 2, "sqft": u.foot ** 2})
TEMPS = {"c", "f", "k", "celsius", "fahrenheit", "kelvin", "centigrade"}


def unit_key(name: str) -> str:
    """"Degrees Celsius" -> "celsius", "kilometres per hour" -> "kmh"; "" when it is not a unit NEO knows."""
    s = " ".join(name.lower().replace("°", " ").replace("degrees", " ").replace("degree", " ").split()).rstrip(".")
    s = UNIT_PHRASES.get(s, s).replace("centigrade", "celsius")
    return s if s in UNIT_NAMES or s in TEMPS else ""


def convert(value: float, source: str, target: str) -> str:
    s, t = unit_key(source) or source.lower().strip().rstrip("."), unit_key(target) or target.lower().strip().rstrip(".")
    if s in TEMPS and t in TEMPS:
        k = {"c": lambda v: v + 273.15, "celsius": lambda v: v + 273.15, "f": lambda v: (v - 32) * 5 / 9 + 273.15, "fahrenheit": lambda v: (v - 32) * 5 / 9 + 273.15,
             "k": lambda v: v, "kelvin": lambda v: v}[s](float(value))
        out = {"c": k - 273.15, "celsius": k - 273.15, "f": (k - 273.15) * 9 / 5 + 32, "fahrenheit": (k - 273.15) * 9 / 5 + 32, "k": k, "kelvin": k}[t]
        return f"{value:g} {source} = {out:.5g} {target}"
    if s not in UNIT_NAMES or t not in UNIT_NAMES:
        raise ScienceError(f"I do not know the unit {source if s not in UNIT_NAMES else target}")
    try:
        ratio = sp.simplify(u.convert_to(UNIT_NAMES[s], UNIT_NAMES[t]) / UNIT_NAMES[t])
    except Exception as exc:
        raise ScienceError(f"{source} cannot be converted to {target}") from exc
    if ratio.atoms(u.Quantity):
        raise ScienceError(f"{source} cannot be converted to {target} (different kinds of quantity)")
    return f"{value:g} {source} = {float(value) * float(ratio):.6g} {target}"


# ---- circuits -------------------------------------------------------------------------------------------------------------------------------

def resistors(values: list[float], mode: str = "series") -> str:
    if not values or any(v <= 0 for v in values):
        raise ScienceError("resistances must be positive numbers")
    total = sum(values) if mode == "series" else 1 / sum(1 / v for v in values)
    return f"{len(values)} resistors in {mode}: {total:.6g} ohms"


def divider(vin: float, r1: float, r2: float) -> str:
    if r1 <= 0 or r2 <= 0:
        raise ScienceError("resistances must be positive numbers")
    vout = vin * r2 / (r1 + r2)
    return f"Output {vout:.4g} V ({r2 / (r1 + r2):.1%} of {vin:g} V); current {vin / (r1 + r2) * 1000:.4g} mA; power {vin ** 2 / (r1 + r2) * 1000:.4g} mW"


def rc(r: float, c: float) -> str:
    if r <= 0 or c <= 0:
        raise ScienceError("resistance and capacitance must be positive")
    tau = r * c
    return f"Time constant {tau:.4g} s; cutoff frequency {1 / (2 * math.pi * tau):.4g} Hz; 99% settled after {4.6 * tau:.4g} s"


def ohms_law(volts: float | None = None, amps: float | None = None, ohms: float | None = None) -> str:
    given = [x is not None for x in (volts, amps, ohms)]
    if sum(given) != 2:
        raise ScienceError("give exactly two of volts, amps and ohms")
    if volts is None:
        volts = amps * ohms
    elif amps is None:
        if ohms == 0:
            raise ScienceError("resistance cannot be zero")
        amps = volts / ohms
    else:
        if amps == 0:
            raise ScienceError("current cannot be zero")
        ohms = volts / amps
    return f"{volts:.6g} V, {amps:.6g} A, {ohms:.6g} ohms, power {volts * amps:.6g} W"


# ---- control basics ---------------------------------------------------------------------------------------------------------------------------

def _poly(values: list[float]) -> np.ndarray:
    if not values or not any(values):
        raise ScienceError("give the polynomial coefficients, highest power first")
    return np.array(values, dtype=float)


def poles(num: list[float], den: list[float]) -> str:
    n, d = _poly(num), _poly(den)
    p, z = np.roots(d), np.roots(n) if len(n) > 1 else np.array([])
    stable = bool(np.all(p.real < 0))
    marginal = bool(np.any(np.isclose(p.real, 0)) and np.all(p.real <= 1e-9))
    word = "stable" if stable else "marginally stable" if marginal else "UNSTABLE"
    fmt = lambda arr: ", ".join(f"{c.real:.4g}{c.imag:+.4g}j" if abs(c.imag) > 1e-9 else f"{c.real:.4g}" for c in arr) or "none"
    return f"Poles: {fmt(p)}. Zeros: {fmt(z)}. The system is {word}."


def step(num: list[float], den: list[float], horizon: float = 0.0) -> str:
    n, d = _poly(num), _poly(den)
    if len(n) > len(d):
        raise ScienceError("the numerator cannot have a higher order than the denominator")
    p = np.roots(d)
    if not np.all(p.real < 0):
        raise ScienceError("the system is not stable, so it has no settling value")
    gain = n[-1] / d[-1] if len(d) > 0 and d[-1] != 0 else float("nan")
    if not math.isfinite(gain):
        raise ScienceError("that system has a pole at zero (an integrator)")
    slowest = float(np.min(np.abs(p.real)))
    horizon = horizon or 8 / slowest
    t = np.linspace(0, horizon, 4000)
    # simulate with a simple state-space (companion form) using small Euler steps on a fine grid
    a0 = d / d[0]
    order = len(a0) - 1
    nn = np.concatenate([np.zeros(len(a0) - len(n)), n]) / d[0]
    A = np.zeros((order, order))
    if order > 1:
        A[:-1, 1:] = np.eye(order - 1)
    A[-1, :] = -a0[1:][::-1]
    B = np.zeros(order)
    B[-1] = 1
    C = (nn[1:] - nn[0] * a0[1:])[::-1]
    D = nn[0]
    x, dt, y = np.zeros(order), t[1] - t[0], []
    for _ in t:
        y.append(float(C @ x + D))
        x = x + dt * (A @ x + B)
    y = np.array(y)
    final = y[-1]
    peak = float(y.max())
    overshoot = max(0.0, (peak - final) / final * 100) if abs(final) > 1e-12 else 0.0
    band = np.where(np.abs(y - final) > 0.02 * abs(final))[0]
    settle = float(t[band[-1]]) if len(band) else 0.0
    rise = None
    if abs(final) > 1e-12:
        lo, hi = np.argmax(y >= 0.1 * final), np.argmax(y >= 0.9 * final)
        rise = float(t[hi] - t[lo]) if hi > lo else None
    return (f"Final value {final:.4g} (DC gain {gain:.4g}); overshoot {overshoot:.1f}%; 2% settling time {settle:.3g} s" + (f"; rise time {rise:.3g} s" if rise else "")
            + f". Poles: {', '.join(f'{c.real:.3g}{c.imag:+.3g}j' if abs(c.imag) > 1e-9 else f'{c.real:.3g}' for c in p)}.")
