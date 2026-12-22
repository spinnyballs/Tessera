"""The sealed fault list, the marked parts and the scoring for the bench test."""
from __future__ import annotations

import base64
import json
import random
import zlib
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple

from circuit import Circuit, _say, ohms

CIRCUITS = ("led", "bias", "switch", "opamp")
BUILDS_EACH = 3
HEALTHY = 4
# The ten values of a common starter kit. A wrong part comes from here too.
KIT = (10, 100, 220, 330, 1_000, 2_000, 5_100, 10_000, 100_000, 1_000_000)
# Study section 6: flags at least 6 of 8 faults, fails at most 1 of 4 healthy builds, beats the meter in at least 4 of 8.
NEED_FLAGGED, ALLOW_FALSE, NEED_WINS = 6, 1, 4


@dataclass(frozen=True)
class Fault:
    kind: str  # value: wrong resistor; open: one leg in an empty row; flip: turned round
    part: str
    value: Optional[float] = None

    def changes(self) -> Dict[str, object]:
        return {self.part: self.value} if self.kind == "value" else {self.kind: self.part}

    def what(self, c: Circuit) -> str:
        if self.kind == "value":
            return f"{self.part} is {ohms(self.value)} instead of {ohms(c.value(self.part))}"
        return f"{self.part} has one leg in an empty row" if self.kind == "open" else f"{self.part} is turned round"

    def do(self, c: Circuit, used: Set[Tuple[int, str]]) -> str:
        if self.kind == "value":
            return f"Take {self.part} ({ohms(c.value(self.part))}) out and put a {ohms(self.value)} resistor in the same two holes."
        if self.kind == "flip":
            return f"Take {self.part} out and put it back the other way round, in the same rows."
        hole = self._leg(c)
        return f"Move the leg of {self.part} that is in {_say(hole)} to {_say(_empty(hole, used))}, which is empty."

    def undo(self, c: Circuit) -> str:
        if self.kind == "value":
            return f"Take {self.part} out and put the right one ({ohms(c.value(self.part))}) back in the same two holes."
        if self.kind == "flip":
            return f"Take {self.part} out and turn it back to the way it was."
        return f"Move the loose leg of {self.part} back to {_say(self._leg(c))}."

    def _leg(self, c: Circuit) -> str:
        return next(h for h in c.places[self.part] if h not in "+-")


def _empty(hole: str, used: Set[Tuple[int, str]]) -> str:
    row, side = int(hole[:-1]), hole[-1]
    near = sorted(range(1, 64), key=lambda r: (abs(r - row), r))
    return f"{next(r for r in near if (r, side) not in used)}{side}"


@dataclass
class Build:
    id: int
    circuit: str
    fault: Optional[Fault] = None
    labels: Dict[str, str] = field(default_factory=dict)  # part -> mark on the taped resistor (nobody to help)
    touch: str = ""                                       # healthy build: the part the helper takes out and puts back


def wrong_values(ohm: float) -> List[float]:
    """The kit's next value down and up, and the same digits with one zero too few or too many."""
    at = KIT.index(ohm)
    near = {KIT[i] for i in (at - 1, at + 1) if 0 <= i < len(KIT)}
    return sorted(near | ({ohm / 10, ohm * 10} & set(KIT)))


def faults(c: Circuit, helper: bool) -> List[Fault]:
    out = [Fault("value", r, v) for r in c.resistors() for v in wrong_values(c.value(r))]
    if helper:
        two_legs = [p for p in c.places if p[0] in "RD"]
        out += [Fault("open", p) for p in two_legs] + [Fault("flip", p) for p in c.places if p[0] in "DQ"]
    return out


def draw(circuits: Mapping[str, Circuit], helper: bool, rng: random.Random) -> List[Build]:
    """12 builds in random order: 3 of each circuit, 4 healthy, 8 with one fault, no fault twice."""
    while True:
        plan = [name for name in CIRCUITS for _ in range(BUILDS_EACH)]
        rng.shuffle(plan)
        healthy = set(rng.sample(range(len(plan)), HEALTHY))
        if any(all(i in healthy for i, n in enumerate(plan) if n == name) for name in CIRCUITS):
            continue  # every circuit gets at least one fault
        pool = {name: rng.sample(faults(circuits[name], helper), BUILDS_EACH) for name in CIRCUITS}
        builds = [
            Build(i + 1, n, None if i in healthy else pool[n].pop(), touch=rng.choice(circuits[n].resistors()))
            for i, n in enumerate(plan)
        ]
        if helper or _spare(builds, circuits):
            return builds


