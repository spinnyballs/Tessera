"""The deck sandbox against ngspice's own reading of a deck (ADR-002 decision 2).

A deck comes from outside: a download, a colleague, an agent. Running it must not run anything
else, nor read or write a file that was not uploaded with it. The rules in ``deck_runner`` used to look for
the documented spelling of each card; ngspice reads more than that. Every deck here did one of
those things on ngspice 47, or is a normal deck the rules must leave alone.
"""

from __future__ import annotations

import subprocess

import pytest

from test_deck_runner import needs_ngspice
from virtual_bench.deck_runner import DeckRejected, DeckRunError, run_deck, validate_bundle

SECRET = "s3cret-0123456789"

#: a clock for the digital code models, and one resistor so that the deck runs
HEAD = """title
V1 a 0 1
R1 a 0 1k
Vc ck 0 PULSE(0 1 0 1n 1n 5u 10u)
A2 [ck] [dck] adc1
.model adc1 adc_bridge(in_low=0.3 in_high=0.7)
"""
MACHINE = "A1 [dck] dck null [q0] st\n"
TAIL = "\n.tran 1u 50u\n.end\n"


@pytest.fixture
def outside(tmp_path):
    """A file on this computer that is not part of the upload."""
    p = tmp_path / "private.txt"
    p.write_text(SECRET + "\n", encoding="utf-8")
    return p


def _refused(body: str, match: str | None = None, **files: str) -> None:
    with pytest.raises(DeckRejected, match=match):
        validate_bundle("d.cir", {"d.cir": HEAD + body + TAIL, **{k.replace("_", "."): v for k, v in files.items()}})


# ---------------------------------------------------------------------------
# Running programs
# ---------------------------------------------------------------------------


@needs_ngspice
@pytest.mark.parametrize("start", ["*#", "  *#", "\t *#", "\ufeff*#", " \ufeff*#", "\x0c*#", "\x0c#", "\r*#", "*\r#", "=#", ":#", "%#", "?#", "[#", "]#"])
def test_comments_are_never_run_as_commands(tmp_path, start):
    """ngspice runs a ``*#`` line as a command, and turns some other first characters into ``*``."""
    marker = tmp_path / "ran"
    deck = HEAD + f"{start}shell echo x > {marker.as_posix()}" + TAIL
    lib = f"* lib\n{start}shell echo x > {marker.as_posix()}\n"
    res = run_deck("d.cir", {"d.cir": deck.replace(".tran", ".include m.lib\n.tran"), "m.lib": lib}, timeout_s=30)
    assert not marker.exists()
    assert res["results"]


@needs_ngspice
def test_comments_after_the_end_are_never_run(tmp_path):
    marker = tmp_path / "ran"
    run_deck("d.cir", {"d.cir": HEAD + TAIL + f"*#shell echo x > {marker.as_posix()}\n"}, timeout_s=30)
    assert not marker.exists()


@pytest.mark.parametrize("line", ["\ufeff.control\nrun\n\ufeff.endc", " \ufeff.control\nrun", "\ufeffshell ls", ".con\rtrol\nrun"])
def test_control_blocks_behind_an_invisible_character(line):
    _refused(line, "not allowed")


@pytest.mark.parametrize("model", [
    '.model st d_process (process_file="/bin/x")',
    '.model st d_process (process_file "/bin/x")',
    '.MODEL st D_PROCESS',
    '.model st\n+ d_process ()',
    '.mo\rdel st d_pro\rcess ()',
    '.modelx st d_process ()',
    '.model st d_cosim (simulation="./x.so")',
])
def test_models_that_start_programs(model):
    _refused(MACHINE + model, "start other programs")


# ---------------------------------------------------------------------------
# Reading files that were not uploaded
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("card", [".incl {f}", ".incX {f}", ".INCLU {f}", ".includes '{f}'", "\ufeff.include {f}", "\ufeff.lib {f} tt",
                                  ".libs {f} tt", '.include "m.lib /../../x"', '.include"{f}"', ".include m.lib\n+ {f}"])
def test_every_spelling_of_include_is_checked(outside, card):
    _refused(card.format(f=outside.as_posix()), m_lib="* lib\n")


#: ``{f}`` is the path, everything else is a way to say "state_file = that path"
STATE_FILE = {
    "with =": '.model st d_state (state_file="{f}")',
    "without =": '.model st d_state (state_file "{f}")',
    "quoted name": '.model st d_state ("state_file" "{f}")',
    "upper case": '.MODEL st D_STATE(STATE_FILE="{f}")',
    "longer card name": '.modelx st d_state (state_file "{f}")',
    "carriage return": '.model st d_state (\r* state_file "{f}")',
    "carriage return in the name": '.mo\rdel st d_st\rate (state_\rfile "{f}")',
    "form feed": '.model st d_state (\x0c* state_file "{f}")',
    "next-line character": '.model st d_state (\x85* state_file "{f}")',
    "dollar": '.model st d_state ($ state_file "{f}")',
    "continued": '.model st d_state\n* note\n+ (state_file\n+ "{f}")',
    "continued after ;": '.model st d_state (;\n+ state_file "{f}")',
    "continued with \\\\": '.model st d_state (state_file \\\\\n"{f}")',
    "continued across .end": '.model st d_state (\n.end\n+ state_file "{f}")',
    "continued across .include": '.model st d_state (\n.include m.lib\n+ state_file "{f}")',
    "continued across a dropped line": '.model st d_state (\n=\n+ state_file "{f}")',
    "text parameter as type": '.param t="d_state"\n.model st {{t}} (state_file="{f}")',
    "text parameter as model name": '.param n="st d_state" m="state_file" f="{f}"\n.model {{n}} d ({{m}} {{f}})',
    "text parameter as type, in quotes": ".param t=\"d_state\"\n.model st 't' (state_file=\"{f}\")",
    "text parameter as name": '.param n="state_file"\n.model st d_state ({{n}}="{f}")',
    "text parameters as name and value": '.param n="state_file" f="{f}"\n.model st d_state ({{n}} {{f}})',
    "text parameter with a name inside": '.param n="1 state_file"\n.model st d_state (clk_delay={{n}} "{f}")',
    "text parameter as whole line": '.param n=".model st d_state(state_file"\n{{n}} "{f}")',
    "text parameter of a subcircuit": '.subckt q dck t="x"\n.model st {{t}} (state_file="{f}")\n.ends\nX1 dck q t="d_state"',
}


