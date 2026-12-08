"""Engineering and science tools. All low risk: they only calculate."""

from neo.response import Response
from neo.science import calc
from neo.tools import Tool, ToolError


def _nums(text) -> list[float]:
    try:
        return [float(x) for x in str(text).replace(",", " ").split()]
    except ValueError as exc:
        raise ToolError("give numbers separated by spaces") from exc


def _g(fn, *a):
    try:
        return fn(*a)
    except calc.ScienceError as exc:
        raise ToolError(str(exc)) from exc


def build_science_tools() -> list[Tool]:
    return [
        Tool("sci_calc", "Calculate an expression exactly.", {"expression": "the formula"}, "low", lambda expression: Response.of(_g(calc.calc, expression))),
        Tool("sci_solve", "Solve an equation.", {"equation": "e.g. x^2-4=0", "variable": "optional"}, "low", lambda equation, variable="": Response.of(_g(calc.solve, equation, variable))),
        Tool("sci_derive", "Differentiate.", {"expression": "formula", "variable": "x"}, "low", lambda expression, variable="x": Response.of(_g(calc.derive, expression, variable))),
        Tool("sci_integrate", "Integrate.", {"expression": "formula", "variable": "x"}, "low", lambda expression, variable="x": Response.of(_g(calc.integrate, expression, variable))),
        Tool("sci_convert", "Convert units.", {"value": "number", "from_unit": "unit", "to_unit": "unit"}, "low", lambda value, from_unit, to_unit: Response.of(_g(calc.convert, float(value), from_unit, to_unit))),
        Tool("circuit_resistors", "Total resistance in series or parallel.", {"values": "ohms", "mode": "series or parallel"}, "low",
             lambda values, mode="series": Response.of(_g(calc.resistors, _nums(values), "parallel" if "par" in str(mode) else "series"))),
        Tool("circuit_divider", "Voltage divider.", {"vin": "volts", "r1": "ohms", "r2": "ohms"}, "low", lambda vin, r1, r2: Response.of(_g(calc.divider, float(vin), float(r1), float(r2)))),
        Tool("circuit_rc", "RC time constant and cutoff.", {"r": "ohms", "c": "farads"}, "low", lambda r, c: Response.of(_g(calc.rc, float(r), float(c)))),
        Tool("circuit_ohm", "Ohm's law from two known values.", {"volts": "V", "amps": "A", "ohms": "ohm"}, "low",
             lambda volts=None, amps=None, ohms=None: Response.of(_g(calc.ohms_law, *(None if x in (None, "") else float(x) for x in (volts, amps, ohms))))),
        Tool("control_poles", "Poles, zeros and stability of a transfer function.", {"num": "numerator coefficients", "den": "denominator coefficients"}, "low",
             lambda num, den: Response.of(_g(calc.poles, _nums(num), _nums(den)))),
        Tool("control_step", "Step response: overshoot, settling and rise time.", {"num": "numerator coefficients", "den": "denominator coefficients"}, "low",
             lambda num, den: Response.of(_g(calc.step, _nums(num), _nums(den)))),
    ]