def _bag_sizes(circuits: Mapping[str, Circuit]) -> Dict[float, int]:
    """How many of each value to mark: always the same number, so the sheet says nothing about the draw."""
    right = [c.value(r) for c in circuits.values() for r in c.resistors()]
    wrong = {v for c in circuits.values() for f in faults(c, helper=False) for v in [f.value]}
    return {v: right.count(v) * BUILDS_EACH + (1 if v in right else 2) for v in sorted(wrong | set(right))}


def _needed(builds: Sequence[Build], circuits: Mapping[str, Circuit]) -> List[float]:
    return [
        b.fault.value if b.fault and b.fault.part == r else circuits[b.circuit].value(r)
        for b in builds for r in circuits[b.circuit].resistors()
    ]


def _spare(builds: Sequence[Build], circuits: Mapping[str, Circuit]) -> bool:
    need = _needed(builds, circuits)
    return all(need.count(v) <= n for v, n in _bag_sizes(circuits).items())


def mark(builds: Sequence[Build], circuits: Mapping[str, Circuit], rng: random.Random) -> Dict[float, List[str]]:
    """Give every resistor of every build its own mark. Returns the preparation sheet: value -> marks."""
    marks = [a + n for a in "ABCDEFGHJKLMNPQRSTUVWXYZ" for n in "23456789"]
    rng.shuffle(marks)
    bags = {v: sorted(marks.pop() for _ in range(n)) for v, n in _bag_sizes(circuits).items()}
    left = {v: rng.sample(labels, len(labels)) for v, labels in bags.items()}
    for b in builds:
        c = circuits[b.circuit]
        for r in c.resistors():
            b.labels[r] = left[b.fault.value if b.fault and b.fault.part == r else c.value(r)].pop()
    return bags


def seal(builds: Sequence[Build]) -> str:
    """Not encryption: it only stops the list being read by accident."""
    packed = zlib.compress(json.dumps([asdict(b) for b in builds]).encode())
    return "Sealed. The script opens this when you run 'score'.\n" + base64.b64encode(packed).decode() + "\n"


def unseal(text: str) -> List[Build]:
    rows = json.loads(zlib.decompress(base64.b64decode(text.splitlines()[1])))
    return [Build(**{**r, "fault": Fault(**r["fault"]) if r["fault"] else None}) for r in rows]


def review_order(builds: Sequence[Build]) -> List[Build]:
    """The desk round goes through the builds in another order, the same one every time it is resumed."""
    order = list(builds)
    random.Random(seal(builds)).shuffle(order)
    return order


# ---- scoring ---------------------------------------------------------------------------------

@dataclass
class Answer:
    named: List[str]      # the one or two parts to check first
    faulty: bool          # said something is wrong
    seconds: float
    flagged: bool = False  # script only: at least one reading is a FAIL

    def level(self, fault: Fault) -> int:
        """2: named the part. 1: saw that something is wrong. 0: missed it."""
        return 2 if fault.part in self.named else 1 if self.faulty or self.flagged else 0


def beats(script: Answer, meter: Answer, fault: Fault) -> bool:
    """The better answer wins. If both named the part, the faster one wins. Otherwise nobody does."""
    s, m = script.level(fault), meter.level(fault)
    return s > m or (s == m == 2 and script.seconds < meter.seconds)


def pass_rule(flagged: int, false_alarms: int, wins: int) -> List[Tuple[str, bool]]:
    faulty = len(CIRCUITS) * BUILDS_EACH - HEALTHY
    return [
        (f"The script flagged {flagged} of {faulty} faults (needs {NEED_FLAGGED})", flagged >= NEED_FLAGGED),
        (f"It called {false_alarms} of {HEALTHY} healthy builds FAIL (at most {ALLOW_FALSE})", false_alarms <= ALLOW_FALSE),
        (f"It beat the meter alone on {wins} of {faulty} faults (needs {NEED_WINS})", wins >= NEED_WINS),
    ]
