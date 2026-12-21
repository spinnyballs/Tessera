"""Run an imported SPICE deck as it is, in a sandboxed batch ngspice (ADR-002 stage 1, issue #43).

The deck's own analyses (``.op``/``.dc``/``.ac``/``.tran``) and ``.meas`` lines are kept. The
runner only adds output plumbing (see ``prepare_deck``): a ``.save`` list, so a large design does
not keep every internal node, ``.options interp`` for transients, and a fixed control block that
writes each analysis to a raw file.

Sandbox (ADR-002 decision 2):
- batch mode only; ``.control``/``.endc``, ``shell``/``system`` lines and ``*ng_script`` decks are
  rejected, and ``*#`` comments (which ngspice runs as commands) are made plain comments,
- models that start a program or load a library (``d_process``, ``d_cosim``) are rejected,
- ``.include``/``.lib`` and the file parameters of models may only name files uploaded with the
  deck, and ``.options`` may not name files at all,
- the rules follow how ngspice reads a deck, not only how its manual writes one: any card that
  starts with ``.inc`` is an include, ``name "value"`` means ``name="value"``, and so on,
- wall-clock timeout, output-size cap (waveform file + log) and memory cap,
- callers serialize runs (the Studio backend holds its simulation lock).
"""

from __future__ import annotations

import gc
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Protocol, Sequence, Set, Tuple

import numpy as np

from .spice_expr import normalize_rkm_values
from .band_filter import BandSettings, band_measurements, band_rows
from .spice_sim import _ensure_ngspice

# ---------------------------------------------------------------------------
# Limits (overridable per call; env defaults so a slow laptop can raise them)
# ---------------------------------------------------------------------------


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


DEFAULT_TIMEOUT_S = _env_float("TESSERA_SPICE_TIMEOUT_S", 600.0)
MAX_TIMEOUT_S = 1800.0
DEFAULT_MAX_OUTPUT_MB = _env_float("TESSERA_SPICE_MAX_OUTPUT_MB", 512.0)
DEFAULT_MAX_MEMORY_MB = _env_float("TESSERA_SPICE_MAX_MEMORY_MB", 2048.0)
MAX_FILES = 16
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_BYTES = 8 * 1024 * 1024
# ngspice turns each par('...') in .meas/.save/.print/.plot/.four lines into a B-source node pa_NN
# and stops the run at the 101st ("ERROR: More than 99 function calls to par()"; checked in ngspice
# 42 and 47: 100 run, 101 do not).
MAX_PAR_CALLS = 100
DEFAULT_MAX_POINTS = 2000
MAX_POINTS = 20000
MAX_SIGNALS = 64
DEFAULT_SIGNAL_LIMIT = 12

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RESERVED_NAMES = {"spinit", ".spiceinit", "spice.rc", "tessera_run.cir", "tessera_run.log"}

UNITS = {"voltage": "V", "current": "A", "time": "s", "frequency": "Hz", "notype": "", "impedance": "Ohm"}


class DeckRejected(ValueError):
    """The deck breaks a sandbox rule or cannot be simulated with what was uploaded."""


class DeckRunError(RuntimeError):
    """ngspice failed, timed out or hit a resource cap."""


class DeckCancelled(Exception):
    """The user cancelled the run; ngspice was stopped. Deliberately not a DeckRunError, so callers
    that skip one failed run and carry on (the Sub-CCT evaluation) stop the whole job instead."""


class CancelFlag(Protocol):
    """Anything with ``is_set()``, e.g. ``threading.Event``. Checked between and during ngspice runs."""

    def is_set(self) -> bool: ...


def check_cancel(cancel: Optional[CancelFlag]) -> None:
    if cancel is not None and cancel.is_set():
        raise DeckCancelled("Cancelled.")


@dataclass
class DeckLine:
    file: str
    line_no: int
    text: str  # continuation lines joined, comments stripped, original case


@dataclass
class DeckInfo:
    analyses: List[str] = field(default_factory=list)  # 'op', 'dc', 'ac', 'tran', ...
    subckts_defined: Set[str] = field(default_factory=set)
    models_defined: Set[str] = field(default_factory=set)
    top_nodes: List[str] = field(default_factory=list)
    meas_vectors: List[str] = field(default_factory=list)
    par_count: int = 0  # par('...') expressions; ngspice turns each into node pa_NN
    has_save: bool = False
    tran_args: Optional[List[str]] = None


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def logical_lines(text: str, file: str) -> List[DeckLine]:
    """Join ``+`` continuations and drop comments. The first line of a SPICE deck is its title."""
    out: List[DeckLine] = []
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        stripped = line.lstrip()
        if stripped.startswith("+") and out:
            out[-1].text += " " + _strip_inline_comment(stripped[1:]).strip()
            continue
        if not stripped or stripped.startswith("*"):
            continue
        out.append(DeckLine(file, i, _strip_inline_comment(stripped).strip()))
    return [ln for ln in out if ln.text]


def _strip_inline_comment(s: str) -> str:
    # ngspice inline comments: ';' anywhere, '$ ' (dollar followed by space), '//'.
    s = s.split(";", 1)[0]
    s = re.split(r"\$\s|//", s, maxsplit=1)[0]
    return s


def _check_bundle_path(target: str, bundle: Set[str], where: str) -> None:
    clean = target.replace("\\", "/")
    if clean.startswith("/") or re.match(r"^[A-Za-z]:", clean) or clean.startswith("~"):
        raise DeckRejected(f"{where}: '{target}' is an absolute path. Upload the file with the deck instead.")
    if ".." in clean.split("/"):
        raise DeckRejected(f"{where}: '{target}' points outside the uploaded files.")
    if clean not in bundle:
        raise DeckRejected(
            f"{where}: '{target}' was not uploaded with the deck. Add it to the upload (uploaded: "
            f"{', '.join(sorted(bundle)) or 'none'})."
        )


_FORBIDDEN_DOT = (".control", ".endc")
_FORBIDDEN_CMDS = ("shell", "system", "exec", "!")
_FILE_PARAM = re.compile(r"\b(?:input_|state_|process_)?file\s*=\s*[\"']?([^\"'\s)]+)", re.I)

#: ngspice skips these before it looks at the first character of a line
_LEAD = r"(?:[^\S\n]|\ufeff)*"
#: ``*#`` starts a command, and ngspice turns some other first characters (``=``, ``:``, a form feed) into ``*``
_COMMAND_COMMENT = re.compile(rf"^({_LEAD}[^\w\s]?)#", re.M)
#: XSPICE code models that start a program or load a library
_PROGRAM_MODELS = {"d_process", "d_cosim"}
#: Model types that ngspice builds in. They take numbers only; every other type is a code model.
_NATIVE_MODELS = {
    "r", "res", "c", "cap", "l", "ind", "d", "npn", "pnp", "nmos", "pmos", "vdmos", "vdmosn", "vdmosp", "njf", "pjf",
    "nmf", "pmf", "nhfet", "phfet", "sw", "csw", "vswitch", "iswitch", "ltra", "txl", "cpl", "urc",
}
#: Cards that end or drop something: a ``+`` after one of them continues an earlier line, or nothing.
_NOT_CONTINUED = (".end", ".inc", ".lib", ".title", ".else", ".if")
_TOKEN_SEPARATORS = re.compile(r"[\s=,\"'()\[\]{}<>]+")


@dataclass
class _Card:
    line_no: int
    raw: str  # as uploaded, continuation lines joined
    text: str  # the same without ``;`` and ``//`` comments, the two ngspice always drops


