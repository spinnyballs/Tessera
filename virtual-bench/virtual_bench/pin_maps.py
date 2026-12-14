"""Tile pin maps: symbol pin -> tile pin or bay power pad (ADR-002 decision 3, issue #44).

An imported part is matched to a catalog tile by ``rank_tile``: supplier SKU, then manufacturer +
MPN, then MPN-like identifiers (KiCad value, library part, subcircuit name) compared as whole
tokens against the tile's ``mpns``, then the tile's core chip
(docs/research/part-identity-in-eda.md §5.3). A bare chip is never placed on a module tile that
carries the same chip without the user's say-so (``CORE_SUBSTITUTE``). Plain inductors and shunts
match by value. Its symbol pins are then matched to the tile's functions in three passes:

1. by pin name aliases (``inp``, ``in+``, ``+in`` ... -> ``IN_POS``), after dropping the
   ``_<pin number>`` suffix converted libraries add (``IOVDD_1`` -> ``IOVDD``), then by pin number
   for the pins names did not explain, when the part's footprint is a package the tile lists in
   ``pad_maps`` (a named pin that disagrees with the package table is reported, not changed),
2. by the conventional SPICE pin order of that part family, when names did not match,
3. into the tile's general-purpose pool (MCU GPIOs), for signals with no named function. Supply,
   ground and not-connected pins (by name or KiCad pin type) never take a pool pin.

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

from .part_identity import PartFacts, first_match, is_supply_pin, mpn_matches, parse_package, split_pin_suffix
from .spec import TILE_LIBRARY

__all__ = ["PinFn", "Carry", "TilePinMap", "TILE_PIN_MAPS", "PinAssignment", "TileMatch", "MATCH_LEVELS",
           "rank_tile", "match_tile", "map_pins", "norm_pin", "pin_maps_catalog"]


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
    #: Module tiles: the core chip's own name for this function ("GPIO6") ...
    core_pin: str = ""
    #: ... and the label printed on the module ("D4"). Both become aliases (GPIO6, GP6, IO6, D4).
    module_pin: str = ""

    def all_aliases(self) -> Tuple[str, ...]:
        extra: List[str] = []
        m = re.match(r"^(?:GPIO|GP|IO|P)(\d+)$", self.core_pin, re.I)
        if m:
            extra += [f"gpio{m.group(1)}", f"gp{m.group(1)}", f"io{m.group(1)}"]
        elif self.core_pin:
            extra.append(self.core_pin)
        if self.module_pin:
            extra.append(self.module_pin)
        return tuple(self.aliases) + tuple(extra)

    def to_dict(self) -> dict:
        return {"name": self.name, "target": list(self.target), "aliases": list(self.aliases), "role": self.role,
                "pool": self.pool, "sense_pin": self.sense_pin, "core_pin": self.core_pin,
                "module_pin": self.module_pin}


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
    #: Base MPNs this tile serves as-is: the fitted part and its drop-in equivalents. Compared as
    #: whole identifiers with an orderable suffix allowed (``OPA2172IDR`` -> ``OPA2172``), never as
    #: substrings. The tile's core chip (``TileDef.core_chip``) is matched separately.
    mpns: Tuple[str, ...] = ()
    #: Primitive parts matched by value instead: (element letter, value, relative tolerance).
    primitive: Optional[Tuple[str, float, float]] = None
    channels: Tuple[Tuple[PinFn, ...], ...] = ()
    common: Tuple[PinFn, ...] = ()
    #: Conventional SPICE order of one channel + common functions, for decks with unusual pin names.
    positional: Tuple[str, ...] = ()
    carries: Tuple[Carry, ...] = ()
    #: Symbol pin names that are known to be simulation-only on this part (no tile pin).
    virtual_ok: Tuple[str, ...] = ()
    #: Pin number -> function for packages the tile accepts: ((("SOIC-8", "DIP-8"), (("2", "IN_NEG"), ...)), ...).
    #: Covers channel 0 and the common functions. Numbers are the physical truth EDA tools map by.
    pad_maps: Tuple[Tuple[Tuple[str, ...], Tuple[Tuple[str, str], ...]], ...] = ()
    #: Module tiles: core-chip pins the module handles itself (regulator, crystal, flash, USB...).
    #: A bare chip put on the module (CORE_SUBSTITUTE) lists these as "handled by the module".
    absorbed: Tuple[str, ...] = ()

    def pad_map(self, package_key: str) -> Optional[Dict[str, str]]:
        for keys, pairs in self.pad_maps:
            if package_key and package_key in keys:
                return dict(pairs)
        return None

    def functions(self, channel: int = 0) -> Tuple[PinFn, ...]:
        ch = self.channels[channel] if self.channels else ()
        return tuple(ch) + tuple(self.common)

    def fn(self, name: str, channel: int = 0) -> Optional[PinFn]:
        return next((f for f in self.functions(channel) if f.name == name), None)

    def to_dict(self) -> dict:
        return {
            "part_id": self.part_id,
            "mpns": list(self.mpns),
            "primitive": list(self.primitive) if self.primitive else None,
            "channels": [[f.to_dict() for f in ch] for ch in self.channels],
            "common": [f.to_dict() for f in self.common],
            "positional": list(self.positional),
            "carries": [{"kind": c.kind, "between": list(c.between), "note": c.note} for c in self.carries],
            "pad_maps": [{"packages": list(k), "pins": {n: f for n, f in pairs}} for k, pairs in self.pad_maps],
            "absorbed": list(self.absorbed),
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

#: Standard 8-pin op-amp packages, and the dual op-amp pinout (channel A + supplies).
_PKG_8 = ("SOIC-8", "DIP-8", "MSOP-8")
_DUAL_8 = (("1", "OUT"), ("2", "IN_NEG"), ("3", "IN_POS"), ("4", "V-"), ("8", "V+"))

TILE_PIN_MAPS: Dict[str, TilePinMap] = {
    # ---------------- digital ----------------
    "RP2040_XIAO": TilePinMap(
        part_id="RP2040_XIAO",
        mpns=("102010428", "XIAO-RP2040", "SEEED-XIAO-RP2040", "SEEEDUINO-XIAO-RP2040"),
        # core_pin = RP2040 GPIO, module_pin = XIAO label (Seeed / NuttX XIAO RP2040 pin map):
        # D4/D5 are GPIO6/GPIO7, so SDA/SCL must not alias gp4/gp5 (GPIO4 is MISO, D9).
        channels=((
            PinFn("SDA", ("pin", 1), ("sda", "i2csda"), core_pin="GPIO6", module_pin="D4"),
            PinFn("SCL", ("pin", 2), ("scl", "i2cscl"), core_pin="GPIO7", module_pin="D5"),
            PinFn("SCK", ("pin", 3), ("sck", "spisck"), pool=1, core_pin="GPIO2", module_pin="D8"),
            PinFn("MOSI", ("pin", 4), ("mosi", "tx"), pool=2, core_pin="GPIO3", module_pin="D10"),
            PinFn("MISO", ("pin", 5), ("miso", "rx"), pool=3, core_pin="GPIO4", module_pin="D9"),
            PinFn("CS_GPIO", ("pin", 6), ("cs", "gpio", "csn"), pool=4, core_pin="GPIO1", module_pin="D7"),
            PinFn("PWM_CTRL", ("pin", 8), ("pwm", "pwmctrl", "pwm1", "pwmout"), pool=5),
            PinFn("ADC0", ("pin", 7), ("adc0", "adc", "ain", "a0"), pool=6, core_pin="GPIO26", module_pin="D0"),
        ),),
        common=_DIG_SUPPLY,
        absorbed=("IOVDD", "DVDD", "VREG_VIN", "VREG_IN", "VREG_VOUT", "USB_VDD", "ADC_AVDD", "GND", "XIN", "XOUT",
                  "QSPI_SS", "QSPI_SS_N", "QSPI_SCLK", "QSPI_SD0", "QSPI_SD1", "QSPI_SD2", "QSPI_SD3", "USB_DP",
                  "USB_DM", "TESTEN", "RUN", "SWCLK", "SWD", "SWDIO"),
    ),
    "ESP32C3_MINI": TilePinMap(
        part_id="ESP32C3_MINI",
        mpns=("ESP32-C3-MINI-1",),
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
        mpns=("BME280",),
        channels=(_I2C + (
            PinFn("CSB", ("pin", 3), ("csb", "cs", "csn")),
            PinFn("SDO_ADDR", ("pin", 4), ("sdo", "addr", "sdoaddr", "ad0")),
        ),),
        common=_DIG_SUPPLY,
    ),
    "SHT40_I2C": TilePinMap(
        part_id="SHT40_I2C",
        mpns=("SHT40", "SHT4X", "SHT41", "SHT45"),
        channels=(_I2C,),
        common=_DIG_SUPPLY,
        positional=("SDA", "SCL", "VDD", "GND"),
    ),
    "MCP3202_SPI_ADC": TilePinMap(
        part_id="MCP3202_SPI_ADC",
        mpns=("MCP3202",),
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
        mpns=("ADS1115", "ADS1114", "ADS1113"),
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
        mpns=("OPA172",),
        channels=(_opamp_channel(3, 2, 6),),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
        pad_maps=(
            (_PKG_8, (("2", "IN_NEG"), ("3", "IN_POS"), ("4", "V-"), ("6", "OUT"), ("7", "V+"))),
            (("SOT-23-5",), (("1", "OUT"), ("2", "V-"), ("3", "IN_POS"), ("4", "IN_NEG"), ("5", "V+"))),
        ),
    ),
    "LM358_DUAL_OPAMP": TilePinMap(
        part_id="LM358_DUAL_OPAMP",
        mpns=("LM358", "LM2904"),
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=(
            PinFn("V+", ("pad", "VPOS"), _VPOS, role="supply"),
            PinFn("V-", ("pad", "GND"), _VNEG + _GND, role="ground"),
        ),
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
        pad_maps=((_PKG_8, _DUAL_8),),
    ),
    "OPA2172_DUAL": TilePinMap(
        part_id="OPA2172_DUAL",
        mpns=("OPA2172", "OPA2171", "OPA2192"),
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
        pad_maps=((_PKG_8, _DUAL_8),),
    ),
    "OPA4172_QUAD": TilePinMap(
        part_id="OPA4172_QUAD",
        mpns=("OPA4172", "OPA4171", "OPA4192"),
        # standalone, channels A and B reach the bay; C and D only through a loop cell or blade
        channels=(_opamp_channel(3, 2, 1, "a"), _opamp_channel(5, 6, 7, "b")),
        common=_ANALOG_SUPPLY,
        positional=("IN_POS", "IN_NEG", "V+", "V-", "OUT"),
        # standard quad pinout: channel A on 1-3, V+ on 4, V- on 11
        pad_maps=((("SOIC-14", "DIP-14", "TSSOP-14"), (("1", "OUT"), ("2", "IN_NEG"), ("3", "IN_POS"), ("4", "V+"),
                                                       ("11", "V-"))),),
    ),
    "INA219_CSA": TilePinMap(
        part_id="INA219_CSA",
        mpns=("INA180", "INA219", "INA181", "INA240"),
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
        mpns=("TPS5430", "TPS5431"),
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


#: Match levels, best first. EXACT/EQUIVALENT/CORE place the tile; CORE_SUBSTITUTE waits for the user.
MATCH_LEVELS = ("EXACT", "EQUIVALENT", "CORE", "CORE_SUBSTITUTE")


@dataclass
class TileMatch:
    """Why a part matched a tile (shown in the import report)."""

    part_id: str
    #: EXACT: supplier SKU or manufacturer + MPN of the fitted part. EQUIVALENT: an MPN the tile
    #: serves. CORE: named after the tile's core chip, form unknown (a SPICE model of the MCU).
    #: CORE_SUBSTITUTE: a bare chip (or another module) whose chip is the core of a module tile.
    level: str
    evidence: str

    @property
    def needs_confirm(self) -> bool:
        return self.level == "CORE_SUBSTITUTE"

    def to_dict(self) -> dict:
        return {"part_id": self.part_id, "level": self.level, "evidence": self.evidence,
                "needs_confirm": self.needs_confirm}


def _rank_one(facts: PartFacts, pid: str, pm: TilePinMap) -> Optional[TileMatch]:
    tdef = TILE_LIBRARY.get(pid)
    if tdef is None:
        return None
    part, tile_form, core = tdef.part, tdef.form, tdef.core_chip
    design_form = facts.form
    cands = facts.identifiers()
    level, evidence = "", ""
    if part is not None:
        skus = {(a, b.upper()) for a, b in part.skus}
        hit = next(((a, b) for a, b in facts.skus if (a, b.upper()) in skus), None)
        if hit:
            level, evidence = "EXACT", f"{hit[0]} {hit[1]}"
        elif facts.mpn and part.mpn and mpn_matches(facts.mpn, part.mpn) and (
                not facts.manufacturer or not part.manufacturer or facts.manufacturer == part.manufacturer):
            level, evidence = "EXACT", f"MPN {facts.mpn}" + (f" ({facts.manufacturer})" if facts.manufacturer else "")
    if not level:
        hit3 = first_match(cands, pm.mpns)
        if hit3:
            level, evidence = "EQUIVALENT", f"{hit3[0]} {hit3[1]} = {hit3[2]}"
    if level and tile_form in ("chip", "module") and design_form in ("chip", "module") and design_form != tile_form:
        # A part that names the tile but is a different form (a module footprint for a chip tile...)
        level = ""
    if level:
        return TileMatch(pid, level, evidence)
    if not core or tile_form != "module":
        return None
    hit3 = first_match(cands, (core,))
    if not hit3:
        return None
    what = f"{hit3[0]} {hit3[1]} is the {core} on this {tdef.part_name}"
    pkg = facts.package
    too_many = bool(part and part.pin_count and facts.pin_count > part.pin_count)
    if design_form == "chip" or too_many:
        size = f"{pkg.family} {pkg.pins} pins" if pkg.family and pkg.pins else f"{facts.pin_count} pins"
        return TileMatch(pid, "CORE_SUBSTITUTE",
                         f"bare {core} ({size}); the {tdef.part_name} module can stand in for it, but its supply, "
                         f"crystal, flash and USB pins are handled on the module. Set the part to TILE to use it.")
    if design_form == "module":
        return TileMatch(pid, "CORE_SUBSTITUTE",
                         f"a different {core} module; the {tdef.part_name} can stand in for it. Set the part to TILE "
                         f"to use it.")
    return TileMatch(pid, "CORE", what + " (behavioural model, form unknown)")


def rank_tile(facts: PartFacts, *, known: Optional[Sequence[str]] = None) -> Optional[TileMatch]:
    """Best catalog tile for an imported IC (docs/research/part-identity-in-eda.md §5.3)."""
    allowed = set(known) if known is not None else set(TILE_PIN_MAPS)
    best: Optional[TileMatch] = None
    for pid, pm in TILE_PIN_MAPS.items():
        if pid not in allowed or pm.primitive is not None:
            continue
        m = _rank_one(facts, pid, pm)
        if m and (best is None or MATCH_LEVELS.index(m.level) < MATCH_LEVELS.index(best.level)):
            best = m
    return best


def match_tile(*, kind: str, name: str = "", value: Optional[float] = None, esr: bool = False,
               known: Optional[Sequence[str]] = None, facts: Optional[PartFacts] = None) -> Optional[str]:
    """Tile for a part: X instances / KiCad symbols by identity, L/R primitives by value.

    Returns the tile only when it can be placed without asking (not for ``CORE_SUBSTITUTE``);
    use ``rank_tile`` for the level and the evidence.
    """
    allowed = set(known) if known is not None else set(TILE_PIN_MAPS)
    if kind in ("X", "U") and (name or facts is not None):
        m = rank_tile(facts if facts is not None else PartFacts(model=name), known=known)
        if m and not m.needs_confirm:
            return m.part_id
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
    #: Of ``virtual``: core-chip pins a module tile handles itself (CORE_SUBSTITUTE).
    absorbed: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"part_id": self.part_id, "functions": list(self.functions), "method": self.method,
                "virtual": list(self.virtual), "notes": list(self.notes), "absorbed": list(self.absorbed)}


def map_pins(part_id: str, symbol_pins: Sequence[str], *, no_pool: Sequence[int] = (), pool: bool = True,
             pin_numbers: Sequence[str] = (), pin_types: Sequence[str] = (), footprint: str = "") -> PinAssignment:
    """Match ``symbol_pins`` (subcircuit port names, or KiCad pin names) to tile functions.

    ``no_pool`` lists pin indices that must not take a general-purpose pin (data that only
    exists in simulation, found from the netlist by the caller); ``pool=False`` skips the pool pass.
    KiCad parts also pass their ``pin_numbers``, ``pin_types`` and ``footprint``: numbers drive
    the pad-map pass and strip ``NAME_<number>`` suffixes, types keep supply pins out of the pool.
    """
    pm = TILE_PIN_MAPS[part_id]
    fns = pm.functions(0)
    numbers = [str(n) for n in pin_numbers] if len(pin_numbers) == len(symbol_pins) else [""] * len(symbol_pins)
    types = [str(t) for t in pin_types] if len(pin_types) == len(symbol_pins) else [""] * len(symbol_pins)
    clean = [split_pin_suffix(p, numbers[i]) for i, p in enumerate(symbol_pins)]
    names = [norm_pin(p) for p in clean]
    out: List[Optional[str]] = [None] * len(names)
    used: Dict[str, int] = {}
    method = "names"

    pad_map = pm.pad_map(parse_package(footprint).key) if footprint and any(numbers) else None
    conflicts: List[str] = []

    def pad_pass() -> None:
        # Pins the names did not explain take their function from the package's pin number;
        # a named pin that disagrees with the package table is kept as named and reported.
        nonlocal method
        if not pad_map:
            return
        for i, num in enumerate(numbers):
            fn = pad_map.get(num)
            if out[i] is not None:
                if fn and fn != out[i]:
                    conflicts.append(f"{symbol_pins[i]} (pin {num}) is {out[i]} by name, {fn} by package")
                continue
            if fn and fn not in used and any(f.name == fn for f in fns):
                out[i] = fn
                used[fn] = i
                method = "numbers" if method == "names" else method

    def alias_pass() -> None:
        for i, n in enumerate(names):
            if out[i] is not None:
                continue
            for f in fns:
                if f.name in used:
                    continue
                if n == norm_pin(f.name) or n in tuple(norm_pin(a) for a in f.all_aliases()):
                    out[i] = f.name
                    used[f.name] = i
                    break

    alias_pass()
    pad_pass()
    unmatched = [i for i, f in enumerate(out) if f is None]
    if unmatched and method == "names" and pm.positional and len(names) == len(pm.positional):
        # Names did not explain every pin: fall back to the part family's pin order, but only
        # if it agrees with every pin that did match by name.
        agrees = all(out[i] is None or out[i] == pm.positional[i] for i in range(len(names)))
        if agrees:
            out = list(pm.positional)
            used = {f: i for i, f in enumerate(out) if f}
            method = "positional"
    unmatched = [i for i, f in enumerate(out) if f is None]
    free = sorted((f for f in fns if f.pool and f.name not in used), key=lambda f: f.pool) if pool else []
    skipped_supply: List[str] = []
    for i in unmatched:
        if not free:
            break
        if i in no_pool:
            continue
        if is_supply_pin(clean[i], types[i]) or norm_pin(clean[i]) in {norm_pin(a) for a in pm.absorbed}:
            skipped_supply.append(symbol_pins[i])
            continue
        f = free.pop(0)
        out[i] = f.name
        used[f.name] = i
        method = "mixed" if method in ("names", "numbers") else method
    asg = PinAssignment(part_id=part_id, functions=list(out), method=method)
    asg.virtual = [symbol_pins[i] for i, f in enumerate(out) if f is None]
    absorbed = {norm_pin(a) for a in pm.absorbed}
    asg.absorbed = [symbol_pins[i] for i, f in enumerate(out) if f is None and norm_pin(clean[i]) in absorbed]
    if any(f.pool for f in fns) and method == "mixed":
        asg.notes.append("GPIO signals without a named tile pin were given free general-purpose pins.")
    if conflicts:
        asg.notes.append("Pin names and the package pinout disagree (names kept): " + "; ".join(conflicts) + ".")
    if skipped_supply:
        asg.notes.append("Supply, ground and not-connected pins never take a general-purpose pin: "
                         + ", ".join(skipped_supply[:8]) + (" ..." if len(skipped_supply) > 8 else "") + ".")
    return asg
