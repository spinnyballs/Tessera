"""Tile pin maps: symbol pin -> tile pin or bay power pad (ADR-002 decision 3, issue #44).

An imported part is matched to a catalog tile by name (subcircuit name, KiCad value or library
part) or, for plain inductors and shunts, by value. Its symbol pins are then matched to the
tile's functions in three passes:

1. by pin name aliases (``inp``, ``in+``, ``+in`` ... -> ``IN_POS``),
2. by the conventional SPICE pin order of that part family, when names did not match,
3. into the tile's general-purpose pool (MCU GPIOs), for signals with no named function.

A symbol pin with no tile function is *virtual*: it exists only in simulation (an ADC code or a
temperature reported over I2C, a sensor's physical stimulus) and is listed in the import report.

Each function lands on a tile signal pin (``("pin", n)``) or a bay power pad (``("pad", rail)``).
Multi-channel tiles (the LM358 holds two op-amps) list one function set per channel.
Some tiles carry parts on their carrier board (``carries``): the TPS5430 tile has its catch
diode and input capacitors, the inductor tile its output capacitors, so those parts of an
imported buck stage need no bay of their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = ["PinFn", "Carry", "TilePinMap", "TILE_PIN_MAPS", "PinAssignment", "match_tile", "map_pins",
           "norm_pin", "pin_maps_catalog"]


def norm_pin(name: str) -> str:
    """Normalise a pin name for alias matching: lower case, '+'/'-' kept, separators removed."""
    s = name.strip().lower()
    s = re.sub(r"[\s_/.]", "", s)
    return s


@dataclass(frozen=True)
class PinFn:
    """One function of a tile channel."""

    name: str
    target: Tuple[str, object]  # ("pin", 3) | ("pad", "VPOS")
    aliases: Tuple[str, ...] = ()
    role: str = "signal"  # signal | supply | ground
    #: May take any otherwise unmatched digital signal (MCU GPIO pool), in this order.
    pool: int = 0
    #: Kelvin sense pin for signal-level connections to a power terminal (shunt tiles).
    sense_pin: Optional[int] = None

    def to_dict(self) -> dict:
        return {"name": self.name, "target": list(self.target), "aliases": list(self.aliases), "role": self.role,
                "pool": self.pool, "sense_pin": self.sense_pin}


@dataclass(frozen=True)
class Carry:
    """A part the tile's carrier board already holds: ``kind`` between two tile functions
    (``"GND"`` means the ground net)."""

    kind: str  # "C" | "D" | "R"
    between: Tuple[str, str]  # tile functions; "GND" = ground net, "ANY" = any other net
    note: str = ""
    #: Tile function that reaches the far end of the carried part (TPS5430 VSENSE -> divider top).
    link: Optional[str] = None


@dataclass(frozen=True)
class TilePinMap:
    part_id: str
    #: Substrings of a subcircuit name, value or library part that select this tile.
    match: Tuple[str, ...] = ()
    #: Primitive parts matched by value instead: (element letter, value, relative tolerance).
    primitive: Optional[Tuple[str, float, float]] = None
    channels: Tuple[Tuple[PinFn, ...], ...] = ()
    common: Tuple[PinFn, ...] = ()
    #: Conventional SPICE order of one channel + common functions, for decks with unusual pin names.
    positional: Tuple[str, ...] = ()
    carries: Tuple[Carry, ...] = ()
    #: Symbol pin names that are known to be simulation-only on this part (no tile pin).
    virtual_ok: Tuple[str, ...] = ()

    def functions(self, channel: int = 0) -> Tuple[PinFn, ...]:
        ch = self.channels[channel] if self.channels else ()
        return tuple(ch) + tuple(self.common)

    def fn(self, name: str, channel: int = 0) -> Optional[PinFn]:
        return next((f for f in self.functions(channel) if f.name == name), None)

    def to_dict(self) -> dict:
        return {
            "part_id": self.part_id,
            "match": list(self.match),
            "primitive": list(self.primitive) if self.primitive else None,
            "channels": [[f.to_dict() for f in ch] for ch in self.channels],
            "common": [f.to_dict() for f in self.common],
            "positional": list(self.positional),
            "carries": [{"kind": c.kind, "between": list(c.between), "note": c.note} for c in self.carries],
        }


_INP = ("inp", "in+", "+in", "inplus", "noninv", "noninverting", "vin+", "ip", "inap", "ina+", "+", "plus", "in_p", "vinp")
_INN = ("inn", "in-", "-in", "inminus", "inv", "inverting", "vin-", "im", "inan", "ina-", "-", "minus", "in_n", "vinn")
_OUT = ("out", "o", "output", "vout", "vo", "y", "outa")
_VPOS = ("vcc", "vdd", "v+", "vp", "vpos", "vs", "vs+", "+vs", "avdd", "vcc+", "pwr", "supply", "vsupply", "vccp")
_VNEG = ("vee", "v-", "vn", "vneg", "vs-", "-vs", "vcc-", "vssn")
_GND = ("gnd", "agnd", "dgnd", "ground", "0", "vss", "com", "gnda", "gndd", "pgnd", "gndpwr")


def _opamp_channel(in_pos: int, in_neg: int, out: int, suffix: str = "") -> Tuple[PinFn, ...]:
    extra_p = (f"in{suffix}+", f"+in{suffix}", f"in{suffix}p") if suffix else ()
    extra_n = (f"in{suffix}-", f"-in{suffix}", f"in{suffix}n") if suffix else ()
    extra_o = (f"out{suffix}",) if suffix else ()
    return (
        PinFn("IN_POS", ("pin", in_pos), _INP + extra_p),
        PinFn("IN_NEG", ("pin", in_neg), _INN + extra_n),
        PinFn("OUT", ("pin", out), _OUT + extra_o),
    )


_ANALOG_SUPPLY = (
    PinFn("V+", ("pad", "VPOS"), _VPOS, role="supply"),
    PinFn("V-", ("pad", "VNEG"), _VNEG, role="supply"),
)
_DIG_SUPPLY = (
    PinFn("VDD", ("pad", "VDD_DIG"), ("vdd", "vcc", "v+", "vddio", "vio", "3v3", "vdd33", "iovdd", "vs", "vin"), role="supply"),
    PinFn("GND", ("pad", "GND"), _GND, role="ground"),
)
_I2C = (
    PinFn("SDA", ("pin", 1), ("sda", "sdi", "sdio", "i2csda", "data")),
    PinFn("SCL", ("pin", 2), ("scl", "sck", "sclk", "i2cscl", "clk")),
)

TILE_PIN_MAPS: Dict[str, TilePinMap] = {
    # ---------------- digital ----------------
    "RP2040_XIAO": TilePinMap(
        part_id="RP2040_XIAO",
        match=("rp2040", "xiao"),
        channels=((
            PinFn("SDA", ("pin", 1), ("sda", "i2csda", "gp4", "d4")),
            PinFn("SCL", ("pin", 2), ("scl", "i2cscl", "gp5", "d5")),
            PinFn("SCK", ("pin", 3), ("sck", "spisck", "gp2"), pool=1),
            PinFn("MOSI", ("pin", 4), ("mosi", "tx", "gp3"), pool=2),
            PinFn("MISO", ("pin", 5), ("miso", "rx", "gp4"), pool=3),
            PinFn("CS_GPIO", ("pin", 6), ("cs", "gpio", "csn", "gp1"), pool=4),
            PinFn("PWM_CTRL", ("pin", 8), ("pwm", "pwmctrl", "pwm1", "pwmout"), pool=5),
            PinFn("ADC0", ("pin", 7), ("adc0", "adc", "ain", "a0", "gp26"), pool=6),
        ),),
        common=_DIG_SUPPLY,
    ),
    "ESP32C3_MINI": TilePinMap(
        part_id="ESP32C3_MINI",
        match=("esp32-c3", "esp32c3"),
        channels=((
            PinFn("SDA", ("pin", 1), ("sda",)),
            PinFn("SCL", ("pin", 2), ("scl",)),
            PinFn("UART_TX", ("pin", 3), ("tx", "txd", "uarttx"), pool=1),
            PinFn("UART_RX", ("pin", 4), ("rx", "rxd", "uartrx"), pool=2),
            PinFn("SPI_CS", ("pin", 5), ("cs", "spics", "gpio"), pool=3),
            PinFn("GPIO_DAC", ("pin", 8), ("pwm", "dac", "gpiodac"), pool=4),
            PinFn("ADC0", ("pin", 6), ("adc0", "adc", "ain0", "a0"), pool=5),
            PinFn("ADC1", ("pin", 7), ("adc1", "ain1", "a1"), pool=6),
        ),),
        common=_DIG_SUPPLY,
    ),
    "BME280_I2C": TilePinMap(
        part_id="BME280_I2C",
        match=("bme280",),
        channels=(_I2C + (
            PinFn("CSB", ("pin", 3), ("csb", "cs", "csn")),
            PinFn("SDO_ADDR", ("pin", 4), ("sdo", "addr", "sdoaddr", "ad0")),
        ),),
        common=_DIG_SUPPLY,
    ),
    "SHT40_I2C": TilePinMap(
        part_id="SHT40_I2C",
        match=("sht40", "sht4x", "sht41", "sht45"),
        channels=(_I2C,),
        common=_DIG_SUPPLY,
        positional=("SDA", "SCL", "VDD", "GND"),
    ),
    "MCP3202_SPI_ADC": TilePinMap(
        part_id="MCP3202_SPI_ADC",
        match=("mcp3202",),
        channels=((
            PinFn("CS", ("pin", 1), ("cs", "csn", "shdn", "csshdn")),
            PinFn("CLK", ("pin", 2), ("clk", "sck", "sclk")),
            PinFn("DIN", ("pin", 3), ("din", "mosi", "sdi")),
            PinFn("DOUT", ("pin", 4), ("dout", "miso", "sdo")),
            PinFn("VREF", ("pin", 6), ("vref", "ref")),
            PinFn("CH0", ("pin", 7), ("ch0", "ain0", "in0", "a0")),
            PinFn("CH1", ("pin", 8), ("ch1", "ain1", "in1", "a1")),
        ),),
        common=_DIG_SUPPLY,
    ),
    "ADS1115_ADC": TilePinMap(
        part_id="ADS1115_ADC",
        match=("ads1115", "ads111"),
        channels=(_I2C + (
            PinFn("ADDR", ("pin", 3), ("addr", "a0addr")),
            PinFn("ALRT", ("pin", 4), ("alrt", "alert", "rdy", "alertrdy")),
            PinFn("AIN0", ("pin", 7), ("ain0", "in0", "ch0", "a0")),
            PinFn("AIN1", ("pin", 8), ("ain1", "in1", "ch1", "a1")),
            PinFn("AIN2", ("pin", 6), ("ain2", "in2", "ch2", "a2")),
        ),),
        common=_DIG_SUPPLY,
    ),
    # ---------------- analog ----------------
    "OPA172_OPAMP": TilePinMap(
        part_id="OPA172_OPAMP",
        match=("opa172",),
        channels=(_opamp_channel(3, 2, 6),),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
    ),
    "LM358_DUAL_OPAMP": TilePinMap(
        part_id="LM358_DUAL_OPAMP",
        match=("lm358", "lm2904"),
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=(
            PinFn("V+", ("pad", "VPOS"), _VPOS, role="supply"),
            PinFn("V-", ("pad", "GND"), _VNEG + _GND, role="ground"),
        ),
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
    ),
    "OPA2172_DUAL": TilePinMap(
        part_id="OPA2172_DUAL",
        match=("opa2172", "opa2171", "opa2192"),
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
    ),
    "OPA4172_QUAD": TilePinMap(
        part_id="OPA4172_QUAD",
        match=("opa4172", "opa4171", "opa4192"),
        # standalone, channels A and B reach the bay; C and D only through a loop cell or blade
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
    ),
    "INA219_CSA": TilePinMap(
        part_id="INA219_CSA",
        match=("ina180", "ina219", "ina181", "ina240"),
        channels=((
            PinFn("IN_POS", ("pin", 3), ("inp", "in+", "+in", "vin+", "sense+", "isns+")),
            PinFn("IN_NEG", ("pin", 4), ("inn", "in-", "-in", "vin-", "sense-", "isns-")),
            PinFn("OUT", ("pin", 1), _OUT),
            PinFn("REF", ("pin", 6), ("ref", "vref")),
        ),),
        common=(
            PinFn("VS", ("pad", "VPOS"), _VPOS, role="supply"),
            PinFn("GND", ("pad", "GND"), _GND, role="ground"),
        ),
        positional=("IN_POS", "IN_NEG", "OUT", "VS", "GND"),
    ),
    # ---------------- power ----------------
    "TPS5430_BUCK": TilePinMap(
        part_id="TPS5430_BUCK",
        match=("tps5430", "tps5431"),
        channels=((
            PinFn("PH", ("pin", 2), ("ph", "sw", "lx", "phase", "swout", "sw_out")),
            PinFn("VSENSE", ("pin", 4), ("vsense", "vout", "sense", "voutsense")),
            PinFn("ENA", ("pin", 5), ("ena", "en", "enable", "on")),
            PinFn("FB", ("pin", 6), ("fb", "feedback", "vfb")),
        ),),
        common=(
            PinFn("VIN", ("pad", "VIN_PWR"), ("vin", "vi", "in", "pvin", "vcc"), role="supply"),
            PinFn("GND", ("pad", "PGND"), _GND, role="ground"),
        ),
        positional=("VIN", "PH", "GND", "FB", "ENA"),
        carries=(
            Carry("D", ("PH", "GND"), "catch diode on the TPS5430 carrier"),
            Carry("C", ("VIN", "GND"), "input capacitors on the TPS5430 carrier (60 uF)"),
            Carry("R", ("FB", "GND"), "feedback divider (bottom) populated on the TPS5430 carrier"),
            Carry("R", ("FB", "ANY"), "feedback divider (top) populated on the TPS5430 carrier", link="VSENSE"),
        ),
    ),
    "INDUCTOR_10UH": TilePinMap(
        part_id="INDUCTOR_10UH",
        primitive=("L", 10e-6, 0.10),
        channels=((
            PinFn("L_IN", ("pin", 1), ("1", "a", "p", "in")),
            PinFn("L_OUT", ("pin", 2), ("2", "b", "n", "out")),
        ),),
        positional=("L_IN", "L_OUT"),
        carries=(Carry("C", ("L_OUT", "GND"), "output capacitors on the inductor carrier"),),
    ),
    "SHUNT_100MOHM": TilePinMap(
        part_id="SHUNT_100MOHM",
        primitive=("R", 0.1, 0.01),
        channels=((
            PinFn("I_IN", ("pin", 1), ("1", "a", "p"), sense_pin=5),
            PinFn("I_OUT", ("pin", 2), ("2", "b", "n"), sense_pin=6),
        ),),
        positional=("I_IN", "I_OUT"),
    ),
}


def pin_maps_catalog() -> Dict[str, dict]:
    return {k: v.to_dict() for k, v in TILE_PIN_MAPS.items()}


def match_tile(*, kind: str, name: str = "", value: Optional[float] = None, esr: bool = False,
               known: Optional[Sequence[str]] = None) -> Optional[str]:
    """Tile for a part: X instances / KiCad symbols by name, L/R primitives by value."""
    allowed = set(known) if known is not None else set(TILE_PIN_MAPS)
    low = name.lower()
    if kind in ("X", "U") and low:
        for pid, pm in TILE_PIN_MAPS.items():
            if pid in allowed and pm.match and any(m in low for m in pm.match):
                return pid
    if value is not None and not esr:
        for pid, pm in TILE_PIN_MAPS.items():
            if pid in allowed and pm.primitive and pm.primitive[0] == kind:
                target, tol = pm.primitive[1], pm.primitive[2]
                if abs(value - target) <= tol * target:
                    return pid
    return None


@dataclass
class PinAssignment:
    """How the symbol pins of one part land on a tile channel."""

    part_id: str
    #: symbol pin index -> tile function name, or None for virtual (simulation-only) pins
    functions: List[Optional[str]] = field(default_factory=list)
    method: str = "names"  # names | positional | pool | mixed
    virtual: List[str] = field(default_factory=list)  # symbol pin names with no tile function
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"part_id": self.part_id, "functions": list(self.functions), "method": self.method,
                "virtual": list(self.virtual), "notes": list(self.notes)}


def map_pins(part_id: str, symbol_pins: Sequence[str], *, no_pool: Sequence[int] = (), pool: bool = True) -> PinAssignment:
    """Match ``symbol_pins`` (subcircuit port names, or KiCad pin names) to tile functions.

    ``no_pool`` lists pin indices that must not take a general-purpose pin (data that only
    exists in simulation, found from the netlist by the caller); ``pool=False`` skips the pool pass.
    """
    pm = TILE_PIN_MAPS[part_id]
    fns = pm.functions(0)
    names = [norm_pin(p) for p in symbol_pins]
    out: List[Optional[str]] = [None] * len(names)
    used: Dict[str, int] = {}

    def alias_pass() -> None:
        for i, n in enumerate(names):
            for f in fns:
                if f.name in used:
                    continue
                if n == norm_pin(f.name) or n in tuple(norm_pin(a) for a in f.aliases):
                    out[i] = f.name
                    used[f.name] = i
                    break

    alias_pass()
    method = "names"
    unmatched = [i for i, f in enumerate(out) if f is None]
    if unmatched and pm.positional and len(names) == len(pm.positional):
        # Names did not explain every pin: fall back to the part family's pin order, but only
        # if it agrees with every pin that did match by name.
        agrees = all(out[i] is None or out[i] == pm.positional[i] for i in range(len(names)))
        if agrees:
            out = list(pm.positional)
            used = {f: i for i, f in enumerate(out) if f}
            method = "positional"
    unmatched = [i for i, f in enumerate(out) if f is None]
    free = sorted((f for f in fns if f.pool and f.name not in used), key=lambda f: f.pool) if pool else []
    for i in unmatched:
        if not free:
            break
        if i in no_pool:
            continue
        f = free.pop(0)
        out[i] = f.name
        used[f.name] = i
        method = "mixed" if method == "names" else method
    asg = PinAssignment(part_id=part_id, functions=list(out), method=method)
    asg.virtual = [symbol_pins[i] for i, f in enumerate(out) if f is None]
    if any(f.pool for f in fns) and method == "mixed":
        asg.notes.append("GPIO signals without a named tile pin were given free general-purpose pins.")
    return asg