def _cards(text: str, name: str, main: bool) -> List[_Card]:
    """The deck's lines as ngspice reads them. Unlike ``logical_lines`` this only takes a newline as a
    line end and only drops comments that ngspice drops, so nothing can hide behind the difference."""
    out: List[Tuple[int, List[str], List[str]]] = []  # line number, raw pieces, pieces without comments
    for no, line in enumerate(text.split("\n"), start=1):
        raw = re.sub(rf"^{_LEAD}", "", line).rstrip()
        if not raw or raw.startswith("*") or (main and no == 1 and not raw.startswith(".")):
            continue  # nothing, a comment, or the title
        if raw.endswith("\\\\"):
            raise DeckRejected(f"{name} line {no}: continue a line with '+' on the next one, not with '\\\\'.")
        bare = re.split(r";|//", raw, maxsplit=1)[0].strip()
        if not raw.startswith("+"):
            out.append((no, [raw], [bare]))
            continue
        start = out[-1][1][0] if out else ""
        if not re.match(r"[.\w]", start) or start.lower().startswith(_NOT_CONTINUED):
            raise DeckRejected(f"{name} line {no}: this '+' line does not continue a part or a model.")
        out[-1][1].append(raw[1:].strip())
        out[-1][2].append(bare[1:].strip())
    return [_Card(no, " ".join(raws), " ".join(bares).strip()) for no, raws, bares in out]


def _check_card(card: _Card, bundle: Set[str], where: str, main: bool, text_params: bool) -> None:
    head = card.text.split()[0].lower() if card.text else ""
    names = [t for t in _TOKEN_SEPARATORS.split(card.raw) if t]
    for t in names:
        if t.lower() in _PROGRAM_MODELS:
            raise DeckRejected(f"{where}: '{t}' models start other programs and are not allowed.")
        if t.lower() == "measoutfile":
            raise DeckRejected(f"{where}: '{t}' writes a file and is not allowed.")
    if re.search(r"^'|\{|^\..*'", head):
        raise DeckRejected(f"{where}: a line cannot start with an expression.")

    if head.startswith((".inc", ".lib")):
        rest = card.text[len(head):].strip()
        quoted = re.match(r"([\"'])(.*?)\1", rest)
        words = rest.split()
        # in a library file, `.lib name` starts a section; anywhere else it includes a file
        if head.startswith(".lib") and not main and words and (len(words) == 1 or words[1].startswith("$")):
            return
        if not words:
            raise DeckRejected(f"{where}: {head} needs a file name.")
        _check_bundle_path(quoted.group(2) if quoted else words[0].strip("\"'"), bundle, where)
        _check_no_parent(rest, where)
    elif head.startswith(".model"):
        _check_model(card, bundle, where, text_params)
    else:
        if head.startswith(".opt"):
            words = [t for t in _TOKEN_SEPARATORS.split(card.text) if t]
            bad = next((t for t in words if re.search(r"(file|path)$", t, re.I)), None)
            if bad:
                raise DeckRejected(f"{where}: the option '{bad}' names a file and is not allowed.")
            if text_params and re.search(r"[{']", card.text):
                raise DeckRejected(f"{where}: options cannot use expressions in a deck with text parameters.")
        _check_file_names(card, bundle, where, ("state_file", "input_file", "process_file"))
        for m in _FILE_PARAM.finditer(card.text):
            _check_bundle_path(m.group(1), bundle, where)


def _check_model(card: _Card, bundle: Set[str], where: str, text_params: bool) -> None:
    """A code model may read a file, so its type and file names must be plain to see."""
    words = [w for w in re.split(r"[\s=,()\"]+", card.text) if w]
    kind = words[2].lower() if len(words) > 2 else ""
    if kind and (re.search(r"[{']", words[1]) or not re.fullmatch(r"(?:ako:)?[a-z_]\w*", kind)):
        raise DeckRejected(f"{where}: write the name and type of the model out ('{words[1]} {words[2]}').")
    _check_file_names(card, bundle, where, ("state_file", "input_file", "process_file"))
    if kind in _NATIVE_MODELS:
        return
    _check_file_names(card, bundle, where)
    if text_params and re.search(r"[{']", card.raw):
        raise DeckRejected(f"{where}: a '{kind}' model cannot use expressions in a deck with text parameters.")
    # `name={value}` is a number; an expression anywhere else could stand for the name of a parameter
    if re.search(r"[{']", re.sub(r"=\s*(?:\{[^{}]*\}|'[^']*'|\[[^\[\]]*\])", "", card.text)):
        raise DeckRejected(f"{where}: write the parameters of a '{kind}' model as name=value.")


def _check_file_names(card: _Card, bundle: Set[str], where: str, names: Optional[Tuple[str, ...]] = None) -> None:
    """Every ``<name> <value>`` or ``<name>=<value>`` whose name ends in ``file`` (or is one of ``names``)."""
    words = [t for t in _TOKEN_SEPARATORS.split(card.raw if names else card.text) if t]
    for i, t in enumerate(words):
        if t.lower() in names if names else t.lower().endswith("file"):
            if i + 1 == len(words):
                raise DeckRejected(f"{where}: '{t}' needs a file name.")
            _check_bundle_path(words[i + 1], bundle, where)
            _check_no_parent(card.raw, where)


def _check_no_parent(text: str, where: str) -> None:
    if re.search(r"(?:^|[\\/\s\"'])\.\.(?:[\\/\s\"']|$)", text):
        raise DeckRejected(f"{where}: '..' points outside the uploaded files.")


def _plain_text(text: str) -> str:
    """The deck as it is checked and handed to ngspice: without carriage returns (ngspice drops them,
    also inside a word) and with ``*#`` comments that it cannot take for commands."""
    return _COMMAND_COMMENT.sub(r"\1 #", text.replace("\r", ""))


def validate_bundle(main_name: str, files: Dict[str, str], *, internal: bool = False) -> None:
    """Apply the sandbox rules to the deck and every uploaded include file.

    ``internal``: the deck was written by Tessera itself (a Sub-CCT, whole-design or recombined deck
    built from an upload that already passed these checks). The upload size caps are for what a user
    sends; Tessera's own decks embed replayed waveforms and the back-annotated board, so they can be
    larger, and ngspice's time and memory limits bound them instead. Every other rule still applies.
    """
    if main_name not in files:
        raise DeckRejected(f"Main deck '{main_name}' is not in the upload.")
    if len(files) > MAX_FILES:
        raise DeckRejected(f"Too many files ({len(files)}); at most {MAX_FILES} per run.")
    total = 0
    for name, text in files.items():
        segs = name.split("/")
        if (
            len(segs) > 3
            or not all(_SAFE_NAME.match(seg) for seg in segs)
            or name.lower() in _RESERVED_NAMES
            or name.lower().startswith("tessera_")
        ):
            raise DeckRejected(
                f"File name '{name}' is not allowed (letters, digits, '.', '_', '-'; up to two folder levels; "
                "no '..' or dot files)."
            )
        size = len(text.encode("utf-8"))
        if size > MAX_FILE_BYTES and not internal:
            raise DeckRejected(f"'{name}' is {size / 1e6:.1f} MB; the limit is {MAX_FILE_BYTES / 1e6:.0f} MB per file.")
        total += size
        if "\x00" in text:
            raise DeckRejected(f"'{name}' is not a text file.")
    if total > MAX_BUNDLE_BYTES and not internal:
        raise DeckRejected(f"Upload is {total / 1e6:.1f} MB; the limit is {MAX_BUNDLE_BYTES / 1e6:.0f} MB.")

    files = {name: _plain_text(text) for name, text in files.items()}
    bundle = set(files)
    cards = {name: _cards(text, name, name == main_name) for name, text in files.items()}
    #: a quoted parameter is text that ngspice pastes in wherever {name} stands
    text_params = any('"' in c.raw and not c.raw.lower().startswith((".model", ".inc", ".lib"))
                      for cs in cards.values() for c in cs)
    for name, text in files.items():
        first = text.lstrip().splitlines()[0].strip().lower() if text.strip() else ""
        if first.startswith("*ng_script"):
            raise DeckRejected(f"{name}: '*ng_script' control scripts are not allowed; upload a circuit deck.")
        for raw_no, raw in enumerate(text.splitlines(), start=1):
            low = raw.strip("\ufeff \t\r\n\x0b\x0c").lower()
            if not low:
                continue
            # A commented-out .control is harmless, but `.control` must never appear as a command.
            word = low.split()[0]
            if word in _FORBIDDEN_DOT or low.startswith(_FORBIDDEN_DOT):
                raise DeckRejected(
                    f"{name} line {raw_no}: '.control' blocks are not allowed. Tessera runs decks in batch mode; "
                    "put results in .meas lines instead."
                )
            if word in _FORBIDDEN_CMDS or low.startswith("!"):
                raise DeckRejected(f"{name} line {raw_no}: '{word}' commands are not allowed.")
        for card in cards[name]:
            _check_card(card, bundle, f"{name} line {card.line_no}", name == main_name, text_params)


