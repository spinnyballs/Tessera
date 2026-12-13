#!/usr/bin/env python3
"""Translate a Tessera-generated ngspice deck into a Xyce deck, changing only what Xyce cannot read.

Every rewrite is listed in CHANGES (printed with --explain). Usage:
    ng2xyce.py IN.cir OUT.cir [--opts ngspice|xyce|tight] [--print v(v12),...] [--swmode band|mid]
"""
from __future__ import annotations

import argparse
import re
import sys

CHANGES = {
    "sw": "ngspice SW(VT,VH) hysteretic switch -> Xyce VSWITCH(VON=VT+VH, VOFF=VT-VH): the hysteresis band "
          "becomes Xyce's smooth (log-R) transition band. All Tessera SW controls are clean 0/1 edges, so the band "
          "is crossed in ~1 ns.",
    "sw_mid": "ngspice SW(VT,VH) -> Xyce VSWITCH(VON=VT+1m, VOFF=VT-1m): an abrupt switch at VT with no hysteresis.",
    "vdmos": "ngspice VDMOS model -> subcircuit: level-1 NMOS (KP, VTO same, W=L) + Rg/Rd/Rs + Cgs + Cgd "
             "(mean of Cgdmax/Cgdmin) + body diode (IS, CJO, Rb). Xyce's own VDMOS is a different model.",
    "subckt_params": "'.subckt name nodes P=V ...' -> '.subckt name nodes PARAMS: P=V ...' (Xyce syntax).",
    "par_meas": ".meas ... par('expr') -> .measure ... {expr} (Xyce takes an expression directly).",
    "logic": "'&&' -> '&' and '||' -> '|' inside expressions (Xyce logical operators).",
    "control": "ngspice .save / .control ... .endc removed; Xyce writes .measure results to <deck>.mt0 and the "
               "listed waveforms with .print tran.",
    "options": "ngspice .options line -> Xyce .options timeint/device/nonlin (see --opts).",
    "bsrc_braces": "B-source 'V=expr' / 'I=expr' -> 'V={expr}' (Xyce needs braces around an expression with spaces).",
    "hier": "subcircuit-internal nodes in .measure: v(xmcu.t_c) -> v(xmcu:t_c) (Xyce's hierarchy separator is ':'; "
            "Tessera's flattened node names such as xb12.ph are real node names and stay as they are).",
    "pwl_dupes": "PWL time points that repeat (Tessera prints 9 significant digits) -> nudged 1 ps apart. "
                 "ngspice warns about them; Xyce 7.10 accepts them in a small test, so this is a precaution.",
    "pulse_pw0": "PULSE with PW=0 -> PW given explicitly (variant runs only: old ngspice <= 45 meaning, PW=0 -> TSTOP).",
}


def explain() -> str:
    return "\n".join(f"- {k}: {v}" for k, v in CHANGES.items())


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[a-zA-Z]*"


def _kv(body: str) -> dict:
    return {k.upper(): v for k, v in re.findall(r"(\w+)\s*=\s*([^\s)]+)", body)}


def _val(s: str) -> float:
    scale = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
    m = re.match(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)([a-zA-Z]*)", s)
    num, suf = float(m.group(1)), m.group(2).lower()
    for k in ("meg", "t", "g", "k", "m", "u", "n", "p", "f"):
        if suf.startswith(k):
            return num * scale[k]
    return num


