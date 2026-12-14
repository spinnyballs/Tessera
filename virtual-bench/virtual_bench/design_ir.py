"""Design IR: one hierarchical model for every imported design (ADR-002 decision 3, issue #44).

SPICE decks (``.cir``/``.sp`` with ``.include``/``.lib`` files) and KiCad ``.net`` exports
parse into the same :class:`Design`: instances with their nodes, ``.subckt`` definitions
(nested ones too), ``.model`` cards, ``.param``/``.func`` definitions, analyses and the
other dot-commands. Nothing is dropped silently: whatever cannot be represented is listed
in ``Design.report`` as an error or warning.

``Design.to_spice()`` writes the IR back as one self-contained deck that simulates the same
as the original (include files are inlined). ``Design.to_dict()``/``from_dict()`` store it
in ``*.tessera.json``. ``flatten()`` expands chosen subcircuit instances into leaves with
hierarchical names (``xina.n1m`` for nodes, ``XINA.RF1`` for parts), evaluating parameter
expressions in each instance's scope, which is what the partitioner and placer work on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .spice_expr import ExprError, evaluate, format_number, normalize_rkm_values, parse_number

__all__ = [
    "Element",
    "Directive",
    "ModelDef",
    "SubcktDef",
    "Design",
    "ImportIssue",
    "FlatLeaf",
    "FlatDesign",
    "parse_spice_design",
    "parse_kicad_design",
    "flatten",
    "flat_deck",
    "plain_value",
    "split_tokens",
    "GROUND_NAMES",
]

GROUND_NAMES = frozenset({"0", "gnd", "gnd!"})

# Every ngspice element letter and how its nodes are read.
ELEMENT_KINDS: Dict[str, str] = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "K": "coupled inductors",
    "V": "voltage source",
    "I": "current source",
    "E": "VCVS",
    "F": "CCCS",
    "G": "VCCS",
    "H": "CCVS",
    "B": "behavioural source",
    "D": "diode",
    "Q": "BJT",
    "J": "JFET",
    "M": "MOSFET",
    "Z": "MESFET",
    "S": "voltage switch",
    "W": "current switch",
    "T": "lossless line",
    "O": "lossy line",
    "U": "RC line",
    "Y": "TXL line",
    "P": "coupled lines",
    "X": "subcircuit instance",
    "A": "XSPICE code model",
    "N": "OSDI / Verilog-A device",
}

_FIXED_NODES = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "B": 2, "D": 2, "J": 3, "Z": 3, "S": 4, "W": 2, "T": 4,
                "O": 4, "U": 3, "Y": 4, "K": 0}
# Elements whose node count depends on the model (nodes end where a known model name starts).
_MODEL_NODES = {"Q": (3, 3, 5), "M": (4, 3, 7), "N": (2, 1, 12), "P": (4, 2, 16)}
_EG_KEYWORDS = ("value", "vol", "cur", "table", "laplace", "freq", "poly", "{", "'")
_ANALYSES = (".op", ".dc", ".ac", ".tran", ".noise", ".tf", ".pz", ".sens", ".disto", ".sp", ".pss")
_KNOWN_DOTS = {
    ".options", ".option", ".opt", ".temp", ".ic", ".nodeset", ".save", ".probe", ".print", ".plot",
    ".four", ".meas", ".measure", ".width", ".csparam", ".title", ".end", ".endl", ".global", ".param",
    ".func", ".model", ".subckt", ".ends", ".include", ".inc", ".lib", ".control", ".endc", ".if",
    ".else", ".elseif", ".endif", ".osdi", ".spiceinit", ".data", ".enddata", ".hdl", *_ANALYSES,
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class ImportIssue:
    severity: str  # "error" | "warning" | "info"
    message: str
    where: str = ""

    def to_dict(self) -> dict:
        return {"severity": self.severity, "message": self.message, "where": self.where}


@dataclass
class Element:
    """One instance line. ``rest`` is everything after the nodes, kept as written."""

    ref: str
    nodes: List[str]
    rest: str = ""
    model: Optional[str] = None  # model, subcircuit or controlling source name
    params: Dict[str, str] = field(default_factory=dict)  # X instance overrides (lower-case keys)
    where: str = ""
    #: KiCad: symbol pin name per node position (same length as ``nodes``).
    pin_names: List[str] = field(default_factory=list)
    #: KiCad: value / footprint / library part of the symbol.
    value: str = ""
    footprint: str = ""
    #: KiCad: the symbol's description, ``lib:part`` and its fields (MPN, Manufacturer, LCSC...),
    #: symbol fields over library fields. Read by part_identity to match tiles.
    description: str = ""
    lib_part: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    #: KiCad: pin number and electrical type per node position (same length as ``nodes``).
    pin_numbers: List[str] = field(default_factory=list)
    pin_types: List[str] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return self.ref[0].upper()

    def line(self) -> str:
        return " ".join([self.ref, *self.nodes, self.rest]).rstrip()

    def to_dict(self) -> dict:
        d = {"ref": self.ref, "nodes": list(self.nodes), "rest": self.rest, "model": self.model,
             "params": dict(self.params), "where": self.where}
        if self.pin_names:
            d["pin_names"] = list(self.pin_names)
        if self.value:
            d["value"] = self.value
        if self.footprint:
            d["footprint"] = self.footprint
        for k in ("description", "lib_part"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.fields:
            d["fields"] = dict(self.fields)
        if self.pin_numbers:
            d["pin_numbers"] = list(self.pin_numbers)
        if self.pin_types:
            d["pin_types"] = list(self.pin_types)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Element":
        return cls(ref=d["ref"], nodes=list(d.get("nodes", [])), rest=d.get("rest", ""), model=d.get("model"),
                   params=dict(d.get("params", {})), where=d.get("where", ""),
                   pin_names=list(d.get("pin_names", [])), value=d.get("value", ""), footprint=d.get("footprint", ""),
                   description=d.get("description", ""), lib_part=d.get("lib_part", ""),
                   fields=dict(d.get("fields", {})), pin_numbers=list(d.get("pin_numbers", [])),
                   pin_types=list(d.get("pin_types", [])))


@dataclass
class Directive:
    """A dot-command kept in order (analyses, ``.meas``, ``.options``, ``.ic`` ...)."""

    keyword: str  # lower-case, with the dot
    text: str  # the whole logical line
    where: str = ""

    def to_dict(self) -> dict:
        return {"keyword": self.keyword, "text": self.text, "where": self.where}

    @classmethod
    def from_dict(cls, d: dict) -> "Directive":
        return cls(d["keyword"], d["text"], d.get("where", ""))


@dataclass
class ModelDef:
    name: str
    mtype: str
    text: str  # the whole logical .model line
    where: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "mtype": self.mtype, "text": self.text, "where": self.where}

    @classmethod
    def from_dict(cls, d: dict) -> "ModelDef":
        return cls(d["name"], d.get("mtype", ""), d["text"], d.get("where", ""))


@dataclass
class SubcktDef:
    name: str
    ports: List[str]
    defaults: List[Tuple[str, str]] = field(default_factory=list)  # parameters on the .subckt line
    params: List[Tuple[str, str]] = field(default_factory=list)  # .param lines inside the body
    funcs: List[str] = field(default_factory=list)
    models: Dict[str, ModelDef] = field(default_factory=dict)
    subckts: Dict[str, "SubcktDef"] = field(default_factory=dict)  # nested definitions
    elements: List[Element] = field(default_factory=list)
    directives: List[Directive] = field(default_factory=list)  # e.g. .ic inside the body
    where: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ports": list(self.ports),
            "defaults": [list(p) for p in self.defaults],
            "params": [list(p) for p in self.params],
            "funcs": list(self.funcs),
            "models": {k: m.to_dict() for k, m in self.models.items()},
            "subckts": {k: s.to_dict() for k, s in self.subckts.items()},
            "elements": [e.to_dict() for e in self.elements],
            "directives": [d.to_dict() for d in self.directives],
            "where": self.where,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SubcktDef":
        return cls(
            name=d["name"],
            ports=list(d.get("ports", [])),
            defaults=[(a, b) for a, b in d.get("defaults", [])],
            params=[(a, b) for a, b in d.get("params", [])],
            funcs=list(d.get("funcs", [])),
            models={k: ModelDef.from_dict(v) for k, v in d.get("models", {}).items()},
            subckts={k: SubcktDef.from_dict(v) for k, v in d.get("subckts", {}).items()},
            elements=[Element.from_dict(e) for e in d.get("elements", [])],
            directives=[Directive.from_dict(x) for x in d.get("directives", [])],
            where=d.get("where", ""),
        )

    def write(self, out: List[str]) -> None:
        head = f".subckt {self.name} {' '.join(self.ports)}".rstrip()
        if self.defaults:
            head += " " + " ".join(f"{k}={v}" for k, v in self.defaults)
        out.append(head)
        for k, v in self.params:
            out.append(f".param {k}={v}")
        out.extend(self.funcs)
        for m in self.models.values():
            out.append(m.text)
        for s in self.subckts.values():
            s.write(out)
        for e in self.elements:
            out.append(e.line())
        for dct in self.directives:
            out.append(dct.text)
        out.append(f".ends {self.name}")


@dataclass
class Design:
    """The whole imported design. Names are kept as written; lookups are case-insensitive."""

    title: str = ""
    source_kind: str = "spice"  # "spice" | "kicad"
    source_files: List[str] = field(default_factory=list)
    params: List[Tuple[str, str]] = field(default_factory=list)
    funcs: List[str] = field(default_factory=list)
    globals: List[str] = field(default_factory=list)
    models: Dict[str, ModelDef] = field(default_factory=dict)  # lower-case name -> model
    subckts: Dict[str, SubcktDef] = field(default_factory=dict)  # lower-case name -> definition
    elements: List[Element] = field(default_factory=list)  # top level
    directives: List[Directive] = field(default_factory=list)
    report: List[ImportIssue] = field(default_factory=list)

    # ----- queries -----
    @property
    def analyses(self) -> List[str]:
        return [d.keyword[1:] for d in self.directives if d.keyword in _ANALYSES]

    def subckt(self, name: str) -> Optional[SubcktDef]:
        return self.subckts.get(name.lower())

    def element(self, ref: str) -> Optional[Element]:
        low = ref.lower()
        return next((e for e in self.elements if e.ref.lower() == low), None)

    def top_nodes(self) -> List[str]:
        seen: Dict[str, None] = {}
        for e in self.elements:
            for n in e.nodes:
                seen.setdefault(n.lower(), None)
        return list(seen)

    def is_ground(self, node: str) -> bool:
        low = node.lower()
        return low in GROUND_NAMES

    def counts(self) -> Dict[str, int]:
        by_kind: Dict[str, int] = {}

        def walk(els: Iterable[Element]) -> None:
            for e in els:
                by_kind[e.kind] = by_kind.get(e.kind, 0) + 1

        walk(self.elements)
        for s in _all_subckts(self.subckts):
            walk(s.elements)
        return dict(sorted(by_kind.items()))

    def summary(self) -> dict:
        return {
            "title": self.title,
            "source_kind": self.source_kind,
            "files": list(self.source_files),
            "top_level_parts": len(self.elements),
            "subckts": len(list(_all_subckts(self.subckts))),
            "models": len(self.models) + sum(len(s.models) for s in _all_subckts(self.subckts)),
            "params": len(self.params),
            "nets": len([n for n in self.top_nodes() if not self.is_ground(n)]),
            "analyses": self.analyses,
            "meas": sum(1 for d in self.directives if d.keyword in (".meas", ".measure")),
            "element_kinds": self.counts(),
            "errors": sum(1 for r in self.report if r.severity == "error"),
            "warnings": sum(1 for r in self.report if r.severity == "warning"),
        }

    # ----- output -----
    def to_spice(self, *, title: Optional[str] = None, directives: Optional[Sequence[Directive]] = None,
                 extra_elements: Sequence[str] = (), elements: Optional[Sequence[Element]] = None) -> str:
        """Write a self-contained deck: definitions first, then the circuit, then analyses."""
        out: List[str] = [title if title is not None else (self.title or "* Tessera design")]
        out.append("* Written by Tessera from the design IR (ADR-002 stage 2)")
        if self.globals:
            out.append(".global " + " ".join(self.globals))
        for k, v in self.params:
            out.append(f".param {k}={v}")
        out.extend(self.funcs)
        for m in self.models.values():
            out.append(m.text)
        for s in self.subckts.values():
            s.write(out)
        for e in (self.elements if elements is None else elements):
            out.append(e.line())
        out.extend(extra_elements)
        for d in (self.directives if directives is None else directives):
            if d.keyword in (".end",):
                continue
            out.append(d.text)
        out.append(".end")
        return "\n".join(_wrap(line) for line in out) + "\n"

    def to_dict(self) -> dict:
        return {
            "format": "tessera.design",
            "version": 1,
            "title": self.title,
            "source_kind": self.source_kind,
            "source_files": list(self.source_files),
            "params": [list(p) for p in self.params],
            "funcs": list(self.funcs),
            "globals": list(self.globals),
            "models": {k: m.to_dict() for k, m in self.models.items()},
            "subckts": {k: s.to_dict() for k, s in self.subckts.items()},
            "elements": [e.to_dict() for e in self.elements],
            "directives": [d.to_dict() for d in self.directives],
            "report": [r.to_dict() for r in self.report],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Design":
        if d.get("format") != "tessera.design":
            raise ValueError("Not a Tessera design IR (missing format 'tessera.design').")
        if int(d.get("version", 0)) != 1:
            raise ValueError(f"Unsupported design IR version {d.get('version')}.")
        return cls(
            title=d.get("title", ""),
            source_kind=d.get("source_kind", "spice"),
            source_files=list(d.get("source_files", [])),
            params=[(a, b) for a, b in d.get("params", [])],
            funcs=list(d.get("funcs", [])),
            globals=list(d.get("globals", [])),
            models={k: ModelDef.from_dict(v) for k, v in d.get("models", {}).items()},
            subckts={k: SubcktDef.from_dict(v) for k, v in d.get("subckts", {}).items()},
            elements=[Element.from_dict(e) for e in d.get("elements", [])],
            directives=[Directive.from_dict(x) for x in d.get("directives", [])],
            report=[ImportIssue(**r) for r in d.get("report", [])],
        )


def _all_subckts(defs: Dict[str, SubcktDef]) -> Iterable[SubcktDef]:
    for s in defs.values():
        yield s
        yield from _all_subckts(s.subckts)


def _wrap(line: str, width: int = 400) -> str:
    """Keep very long lines readable: ngspice accepts '+' continuations anywhere between tokens."""
    if len(line) <= width or line.startswith("*"):
        return line
    toks: List[str] = []
    for t in split_tokens(line):
        # a long PWL(...) is one token: break it between its numbers (continuations are joined first)
        toks.extend(t.split() if len(t) > width else [t])
    out, cur = [], ""
    for t in toks:
        if cur and len(cur) + 1 + len(t) > width:
            out.append(cur)
            cur = "+ " + t
        else:
            cur = f"{cur} {t}" if cur else t
    out.append(cur)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Tokenizing
# ---------------------------------------------------------------------------


def split_tokens(text: str) -> List[str]:
    """Split on whitespace outside (), {}, [] and quotes; ``a = b`` becomes ``a=b``."""
    toks: List[str] = []
    cur: List[str] = []
    depth = 0
    quote: Optional[str] = None
    for ch in text:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            cur.append(ch)
            continue
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        if ch.isspace() and depth == 0:
            if cur:
                toks.append("".join(cur))
                cur = []
            continue
        cur.append(ch)
    if cur:
        toks.append("".join(cur))
    # join "a = b", "a= b", "a =b"
    out: List[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "=" and out and i + 1 < len(toks):
            out[-1] = f"{out[-1]}={toks[i + 1]}"
            i += 2
            continue
        if t.endswith("=") and len(t) > 1 and i + 1 < len(toks) and "(" not in t:
            out.append(t + toks[i + 1])
            i += 2
            continue
        if t.startswith("=") and len(t) > 1 and out:
            out[-1] = out[-1] + t
            i += 1
            continue
        out.append(t)
        i += 1
    return out


def _strip_inline_comment(s: str) -> str:
    # ngspice inline comments: ';' anywhere, '$ ' (dollar + space), '//'. Quotes protect them.
    out = []
    quote = None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif ch == ";" or (ch == "$" and (i + 1 == len(s) or s[i + 1].isspace())) or s.startswith("//", i):
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _logical_lines(text: str, file: str, has_title: bool) -> Tuple[str, List[Tuple[str, str]]]:
    """Return (title, [(where, line)]) with '+' continuations joined and comments removed."""
    raw_lines = text.replace("﻿", "").splitlines()
    title = ""
    start = 0
    if has_title and raw_lines:
        first = raw_lines[0].strip()
        if not first.startswith("."):
            title = raw_lines[0].rstrip()
            start = 1
    out: List[Tuple[str, str]] = []
    for i in range(start, len(raw_lines)):
        line = raw_lines[i].rstrip()
        stripped = line.lstrip()
        if not stripped or stripped.startswith("*"):
            continue
        if stripped.startswith("+"):
            if out:
                w, prev = out[-1]
                out[-1] = (w, prev + " " + _strip_inline_comment(stripped[1:]).strip())
            continue
        body = _strip_inline_comment(stripped).strip()
        if body:
            out.append((f"{file}:{i + 1}", body))
    return title, out


def _parse_assignments(text: str) -> List[Tuple[str, str]]:
    """``a=1 b={a*2} c = 3`` -> [(a, 1), (b, {a*2}), (c, 3)]."""
    out: List[Tuple[str, str]] = []
    for tok in split_tokens(text):
        if "=" in tok and not tok.startswith(("=", "(")):
            k, v = tok.split("=", 1)
            out.append((k.strip(), v.strip()))
    return out


# ---------------------------------------------------------------------------
# Element parsing
# ---------------------------------------------------------------------------


def _split_element(line: str, known_models: Set[str], known_subckts: Set[str], issues: List[ImportIssue],
                   where: str) -> Optional[Element]:
    kind = line[0].upper()
    if kind not in ELEMENT_KINDS:
        issues.append(ImportIssue("error", f"Unknown element letter '{line[0]}' in '{line[:40]}'; it was not imported.", where))
        return None
    if kind == "A":
        return _split_xspice(line, where)
    toks = split_tokens(line)
    ref = toks[0]
    args = toks[1:]
    if kind == "X":
        # X name n1 n2 ... subckt [params:] k=v ...
        pos = len(args)
        for i, t in enumerate(args):
            if "=" in t or t.lower() == "params:":
                pos = i
                break
        head = args[:pos]
        if not head:
            issues.append(ImportIssue("error", f"{ref}: subcircuit instance without a subcircuit name.", where))
            return None
        params = {k.lower(): v for k, v in _parse_assignments(" ".join(t for t in args[pos:] if t.lower() != "params:"))}
        rest = " ".join(args[len(head) - 1:])
        return Element(ref=ref, nodes=head[:-1], rest=rest, model=head[-1], params=params, where=where)
    if kind in ("E", "G"):
        n = 4
        if len(args) >= 3 and args[2].lower().startswith(_EG_KEYWORDS):
            n = 2
            if args[2].lower().startswith("poly"):
                m = re.match(r"poly\s*\(\s*(\d+)\s*\)", args[2], re.I)
                n = 2 + 2 * int(m.group(1)) if m else 2
        return Element(ref=ref, nodes=args[:n], rest=" ".join(args[n:]), where=where)
    if kind in ("F", "H"):
        model = None
        if len(args) >= 3 and not args[2].lower().startswith("poly"):
            model = args[2]
        return Element(ref=ref, nodes=args[:2], rest=" ".join(args[2:]), model=model, where=where)
    if kind == "W":
        return Element(ref=ref, nodes=args[:2], rest=" ".join(args[2:]),
                       model=args[3] if len(args) > 3 else None, where=where)
    if kind == "K":
        return Element(ref=ref, nodes=[], rest=" ".join(args), where=where)
    if kind in _MODEL_NODES:
        default, lo, hi = _MODEL_NODES[kind]
        n = None
        for cand in range(lo, min(hi, len(args) - 1) + 1):
            if args[cand].lower() in known_models:
                n = cand
                break
        if n is None:
            n = min(default, max(len(args) - 1, 0))
            if args[n:] and args[n].lower() not in known_models:
                issues.append(ImportIssue(
                    "warning", f"{ref}: model '{args[n] if n < len(args) else '?'}' is not defined in the upload; "
                    f"assumed {n} nodes.", where))
        return Element(ref=ref, nodes=args[:n], rest=" ".join(args[n:]), model=args[n] if n < len(args) else None,
                       where=where)
    n = _FIXED_NODES[kind]
    if len(args) < n:
        issues.append(ImportIssue("error", f"{ref}: needs {n} nodes, found {len(args)}; not imported.", where))
        return None
    model = None
    if kind in ("D", "J", "Z", "S", "T", "O", "U", "Y") and len(args) > n:
        model = args[n]
    elif kind in ("R", "C", "L") and len(args) > n + 1 and args[n + 1].lower() in known_models:
        model = args[n + 1]
    elif kind in ("R", "C", "L") and len(args) > n and args[n].lower() in known_models:
        model = args[n]
    return Element(ref=ref, nodes=args[:n], rest=" ".join(args[n:]), model=model, where=where)


def _split_xspice(line: str, where: str) -> Element:
    """``A1 [a b] %vd(c d) e model`` - nodes are every connection token, the model is last."""
    m = re.match(r"(\S+)\s+(.*)$", line)
    ref, body = (m.group(1), m.group(2)) if m else (line, "")
    toks = split_tokens(body)
    model = toks[-1] if toks else None
    nodes: List[str] = []
    for t in toks[:-1]:
        for n in re.findall(r"[A-Za-z0-9_.#:+-]+", re.sub(r"%[a-z_]+", " ", t, flags=re.I)):
            if n.lower() not in ("null",):
                nodes.append(n)
    # keep the original connection text (brackets, port types) in rest; nodes are informational.
    return Element(ref=ref, nodes=[], rest=body, model=model, where=where, pin_names=nodes)


# ---------------------------------------------------------------------------
# SPICE parser
# ---------------------------------------------------------------------------


class _SpiceParser:
    def __init__(self, files: Dict[str, str]) -> None:
        self.files = {k.replace("\\", "/"): v for k, v in files.items()}
        self.issues: List[ImportIssue] = []
        self.included: List[str] = []

    def expand(self, name: str, text: str, *, has_title: bool, depth: int = 0,
               section: Optional[str] = None) -> Tuple[str, List[Tuple[str, str]]]:
        """Logical lines of ``name`` with ``.include``/``.lib`` inlined from the uploaded files."""
        title, lines = _logical_lines(text, name, has_title)
        if section is not None:
            lines = self._lib_section(lines, section, name)
        out: List[Tuple[str, str]] = []
        in_control = False
        for where, ln in lines:
            low = ln.lower()
            word = low.split()[0]
            if word == ".control":
                in_control = True
                self.issues.append(ImportIssue(
                    "error", ".control block removed: Tessera runs decks in batch mode. Put results in .meas lines.", where))
                continue
            if word == ".endc":
                in_control = False
                continue
            if in_control:
                continue
            if word in (".include", ".inc") or (word == ".lib" and len(split_tokens(ln)) >= 2):
                toks = split_tokens(ln)
                target = toks[1].strip("\"'").replace("\\", "/") if len(toks) > 1 else ""
                sect = toks[2] if word == ".lib" and len(toks) > 2 else None
                if word == ".lib" and sect is None and depth > 0:
                    # inside a library file, `.lib name` starts a section
                    out.append((where, ln))
                    continue
                if target not in self.files:
                    self.issues.append(ImportIssue(
                        "error", f"'{target}' was not uploaded with the deck; its definitions are missing.", where))
                    out.append((where, f"* missing include: {ln}"))
                    continue
                if depth > 8:
                    self.issues.append(ImportIssue("error", f"Includes nested too deeply at '{target}'.", where))
                    continue
                if target not in self.included:
                    self.included.append(target)
                _, inner = self.expand(target, self.files[target], has_title=False, depth=depth + 1, section=sect)
                out.extend(inner)
                continue
            out.append((where, ln))
        return title, out

    def _lib_section(self, lines: List[Tuple[str, str]], section: str, name: str) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        inside = False
        found = False
        for where, ln in lines:
            toks = split_tokens(ln)
            w = toks[0].lower()
            if w == ".lib" and len(toks) == 2 and not inside:
                inside = toks[1].lower() == section.lower()
                found = found or inside
                continue
            if w == ".endl":
                inside = False
                continue
            if inside:
                out.append((where, ln))
        if not found:
            self.issues.append(ImportIssue("error", f"Section '{section}' not found in '{name}'.", name))
        return out


def parse_spice_design(main_name: str, files: Dict[str, str]) -> Design:
    """Parse a SPICE deck and its uploaded include files into a :class:`Design`."""
    p = _SpiceParser(files)
    main_key = main_name.replace("\\", "/")
    if main_key not in p.files:
        raise ValueError(f"Main deck '{main_name}' is not in the upload.")
    title, lines = p.expand(main_key, p.files[main_key], has_title=True)
    design = Design(title=title or "* untitled", source_kind="spice", source_files=sorted(p.files))

    # Pass 1: names of every model and subcircuit (an instance may come before its definition).
    known_models: Set[str] = set()
    known_subckts: Set[str] = set()
    for _, ln in lines:
        toks = split_tokens(ln)
        w = toks[0].lower()
        if w == ".model" and len(toks) > 1:
            known_models.add(toks[1].lower())
        elif w == ".subckt" and len(toks) > 1:
            known_subckts.add(toks[1].lower())

    stack: List[SubcktDef] = []
    for where, ln in lines:
        toks = split_tokens(ln)
        w = toks[0].lower()
        scope = stack[-1] if stack else None
        if w == ".subckt":
            if len(toks) < 2:
                p.issues.append(ImportIssue("error", ".subckt without a name.", where))
                continue
            ports, defaults = [], []
            for t in toks[2:]:
                if t.lower() == "params:":
                    continue
                if "=" in t:
                    k, v = t.split("=", 1)
                    defaults.append((k, v))
                else:
                    ports.append(t)
            stack.append(SubcktDef(name=toks[1], ports=ports, defaults=defaults, where=where))
            continue
        if w == ".ends":
            if not stack:
                p.issues.append(ImportIssue("warning", ".ends without a matching .subckt; ignored.", where))
                continue
            done = stack.pop()
            target = stack[-1].subckts if stack else design.subckts
            if done.name.lower() in target:
                p.issues.append(ImportIssue("warning", f"Subcircuit '{done.name}' is defined twice; the last one is used.", where))
            target[done.name.lower()] = done
            continue
        if w == ".model":
            if len(toks) < 3:
                p.issues.append(ImportIssue("error", f".model needs a name and type: '{ln[:60]}'.", where))
                continue
            mtype = re.split(r"[\s(]", toks[2], maxsplit=1)[0].lower()
            md = ModelDef(name=toks[1], mtype=mtype, text=ln, where=where)
            (scope.models if scope else design.models)[toks[1].lower()] = md
            continue
        if w == ".param":
            assigns = _parse_assignments(ln[len(toks[0]):])
            if not assigns:
                p.issues.append(ImportIssue("warning", f"Could not read '{ln[:60]}'.", where))
            (scope.params if scope else design.params).extend(assigns)
            continue
        if w == ".func":
            (scope.funcs if scope else design.funcs).append(ln)
            continue
        if w == ".global":
            design.globals.extend(toks[1:])
            continue
        if w == ".end":
            break
        if w in (".endl",):
            continue
        if w == ".lib":
            # a section marker left in the main deck (no file); harmless
            continue
        if w.startswith("."):
            if w in (".if", ".else", ".elseif", ".endif"):
                p.issues.append(ImportIssue("warning", f"'{w}' conditional kept as written; Tessera does not evaluate it.", where))
            elif w not in _KNOWN_DOTS:
                p.issues.append(ImportIssue("warning", f"Unknown dot-command '{toks[0]}' kept as written.", where))
            if scope:
                if w in (".ic", ".nodeset", ".options", ".option", ".opt", ".temp") or w not in _KNOWN_DOTS:
                    scope.directives.append(Directive(w, ln, where))
                else:
                    p.issues.append(ImportIssue("warning", f"'{w}' inside subcircuit '{scope.name}' kept in the subcircuit.", where))
                    scope.directives.append(Directive(w, ln, where))
            else:
                design.directives.append(Directive(w, ln, where))
            continue
        ln, rkm = normalize_rkm_values(ln)
        if rkm:
            p.issues.append(ImportIssue(
                "warning", f"{toks[0]}: value {', '.join(f'{a} read as {b}' for a, b in rkm)}. ngspice 42 would read "
                f"'{rkm[0][0]}' as '{re.match(r'[+-]?[0-9]+[A-Za-z]', rkm[0][0]).group(0).rstrip('rR')}'; Tessera writes "
                f"'{rkm[0][1]}' into every deck it runs so the simulation matches the part you build.", where))
        el = _split_element(ln, known_models, known_subckts, p.issues, where)
        if el is None:
            continue
        if el.kind == "X" and el.model and el.model.lower() not in known_subckts:
            p.issues.append(ImportIssue(
                "error", f"{el.ref}: subcircuit '{el.model}' is not defined in the upload (add its .lib file).", where))
        if el.kind in ("D", "Q", "J", "M", "Z", "S", "W") and el.model and el.model.lower() not in known_models \
                and el.kind not in ("M", "Q"):
            p.issues.append(ImportIssue(
                "error", f"{el.ref}: model '{el.model}' is not defined in the upload.", where))
        if el.kind == "A":
            p.issues.append(ImportIssue(
                "warning", f"{el.ref}: XSPICE code model kept for simulation; it has no tile and stays SIM-ONLY.", where))
        if el.kind == "N":
            p.issues.append(ImportIssue(
                "warning", f"{el.ref}: OSDI device kept for simulation; it has no tile and stays SIM-ONLY.", where))
        (scope.elements if scope else design.elements).append(el)

    if stack:
        p.issues.append(ImportIssue("error", f"Subcircuit '{stack[-1].name}' has no .ends.", stack[-1].where))
        while stack:
            done = stack.pop()
            (stack[-1].subckts if stack else design.subckts)[done.name.lower()] = done
    if not design.elements and design.subckts:
        p.issues.append(ImportIssue(
            "info", "No top-level circuit: this file is a subcircuit library. Instantiate it in a deck to partition it."))
    if not design.analyses:
        p.issues.append(ImportIssue("info", "No analysis line (.op/.dc/.ac/.tran); the design can be partitioned but not simulated as-is."))
    design.report = p.issues
    return design


# ---------------------------------------------------------------------------
# KiCad .net parser (S-expression export) into the same IR
# ---------------------------------------------------------------------------

_SEXPR_TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+')


def _parse_sexpr(text: str) -> list:
    stack: List[list] = [[]]
    for tok in _SEXPR_TOKEN.findall(text):
        if tok == "(":
            stack.append([])
        elif tok == ")":
            if len(stack) < 2:
                raise ValueError("Unbalanced parentheses in the KiCad netlist.")
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok[1:-1].replace('\\"', '"') if tok.startswith('"') else tok)
    if len(stack) != 1:
        raise ValueError("Unbalanced parentheses in the KiCad netlist.")
    return stack[0]


def _child(e: list, name: str) -> Optional[list]:
    return next((c for c in e if isinstance(c, list) and c and c[0] == name), None)


def _children(e: list, name: str) -> List[list]:
    return [c for c in e if isinstance(c, list) and c and c[0] == name]


def _val(e: Optional[list]) -> str:
    return e[1] if e and len(e) > 1 and isinstance(e[1], str) else ""


_KICAD_PREFIX = {"R": "R", "C": "C", "L": "L", "D": "D", "Q": "Q", "J": "X", "U": "X", "IC": "X"}


def _kicad_fields(e: list) -> Dict[str, str]:
    """``(fields (field (name "MPN") "RP2040") ...)`` and KiCad 8+ ``(property (name ..) (value ..))``."""
    out: Dict[str, str] = {}
    for f in _children(_child(e, "fields") or [], "field"):
        nm = _val(_child(f, "name"))
        val = next((x for x in f[1:] if isinstance(x, str)), "")
        if nm:
            out[nm] = val
    for pr in _children(e, "property"):
        nm, val = _val(_child(pr, "name")), _val(_child(pr, "value"))
        if nm and not nm.startswith("ki_") and nm not in ("Sheetname", "Sheetfile"):
            out.setdefault(nm, val)
    return out


def parse_kicad_design(name: str, text: str) -> Design:
    """KiCad ``.net`` into the IR. Every symbol becomes an instance whose nodes are its nets,
    with the symbol pin names kept in ``pin_names`` so tile pin maps can match them."""
    roots = _parse_sexpr(text)
    root = next((e for e in roots if isinstance(e, list) and e and e[0] == "export"), None)
    if root is None:
        raise ValueError("No (export ...) block: is this a KiCad .net file?")
    issues: List[ImportIssue] = []
    design = Design(title=f"* KiCad netlist {name}", source_kind="kicad", source_files=[name])
    comps = _child(root, "components") or []
    pins_of: Dict[str, List[Tuple[str, str, str]]] = {}  # ref -> [(pin number, pin name, net)]
    pin_type_of: Dict[Tuple[str, str], str] = {}  # (ref, pin number) -> KiCad electrical type
    for n in _children(_child(root, "nets") or [], "net"):
        net_name = _val(_child(n, "name")) or f"net{_val(_child(n, 'code'))}"
        net_name = net_name.lstrip("/").replace("/", "_") or "unnamed"
        if net_name.upper() in ("GND", "GNDA", "GNDD", "0"):
            net_name = "0"
        for nd in _children(n, "node"):
            ref = _val(_child(nd, "ref"))
            pins_of.setdefault(ref, []).append((_val(_child(nd, "pin")), _val(_child(nd, "pinfunction")), net_name))
    for n in _children(_child(root, "nets") or [], "net"):
        for nd in _children(n, "node"):
            if _val(_child(nd, "pintype")):
                pin_type_of[(_val(_child(nd, "ref")), _val(_child(nd, "pin")))] = _val(_child(nd, "pintype"))
    libparts: Dict[str, List[Tuple[str, str]]] = {}
    lib_types: Dict[str, Dict[str, str]] = {}
    lib_fields: Dict[str, Dict[str, str]] = {}
    lib_desc: Dict[str, str] = {}
    for lp in _children(_child(root, "libparts") or [], "libpart"):
        key = f"{_val(_child(lp, 'lib'))}:{_val(_child(lp, 'part'))}"
        lpins = _children(_child(lp, "pins") or [], "pin")
        libparts[key] = [(_val(_child(p, "num")), _val(_child(p, "name"))) for p in lpins]
        lib_types[key] = {_val(_child(p, "num")): _val(_child(p, "type")) for p in lpins}
        lib_fields[key] = _kicad_fields(lp)
        lib_desc[key] = _val(_child(lp, "description"))
    for c in _children(comps, "comp"):
        ref = _val(_child(c, "ref"))
        value = _val(_child(c, "value"))
        footprint = _val(_child(c, "footprint"))
        ls = _child(c, "libsource")
        lib_key = ""
        if ls:
            lib_key = f"{_val(_child(ls, 'lib'))}:{_val(_child(ls, 'part'))}"
        pins = sorted(pins_of.get(ref, []), key=lambda t: (int(t[0]) if t[0].isdigit() else 10_000, t[0]))
        names = []
        for num, fn, _ in pins:
            if not fn:
                fn = next((nm for pn, nm in libparts.get(lib_key, []) if pn == num), "")
            names.append(fn or num)
        numbers = [num for num, _, _ in pins]
        types = [pin_type_of.get((ref, num)) or lib_types.get(lib_key, {}).get(num, "") for num in numbers]
        fields = {**lib_fields.get(lib_key, {}), **{k: v for k, v in _kicad_fields(c).items() if v}}
        fields.pop("Footprint", None)
        fields.pop("Value", None)
        fields.pop("Reference", None)
        desc = (_val(_child(c, "description")) or fields.pop("Description", "") or lib_desc.get(lib_key, "")
                or (_val(_child(ls, "description")) if ls else ""))
        fields.pop("Description", None)
        ident = dict(description=desc, lib_part=lib_key, fields=fields, pin_numbers=numbers,
                     pin_types=types if any(types) else [])
        prefix = re.match(r"[A-Za-z]+", ref)
        letter = _KICAD_PREFIX.get(prefix.group(0).upper() if prefix else "", "X")
        nodes = [net for _, _, net in pins]
        if letter in ("R", "C", "L") and len(nodes) == 2:
            # KiCad's own simulator reads 4k7 as 4.7k; write it so ngspice agrees (SIM-01).
            rest = next((b for _a, b in normalize_rkm_values(f"{letter}x a b {value}")[1]), value)
            el = Element(ref=ref if ref[0].upper() == letter else f"{letter}{ref}", nodes=nodes, rest=rest,
                         pin_names=names, value=value, footprint=footprint, where=f"{name}:{ref}", **ident)
        elif letter == "D" and len(nodes) == 2:
            el = Element(ref=ref, nodes=nodes, rest=value or "D", model=value or "D", pin_names=names,
                         value=value, footprint=footprint, where=f"{name}:{ref}", **ident)
        else:
            sub = re.sub(r"[^A-Za-z0-9_]+", "_", value or lib_key or "PART").strip("_") or "PART"
            xref = ref if ref.upper().startswith("X") else f"X{ref}"
            el = Element(ref=xref, nodes=nodes, rest=sub, model=sub, pin_names=names, value=value,
                         footprint=footprint, where=f"{name}:{ref}", **ident)
            if not nodes:
                issues.append(ImportIssue("warning", f"{ref} ({value}) has no connected pins.", f"{name}:{ref}"))
        design.elements.append(el)
    issues.append(ImportIssue(
        "info", "KiCad netlists carry no simulation models; parts map to tiles by value and symbol pin names. "
        "Upload a SPICE deck to simulate the design as-is."))
    design.report = issues
    return design


# ---------------------------------------------------------------------------
# Flattening
# ---------------------------------------------------------------------------


@dataclass
class FlatLeaf:
    """One part after flattening. ``line`` is valid at the top level of a deck."""

    ref: str  # display ref: XINA.RF1 (path then leaf)
    kind: str
    nodes: List[str]  # flat node names (lower-case)
    model: Optional[str]
    line: str  # SPICE line with flat names and evaluated parameters
    path: Tuple[str, ...] = ()
    #: X leaves: the subcircuit definition name and the instance parameters (evaluated).
    subckt: Optional[str] = None
    params: Dict[str, float] = field(default_factory=dict)
    #: The element as written (for X: ports of its definition).
    ports: List[str] = field(default_factory=list)
    pin_names: List[str] = field(default_factory=list)
    value: Optional[float] = None  # R/C/L value in SI units when it is a plain number
    top_ref: str = ""  # the top-level instance this leaf came from
    where: str = ""

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "kind": self.kind, "nodes": list(self.nodes), "model": self.model, "line": self.line,
            "path": list(self.path), "subckt": self.subckt, "params": dict(self.params), "ports": list(self.ports),
            "pin_names": list(self.pin_names), "value": self.value, "top_ref": self.top_ref, "where": self.where,
        }


@dataclass
class FlatDesign:
    leaves: List[FlatLeaf]
    extra_models: List[str]  # models hoisted out of flattened subcircuits (renamed)
    issues: List[ImportIssue]

    def nets(self) -> Dict[str, List[Tuple[str, int]]]:
        out: Dict[str, List[Tuple[str, int]]] = {}
        for lf in self.leaves:
            for i, n in enumerate(lf.nodes):
                out.setdefault(n, []).append((lf.ref, i))
        return out


ExpandFn = Callable[[Element, SubcktDef, Tuple[str, ...]], bool]

_BRACED = re.compile(r"\{[^{}]*\}")


def _scope_for(design: Design, sub: Optional[SubcktDef], inst: Optional[Element],
               parent_scope: Dict[str, object]) -> Dict[str, object]:
    """Parameter scope inside an instance of ``sub``: globals, .subckt defaults, instance
    overrides (evaluated in the parent scope), then the body's own .param lines."""
    scope: Dict[str, object] = dict(parent_scope)
    if sub is None:
        return scope
    for k, v in sub.defaults:
        scope[k.lower()] = v
    if inst is not None:
        for k, v in inst.params.items():
            scope[k.lower()] = evaluate(v, parent_scope)
    for k, v in sub.params:
        scope[k.lower()] = v
    # resolve to numbers now so expressions do not see later shadowing
    resolved: Dict[str, object] = {}
    for k in scope:
        resolved[k] = evaluate(str(scope[k]), scope) if not isinstance(scope[k], (int, float)) else scope[k]
    return resolved