_NODE_COUNT = {"r": 2, "c": 2, "l": 2, "v": 2, "i": 2, "d": 2, "e": 4, "g": 4, "f": 2, "h": 2,
               "b": 2, "s": 4, "w": 2, "j": 3, "z": 3, "m": 4, "q": 3, "t": 4, "o": 4, "u": 3, "k": 0, "a": 0}


def _element_nodes(tok: List[str]) -> List[str]:
    kind = tok[0][0].lower()
    if kind == "x":
        rest = [t for t in tok[1:] if "=" not in t]
        return rest[:-1]
    n = _NODE_COUNT.get(kind, 0)
    return [t for t in tok[1 : 1 + n] if "=" not in t and "(" not in t]


_VEC = re.compile(r"\b(v|i|vm|vdb|vp|vr|vi|vph|im|idb|ip|ir|ii)\(\s*([^),\s]+)\s*(?:,\s*([^)\s]+)\s*)?\)", re.I)


def _vectors_in(expr: str) -> List[str]:
    out: List[str] = []
    for m in _VEC.finditer(expr):
        fn = m.group(1).lower()
        base = "i" if fn.startswith("i") else "v"
        out.append(f"{base}({m.group(2).lower()})")
        if m.group(3) and base == "v":
            out.append(f"v({m.group(3).lower()})")
    return out


def analyse_deck(main_name: str, files: Dict[str, str]) -> DeckInfo:
    """Read the deck structure: analyses, definitions, top-level nodes and .meas vectors."""
    info = DeckInfo()
    top_nodes: List[str] = []
    seen_nodes: Set[str] = set()
    for name, text in files.items():
        depth = 0
        lines = logical_lines(text, name)
        if name == main_name and lines and lines[0].line_no == 1:
            lines = lines[1:]  # title line
        for ln in lines:
            tok = ln.text.split()
            head = tok[0].lower()
            if head == ".subckt" and len(tok) > 1:
                info.subckts_defined.add(tok[1].lower())
                depth += 1
                continue
            if head == ".ends":
                depth = max(0, depth - 1)
                continue
            if head == ".model" and len(tok) > 1:
                info.models_defined.add(tok[1].lower())
                continue
            if name != main_name or depth:
                continue
            if head.startswith((".meas", ".save", ".probe", ".four", ".print", ".plot")) and "par(" in ln.text.lower():
                info.par_count += ln.text.lower().count("par(")
            if head in (".op", ".dc", ".ac", ".tran", ".noise", ".tf", ".disto", ".pz", ".sens"):
                info.analyses.append(head[1:])
                if head == ".tran":
                    info.tran_args = tok[1:]
            elif head in (".meas", ".measure"):
                for v in _vectors_in(ln.text):
                    if v not in info.meas_vectors:
                        info.meas_vectors.append(v)
            elif head in (".save", ".probe"):
                info.has_save = True
            elif not head.startswith("."):
                for n in _element_nodes(tok):
                    nl = n.lower()
                    if nl not in ("0", "gnd") and nl not in seen_nodes:
                        seen_nodes.add(nl)
                        top_nodes.append(nl)
    info.top_nodes = top_nodes
    return info


def check_definitions(main_name: str, files: Dict[str, str], info: DeckInfo) -> None:
    """Report subcircuits and diode models the deck uses but never defines."""
    missing: Dict[str, str] = {}
    for name, text in files.items():
        for ln in logical_lines(text, name)[(1 if name == main_name else 0):]:
            tok = ln.text.split()
            kind = tok[0][0].lower()
            if kind == "x":
                rest = [t for t in tok[1:] if "=" not in t]
                if rest:
                    sub = rest[-1].lower()
                    if sub not in info.subckts_defined:
                        missing.setdefault(f"subcircuit '{rest[-1]}'", f"{tok[0]} ({name} line {ln.line_no})")
            elif kind == "d" and len(tok) >= 4:
                model = tok[3].lower()
                if "=" not in model and model not in info.models_defined:
                    missing.setdefault(f"diode model '{tok[3]}'", f"{tok[0]} ({name} line {ln.line_no})")
    if missing:
        items = "; ".join(f"{what}, used by {who}" for what, who in sorted(missing.items()))
        raise DeckRejected(
            f"The deck needs definitions it does not include: {items}. Upload the vendor model or "
            ".lib file with the deck (Tessera has no built-in vendor model library)."
        )


# ---------------------------------------------------------------------------
# Deck preparation
# ---------------------------------------------------------------------------


_SAFE_VECTOR = re.compile(r"[vi]\([a-z0-9_.#:\[\]+-]+\)")


def _normalize_signal(sig: str) -> str:
    s = sig.strip().lower()
    if not s:
        raise DeckRejected("Empty signal name.")
    if not re.fullmatch(r"[a-z0-9_.#:\[\]+-]+|[vi]\([a-z0-9_.#:\[\]+-]+\)", s):
        raise DeckRejected(f"Signal '{sig}' is not a node name or v(...)/i(...) vector.")
    return s if "(" in s else f"v({s})"


def choose_signals(info: DeckInfo, requested: Optional[Sequence[str]]) -> List[str]:
    if requested:
        if len(requested) > MAX_SIGNALS:
            raise DeckRejected(f"At most {MAX_SIGNALS} signals per run.")
        return list(dict.fromkeys(_normalize_signal(s) for s in requested))
    # Default: what the designer measures, then the remaining top-level nodes, capped. Node names
    # go into the control block, so only names that pass the same check as requested signals are
    # picked: KiCad-derived decks carry nets like "unconnected-(D2-Pad4)", which ngspice accepts
    # as a node but cannot parse in a vector list (the whole run then came back empty).
    picks = [v for v in info.meas_vectors if v.startswith("v(") and "." not in v and _SAFE_VECTOR.fullmatch(v)]
    for n in info.top_nodes:
        v = f"v({n})"
        if n.startswith("unconnected-") or not _SAFE_VECTOR.fullmatch(v):
            continue
        if v not in picks:
            picks.append(v)
    return picks[:DEFAULT_SIGNAL_LIMIT]


_PLOT_KINDS = ("op", "dc", "ac", "tran", "noise", "tf", "pz", "sens", "disto")


