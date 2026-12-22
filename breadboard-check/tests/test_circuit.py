"""Circuit files, the ngspice run and the predicted band."""
import math
import re
from pathlib import Path

import pytest

import circuit as ct
from readings import Meter, Reading

FOLDER = Path(__file__).resolve().parents[1]
NAMES = ["led", "bias", "switch", "opamp"]
METER = Meter(percent=0.5, counts=3, ohms=10e6)


def load(name):
    return ct.load(FOLDER / "circuits" / f"{name}.cir")


@pytest.mark.parametrize("text, value", [("330", 330), ("5.1k", 5100), ("1Meg", 1e6), ("7m", 7e-3), ("20n", 20e-9), ("3.4e-15", 3.4e-15)])
def test_spice_numbers(text, value):
    assert ct.number(text) == pytest.approx(value)


@pytest.mark.parametrize("ohms, text", [(100, "100"), (5100, "5.1k"), (10000, "10k"), (1e6, "1M")])
def test_resistor_values_read_like_the_bag(ohms, text):
    assert ct.ohms(ohms) == text


def test_hand_calculated_divider(tmp_path):
    f = tmp_path / "div.cir"
    f.write_text("* divider\nV1 in 0 5\nR1 in out 10k\nR2 out 0 10k\n*@ supply V1\n")
    p = ct.predict(ct.load(f), Meter(0.0, 0, 1e12), tol_pct=5)
    assert list(p) == ["out"]                       # the supply is not a reading
    assert p["out"].volts == pytest.approx(2.5, abs=1e-4)
    # Each 5 % resistor alone moves 2.5 V by 64 mV at most; two of them at k = 2.
    a = 5 * (10e3 / (10e3 + 9.5e3)) - 2.5
    assert p["out"].half_widths["R1"] == pytest.approx(a, rel=1e-3)
    assert p["out"].u(0.0) == pytest.approx(2 * math.sqrt(2 * a * a / 3), rel=2e-3)


def test_meter_input_resistance_pulls_a_high_resistance_node_down(tmp_path):
    f = tmp_path / "div.cir"
    f.write_text("* divider\nV1 in 0 5\nR1 in out 1Meg\nR2 out 0 1Meg\n*@ supply V1\n")
    p = ct.predict(ct.load(f), Meter(0.0, 0, 1e6), tol_pct=5)
    assert p["out"].volts == pytest.approx(5 / 3, rel=1e-3)


def test_measured_supply_replaces_the_nominal_one_and_adds_its_meter_error():
    c = load("led")
    low = ct.predict(c, METER, tol_pct=5, supply=Reading(4.70, 0.01))
    nom = ct.predict(c, METER, tol_pct=5)
    assert low["k"].volts < nom["k"].volts - 0.05
    assert low["k"].half_widths["the supply reading"] > 0


def test_tighter_parts_give_a_tighter_band():
    c = load("bias")
    assert ct.predict(c, METER, tol_pct=1)["e"].u(0.01) < ct.predict(c, METER, tol_pct=5)["e"].u(0.01)


@pytest.mark.parametrize("name, expect", [
    ("led", {"a": 2.60, "k": 0.73}),
    ("bias", {"b": 1.67, "c": 2.95, "e": 1.03}),
    ("switch", {"b": 1.45, "a": 2.69, "c": 0.82, "e": 0.73}),
    ("opamp", {"p": 0.833, "m": 0.833, "o": 2.50}),
])
def test_the_four_circuits_sit_where_hand_calculation_puts_them(name, expect):
    p = ct.predict(load(name), METER, tol_pct=5)
    assert {n: round(x.volts, 3) for n, x in p.items()} == pytest.approx(expect, abs=0.03)


def test_changes_open_a_leg_and_turn_a_part_round():
    led = load("led")
    healthy, no_led, turned = ct.solve([(led, {}), (led, {"open": "D1"}), (led, {"flip": "D1"})])
    assert healthy["k"] > 0.6
    assert no_led["k"] < 0.01 and no_led["a"] > 4.9
    assert turned["k"] < 0.01 and turned["a"] > 4.9


@pytest.mark.parametrize("line", [".control", ".include other.cir", ".lib x.lib", "*#shell dir"])
def test_a_circuit_file_cannot_run_commands_or_pull_in_other_files(tmp_path, line):
    f = tmp_path / "bad.cir"
    f.write_text(f"* t\nV1 a 0 5\nR1 a 0 1k\n{line}\n*@ supply V1\n")
    with pytest.raises(ct.CircuitError):
        ct.load(f)


