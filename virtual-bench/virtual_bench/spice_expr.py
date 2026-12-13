"""Small, safe evaluator for SPICE parameter expressions (ADR-002 stage 2, issue #44).

Used when the design IR flattens a subcircuit instance: ``{RF}``, ``{5/IQ}`` or
``{GM/(6.2832*GBW)}`` must become numbers in the instance's own parameter scope. Only
arithmetic, comparisons, the ternary operator and a fixed list of math functions are
supported; there is no access to Python objects, so an uploaded deck cannot run code.

Anything the evaluator does not understand raises ``ExprError``; callers then keep the
instance as one opaque block instead of guessing.
"""

from __future__ import annotations

import math
import re
from typing import Callable, Dict, List, Mapping, Optional, Tuple

__all__ = ["ExprError", "parse_number", "evaluate", "format_number", "rkm_to_spice", "normalize_rkm_values"]


class ExprError(ValueError):
    """The expression uses something this evaluator does not support or cannot resolve."""


_SCALE = {
    "t": 1e12,
    "g": 1e9,
    "meg": 1e6,
    "k": 1e3,
    "mil": 25.4e-6,
    "m": 1e-3,
    "u": 1e-6,
    "µ": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "a": 1e-18,
}

_NUMBER = re.compile(
    r"(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(?P<scale>meg|mil|[tgkmuµnpfa])?(?P<unit>[a-zA-Z]*)",
    re.I,
)


def parse_number(text: str) -> Optional[float]:
    """Read a SPICE number such as ``10k``, ``4.7uF``, ``1Meg``, ``2.5e-3`` or ``0R1``. None if not a number."""
    s = text.strip()
    if not s:
        return None
    sign = 1.0
    if s[0] in "+-":
        sign = -1.0 if s[0] == "-" else 1.0
        s = s[1:]
    rk = re.fullmatch(r"(\d+)([rkm]|meg|u|n|p)(\d+)", s, re.I)
    if rk:
        scale = 1.0 if rk.group(2).lower() == "r" else _SCALE[rk.group(2).lower()]
        return sign * float(f"{rk.group(1)}.{rk.group(3)}") * scale
    m = _NUMBER.fullmatch(s)
    if not m:
        return None
    val = float(m.group("num"))
    sc = (m.group("scale") or "").lower()
    if sc:
        val *= _SCALE[sc]
    return sign * val


#: ``4k7``, ``2R2``, ``1meg5``: the multiplier letter doubles as the decimal point (IEC 60062 "RKM" code).
_RKM = re.compile(r"(?P<sign>[+-]?)(?P<int>\d+)(?P<mult>meg|[rkmunp])(?P<frac>\d+)", re.I)


def rkm_to_spice(token: str) -> Optional[str]:
    """``4k7`` -> ``4.7k``, ``2R2`` -> ``2.2``; None if ``token`` is not an RKM value.

    ngspice (42 and earlier) stops at the first letter, so it reads ``4k7`` as ``4k`` and ``2R2`` as
    ``2``. LTspice and KiCad read them the way the designer meant (4.7 k, 2.2 ohm). Tessera keeps the
    designer's meaning and writes the value in a form every simulator agrees on (audit SIM-01).
    """
    m = _RKM.fullmatch(token.strip())
    if not m:
        return None
    mult = m.group("mult").lower()
    suffix = "" if mult == "r" else ("meg" if mult == "meg" else mult)
    return f"{m.group('sign')}{m.group('int')}.{m.group('frac')}{suffix}"


_RKM_VALUE_KEYS = ("r", "c", "l", "value", "resistance", "capacitance", "inductance")