def prepare_deck(main_text: str, info: DeckInfo, signals: Sequence[str], interp: bool,
                 tran_extra: Sequence[str] = ()) -> str:
    """Append Tessera's output plumbing right before the final ``.end``.

    ``.save`` keeps only the plotted signals and what the ``.meas`` lines read (including the
    ``pa_NN`` nodes ngspice makes for ``par('...')``), and a fixed, server-written control block runs
    the deck's own analyses and writes each plot to a binary raw file. ngspice refuses ``.meas`` in
    batch mode with ``-r``, so the raw files are written from this block instead. The block never
    contains text taken from the upload: signal names are validated by ``_normalize_signal``.

    ``interp`` (off by default) adds ``.options interp``: smaller output on the TSTEP grid, but
    ``.meas`` then runs on interpolated data and can miss short peaks.

    ``tran_extra``: more (validated, saved) vectors for the transient raw file only, such as the ones
    the band filter recomputes PP/RMS rows from; they are not returned as plotted signals.
    """
    extra: List[str] = ["* --- added by Tessera (stage-1 runner): output plumbing only ---"]
    meas_saves = [] if info.has_save else [*info.meas_vectors, *(f"v(pa_{i:02d})" for i in range(info.par_count))]
    saves = list(dict.fromkeys([*signals, *meas_saves]))
    for i in range(0, len(saves), 16):
        extra.append(".save " + " ".join(saves[i : i + 16]))
    if interp and "tran" in info.analyses:
        extra.append(".options interp")
    extra += [".control", "set filetype=binary", "run"]
    for kind in dict.fromkeys(info.analyses):
        if kind in _PLOT_KINDS:
            written = list(dict.fromkeys([*signals, *(tran_extra if kind == "tran" and signals else ())]))
            vecs = " ".join(written) if kind in ("tran", "ac", "dc") and signals else ""
            extra += [f"setplot {kind}1", f"write tessera_{kind}.raw {vecs}".rstrip()]
    extra += ["quit", ".endc"]
    block = "\n".join(extra) + "\n"
    m = list(re.finditer(r"^[ \t]*\.end[ \t]*$", main_text, re.M | re.I))
    if m:
        pos = m[-1].start()
        return main_text[:pos] + block + main_text[pos:]
    return main_text.rstrip("\n") + "\n" + block + ".end\n"


# ---------------------------------------------------------------------------
# Raw file + log parsing
# ---------------------------------------------------------------------------


@dataclass
class RawPlot:
    plotname: str
    complex: bool
    names: List[str]
    types: List[str]
    data: np.ndarray  # (points, vars), float or complex


def read_rawfile(path: str) -> List[RawPlot]:
    """Parse an ngspice raw file (binary via memory map, or ascii) with one or more plots."""
    plots: List[RawPlot] = []
    file_size = os.path.getsize(path)
    with open(path, "rb") as fh:
        while fh.tell() < file_size:
            header: Dict[str, str] = {}
            names: List[str] = []
            types: List[str] = []
            n_vars = 0
            in_vars = False
            line = ""
            while True:
                raw = fh.readline()
                if not raw:
                    return plots
                line = raw.decode("latin-1").rstrip("\r\n")
                if in_vars and line[:1] in ("\t", " ") and len(names) < n_vars:
                    parts = line.split()
                    names.append(parts[1].lower())
                    types.append(parts[2].lower() if len(parts) > 2 else "notype")
                    continue
                in_vars = False
                if line.startswith(("Binary:", "Values:")):
                    break
                if ":" in line:
                    k, v = line.split(":", 1)
                    header[k.strip().lower()] = v.strip()
                    if k.strip().lower() == "variables":
                        in_vars = True
                        n_vars = int(header.get("no. variables", "0"))
            is_complex = "complex" in header.get("flags", "").lower()
            n_points = int(header.get("no. points", "0") or 0)
            if line.startswith("Binary:"):
                width = n_vars * (16 if is_complex else 8)
                offset = fh.tell()
                if n_points <= 0:
                    n_points = (file_size - offset) // width
                cols = n_vars * (2 if is_complex else 1)
                arr = np.memmap(path, dtype="<f8", mode="r", offset=offset, shape=(n_points, cols))
                data = arr[:, 0::2] + 1j * arr[:, 1::2] if is_complex else arr
                fh.seek(offset + n_points * width)
            else:
                toks = fh.read().decode("latin-1").split()
                vals: List[List[complex]] = []
                ti = 0
                for _ in range(n_points):
                    ti += 1  # point index
                    row: List[complex] = []
                    for _v in range(n_vars):
                        t = toks[ti]
                        ti += 1
                        if is_complex:
                            re_s, im_s = t.split(",")
                            row.append(complex(float(re_s), float(im_s)))
                        else:
                            row.append(float(t))
                    vals.append(row)
                data = np.asarray(vals)
            plots.append(RawPlot(header.get("plotname", ""), is_complex, names, types, data))
    return plots


_MEAS_OK = re.compile(r"^\s*([A-Za-z_][\w]*)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)", re.M)
_MEAS_FAIL = re.compile(r"^\s*(?:Error:\s*)?measure\s+(?:\S+\s+)?['\"]?([A-Za-z_]\w*)['\"]?\s+failed", re.M | re.I)


def parse_measurements(log: str, meas_names: Iterable[str]) -> Dict[str, Optional[float]]:
    wanted = {m.lower() for m in meas_names}
    out: Dict[str, Optional[float]] = {}
    for m in _MEAS_OK.finditer(log):
        key = m.group(1).lower()
        if key in wanted and key not in out:
            out[key] = float(m.group(2))
    for name in wanted:
        out.setdefault(name, None)
    return {k: out[k] for k in sorted(out)}


_MEAS_ERR = re.compile(r"^\s*Error:\s*measure\s+['\"]?([A-Za-z_]\w*)['\"]?\s+(?:\S+\s*)?:\s*(.+?)\s*$", re.M | re.I)


def parse_measurement_errors(log: str, meas_names: Iterable[str]) -> Dict[str, str]:
    """ngspice's own reason for each failed ``.meas`` ("out of interval", "no such vector ...")."""
    wanted = {m.lower() for m in meas_names}
    out: Dict[str, str] = {}
    for m in _MEAS_ERR.finditer(log):
        key = m.group(1).lower()
        if key in wanted and key not in out:
            out[key] = m.group(2)
    return out


def _meas_names(main_text: str) -> List[str]:
    names = []
    for ln in logical_lines(main_text, "main")[1:]:
        tok = ln.text.split()
        if tok[0].lower() in (".meas", ".measure") and len(tok) >= 3:
            names.append(tok[2])
    return names


_MISSING_PATTERNS = [
    (re.compile(r"unknown subckt:?\s*(.+)", re.I), "subcircuit"),
    (re.compile(r"could not find a valid modelname", re.I), "model"),
    (re.compile(r"unable to find definition of model\s*(\S+)", re.I), "model"),
    (re.compile(r"model\s+(\S+)\s+not found", re.I), "model"),
    (re.compile(r"no such vector\s*(\S+)", re.I), "vector"),
]


def explain_failure(log: str) -> Optional[str]:
    low = log.lower()
    if "timestep too small" in low or "singular matrix" in low or "operating point could not be" in low:
        return (
            "The circuit did not converge in ngspice (operating point or timestep failure). Check for voltage-source "
            "loops, floating nodes or missing ground; the same deck fails in plain ngspice."
        )
    for pat, kind in _MISSING_PATTERNS:
        m = pat.search(log)
        if m:
            what = m.group(1).strip() if m.groups() else ""
            if kind == "vector":
                return f"A .meas or .save line names a vector the circuit does not have: {what}."
            return (
                f"ngspice could not find a {kind} definition{(': ' + what) if what else ''}. "
                "Upload the vendor model or .lib file with the deck."
            )
    return None