def _subst_braces(text: str, scope: Dict[str, object]) -> str:
    def rep(m: "re.Match[str]") -> str:
        return format_number(evaluate(m.group(0), scope))

    return _BRACED.sub(rep, text)


def _global_scope(design: Design) -> Dict[str, object]:
    scope: Dict[str, object] = {}
    for k, v in design.params:
        scope[k.lower()] = v
    out: Dict[str, object] = {}
    for k in scope:
        try:
            out[k] = evaluate(str(scope[k]), scope)
        except ExprError:
            out[k] = scope[k]
    return out


def plain_value(el_rest: str, scope: Dict[str, object]) -> Optional[float]:
    """Value of an R/C/L from its ``rest`` (first token), evaluated; None if it is not a plain value."""
    toks = split_tokens(el_rest)
    if not toks:
        return None
    t = toks[0]
    if "=" in t and t.lower().split("=", 1)[0] in ("r", "c", "l", "value"):
        t = t.split("=", 1)[1]
    if t.lower() in ("dc",) and len(toks) > 1:
        t = toks[1]
    v = parse_number(t)
    if v is not None:
        return v
    if t.startswith("{") or t.startswith("'"):
        try:
            return evaluate(t, scope)
        except ExprError:
            return None
    return None


def flatten(design: Design, expand: Optional[ExpandFn] = None) -> FlatDesign:
    """Expand subcircuit instances for which ``expand(inst, definition, path)`` is true.

    Instances that are not expanded stay X leaves (their definition is emitted with the deck).
    Expansion needs the instance parameters to evaluate; if they do not, the instance stays a
    leaf and a warning says why.
    """
    issues: List[ImportIssue] = []
    leaves: List[FlatLeaf] = []
    hoisted: List[str] = []
    gscope = _global_scope(design)
    globals_low = {g.lower() for g in design.globals} | set(GROUND_NAMES)

    def flat_node(node: str, path: Tuple[str, ...], portmap: Dict[str, str]) -> str:
        low = node.lower()
        if low in portmap:
            return portmap[low]
        if low in globals_low or not path:
            return low
        return ".".join(p.lower() for p in path) + "." + low

    def visit(elements: Sequence[Element], path: Tuple[str, ...], portmap: Dict[str, str],
              scope: Dict[str, object], defs: Dict[str, SubcktDef], models: Dict[str, ModelDef],
              top_ref: Optional[str]) -> None:
        model_rename: Dict[str, str] = {}
        if path:
            for mk, md in models.items():
                new = f"{md.name}__{'_'.join(path)}"
                model_rename[mk] = new
                try:
                    text = _subst_braces(md.text, scope)
                except ExprError:
                    text = md.text
                hoisted.append(re.sub(r"^(\.model\s+)" + re.escape(md.name), r"\g<1>" + new, text, flags=re.I))
        for el in elements:
            here = path + (el.ref,)
            tref = top_ref or el.ref
            sub = None
            if el.kind == "X" and el.model:
                sub = defs.get(el.model.lower()) or design.subckts.get(el.model.lower())
            if sub is not None and expand is not None and expand(el, sub, path):
                if len(el.nodes) != len(sub.ports):
                    issues.append(ImportIssue(
                        "error", f"{'.'.join(here)}: {len(el.nodes)} nodes but '{sub.name}' has {len(sub.ports)} ports.",
                        el.where))
                else:
                    try:
                        inner_scope = _scope_for(design, sub, el, scope)
                    except ExprError as exc:
                        issues.append(ImportIssue(
                            "warning", f"{'.'.join(here)} kept as one block: its parameters do not evaluate ({exc}).",
                            el.where))
                    else:
                        pm = {p.lower(): flat_node(n, path, portmap) for p, n in zip(sub.ports, el.nodes)}
                        visit(sub.elements, here, pm, inner_scope, {**defs, **sub.subckts},
                              sub.models, tref)
                        continue
            nodes = [flat_node(n, path, portmap) for n in el.nodes]
            ref = ".".join(here)
            emit_ref = ref if not path else f"{el.ref[0]}.{'.'.join(p for p in path)}.{el.ref}"
            rest = el.rest
            params: Dict[str, float] = {}
            if path:
                try:
                    rest = _subst_braces(rest, scope)
                except ExprError as exc:
                    issues.append(ImportIssue("warning", f"{ref}: {exc}; kept as written.", el.where))
                if el.model and el.model.lower() in model_rename:
                    rest = re.sub(r"(?<![\w.])" + re.escape(el.model) + r"(?![\w.])", model_rename[el.model.lower()], rest, count=1)
                if el.kind == "X" and el.params:
                    for k, v in el.params.items():
                        try:
                            params[k] = evaluate(v, scope)
                        except ExprError:
                            pass
                if el.kind in ("F", "H", "W") and el.model:
                    rest = re.sub(r"(?<![\w.])" + re.escape(el.model) + r"(?![\w.])",
                                  f"{el.model[0]}.{'.'.join(path)}.{el.model}", rest, count=1)
                if el.kind in ("B", "E", "G") or re.search(r"\b[vi]\(", rest, re.I):
                    local_refs = {e.ref.lower() for e in elements}
                    rest = _rename_vectors(
                        rest, lambda n: flat_node(n, path, portmap),
                        lambda s: f"{s[0]}.{'.'.join(path)}.{s}" if s.lower() in local_refs else s)
                    try:
                        rest = _subst_bare_params(rest, scope)
                    except ExprError as exc:
                        issues.append(ImportIssue("warning", f"{ref}: {exc}; kept as written.", el.where))
            elif el.kind == "X" and el.params:
                for k, v in el.params.items():
                    try:
                        params[k] = evaluate(v, scope)
                    except ExprError:
                        pass
            value = plain_value(rest, scope) if el.kind in ("R", "C", "L") else None
            leaves.append(FlatLeaf(
                ref=ref, kind=el.kind, nodes=nodes, model=el.model, line=" ".join([emit_ref, *nodes, rest]).rstrip(),
                path=path, subckt=sub.name if sub is not None else None, params=params,
                ports=list(sub.ports) if sub is not None else [], pin_names=list(el.pin_names), value=value,
                top_ref=tref, where=el.where,
            ))

    visit(design.elements, (), {}, gscope, design.subckts, design.models, None)
    return FlatDesign(leaves=leaves, extra_models=hoisted, issues=issues)