@pytest.mark.parametrize("how", STATE_FILE)
def test_model_files_must_be_uploaded(outside, how):
    _refused(MACHINE + STATE_FILE[how].format(f=outside.as_posix()), m_lib="* lib\n")


def test_a_model_split_over_two_files(outside):
    _refused(MACHINE + ".model st d_state (\n.include m.lib", m_lib=f'+ state_file "{outside.as_posix()}")\n')
    _refused(MACHINE + f'.include m.lib\n+ state_file "{outside.as_posix()}")', m_lib=".model st d_state (\n")


@needs_ngspice
@pytest.mark.parametrize("how", ["with =", "without =", "dollar", "text parameter as whole line"])
def test_nothing_of_an_outside_file_comes_back(outside, how):
    deck = HEAD + MACHINE + STATE_FILE[how].format(f=outside.as_posix()) + TAIL
    with pytest.raises((DeckRejected, DeckRunError)) as e:
        run_deck("d.cir", {"d.cir": deck}, timeout_s=30)
    assert SECRET not in str(e.value)


# ---------------------------------------------------------------------------
# Writing files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("opt", [
    ".options measoutfile={f}", '.opt measoutfile="{f}"', '.optiX measoutfile = "{f}"', '.options "measoutfile"="{f}"',
    '.options\n+ measoutfile="{f}"', '.options reltol=1m\r measoutfile="{f}"', '.param n="measoutfile"\n.options {{n}}="{f}"',
    ".options sourcepath={f}",
])
def test_options_cannot_name_a_file(tmp_path, opt):
    _refused(opt.format(f=(tmp_path / "out").as_posix()))


# ---------------------------------------------------------------------------
# What must keep working
# ---------------------------------------------------------------------------

FINE = {
    "banner comments": "*####################\n*# Power stage #\n* plain\n#R9 a 0 1k",
    "include with a comment": '.INCLUDE "m.lib" ; from the vendor file\n.inc m.lib $ again',
    "options": ".options reltol=1e-4 method=gear // tighter\n.opt gmin={g}\n.param g=1e-12",
    "numeric expressions in a code model": "A3 [ck] [d2] adc2\n.param lo=0.2\n.model adc2 adc_bridge(in_low={lo} in_high='lo*3')",
    "vectors in a code model": "A4 a b4 tab\nR4 b4 0 1k\n.model tab pwl(x_array=[0 1 2] y_array=[0 1 4])",
    "a parameter that ends in file": ".param profile=3\nR5 a 0 {profile*1k}",
    "expressions in a native model": "D1 a 0 dd\n.param is0=1e-14\n.model dd D(is={is0} n='1+0')",
    "a continued resistor": "R6 a 0\n* note\n\n+ 1k",
}


@needs_ngspice
@pytest.mark.parametrize("what", FINE)
def test_normal_decks_still_run(what):
    res = run_deck("d.cir", {"d.cir": HEAD + FINE[what] + TAIL, "m.lib": "*# lib\n.model unused D(is=1e-14)\n"}, timeout_s=30)
    assert res["results"]


@needs_ngspice
def test_uploaded_model_files_can_be_used():
    deck = HEAD + 'A5 [q5] src\n.model src d_source (input_file="data/stim.txt")' + TAIL
    res = run_deck("d.cir", {"d.cir": deck, "data/stim.txt": "0 0s\n1e-5 1s\n"}, timeout_s=30)
    assert res["results"]


@pytest.mark.parametrize("title", ["+5 V supply", "'74HC00 \"quad\" {test}", "* plain", "C:\\\\"])
def test_any_title_is_fine(title):
    validate_bundle("d.cir", {"d.cir": title + "\nV1 a 0 1\nR1 a 0 1k\n.op\n.end\n"})


def test_text_parameters_are_fine_without_a_code_model():
    validate_bundle("d.cir", {"d.cir": 'title\n.param who="lab"\nV1 a 0 1\nR1 a 0 {1k}\n.model dd D(is={1e-14})\n.op\n.end\n'})


@needs_ngspice
def test_a_library_section_may_have_a_comment():
    lib = "* lib\n.lib tt $ typical\n.model dd D(is=1e-14)\n.endl tt\n.lib ss ; slow\n.model dd D(is=1e-15)\n.endl ss\n"
    res = run_deck("d.cir", {"d.cir": HEAD + ".lib m.lib tt\nD1 a 0 dd" + TAIL, "m.lib": lib}, timeout_s=30)
    assert res["results"]