def convert(text: str, opts: str = "ngspice", prints=(), swmode: str = "band", pulse_pw0=None) -> tuple[str, list]:
    used = []
    out = []
    lines = []
    for ln in text.splitlines():  # join '+' continuation lines (Xyce reads them too; joined for the rewrites)
        if ln.startswith("+") and lines:
            lines[-1] += " " + ln[1:].strip()
        else:
            lines.append(ln)
    vdmos = {}
    in_control = False
    for ln in lines:
        s = ln.strip()
        low = s.lower()
        if low.startswith(".control"):
            in_control = True
            used.append("control")
            continue
        if in_control:
            if low.startswith(".endc"):
                in_control = False
            continue
        if low.startswith(".save") or low.startswith("* --- added by tessera"):
            continue
        m = re.match(r"\.model\s+(\S+)\s+sw\s*\((.*)\)\s*$", s, re.I)
        if m:
            kv = _kv(m.group(2))
            vt, vh = _val(kv.get("VT", "0")), _val(kv.get("VH", "0"))
            if swmode == "band" and vh > 0:
                von, voff = vt + vh, vt - vh
                used.append("sw")
            else:
                von, voff = vt + 1e-3, vt - 1e-3
                used.append("sw_mid")
            out.append(f".model {m.group(1)} VSWITCH(VON={von:g} VOFF={voff:g} RON={kv.get('RON', '1')} "
                       f"ROFF={kv.get('ROFF', '1e6')})")
            continue
        m = re.match(r"\.model\s+(\S+)\s+vdmos\s*\((.*)\)\s*$", s, re.I)
        if m:
            vdmos[m.group(1).lower()] = (m.group(1), _kv(m.group(2)))
            used.append("vdmos")
            continue
        if low.startswith(".options") or low.startswith(".option "):
            used.append("options")
            out.extend(_options(s, opts))
            continue
        m = re.match(r"(\.subckt\s+\S+)(.*)$", s, re.I)
        if m and "=" in m.group(2) and "params:" not in low:
            toks = m.group(2).split()
            i = next(i for i, t in enumerate(toks) if "=" in t)
            out.append(f"{m.group(1)} {' '.join(toks[:i])} PARAMS: {' '.join(toks[i:])}")
            used.append("subckt_params")
            continue
        if low.startswith(".meas"):
            if "par(" in low:
                s = re.sub(r"par\('([^']*)'\)", r"{\1}", s, flags=re.I)
                used.append("par_meas")
            s = re.sub(r"^\.meas\b", ".measure", s, flags=re.I) if not low.startswith(".measure") else s
            out.append(s)
            continue
        mb = re.match(r"^(B\S+\s+\S+\s+\S+\s+[VI]\s*=\s*)(.*)$", s, re.I)
        if mb and not _one_group(mb.group(2).strip()):
            s = f"{mb.group(1)}{{{mb.group(2).strip().replace('{', '(').replace('}', ')')}}}"
            used.append("bsrc_braces")
        if "PWL(" in s.upper() and not s.startswith("*"):
            s2 = _fix_pwl(s)
            if s2 != s:
                used.append("pwl_dupes")
                s = s2
        if pulse_pw0 is not None and "PULSE(" in s.upper() and not s.startswith("*"):
            s2 = _pulse_pw(s, pulse_pw0)
            if s2 != s:
                used.append("pulse_pw0")
                s = s2
        if ("&&" in s or "||" in s) and not s.startswith("*"):
            s = s.replace("&&", "&").replace("||", "|")
            used.append("logic")
        out.append(s)
    # hierarchical node refs in .measure/.print: ngspice 'xinst.node' -> Xyce 'xinst:node'
    xinst = set()
    depth = 0
    for ln in out:
        l = ln.lower()
        if l.startswith(".subckt"):
            depth += 1
        elif l.startswith(".ends"):
            depth -= 1
        elif depth == 0 and l[:1] == "x":
            xinst.add(l.split()[0])
    def _hier(m):
        a, b = m.group(2), m.group(3)
        if a.lower() in xinst:
            used.append("hier")
            return f"{m.group(1)}({a}:{b.replace('.', ':')})"
        return m.group(0)
    out = [re.sub(r"\b([vViI])\((x[\w]*)\.([\w.]+)\)", _hier, ln) if "(x" in ln.lower() else ln for ln in out]
    prints = [re.sub(r"\b([vViI])\((x[\w]*)\.([\w.]+)\)", _hier, p) for p in prints]
    # VDMOS instances -> subcircuit calls
    if vdmos:
        res = []
        for s in out:
            toks = s.split()
            if toks and toks[0][:1].lower() == "m" and toks[-1].lower() in vdmos:
                name = vdmos[toks[-1].lower()][0]
                nodes = toks[1:4]  # d g s (a 4th node, if any, is the source again in these decks)
                res.append(f"X{toks[0]} {' '.join(nodes)} VDMOS_{name}")
            else:
                res.append(s)
        out = res
        subs = []
        for name, kv in vdmos.values():
            g = lambda k, d: kv.get(k.upper(), d)  # noqa: E731
            cgd = (_val(g("Cgdmax", "0")) + _val(g("Cgdmin", "0"))) / 2
            subs += [
                f"* {CHANGES['vdmos']}",
                f".subckt VDMOS_{name} d g s",
                f"RG g gi {g('Rg', '0.001')}",
                f"RD d di {g('Rd', '0.001')}",
                f"RS si s {g('Rs', '0.001')}",
                f"M1 di gi si si NM_{name} L=1u W=1u",
                f".model NM_{name} NMOS(LEVEL=1 VTO={g('Vto', '1')} KP={g('Kp', '1')})",
                f"CGS gi si {g('Cgs', '0')}",
                f"CGD gi di {cgd:g}",
                f"DB s d DB_{name}",
                f".model DB_{name} D(IS={g('Is', '1e-14')} CJO={g('Cjo', '0')} RS={g('Rb', '0')})",
                ".ends",
            ]
        out = _insert_before_first_instance(out, subs)
    # .print + .end
    body = [ln for ln in out if not re.match(r"^\s*\.end\s*$", ln, re.I)]
    if prints:
        body.append(".print tran format=csv " + " ".join(prints))
    body.append(".end")
    hdr = ["* Translated to Xyce by ng2xyce.py; changes: " + ", ".join(sorted(set(used)))]
    if not body[0].startswith("*"):
        body.insert(0, "* (title)")
    return "\n".join([body[0]] + hdr + body[1:]) + "\n", sorted(set(used))