_IDENT = re.compile(r"(?<![\w.])([A-Za-z_]\w*)(?![\w.(])")
_RESERVED_IDS = {"time", "temper", "hertz", "pi", "e", "v", "i"}


def _subst_bare_params(text: str, scope: Dict[str, object]) -> str:
    """Replace bare parameter names in a behavioural expression by their values. Vector calls
    ``v(..)``/``i(..)`` are protected so node names are never touched."""
    keep: List[str] = []

    def protect(m: "re.Match[str]") -> str:
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"

    body = _VEC_IN_EXPR.sub(protect, text)

    def rep(m: "re.Match[str]") -> str:
        name = m.group(1)
        low = name.lower()
        if low in _RESERVED_IDS or low not in scope:
            return name
        val = scope[low]
        if not isinstance(val, (int, float)):
            val = evaluate(str(val), scope)
        return format_number(float(val))

    # only substitute inside the expression part (after '=' of V=/I=/value=), not keywords
    head, sep, expr = body.partition("=")
    if sep and re.fullmatch(r"\s*[A-Za-z]+\s*", head):
        body = head + sep + _IDENT.sub(rep, expr)
    else:
        body = _IDENT.sub(rep, body)
    return re.sub("\x00(\\d+)\x00", lambda m: keep[int(m.group(1))], body)