def normalize_rkm_values(line: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Rewrite RKM values on an R, C or L element line. Returns the line and ``(old, new)`` pairs.

    Only the value positions change (tokens after the two nodes, bare or as ``r=``/``c=``/``l=``),
    so node and model names that happen to look like ``1k2`` are left alone.
    """
    stripped = line.lstrip()
    if not stripped or stripped[0].upper() not in "RCL":
        return line, []
    parts = re.split(r"(\s+)", line)
    changes: List[Tuple[str, str]] = []
    word = 0  # index among non-space tokens
    for i, tok in enumerate(parts):
        if not tok or tok.isspace():
            continue
        word += 1
        if word <= 3:  # name, node, node
            continue
        key, eq, val = tok.partition("=")
        if eq and key.lower() in _RKM_VALUE_KEYS:
            new = rkm_to_spice(val)
            if new is not None:
                parts[i] = f"{key}={new}"
                changes.append((val, new))
            continue
        new = rkm_to_spice(tok)
        if new is not None:
            parts[i] = new
            changes.append((tok, new))
    return ("".join(parts), changes) if changes else (line, [])


def format_number(x: float) -> str:
    """Format a float so ngspice reads it back exactly enough (12 significant digits)."""
    if x == 0:
        return "0"
    if math.isinf(x) or math.isnan(x):
        raise ExprError(f"Value {x} is not finite.")
    return f"{x:.12g}"


# ---------------------------------------------------------------------------
# Tokenizer + Pratt parser
# ---------------------------------------------------------------------------

_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?:meg|mil|[tgkmuµnpfa])?[a-zA-Z]*)"
    r"|(?P<id>[A-Za-z_][A-Za-z0-9_.]*)"
    r"|(?P<op>\*\*|==|!=|<=|>=|&&|\|\||[-+*/^%(),<>!?:])"
    r")",
    re.I,
)


def _tokenize(text: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise ExprError(f"Cannot read '{text[pos:pos + 12]}' in expression '{text}'.")
        pos = m.end()
        if m.group("num") is not None:
            out.append(("num", m.group("num")))
        elif m.group("id") is not None:
            out.append(("id", m.group("id")))
        else:
            out.append(("op", m.group("op")))
        while pos < len(text) and text[pos].isspace():
            pos += 1
    return out


def _step(x: float) -> float:
    return 1.0 if x > 0 else 0.0


_FUNCS: Dict[str, Callable[..., float]] = {
    "min": min,
    "max": max,
    "abs": abs,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "ln": math.log,
    "log": math.log,
    "log10": math.log10,
    "pow": math.pow,
    "pwr": lambda x, y: math.copysign(abs(x) ** y, x),
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "floor": math.floor,
    "ceil": math.ceil,
    "int": lambda x: float(int(x)),
    "nint": lambda x: float(round(x)),
    "sgn": lambda x: float((x > 0) - (x < 0)),
    "sign": lambda x, y=None: float((x > 0) - (x < 0)) if y is None else math.copysign(abs(x), y),
    "u": _step,
    "uramp": lambda x: x if x > 0 else 0.0,
    "if": lambda c, a, b: a if c else b,
    "limit": lambda x, lo, hi: min(max(x, lo), hi),
}

_CONSTS = {"pi": math.pi, "temper": 27.0, "boltz": 1.380649e-23, "echarge": 1.602176634e-19}

_BINARY = {
    "||": (1, lambda a, b: float(bool(a) or bool(b))),
    "&&": (2, lambda a, b: float(bool(a) and bool(b))),
    "==": (3, lambda a, b: float(a == b)),
    "!=": (3, lambda a, b: float(a != b)),
    "<": (4, lambda a, b: float(a < b)),
    ">": (4, lambda a, b: float(a > b)),
    "<=": (4, lambda a, b: float(a <= b)),
    ">=": (4, lambda a, b: float(a >= b)),
    "+": (5, lambda a, b: a + b),
    "-": (5, lambda a, b: a - b),
    "*": (6, lambda a, b: a * b),
    "/": (6, lambda a, b: a / b),
    "%": (6, lambda a, b: math.fmod(a, b)),
    "^": (8, lambda a, b: a ** b),
    "**": (8, lambda a, b: a ** b),
}
_RIGHT_ASSOC = {"^", "**"}


class _Parser:
    def __init__(self, tokens: List[Tuple[str, str]], lookup: Callable[[str], float]) -> None:
        self.t = tokens
        self.i = 0
        self.lookup = lookup

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, op: Optional[str] = None) -> Tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise ExprError("Expression ended early.")
        if op is not None and tok != ("op", op):
            raise ExprError(f"Expected '{op}', found '{tok[1]}'.")
        self.i += 1
        return tok

    def parse(self) -> float:
        v = self.ternary()
        if self.peek() is not None:
            raise ExprError(f"Unexpected '{self.peek()[1]}'.")  # type: ignore[index]
        return v

    def ternary(self) -> float:
        cond = self.binary(0)
        if self.peek() == ("op", "?"):
            self.take("?")
            a = self.ternary()
            self.take(":")
            b = self.ternary()
            return a if cond else b
        return cond

    def binary(self, min_prec: int) -> float:
        left = self.unary()
        while True:
            tok = self.peek()
            if tok is None or tok[0] != "op" or tok[1] not in _BINARY:
                return left
            prec, fn = _BINARY[tok[1]]
            if prec < min_prec:
                return left
            self.take()
            right = self.binary(prec if tok[1] in _RIGHT_ASSOC else prec + 1)
            try:
                left = float(fn(left, right))
            except (ZeroDivisionError, OverflowError, ValueError) as exc:
                raise ExprError(f"Arithmetic error: {exc}") from exc

    def unary(self) -> float:
        tok = self.peek()
        if tok == ("op", "-"):
            self.take()
            return -self.binary(7)
        if tok == ("op", "+"):
            self.take()
            return self.binary(7)
        if tok == ("op", "!"):
            self.take()
            return float(not self.binary(7))
        return self.atom()

    def atom(self) -> float:
        kind, text = self.take()
        if kind == "num":
            v = parse_number(text)
            if v is None:
                raise ExprError(f"'{text}' is not a number.")
            return v
        if kind == "op" and text == "(":
            v = self.ternary()
            self.take(")")
            return v
        if kind == "id":
            low = text.lower()
            if self.peek() == ("op", "("):
                fn = _FUNCS.get(low)
                if fn is None:
                    raise ExprError(f"Function '{text}' is not supported in parameters.")
                self.take("(")
                args: List[float] = []
                if self.peek() != ("op", ")"):
                    args.append(self.ternary())
                    while self.peek() == ("op", ","):
                        self.take(",")
                        args.append(self.ternary())
                self.take(")")
                try:
                    return float(fn(*args))
                except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
                    raise ExprError(f"{text}(): {exc}") from exc
            return self.lookup(low)
        raise ExprError(f"Unexpected '{text}'.")


def evaluate(expr: str, scope: Mapping[str, object]) -> float:
    """Evaluate ``expr`` (with or without ``{}``/quotes) against ``scope``.

    ``scope`` maps lower-case parameter names to floats, or to unevaluated expression
    strings that are evaluated on demand (in the same scope, with cycle detection).
    """
    text = expr.strip()
    while len(text) >= 2 and ((text[0] == "{" and text[-1] == "}") or (text[0] == text[-1] and text[0] in "'\"")):
        text = text[1:-1].strip()
    if not text:
        raise ExprError("Empty expression.")
    direct = parse_number(text)
    if direct is not None:
        return direct

    cache: Dict[str, float] = {}
    active: List[str] = []

    def lookup(name: str) -> float:
        if name in cache:
            return cache[name]
        if name in scope:
            raw = scope[name]
            if isinstance(raw, (int, float)):
                val = float(raw)
            else:
                if name in active:
                    raise ExprError(f"Parameter '{name}' depends on itself.")
                active.append(name)
                try:
                    val = evaluate(str(raw), {k: v for k, v in scope.items() if k != name} | dict(cache))
                finally:
                    active.pop()
            cache[name] = val
            return val
        if name in _CONSTS:
            return _CONSTS[name]
        raise ExprError(f"Parameter '{name}' is not defined.")

    return _Parser(_tokenize(text), lookup).parse()