PWL_EPS = 1e-12


def _fix_pwl(s: str) -> str:
    """Make PWL time points strictly increasing: a repeated time t becomes t + 1 ps (a 1 ps edge instead of a
    vertical step). Tessera writes PWL times with 9 significant digits, so captured points < 0.1 ns apart collapse."""
    i = s.upper().index("PWL(")
    j = s.index(")", i)
    toks = s[i + 4:j].split()
    if len(toks) % 2:
        return s
    t = [_val(x) for x in toks[0::2]]
    changed = False
    for k in range(1, len(t)):
        if t[k] <= t[k - 1]:
            t[k] = t[k - 1] + PWL_EPS
            changed = True
    if not changed:
        return s
    body = " ".join(f"{a:.15g} {b}" for a, b in zip(t, toks[1::2]))
    return s[:i + 4] + body + s[j:]


def _pulse_pw(s: str, pw: str) -> str:
    """PULSE(V1 V2 TD TR TF PW PER) with PW=0 -> PW=<pw> (to mimic ngspice <= 45, where PW=0 meant TSTOP)."""
    m = re.search(r"PULSE\(([^)]*)\)", s, re.I)
    toks = m.group(1).split()
    if len(toks) >= 6 and toks[5] in ("0", "0.0"):
        toks[5] = pw
        return s[:m.start(1)] + " ".join(toks) + s[m.end(1):]
    return s


def _one_group(e: str) -> bool:
    """True when the whole expression is one {...} group."""
    if not e.startswith("{"):
        return False
    depth = 0
    for i, c in enumerate(e):
        depth += c == "{"
        depth -= c == "}"
        if depth == 0:
            return i == len(e) - 1
    return False


def _insert_before_first_instance(out, subs):
    for i, s in enumerate(out):
        if s.lower().startswith(".subckt") or s.lower().startswith(".model"):
            return out[:i] + subs + out[i:]
    return out[:1] + subs + out[1:]


def _options(s: str, opts: str):
    kv = _kv(s)
    lines = [f"* was: {s}"]
    if opts == "xyce":  # Xyce's own defaults (trap, its own error control)
        return lines
    if opts == "tight":
        return lines + [".options timeint method=gear reltol=1e-4 abstol=1e-9", ".options device vntol=1e-6"]
    # "ngspice": carry the deck's choices over where Xyce has an equivalent
    t = []
    if kv.get("METHOD", "").lower() == "gear":
        t.append("method=gear")
    if "RELTOL" in kv:
        t.append(f"reltol={kv['RELTOL']}")
    out = lines + [".options timeint " + " ".join(t)] if t else lines
    if "ABSTOL" in kv or "VNTOL" in kv:
        out.append(".options device " + " ".join(f"{k.lower()}={kv[k]}" for k in ("ABSTOL", "VNTOL") if k in kv))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?")
    ap.add_argument("dst", nargs="?")
    ap.add_argument("--opts", default="ngspice", choices=["ngspice", "xyce", "tight"])
    ap.add_argument("--print", default="v(v12)")
    ap.add_argument("--swmode", default="band", choices=["band", "mid"])
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("--pulse-pw0", default=None, help="replace PW=0 in PULSE sources with this value")
    a = ap.parse_args()
    if a.explain:
        print(explain())
        sys.exit(0)
    txt, used = convert(open(a.src).read(), a.opts, [p for p in a.print.split(",") if p], a.swmode, a.pulse_pw0)
    open(a.dst, "w").write(txt)
    print(a.dst, "changes:", ", ".join(used))