_VEC_IN_EXPR = re.compile(r"\b([vi])\(\s*([^(),\s]+)\s*(?:,\s*([^()\s]+)\s*)?\)", re.I)


def _rename_vectors(text: str, rename: Callable[[str], str],
                    rename_source: Optional[Callable[[str], str]] = None) -> str:
    def rep(m: "re.Match[str]") -> str:
        fn = m.group(1)
        if fn.lower() == "i":
            if rename_source is None or m.group(3):
                return m.group(0)
            return f"{fn}({rename_source(m.group(2))})"
        a = rename(m.group(2))
        if m.group(3):
            return f"{fn}({a},{rename(m.group(3))})"
        return f"{fn}({a})"

    return _VEC_IN_EXPR.sub(rep, text)


def flat_deck(design: Design, flat: FlatDesign, *, leaves: Optional[Sequence[FlatLeaf]] = None,
              extra_lines: Sequence[str] = (), directives: Optional[Sequence[Directive]] = None,
              title: Optional[str] = None) -> str:
    """Write a deck from flattened leaves: every definition of the design is kept (unexpanded X
    leaves still need them), followed by the leaf lines, ``extra_lines`` and the directives."""
    out: List[str] = [title if title is not None else (design.title or "* Tessera design")]
    out.append("* Written by Tessera from the flattened design IR")
    if design.globals:
        out.append(".global " + " ".join(design.globals))
    for k, v in design.params:
        out.append(f".param {k}={v}")
    out.extend(design.funcs)
    for m in design.models.values():
        out.append(m.text)
    out.extend(flat.extra_models)
    for s in design.subckts.values():
        s.write(out)
    for lf in (flat.leaves if leaves is None else leaves):
        out.append(lf.line)
    out.extend(extra_lines)
    for d in (design.directives if directives is None else directives):
        if d.keyword == ".end":
            continue
        out.append(d.text)
    out.append(".end")
    return "\n".join(_wrap(line) for line in out) + "\n"