@pytest.mark.parametrize("bad, says", [
    ("*@ spread NOPE(IS) 1 2", "NOPE"), ("*@ read zz", "zz"), ("*@ supply VX", "VX"), ("*@ tolerance R9 1", "R9"), ("*@ wat 1", "wat"),
])
def test_a_typo_in_a_circuit_file_is_named(tmp_path, bad, says):
    f = tmp_path / "bad.cir"
    f.write_text(f"* t\nV1 a 0 5\nR1 a b 1k\nR2 b 0 1k\n*@ supply V1\n{bad}\n")
    with pytest.raises(ct.CircuitError, match=re.escape(says)):
        ct.load(f)


def test_a_missing_ngspice_is_explained(monkeypatch):
    monkeypatch.setenv("NGSPICE_BIN", "no-such-ngspice")
    with pytest.raises(ct.CircuitError, match="NGSPICE_BIN"):
        ct.find_ngspice()


# Transistor and LED models as the makers and LTspice publish them, not ours: a stand-in for the real parts.
PUBLISHED = {
    "2N3904": "NPN(IS=1e-14 VAF=100 BF=300 IKF=0.4 BR=4 RB=20 RC=0.1 RE=0.1)",
    "2N2222": "NPN(IS=1e-14 VAF=100 BF=200 IKF=0.3 BR=3 RB=10 RC=0.3 RE=0.2)",
    "BC547B": "NPN(IS=2.39e-14 NF=1.008 ISE=3.545e-15 NE=1.541 BF=294.3 IKF=0.1357 VAF=63.2 BR=7.946 RB=1 RE=0.4683 RC=0.85)",
}
RED = "D(IS=93.2p N=3.73 RS=0.042)"


@pytest.mark.parametrize("npn", PUBLISHED)
@pytest.mark.parametrize("name", ["led", "bias", "switch"])
def test_a_healthy_build_with_other_peoples_part_models_stays_inside_the_band(name, npn):
    ours, real = load(name), load(name)
    for w in real.lines:
        if w[0] == ".model":
            w[2:] = [PUBLISHED[npn] if w[1] == "SMALLNPN" else RED]
    got, = ct.solve([(real, {})])
    for node, p in ct.predict(ours, METER, tol_pct=1).items():
        assert abs(got[node] - p.volts) < p.u(0.0), node


def test_the_ngspice_inside_the_studio_app_is_found(monkeypatch, tmp_path):
    exe = tmp_path / "Tessera Studio" / "backend" / "ngspice" / "bin" / "ngspice_con.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.delenv("NGSPICE_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert Path(ct.find_ngspice()) == exe


# ---- the wiring lists -----------------------------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_wiring_list_builds_exactly_the_simulated_circuit(name):
    """Join holes the way the list says; every node must be one group of rows and no two may touch."""
    c = load(name)
    parent = {}

    def root(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    for a, b in c.wires:
        parent[root(a)] = root(b)
    parent[root("node:0")] = root("-")
    parent[root("node:vcc")] = root("+")
    group = {}
    pairs = [(node, hole) for part, holes in c.places.items() for node, hole in zip(c.nodes_of(part), holes)]
    pairs += [(node, hole) for _, pins in c.chips.values() for node, hole in pins]
    for node, hole in pairs:
        group.setdefault({"0": "0", "vcc": "vcc"}.get(node, node), set()).add(root(hole))
    assert group.pop("0") == {root("-")}
    assert group.pop("vcc") == {root("+")}
    assert all(len(g) == 1 for g in group.values()), group
    flat = [next(iter(g)) for g in group.values()] + [root("+"), root("-")]
    assert len(flat) == len(set(flat)), "two nodes share a row"
    for node, hole, _ in c.reads:
        assert root(hole) in group[node]
    drawn = {p for p in c.parts if p not in c.fixed and p[0] in "RDQ"}
    assert drawn == set(c.places), "a part is missing from the wiring list"


def test_all_four_circuits_fit_one_breadboard_without_sharing_rows():
    used = [load(n).rows() for n in NAMES]
    assert max(max(r for r, _ in rows) for rows in used) <= 63
    assert sum(map(len, used)) == len(set().union(*used))


def test_readme_has_the_same_wiring_lists():
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for n in NAMES:
        for line in load(n).wiring():
            assert line in readme, f"{n}: {line}"