# ---------------------------------------------------------------------------
# Decimation
# ---------------------------------------------------------------------------


def decimate_minmax(x: np.ndarray, y: np.ndarray, max_points: int) -> Tuple[np.ndarray, np.ndarray]:
    """Keep each bin's min and max (in time order) so switching ripple stays visible."""
    n = len(x)
    if n <= max_points:
        return x, y
    bins = max(1, (max_points - 2) // 2)  # two per bin, plus both ends
    edges = np.linspace(0, n, bins + 1).astype(int)
    xs: List[float] = []
    ys: List[float] = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        seg = y[a:b]
        i0 = a + int(np.argmin(seg))
        i1 = a + int(np.argmax(seg))
        keep = {i0, i1}
        if a == 0:
            keep.add(0)  # always keep both ends so the plot spans the whole run
        if b == n:
            keep.add(n - 1)
        for i in sorted(keep):
            xs.append(float(x[i]))
            ys.append(float(y[i]))
    return np.asarray(xs), np.asarray(ys)


def decimate_stride(x: np.ndarray, y: np.ndarray, max_points: int) -> Tuple[np.ndarray, np.ndarray]:
    n = len(x)
    if n <= max_points:
        return x, y
    idx = np.unique(np.linspace(0, n - 1, max_points).astype(int))
    return x[idx], y[idx]


def compress_pwl(x: np.ndarray, y: np.ndarray, tol: float, max_points: int = 50000) -> Tuple[np.ndarray, np.ndarray]:
    """Few PWL points whose straight-line interpolation stays within ``tol`` of every sample.

    Greedy "swinging door": a segment grows while one line from its start can pass within ``tol``
    of every sample so far; it then ends on that line (mid-window slope) above the last sample it
    covers. Repeated time points are dropped (a PWL needs rising time). When the result is longer
    than ``max_points`` the tolerance doubles until it fits.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(x) == 0:
        return x, y
    keep = np.concatenate(([True], np.diff(x) > 0))
    x, y = x[keep], y[keep]
    tol = max(float(tol), 1e-15)
    xs, ys = x.tolist(), y.tolist()
    while True:
        ox, oy = _swinging_door(xs, ys, tol)
        if len(ox) <= max_points:
            return np.asarray(ox), np.asarray(oy)
        tol *= 2.0


def _swinging_door(xs: List[float], ys: List[float], tol: float) -> Tuple[List[float], List[float]]:
    n = len(xs)
    if n <= 2:
        return list(xs), list(ys)
    ox, oy = [xs[0]], [ys[0]]
    ax, ay = xs[0], ys[0]
    lo, hi = -math.inf, math.inf  # slopes from the anchor that pass every sample within tol
    last = 0
    i = 1
    while i < n:
        dx = xs[i] - ax
        nlo = max(lo, (ys[i] - tol - ay) / dx)
        nhi = min(hi, (ys[i] + tol - ay) / dx)
        if nlo > nhi and last > 0 and xs[last] > ax:
            slope = (lo + hi) / 2 if math.isfinite(lo) and math.isfinite(hi) else (ys[last] - ay) / (xs[last] - ax)
            ax, ay = xs[last], ay + slope * (xs[last] - ax)
            ox.append(ax)
            oy.append(ay)
            lo, hi = -math.inf, math.inf
            continue
        lo, hi = nlo, nhi
        last = i
        i += 1
    if ox[-1] != xs[-1]:
        ox.append(xs[-1])
        oy.append(ys[-1])
    return ox, oy


def _finite(a: np.ndarray) -> List[Optional[float]]:
    return [float(v) if math.isfinite(v) else None for v in a]


ANALYSIS_KIND = {
    "transient analysis": "tran",
    "ac analysis": "ac",
    "dc transfer characteristic": "dc",
    "operating point": "op",
    "noise spectral density curves": "noise",
    "transfer function": "tf",
}


def plots_to_json(plots: List[RawPlot], signals: Sequence[str], max_points: int) -> List[Dict[str, object]]:
    wanted = set(signals)
    result: List[Dict[str, object]] = []
    for p in plots:
        kind = ANALYSIS_KIND.get(p.plotname.lower(), p.plotname.lower())
        entry: Dict[str, object] = {"analysis": kind, "plot": p.plotname, "points_total": int(p.data.shape[0])}
        if kind == "op" or p.data.shape[0] == 1:
            entry["values"] = {
                nm: {"value": float(np.real(p.data[0, i])), "unit": UNITS.get(tp, "")}
                for i, (nm, tp) in enumerate(zip(p.names, p.types))
            }
            entry["vectors"] = []
            result.append(entry)
            continue
        scale = np.real(p.data[:, 0])
        entry["scale"] = {"name": p.names[0], "unit": UNITS.get(p.types[0], "")}
        vecs = []
        for i in range(1, len(p.names)):
            nm = _raw_name_to_vector(p.names[i])
            if wanted and nm not in wanted:
                continue
            col = p.data[:, i]
            unit = UNITS.get(p.types[i], "")
            if p.complex:
                mag = np.abs(col)
                xs, mag_d = decimate_stride(scale, mag, max_points)
                _, ph = decimate_stride(scale, np.degrees(np.angle(col)), max_points)
                vecs.append({
                    "name": nm, "unit": unit, "x": _finite(xs), "y": _finite(mag_d),
                    "phase_deg": _finite(ph), "y_kind": "magnitude",
                })
            else:
                dec = decimate_minmax if kind == "tran" else decimate_stride
                xs, ys = dec(scale, np.real(col), max_points)
                vecs.append({"name": nm, "unit": unit, "x": _finite(xs), "y": _finite(ys), "y_kind": "real"})
        entry["vectors"] = vecs
        result.append(entry)
    return result


def capture_vectors(plots: List[RawPlot], names: Sequence[str], rel_tol: float) -> Dict[str, Dict[str, object]]:
    """Full-resolution transient vectors as compressed PWL points (operating point: the value)."""
    out: Dict[str, Dict[str, object]] = {}
    tran = next((p for p in plots if ANALYSIS_KIND.get(p.plotname.lower(), "") == "tran"), None)
    op = next((p for p in plots if ANALYSIS_KIND.get(p.plotname.lower(), "") == "op"), None)
    for plot in (tran, op):
        if plot is None:
            continue
        cols = {_raw_name_to_vector(nm): i for i, nm in enumerate(plot.names)}
        for nm in names:
            if nm in out or nm not in cols:
                continue
            col = np.real(plot.data[:, cols[nm]])
            if plot is op or plot.data.shape[0] == 1:
                out[nm] = {"value": float(col[0])}
                continue
            t = np.real(plot.data[:, 0])
            finite = np.isfinite(col)
            t, col = t[finite], col[finite]
            swing = float(np.ptp(col)) if len(col) else 0.0
            tol = max(swing * rel_tol, 1e-12 if nm.startswith("i(") else 1e-9)
            xs, ys = compress_pwl(t, col, tol)
            out[nm] = {"t": xs.tolist(), "y": ys.tolist(), "points_total": int(len(t))}
    return out


def _band_from_plots(plots: List[RawPlot], deck_text: str, band: Optional[BandSettings]) -> Dict[str, dict]:
    """PP/RMS ``.meas`` rows recomputed from the transient plot (full resolution): through ``band``
    where it is active, and checked for zero-length rows and fast spikes whatever the band."""
    tran = next((p for p in plots if ANALYSIS_KIND.get(p.plotname.lower(), "") == "tran"), None)
    rows = band_rows(deck_text)
    if tran is None or tran.data.shape[0] < 2 or not rows:
        return {}
    cols = {_raw_name_to_vector(nm): i for i, nm in enumerate(tran.names)}
    t = np.real(tran.data[:, 0])
    vecs = {r.vector: np.real(tran.data[:, cols[r.vector]]) for r in rows if r.vector in cols}
    return band_measurements(t, vecs, rows, band)


def _raw_name_to_vector(raw: str) -> str:
    s = raw.lower()
    if s.startswith(("v(", "i(")):
        return s
    if s.endswith("#branch"):
        return f"i({s[: -len('#branch')]})"
    return f"v({s})"


# ---------------------------------------------------------------------------
# Process supervision
# ---------------------------------------------------------------------------


def _posix_limits(max_memory_bytes: int):  # pragma: no cover - runs in the child
    def _apply() -> None:
        import resource

        try:
            resource.setrlimit(resource.RLIMIT_AS, (max_memory_bytes, max_memory_bytes))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            pass

    return _apply


def _windows_working_set(proc: subprocess.Popen) -> Optional[int]:  # pragma: no cover - Windows only
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        handle = int(proc._handle)  # type: ignore[attr-defined]
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return int(max(pmc.PagefileUsage, pmc.WorkingSetSize))
    except Exception:
        return None
    return None


def _ngspice_version(exe: str) -> str:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        out = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=10, creationflags=flags)
        m = re.search(r"ngspice-?\s*(\d+[\w.]*)", out.stdout + out.stderr)
        return m.group(1) if m else ""
    except Exception:
        return ""


def normalize_bundle_values(main_name: str, files: Dict[str, str]) -> Tuple[Dict[str, str], List[str]]:
    """Rewrite RKM values (``4k7``, ``2R2``) on R/C/L lines so ngspice reads what the designer meant.

    ngspice 42 reads ``4k7`` as 4 k; LTspice, KiCad and Tessera's own IR read 4.7 k (audit SIM-01).
    Returns the new bundle and one note per rewritten value.
    """
    out: Dict[str, str] = {}
    notes: List[str] = []
    for name, text in files.items():
        lines = text.splitlines(keepends=True)
        changed = False
        for i, raw in enumerate(lines):
            if name == main_name and i == 0:
                continue  # title line
            new, ch = normalize_rkm_values(raw)
            if ch:
                lines[i] = new
                changed = True
                ref = raw.split()[0]
                notes.extend(f"{ref}: {a} -> {b}" for a, b in ch)
        out[name] = "".join(lines) if changed else text
    return out, notes


_MEAS_KINDS = ("ac", "dc", "tran", "op", "noise", "sp", "tf", "disto", "pz", "sens")


def analysis_passes(main_text: str, analyses: Sequence[str]) -> List[List[str]]:
    """Group the deck's analyses into ngspice runs so that every ``.meas`` gets evaluated.

    ngspice evaluates ``.meas`` lines only against the last analysis it ran, so a deck with ``.ac``
    and ``.tran`` loses its AC measurements (audit RT-06). When the deck measures in an analysis
    that is not the last one, each analysis kind runs on its own. One pass otherwise.
    """
    kinds = list(dict.fromkeys(analyses))
    if len(kinds) < 2:
        return [kinds]
    meas_kinds: List[str] = []
    for ln in logical_lines(main_text, "main")[1:]:
        tok = ln.text.split()
        if tok[0].lower() in (".meas", ".measure") and len(tok) >= 2 and tok[1].lower() in _MEAS_KINDS:
            meas_kinds.append(tok[1].lower())
    if not meas_kinds or set(meas_kinds) <= {kinds[-1]}:
        return [kinds]
    return [[k] for k in kinds]


def deck_for_pass(main_text: str, keep: Sequence[str]) -> str:
    """Comment out the top-level analysis and ``.meas`` lines of every kind not in ``keep``."""
    keep_set = {k.lower() for k in keep}
    out: List[str] = []
    depth = 0
    dropping = False
    for i, raw in enumerate(main_text.splitlines(keepends=True)):
        stripped = raw.lstrip()
        if i == 0:
            out.append(raw)
            continue
        if stripped.startswith("+"):
            out.append(("* " + raw) if dropping else raw)
            continue
        dropping = False
        tok = stripped.split()
        head = tok[0].lower() if tok else ""
        if head == ".subckt":
            depth += 1
        elif head == ".ends":
            depth = max(0, depth - 1)
        elif depth == 0 and head in tuple(f".{k}" for k in _PLOT_KINDS) and head[1:] not in keep_set:
            dropping = True
        elif depth == 0 and head in (".meas", ".measure") and len(tok) >= 2 and tok[1].lower() not in keep_set:
            dropping = True
        out.append(("* [tessera: other analysis pass] " + raw) if dropping else raw)
    return "".join(out)


def run_deck(
    main_name: str,
    files: Dict[str, str],
    *,
    signals: Optional[Sequence[str]] = None,
    max_points: int = DEFAULT_MAX_POINTS,
    timeout_s: Optional[float] = None,
    max_output_mb: Optional[float] = None,
    max_memory_mb: Optional[float] = None,
    interp: bool = False,
    capture: Sequence[str] = (),
    capture_tol: float = 1e-3,
    cancel: Optional[CancelFlag] = None,
    internal: bool = False,
    band: Optional[BandSettings] = None,
) -> Dict[str, object]:
    """Validate, run and parse an uploaded deck. Raises DeckRejected or DeckRunError.

    ``capture``: vectors to return at full resolution as compressed PWL points (``captures``:
    name -> ``{"t", "y", "points_total"}`` for a transient, ``{"value"}`` for an operating point).
    ``capture_tol`` is the PWL error allowed, relative to each vector's peak-to-peak swing.
    ``cancel``: when it is set, ngspice is killed within about half a second and DeckCancelled is raised.
    ``internal``: a deck Tessera wrote itself; see ``validate_bundle``.
    ``band``: recompute PP/RMS ``.meas`` rows through a band filter from the full-resolution
    waveform. Whatever the band, transient PP/RMS rows also get a zero-length-row cleanup and a
    fast-spike check (``band_measurements``: name -> ``{"value", "band", "func", "clean", "dropped",
    "spike"}``; see ``band_filter``).
    """
    check_cancel(cancel)
    validate_bundle(main_name, files, internal=internal)
    info = analyse_deck(main_name, files)
    if not info.analyses:
        raise DeckRejected("The deck has no analysis line (.op, .dc, .ac or .tran), so there is nothing to run.")
    if info.par_count > MAX_PAR_CALLS:
        raise DeckRejected(
            f"The deck uses par('...') {info.par_count} times; ngspice stops past {MAX_PAR_CALLS} "
            "(\"More than 99 function calls to par()\"). Put each expression in a B-source node "
            "(Bx nx 0 V=<expr>) and measure v(nx) instead.")
    check_definitions(main_name, files, info)
    files, rkm_notes = normalize_bundle_values(main_name, files)
    passes = analysis_passes(files[main_name], info.analyses)
    if len(passes) > 1:
        kw = dict(signals=signals, max_points=max_points, timeout_s=timeout_s, max_output_mb=max_output_mb,
                  max_memory_mb=max_memory_mb, interp=interp, capture=capture, capture_tol=capture_tol, cancel=cancel,
                  band=band)
        runs = []
        for keep in passes:
            sub = dict(files)
            sub[main_name] = deck_for_pass(files[main_name], keep)
            runs.append(_run_one_pass(main_name, sub, **kw))  # type: ignore[arg-type]
        res = _merge_passes(main_name, files, info, runs, passes, rkm_notes)
    else:
        res = _run_one_pass(main_name, files, signals=signals, max_points=max_points, timeout_s=timeout_s,
                            max_output_mb=max_output_mb, max_memory_mb=max_memory_mb, interp=interp, capture=capture,
                            capture_tol=capture_tol, cancel=cancel, band=band)
        if rkm_notes:
            res["warnings"].insert(0, _rkm_warning(rkm_notes))  # type: ignore[union-attr]
    zero_pw = zero_width_pulses(files) if "tran" in info.analyses else []
    if zero_pw:
        res["warnings"].append(_pulse_warning(zero_pw, res.get("ngspice_version")))  # type: ignore[union-attr]
    return res


def _rkm_warning(notes: Sequence[str]) -> str:
    shown = "; ".join(notes[:8]) + ("…" if len(notes) > 8 else "")
    return (f"Read {len(notes)} value(s) written with the letter as the decimal point the way LTspice and KiCad do "
            f"({shown}). ngspice on its own would have stopped at the letter (4k7 = 4 k).")


_PULSE_CALL = re.compile(r"\bpulse\s*\(([^)]*)\)", re.I)
_PULSE_BARE = re.compile(r"\bpulse\s+([^()]*)$", re.I)
_ZERO_LITERAL = re.compile(r"^[+-]?(?:0+\.?0*|\.0+)(?:e[+-]?\d+)?[a-z]*$", re.I)


def zero_width_pulses(files: Dict[str, str]) -> List[str]:
    """Names of V/I sources whose PULSE has a literal pulse width of 0 (anywhere in the bundle).

    ngspice changed what that means. Up to ngspice 45 a PW of 0 is "not given": the source holds its
    pulsed level to the end of the run (to the next period, with a jump, when PER is shorter) and
    sets no breakpoint at that edge. From ngspice 46 (voltage sources) and 47 (current sources) it
    is a zero-width pulse with a breakpoint at every corner, as in LTspice. A sawtooth written as
    ``PULSE(0 1 0 {T-10n} 10n 0 T)`` therefore steps over its reset edge on the old versions and
    resolves it on the new ones, which moves every spike that edge causes (docs/investigations/
    2026-12-ngspice-pulse-zero-width.md). Only a literal 0 is seen; a width given as a parameter is not.
    """
    out: List[str] = []
    for name, text in files.items():
        for ln in logical_lines(text, name):
            tok = ln.text.split()
            if not tok or tok[0][0].lower() not in "vi":
                continue
            m = _PULSE_CALL.search(ln.text) or _PULSE_BARE.search(ln.text)
            if not m:
                continue
            args = [a for a in re.split(r"[\s,]+", m.group(1).strip()) if a]
            if len(args) > 5 and _ZERO_LITERAL.match(args[5].strip("{}'")):
                if tok[0] not in out:
                    out.append(tok[0])
    return out


def _pulse_warning(names: Sequence[str], version: object) -> str:
    shown = ", ".join(names[:8]) + ("…" if len(names) > 8 else "")
    return (f"{len(names)} PULSE source(s) have a pulse width of 0 ({shown}). ngspice 46 and newer read that as a "
            "zero-width pulse (a sawtooth, as LTspice does); ngspice 45 and older read 0 as \"not given\", hold the "
            "level and put no breakpoint on that edge, so the solver steps over it. "
            f"This run used ngspice {version or '(unknown version)'}. Fast-edge results (switching spikes, ripple "
            "peak-to-peak) differ between the two; give the pulse a small width of its own (for example 10n) to get "
            "the same waveform on every version.")


def _merge_passes(main_name: str, files: Dict[str, str], info: DeckInfo, runs: List[Dict[str, object]],
                  passes: List[List[str]], rkm_notes: Sequence[str]) -> Dict[str, object]:
    first = runs[0]
    meas: Dict[str, Optional[float]] = {}
    errors: Dict[str, str] = {}
    for r in runs:
        for k, v in r["measurements"].items():  # type: ignore[union-attr]
            if v is not None or k not in meas:
                meas[k] = v
        for k, v in r.get("meas_errors", {}).items():  # type: ignore[union-attr]
            errors.setdefault(k, v)
    errors = {k: v for k, v in errors.items() if meas.get(k) is None}
    warnings: List[str] = []
    if rkm_notes:
        warnings.append(_rkm_warning(rkm_notes))
    warnings.append(
        f"The deck measures in {len(passes)} analyses; ngspice evaluates .meas only for the last analysis it runs, "
        f"so Tessera ran each analysis on its own ({', '.join('.' + p[0] for p in passes)}) and merged the results.")
    failed = sorted(k for k, v in meas.items() if v is None)
    if failed:
        warnings.append(_failed_meas_warning(failed, errors))
    for r in runs:
        for w in r["warnings"]:  # type: ignore[union-attr]
            if ".meas line(s) failed" not in w and w not in warnings:
                warnings.append(w)
    out = dict(first)
    out.update({
        "elapsed_s": round(sum(float(r["elapsed_s"]) for r in runs), 2),  # type: ignore[arg-type]
        "analyses_in_deck": info.analyses,
        "analysis_passes": passes,
        "measurements": {k: meas[k] for k in sorted(meas)},
        "meas_errors": errors,
        "results": [e for r in runs for e in r["results"]],  # type: ignore[union-attr]
        "warnings": warnings,
        "log_tail": "\n".join(f"--- pass {i + 1} (.{p[0]}) ---\n{r['log_tail']}" for i, (p, r) in enumerate(zip(passes, runs))),
    })
    if any("captures" in r for r in runs):
        caps: Dict[str, object] = {}
        for r in runs:
            for k, v in r.get("captures", {}).items():  # type: ignore[union-attr]
                caps.setdefault(k, v)
        out["captures"] = caps
    if any("band_measurements" in r for r in runs):
        bm: Dict[str, object] = {}
        for r in runs:
            for k, v in r.get("band_measurements", {}).items():  # type: ignore[union-attr]
                if v.get("value") is not None or k not in bm:  # type: ignore[union-attr]
                    bm[k] = v
        out["band_measurements"] = bm
    return out


def _failed_meas_warning(failed: Sequence[str], errors: Dict[str, str]) -> str:
    parts = [f"{k} ({errors[k]})" if k in errors else k for k in failed[:12]]
    return f"{len(failed)} .meas line(s) failed: {', '.join(parts)}{'…' if len(failed) > 12 else ''}."


def _run_one_pass(
    main_name: str,
    files: Dict[str, str],
    *,
    signals: Optional[Sequence[str]],
    max_points: int,
    timeout_s: Optional[float],
    max_output_mb: Optional[float],
    max_memory_mb: Optional[float],
    interp: bool,
    capture: Sequence[str],
    capture_tol: float,
    cancel: Optional[CancelFlag],
    band: Optional[BandSettings] = None,
) -> Dict[str, object]:
    check_cancel(cancel)
    info = analyse_deck(main_name, files)
    chosen = choose_signals(info, signals)
    wanted_caps = list(dict.fromkeys(_normalize_signal(c) for c in capture))
    if wanted_caps:
        if len(set(chosen) | set(wanted_caps)) > MAX_SIGNALS:
            raise DeckRejected(f"At most {MAX_SIGNALS} signals per run (plotted plus captured).")
        chosen = list(dict.fromkeys([*chosen, *wanted_caps]))
    max_points = int(min(max(max_points, 50), MAX_POINTS))
    timeout = float(min(timeout_s or DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S))
    out_cap = int((max_output_mb or DEFAULT_MAX_OUTPUT_MB) * 1024 * 1024)
    mem_cap = int((max_memory_mb or DEFAULT_MAX_MEMORY_MB) * 1024 * 1024)

    exe = _ensure_ngspice()
    # the vectors PP/RMS rows read, written to the raw file so band_filter can recompute them
    # (only what the deck saves: Tessera's .save covers every .meas vector unless the deck has its own)
    band_vecs: List[str] = []
    if "tran" in info.analyses and not info.has_save:
        for r in band_rows(files[main_name]):
            try:
                v = _normalize_signal(r.vector)
            except DeckRejected:
                continue
            if v in info.meas_vectors and v not in band_vecs:
                band_vecs.append(v)
    deck_text = prepare_deck(files[main_name], info, chosen, interp, tran_extra=band_vecs)
    meas_names = _meas_names(files[main_name])

    with tempfile.TemporaryDirectory(prefix="tessera_deck_") as tmp:
        for name, text in files.items():
            if name == main_name:
                continue
            dest = os.path.join(tmp, *name.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(_plain_text(text))
        deck_path = os.path.join(tmp, "tessera_run.cir")
        raw_paths = [os.path.join(tmp, f"tessera_{k}.raw") for k in dict.fromkeys(info.analyses) if k in _PLOT_KINDS]
        log_path = os.path.join(tmp, "tessera_run.log")
        with open(deck_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_plain_text(deck_text))

        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPICE_")}
        env["HOME"] = tmp  # no user ~/.spiceinit
        env["USERPROFILE"] = tmp
        kwargs: Dict[str, object] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["preexec_fn"] = _posix_limits(mem_cap)
            kwargs["start_new_session"] = True

        t0 = time.perf_counter()
        with open(log_path, "wb") as log_fh:
            proc = subprocess.Popen(
                [exe, "-b", deck_path],
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=env,
                **kwargs,  # type: ignore[arg-type]
            )
            reason: Optional[str] = None
            cancelled = False
            try:
                while proc.poll() is None:
                    if cancel is not None and cancel.is_set():
                        cancelled = True
                        break
                    elapsed = time.perf_counter() - t0
                    if elapsed > timeout:
                        reason = f"timed out after {timeout:.0f} s (limit TESSERA_SPICE_TIMEOUT_S)"
                        break
                    size = sum(_size(p) for p in raw_paths) + _size(log_path)
                    if size > out_cap:
                        reason = (
                            f"output passed {out_cap / 1048576:.0f} MB (limit TESSERA_SPICE_MAX_OUTPUT_MB). "
                            "Save fewer signals or use a coarser .tran step."
                        )
                        break
                    if os.name == "nt":
                        mem = _windows_working_set(proc)
                        if mem is not None and mem > mem_cap:
                            reason = f"used more than {mem_cap / 1048576:.0f} MB of memory (limit TESSERA_SPICE_MAX_MEMORY_MB)"
                            break
                    dt = 0.1 if elapsed < 2 else 0.5
                    wait = getattr(cancel, "wait", None)
                    if callable(wait):
                        wait(dt)  # a threading.Event wakes at once on cancel
                    else:
                        time.sleep(dt)
            finally:
                if proc.poll() is None:
                    _kill(proc)
        elapsed_s = time.perf_counter() - t0
        if cancelled:
            raise DeckCancelled(f"Cancelled after {elapsed_s:.0f} s; ngspice was stopped.")
        log = _read_tail(log_path, 2_000_000)

        if reason:
            raise DeckRunError(f"ngspice stopped: the run {reason}.")
        written = [p for p in raw_paths if os.path.exists(p)]
        if proc.returncode != 0 or "simulation(s) aborted" in log.lower() or not written:
            hint = explain_failure(log)
            low = log.lower()
            if proc.returncode in (-9, 137) or (proc.returncode and ("memory" in low or "can't allocate" in low)):
                hint = hint or f"ngspice ran out of memory (limit {mem_cap / 1048576:.0f} MB, TESSERA_SPICE_MAX_MEMORY_MB)."
            elif proc.returncode is not None and proc.returncode < 0:
                hint = hint or (
                    f"ngspice crashed (signal {-proc.returncode}). Large decks can also hit the memory limit "
                    f"({mem_cap / 1048576:.0f} MB, TESSERA_SPICE_MAX_MEMORY_MB)."
                )
            raise DeckRunError(
                (hint + "\n\n" if hint else "")
                + f"ngspice produced no results (exit code {proc.returncode}). Last log lines:\n"
                + "\n".join(_clean_log(log).splitlines()[-25:])
            )
        if sum(_size(p) for p in written) + _size(log_path) > out_cap:
            raise DeckRunError(
                f"ngspice stopped: the run output passed {out_cap / 1048576:.0f} MB (limit TESSERA_SPICE_MAX_OUTPUT_MB)."
            )
        plots = [pl for p in written for pl in read_rawfile(p)]
        results = plots_to_json(plots, chosen, max_points)
        captures = capture_vectors(plots, wanted_caps, capture_tol) if wanted_caps else {}
        banded = _band_from_plots(plots, files[main_name], band)
        del plots  # release the memory maps before the temp folder is removed (Windows)
        gc.collect()

    warnings: List[str] = []
    meas = parse_measurements(log, meas_names)
    failed = [k for k, v in meas.items() if v is None]
    meas_errors = {k: v for k, v in parse_measurement_errors(log, meas_names).items() if meas.get(k) is None}
    if failed:
        warnings.append(_failed_meas_warning(failed, meas_errors))
    if not info.has_save:
        warnings.append(
            f"Saved {len(chosen)} signal(s) for plotting plus the .meas vectors; internal subcircuit nodes are not kept."
        )
    if interp and "tran" in info.analyses:
        warnings.append("Transient waveforms are on the deck's TSTEP grid (.options interp).")

    return {
        "deck": main_name,
        "files": sorted(files),
        "ngspice": os.path.basename(exe),
        "ngspice_version": _ngspice_version(exe),
        "elapsed_s": round(elapsed_s, 2),
        "analyses_in_deck": info.analyses,
        "signals": chosen,
        "available_nodes": info.top_nodes,
        "measurements": meas,
        "meas_errors": meas_errors,
        "results": results,
        **({"captures": captures} if wanted_caps else {}),
        **({"band_measurements": banded} if banded else {}),
        "warnings": warnings,
        "log_tail": "\n".join(_clean_log(log).splitlines()[-40:]),
    }


def _kill(proc: subprocess.Popen) -> None:
    """Stop ngspice and wait for it, so the temp folder can be removed (Windows keeps open files locked).
    On POSIX the run has its own session, so the whole process group goes."""
    try:
        if os.name != "nt":
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
        else:  # pragma: no cover - Windows: TerminateProcess
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover
        pass


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _read_tail(path: str, limit: int) -> str:
    size = _size(path)
    with open(path, "rb") as fh:
        if size > limit:
            fh.seek(size - limit)
        return fh.read().decode("utf-8", errors="replace")


def _clean_log(log: str) -> str:
    # ngspice prints a progress counter ("Reference value : ...") with carriage returns.
    lines = []
    for ln in log.replace("\r", "\n").splitlines():
        if ln.strip().startswith("Reference value") or not ln.strip():
            continue
        lines.append(ln)
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - manual check: python -m virtual_bench.deck_runner deck.cir
    import json

    path = sys.argv[1]
    bundle = {os.path.basename(path): open(path, encoding="utf-8").read()}
    for extra in sys.argv[2:]:
        bundle[os.path.basename(extra)] = open(extra, encoding="utf-8").read()
    res = run_deck(os.path.basename(path), bundle)
    print(json.dumps({k: v for k, v in res.items() if k != "results"}, indent=2))
