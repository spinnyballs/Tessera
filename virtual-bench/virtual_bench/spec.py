"""Hardware architecture specification, switch parasitic models, and 1U/2U tile schema."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Dict, FrozenSet, List, Literal, Optional, Sequence, Tuple

from .part_identity import PartRef


ZoneType = Literal["DIGITAL", "ANALOG", "POWER"]
PinRole = Literal[
    "PWR_POS",
    "PWR_NEG",
    "PWR_GND",
    "DIG_OUT",
    "DIG_IN",
    "DIG_IO",
    "OPEN_DRAIN",
    "ANALOG_IN",
    "ANALOG_OUT",
    "ANALOG_IO",
    "PWR_HIGH_I",
    "CTRL_FB",
    "NC",
]


# ---------------------------------------------------------------------------
# Canonical Rev-1 Rail Registries & Zone Limits (ADR-001 Rev-1 Baseline)
# ---------------------------------------------------------------------------

ZONE_ALLOWED_RAILS: Dict[ZoneType, Tuple[str, ...]] = {
    "DIGITAL": ("VDD_DIG", "GND"),
    "ANALOG": ("VPOS", "VNEG", "GND"),
    "POWER": ("VIN_PWR", "VOUT_PWR", "PGND", "LOAD_BUS"),
}

# Bay power-pad (supply rail) limits per zone. Analog bay VPOS/VNEG pads are rated for
# dual-supply op-amps up to +/-15 V (ADR-001 Rev-1.1). This is a *rail* limit: signal swing
# through the CH446Q crosspoint matrix is separately limited to CH446Q_SIGNAL_LIMIT_V.
ZONE_VOLTAGE_LIMITS: Dict[ZoneType, Tuple[float, float]] = {
    "DIGITAL": (-0.3, 3.6),
    "ANALOG": (-15.0, 15.0),
    "POWER": (-40.0, 40.0),
}

POSITIVE_RAILS: FrozenSet[str] = frozenset(
    {"VDD_DIG", "VPOS", "VIN_PWR", "VOUT_PWR", "LOAD_BUS"}
)
NEGATIVE_RAILS: FrozenSet[str] = frozenset({"VNEG"})
GROUND_RAILS: FrozenSet[str] = frozenset({"GND", "PGND"})
ALL_CANONICAL_RAILS: FrozenSet[str] = POSITIVE_RAILS | NEGATIVE_RAILS | GROUND_RAILS

RAIL_ALIASES: Dict[str, str] = {
    "VDD_BAY": "VDD_DIG",
    "VCC": "VPOS",
}


def normalize_rail_name(rail: str, zone: Optional[ZoneType] = None) -> str:
    """Normalize known legacy/convenience rail aliases to canonical Rev-1 names.

    - ``VDD_BAY`` -> ``VDD_DIG``
    - ``VCC`` -> ``VDD_DIG`` when ``zone == "DIGITAL"``, ``VIN_PWR`` when
      ``zone == "POWER"``, else ``VPOS``.

    Unrecognized names are returned stripped and upper-cased so callers (e.g. ERC)
    can explicitly reject them as ``UNKNOWN_RAIL``.
    """
    key = rail.strip().upper()
    if key in ALL_CANONICAL_RAILS:
        return key
    if key == "VDD_BAY":
        return "VDD_DIG"
    if key == "VCC":
        if zone == "DIGITAL":
            return "VDD_DIG"
        if zone == "POWER":
            return "VIN_PWR"
        return "VPOS"
    return RAIL_ALIASES.get(key, key)


def resolve_active_supply(
    bay: BaySpec,
    tile: TileDef,
    norm_rails: Dict[str, float],
) -> Tuple[bool, Optional[float], Optional[float]]:
    """Return ``(is_powered, active_vdd, active_vss)`` for a seated tile.

    Passive tiles (``v_supply_min <= 0``) do not require active power rails and
    return ``(True, None, None)``. Active ICs derive ``active_vdd`` from their
    configured positive bay supply rail and ``active_vss`` from ``VNEG`` (if
    configured) or ground (``0.0 V``).
    """
    if tile.v_supply_min <= 0.0:
        return True, None, None

    # Prefer rails listed on tile.power_pads, falling back to zone positive supply rails
    pad_pos_candidates = [r for r in tile.power_pads if r in POSITIVE_RAILS and r != "LOAD_BUS"]
    zone_pos_candidates = [
        r for r in ZONE_ALLOWED_RAILS[bay.zone] if r in POSITIVE_RAILS and r != "LOAD_BUS"
    ]
    ordered_pos = list(dict.fromkeys(pad_pos_candidates + zone_pos_candidates))

    active_vdd: Optional[float] = None
    for rname in ordered_pos:
        if rname in norm_rails:
            v = norm_rails[rname]
            if active_vdd is None or v > active_vdd:
                active_vdd = v

    if "VNEG" in norm_rails:
        active_vss: Optional[float] = norm_rails["VNEG"]
    elif "GND" in norm_rails:
        active_vss = norm_rails["GND"]
    elif "PGND" in norm_rails:
        active_vss = norm_rails["PGND"]
    else:
        active_vss = 0.0

    is_powered = active_vdd is not None and active_vdd > 1e-6
    return is_powered, active_vdd, active_vss


# ---------------------------------------------------------------------------
# Switch & Contact Parasitic Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SwitchModel:
    """Electrical & parasitic parameters of a switching or contact element."""

    name: str
    r_on: float           # Series on-resistance in Ohms
    c_gnd: float          # Parasitic on-state capacitance to ground per port in Farads
    i_max: float          # Maximum safe continuous current in Amps
    v_min: float          # Minimum safe voltage in Volts
    v_max: float          # Maximum safe voltage in Volts
    t_pd_ns: float = 0.0  # Active propagation delay in nanoseconds (if buffered)
    l_nh: float = 0.0     # Series contact/package inductance in nanohenries
    c_oss: float = 0.0    # Off-state output/port capacitance in Farads
    i_peak: float = 0.0   # Short-peak current in Amps, when it is above ``i_max`` (0 = same as i_max)
    description: str = ""


SWITCH_MODELS: Dict[str, SwitchModel] = {
    "PWR_CLAMP_FET": SwitchModel(
        name="PWR_CLAMP_FET",
        r_on=0.05,
        c_gnd=18e-12,
        i_max=2.0,
        v_min=-15.0,
        v_max=15.0,
        t_pd_ns=0.0,
        l_nh=2.0,
        c_oss=18e-12,
        description="Per-pin low-Rds(on) clamp MOSFET (deferred from Rev-1; kept for future rev modeling)",
    ),
    "POGO_CONTACT": SwitchModel(
        name="POGO_CONTACT",
        r_on=0.03,
        c_gnd=1.5e-12,
        i_max=3.0,
        v_min=-36.0,
        v_max=36.0,
        t_pd_ns=0.0,
        l_nh=2.5,
        c_oss=0.0,
        description="Gold-plated spring leaf / pogo signal contact between baseboard and tile",
    ),
    "SOCKET_THT": SwitchModel(
        name="SOCKET_THT",
        r_on=0.01,
        c_gnd=1e-12,
        i_max=1.0,
        v_min=-36.0,
        v_max=36.0,
        t_pd_ns=0.0,
        l_nh=7.0,
        c_oss=0.0,
        description="Machined-pin THT socket (Mill-Max 0305-style sleeve + ~5 mm lead) on a passive tile position (ADR-003 §2)",
    ),
    "POWER_CONTACT": SwitchModel(
        name="POWER_CONTACT",
        r_on=0.012,
        c_gnd=2.5e-12,
        i_max=5.0,
        v_min=-40.0,
        v_max=40.0,
        t_pd_ns=0.0,
        l_nh=1.5,
        c_oss=0.0,
        description="Paired heavy high-current spring-leaf power contact for Power Zone P1-P4 (5A/40V)",
    ),
    "CH446Q_PASS": SwitchModel(
        name="CH446Q_PASS",
        r_on=65.0,
        c_gnd=22e-12,
        # WCH CH446 datasheet §6: 15 mA continuous per switch is the absolute maximum, 100 mA per
        # chip in total (CH446Q_CHIP_I_MAX). It was 25 mA here before the 2026-12 audit (SIM-02).
        i_max=0.015,
        v_min=-6.0,
        v_max=6.0,
        t_pd_ns=0.0,
        l_nh=3.0,
        c_oss=12e-12,
        description=(
            "WCH CH446Q 8x16 analog crosspoint switch pass element (one switch hop); "
            "VDD/VEE = +/-6 V (12 V span, within 13.2 V recommended / 16 V abs-max)"
        ),
    ),
    "ADG1414_HV": SwitchModel(
        name="ADG1414_HV",
        r_on=9.5,
        c_gnd=32e-12,
        i_max=0.067,
        v_min=-15.0,
        v_max=15.0,
        t_pd_ns=0.0,
        l_nh=2.0,
        c_oss=8e-12,
        description=(
            "ADI ADG1414 SPI daisy-chained octal SPST (+/-15 V supplies) on HV_ABUS express lanes: "
            "9.5 Ohm typ R_on, 8 pF C_off, 32 pF C_on, 67 mA/channel (all 8 on, TSSOP, 25 C)"
        ),
    ),
    "CB3Q_FET_BUS": SwitchModel(
        name="CB3Q_FET_BUS",
        r_on=5.0,
        c_gnd=6e-12,
        i_max=0.064,
        v_min=0.0,
        v_max=5.0,
        t_pd_ns=0.25,
        l_nh=1.8,
        c_oss=3.5e-12,
        description="SN74CB3Q low-capacitance passive FET bus switch for I2C/1-Wire",
    ),
    "FPGA_IO_BUFFER": SwitchModel(
        name="FPGA_IO_BUFFER",
        r_on=100.0,  # 100 Ohm series protection resistor + IOB driver
        c_gnd=8e-12,
        i_max=0.024,
        v_min=-0.3,
        v_max=3.6,
        t_pd_ns=5.0,
        l_nh=3.5,
        c_oss=6e-12,
        description="100 Ohm protection + 3.3V clamped FPGA IOB with 5ns crossbar delay",
    ),
    # Power-bay crosspoint: two CSD88537ND MOSFETs back to back, VOM1271 photovoltaic gate drive
    # (decided 2026-12-22, docs/hardware/power-relay-study.md). R is the typical pair at a 10 V gate;
    # i_max is the continuous limit set by heat (5 A only in short peaks). c_oss is one FET's typical
    # Coss at 30 V: an open pair on a 24 V switch node draws the charge of 85-290 pF per cycle
    # (scripts/power_switch_node.py), so 133 pF sits inside the simulated range.
    "POWER_RELAY": SwitchModel(
        name="POWER_RELAY",
        r_on=0.025,
        c_gnd=5e-12,
        i_max=3.0,
        v_min=-40.0,
        v_max=40.0,
        t_pd_ns=0.0,
        l_nh=4.0,
        c_oss=133e-12,
        i_peak=5.0,
        description="Power Zone MOSFET switch: back-to-back CSD88537ND pair (3 A continuous, 40 V)",
    ),
    # Signal-current switch on the power buses: P4 output sense and the scope taps (TLP172AM, 2 ohm max).
    "POWER_SENSE": SwitchModel(
        name="POWER_SENSE",
        r_on=1.0,
        c_gnd=5e-12,
        i_max=0.5,
        v_min=-40.0,
        v_max=40.0,
        t_pd_ns=0.0,
        l_nh=4.0,
        c_oss=20e-12,
        description="Power Zone sense switch: TLP172AM photorelay (0.5 A, 40 V)",
    ),
}


#: Power buses shared by every power bay (they cross the backplane on module builds). ``PWR_VIN_BUS`` and
#: ``PWR_PGND_BUS`` are copper-tied to a live rail; VOUT and LOAD end at bench terminals.
POWER_BUSES: Tuple[str, ...] = (
    "PWR_VIN_BUS",
    "PWR_VOUT_BUS",
    "PWR_PGND_BUS",
    "PWR_LOAD_BUS",
    "PWR_AUX_BUS0",
    "PWR_AUX_BUS1",
)

#: Rail -> the bus its copper is tied to, with no switch in between.
POWER_RAIL_TO_BUS: Dict[str, str] = {
    "VIN_PWR": "PWR_VIN_BUS",
    "VOUT_PWR": "PWR_VOUT_BUS",
    "PGND": "PWR_PGND_BUS",
    "LOAD_BUS": "PWR_LOAD_BUS",
}

#: Buses that are live whenever the bench is on, whatever the design wires: only a net that holds
#: the same rail may use them. Anything else is a short to the input supply or to ground.
LIVE_RAIL_BUSES: Dict[str, str] = {"PWR_VIN_BUS": "VIN_PWR", "PWR_PGND_BUS": "PGND"}


@dataclass(frozen=True)
class PowerMatrix:
    """Which power-bay pin reaches which power bus. Every power bay is wired the same."""

    name: str
    #: pin -> buses it has a ``POWER_RELAY`` switch onto
    pin_buses: Dict[int, Tuple[str, ...]] = field(hash=False)
    #: pins wired to power ground with no switch
    ground_pins: Tuple[int, ...] = ()
    #: (pin, partner pin): one switch from ``pin`` straight to the 2U partner bay's pin, on no shared bus
    link: Optional[Tuple[int, int]] = None
    #: (pin, partner pin): one ``POWER_SENSE`` switch that reads the 2U partner bay's pin
    sense: Optional[Tuple[int, int]] = None
    #: switch model of the scope taps on the power buses
    scope_switch: str = "POWER_SENSE"
    #: keep nets that do not hold the rail off the buses tied to a live rail (``LIVE_RAIL_BUSES``)
    reserve_live_buses: bool = True

    def switches_per_bay(self) -> Tuple[int, int]:
        """(power switches, sense switches) one power bay needs."""
        return sum(len(b) for b in self.pin_buses.values()) + (self.link is not None), int(self.sense is not None)

    def power_switches_on_pin(self, pin: int) -> int:
        """Power switches hanging on a bay pin's copper; the partner link hangs on the pin at each end."""
        return len(self.pin_buses.get(pin, ())) + (self.link is not None and pin in self.link)


#: The matrix every profile uses: 10 power switches and 1 sense switch per power bay, so 20 + 2 per
#: Rev-1 module (decided 2026-12-22, docs/hardware/power-relay-study.md, matrix F).
TRIMMED_POWER_MATRIX = PowerMatrix(
    name="trimmed",
    pin_buses={
        1: ("PWR_VIN_BUS", "PWR_AUX_BUS0", "PWR_AUX_BUS1", "PWR_LOAD_BUS", "PWR_VOUT_BUS"),
        2: ("PWR_AUX_BUS0", "PWR_AUX_BUS1", "PWR_LOAD_BUS", "PWR_VOUT_BUS"),
    },
    ground_pins=(3,),
    link=(2, 1),
    sense=(4, 2),
)
#: The first twin's matrix, 24 switches per bay and any net on any bus. Kept only so the study can
#: be reproduced (scripts/power_relay_matrix.py): it can short a net to a live rail.
FULL_POWER_MATRIX = PowerMatrix(
    name="full",
    pin_buses={p: POWER_BUSES for p in (1, 2, 3, 4)},
    scope_switch="POWER_RELAY",
    reserve_live_buses=False,
)


#: Longest pin label (board alias or tile label) the bench accepts.
PIN_LABEL_MAX_LEN = 24


def clean_pin_label(label: str) -> str:
    """Normalise a user pin label: trimmed, single-spaced, printable, at most ``PIN_LABEL_MAX_LEN``.

    Returns ``""`` for a blank label (which means "no label"). Raises ``ValueError`` otherwise."""
    text = " ".join(str(label).split())
    if len(text) > PIN_LABEL_MAX_LEN:
        raise ValueError(f"Pin label '{text}' is longer than {PIN_LABEL_MAX_LEN} characters.")
    if any(not ch.isprintable() for ch in text):
        raise ValueError("Pin labels must be printable text.")
    return text


# ---------------------------------------------------------------------------
# Standardized 1U/2U Carrier Tile Schema
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PinDef:
    """Definition of a single signal or power-stage pin on a standardized 1U/2U carrier tile."""

    pin_num: int
    name: str
    role: PinRole
    max_v: float
    min_v: float = -0.3
    est_current_ma: float = 1.0
    notes: str = ""
    allowed_roles: Tuple[PinRole, ...] = ()
    overvoltage_tolerant: bool = False
    #: Display label stored with the tile itself (project tiles: written to the ID chip). Cosmetic:
    #: routing, ERC and nets always use ``pin_num``, and ``name`` stays the canonical pin name.
    label: str = ""

    def effective_roles(self) -> Tuple[PinRole, ...]:
        """Return all valid roles for this pin (primary role first, deduplicated)."""
        if not self.allowed_roles:
            return (self.role,)
        seen: List[PinRole] = [self.role]
        for r in self.allowed_roles:
            if r not in seen:
                seen.append(r)
        return tuple(seen)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["allowed_roles"] = list(self.allowed_roles)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "PinDef":
        return cls(
            pin_num=int(data["pin_num"]),
            name=str(data["name"]),
            role=data["role"],
            max_v=float(data["max_v"]),
            min_v=float(data.get("min_v", -0.3)),
            est_current_ma=float(data.get("est_current_ma", 1.0)),
            notes=str(data.get("notes", "")),
            allowed_roles=tuple(data.get("allowed_roles", ())),
            overvoltage_tolerant=bool(data.get("overvoltage_tolerant", False)),
            label=str(data.get("label", "")),
        )


@dataclass(frozen=True)
class TileDef:
    """Standardized 1U/2U carrier tile definition.

    In Rev-1 (ADR-001), IC supply power and ground are delivered through dedicated
    fixed bay ``power_pads`` (metered via per-bay INA219 + eFuse), keeping Digital
    and Analog signal pins P1-P8 free of power-pin collisions.
    """

    part_id: str
    tile_type: Literal["1U-Passive", "1U-Small-IC", "2U-Med-IC", "1U-Power", "2U-Proto"]
    part_name: str
    preferred_zone: ZoneType
    v_supply_min: float
    v_supply_max: float
    pins: Dict[int, PinDef]
    apriltag_id: int
    description: str = ""
    power_pads: Tuple[str, ...] = ()
    est_supply_ma: float = 0.0
    footprint_u: int = 1
    #: Capacitance the tile puts across its supply input (inrush seen by the bench supply).
    input_cap_uf: float = 0.0
    #: Universal IC tiles (ADR-003 §4b): class of the top stack header a loop cell or blade plugs
    #: into (``OPAMP1``, ``OPAMP2``, ``OPAMP4``, ``INA``); empty for tiles without one.
    header_class: str = ""
    #: Op-amp channels the IC on this tile holds (universal IC tiles).
    amp_channels: int = 0
    #: Height above the bay surface, for the robot's Z axis (ADR-003 §6); 0 = standard tile.
    height_mm: float = 0.0
    #: Passive tiles (ADR-003 §2): position -> (A pin, B pin); a B pin of 0 is the bay GND pad.
    positions: Tuple[Tuple[int, int], ...] = ()
    #: Project tiles (ADR-003 §4b): the registered record's ID; empty for catalog tiles.
    project_tile: str = ""
    #: What the tile physically carries (part_identity.TILE_FORMS): ``chip`` (a bare IC on the
    #: carrier), ``module`` (a vendor module with its own core chip, regulator, crystal...),
    #: ``discrete``, ``socket`` (user-loaded positions) or ``stage`` (an IC plus its companions).
    form: str = "chip"
    #: The fitted orderable part (manufacturer, base MPN, package, pin count, supplier SKUs).
    part: Optional[PartRef] = None
    #: Base MPN of the main IC: "RP2040" on the XIAO RP2040 module tile; the part's own MPN on a chip tile.
    core_chip: str = ""
    #: Coarse category: mcu, opamp, adc, sensor, csa, buck, inductor, shunt, passive.
    category: str = ""

    @property
    def required_rails(self) -> Tuple[str, ...]:
        """Canonical bay power pads required by this tile."""
        return self.power_pads

    @property
    def supports_negative_rail(self) -> bool:
        """Whether this tile accepts a negative supply rail (VNEG)."""
        return "VNEG" in self.power_pads

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pins"] = {str(k): v.to_dict() for k, v in self.pins.items()}
        d["power_pads"] = list(self.power_pads)
        d["positions"] = [list(p) for p in self.positions]
        d["part"] = self.part.to_dict() if self.part else None
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "TileDef":
        raw_pins = data.get("pins", {})
        parsed_pins: Dict[int, PinDef] = {}
        for k, v in raw_pins.items():
            pin_num = int(k)
            if isinstance(v, PinDef):
                parsed_pins[pin_num] = v
            else:
                pin_payload = dict(v)
                pin_payload.setdefault("pin_num", pin_num)
                parsed_pins[pin_num] = PinDef.from_dict(pin_payload)

        tile_type = data["tile_type"]
        default_u = 2 if str(tile_type).startswith("2U") else 1
        return cls(
            part_id=str(data["part_id"]),
            tile_type=tile_type,
            part_name=str(data["part_name"]),
            preferred_zone=data["preferred_zone"],
            v_supply_min=float(data["v_supply_min"]),
            v_supply_max=float(data["v_supply_max"]),
            pins=parsed_pins,
            apriltag_id=int(data["apriltag_id"]),
            description=str(data.get("description", "")),
            power_pads=tuple(data.get("power_pads", ())),
            est_supply_ma=float(data.get("est_supply_ma", 0.0)),
            footprint_u=int(data.get("footprint_u", default_u)),
            input_cap_uf=float(data.get("input_cap_uf", 0.0)),
            header_class=str(data.get("header_class", "")),
            amp_channels=int(data.get("amp_channels", 0)),
            height_mm=float(data.get("height_mm", 0.0)),
            positions=tuple(tuple(int(x) for x in pos) for pos in data.get("positions", ())),  # type: ignore[misc]
            project_tile=str(data.get("project_tile", "")),
            form=str(data.get("form", "chip")),
            part=PartRef.from_dict(data.get("part")),
            core_chip=str(data.get("core_chip", "")),
            category=str(data.get("category", "")),
        )


def _opamp_tile_pins() -> Dict[int, PinDef]:
    """Bay pins of a dual-layout op-amp tile (LM358 order, +/-15 V analog pins)."""
    names = {1: ("OUT_A", "ANALOG_OUT"), 2: ("INA_NEG", "ANALOG_IN"), 3: ("INA_POS", "ANALOG_IN"), 4: ("NC1", "NC"),
             5: ("INB_POS", "ANALOG_IN"), 6: ("INB_NEG", "ANALOG_IN"), 7: ("OUT_B", "ANALOG_OUT"), 8: ("NC2", "NC")}
    return {n: PinDef(n, nm, role, max_v=15.0, min_v=-15.0,  # type: ignore[arg-type]
                      est_current_ma=10.0 if role == "ANALOG_OUT" else (0.0 if role == "NC" else 0.1))
            for n, (nm, role) in names.items()}


def _passive_tile(part_id: str, name: str, tag: int, positions: Tuple[Tuple[int, int], ...], desc: str) -> "TileDef":
    """A 1U-Passive tile (ADR-003 §2): ``positions`` = (A pin, B pin); B pin 0 = bay GND pad.

    On PT-S4 every position's A end is the common node ``M`` (P6) and the tuple is (B pin, 6).
    """
    strap = part_id == "PT_S4"
    pins: Dict[int, PinDef] = {}
    for k, (a, b) in enumerate(positions, start=1):
        if strap:
            pins[a] = PinDef(a, f"X{k}_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0,
                             notes=f"B end of position {k} (jumper: this pin, the GND pad or the VPOS/VNEG rail pad)")
            continue
        pins[a] = PinDef(a, f"X{k}_A", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0)
        if b:
            pins[b] = PinDef(b, f"X{k}_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0)
    if strap:
        pins[6] = PinDef(6, "M", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0, notes="common node")
    for n in range(1, 9):
        pins.setdefault(n, PinDef(n, f"NC{n}", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0))
    grounded = strap or any(b == 0 for _a, b in positions)
    # PT-S4 can also jumper a B end to the bay's VPOS/VNEG rail pad: a divider fed from a supply rail
    # then takes it from the backplane instead of a ~130 Ohm matrix route (dual-fan INA reference)
    pads = ("GND", "VPOS", "VNEG") if strap else (("GND",) if grounded else ())
    return TileDef(
        part_id=part_id, tile_type="1U-Passive", part_name=name, preferred_zone="ANALOG", v_supply_min=0.0,
        v_supply_max=15.0, pins=dict(sorted(pins.items())), apriltag_id=tag, power_pads=pads,
        est_supply_ma=0.0, footprint_u=1, positions=positions,
        description=desc + " (ADR-003 §2; +/-15 V rated for HV_ABUS lanes)",
    )


def _make_tile_library() -> Dict[str, TileDef]:
    return {
        # ---------------------- DIGITAL ZONE TILES ----------------------
        "RP2040_XIAO": TileDef(
            part_id="RP2040_XIAO",
            tile_type="2U-Proto",
            part_name="Seeed XIAO RP2040 Carrier",
            preferred_zone="DIGITAL",
            v_supply_min=1.8,
            v_supply_max=3.6,
            apriltag_id=101,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=45.0,
            footprint_u=2,
            description=(
                "Dual-core MCU 2U carrier (primary 8 signal pins + dedicated VDD_DIG/GND pads): "
                "I2C on P1-P2, SPI on P3-P5, bridge/GPIO/ADC/PWM on P6-P8"
            ),
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0, allowed_roles=("OPEN_DRAIN", "DIG_IO", "DIG_OUT", "DIG_IN")),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0, allowed_roles=("OPEN_DRAIN", "DIG_IO", "DIG_OUT", "DIG_IN")),
                3: PinDef(3, "SCK", "DIG_OUT", max_v=3.6, est_current_ma=4.0, allowed_roles=("DIG_OUT", "DIG_IO", "DIG_IN")),
                4: PinDef(4, "MOSI", "DIG_OUT", max_v=3.6, est_current_ma=4.0, allowed_roles=("DIG_OUT", "DIG_IO", "DIG_IN")),
                5: PinDef(5, "MISO", "DIG_IN", max_v=3.6, est_current_ma=1.0, allowed_roles=("DIG_IN", "DIG_IO", "DIG_OUT")),
                6: PinDef(6, "CS_GPIO", "DIG_OUT", max_v=3.6, est_current_ma=2.0, allowed_roles=("DIG_OUT", "DIG_IO", "ANALOG_IO")),
                7: PinDef(7, "ADC0", "ANALOG_IN", max_v=3.6, est_current_ma=0.5, allowed_roles=("ANALOG_IN", "DIG_IN", "DIG_IO")),
                8: PinDef(8, "PWM_CTRL", "ANALOG_IO", max_v=3.6, est_current_ma=2.0, allowed_roles=("ANALOG_IO", "DIG_OUT", "DIG_IO")),
            },
        ),
        "ESP32C3_MINI": TileDef(
            part_id="ESP32C3_MINI",
            tile_type="2U-Proto",
            part_name="ESP32-C3 Mini Carrier",
            preferred_zone="DIGITAL",
            v_supply_min=3.0,
            v_supply_max=3.6,
            apriltag_id=102,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=80.0,
            footprint_u=2,
            description="RISC-V Wi-Fi/BLE MCU 2U carrier with dedicated VDD_DIG/GND pads and pure signal P1-P8",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0, allowed_roles=("OPEN_DRAIN", "DIG_IO")),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0, allowed_roles=("OPEN_DRAIN", "DIG_IO")),
                3: PinDef(3, "UART_TX", "DIG_OUT", max_v=3.6, est_current_ma=4.0, allowed_roles=("DIG_OUT", "DIG_IO")),
                4: PinDef(4, "UART_RX", "DIG_IN", max_v=3.6, est_current_ma=1.0, allowed_roles=("DIG_IN", "DIG_IO")),
                5: PinDef(5, "SPI_CS", "DIG_OUT", max_v=3.6, est_current_ma=2.0, allowed_roles=("DIG_OUT", "DIG_IO")),
                6: PinDef(6, "ADC0", "ANALOG_IN", max_v=3.3, est_current_ma=0.5, allowed_roles=("ANALOG_IN", "DIG_IN", "DIG_IO")),
                7: PinDef(7, "ADC1", "ANALOG_IN", max_v=3.3, est_current_ma=0.5, allowed_roles=("ANALOG_IN", "DIG_IN", "DIG_IO")),
                8: PinDef(8, "GPIO_DAC", "ANALOG_IO", max_v=3.6, est_current_ma=2.0, allowed_roles=("ANALOG_IO", "DIG_OUT", "DIG_IO")),
            },
        ),
        "BME280_I2C": TileDef(
            part_id="BME280_I2C",
            tile_type="1U-Small-IC",
            part_name="Bosch BME280 Env Sensor",
            preferred_zone="DIGITAL",
            v_supply_min=1.8,
            v_supply_max=3.6,
            apriltag_id=103,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=2.0,
            footprint_u=1,
            description="3.3V max I2C/SPI environmental sensor on 1U-Small-IC carrier (dedicated VDD_DIG/GND pads)",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0, allowed_roles=("OPEN_DRAIN", "DIG_IN", "DIG_IO"), notes="I2C SDA or SPI SDI"),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0, allowed_roles=("OPEN_DRAIN", "DIG_IN"), notes="I2C SCL or SPI SCK"),
                3: PinDef(3, "CSB", "DIG_IN", max_v=3.6, est_current_ma=0.1),
                4: PinDef(4, "SDO_ADDR", "DIG_IN", max_v=3.6, est_current_ma=0.1, allowed_roles=("DIG_IN", "DIG_OUT"), notes="I2C address strap or SPI SDO"),
                5: PinDef(5, "NC1", "NC", max_v=3.6, est_current_ma=0.0),
                6: PinDef(6, "NC2", "NC", max_v=3.6, est_current_ma=0.0),
                7: PinDef(7, "NC3", "NC", max_v=3.6, est_current_ma=0.0),
                8: PinDef(8, "NC4", "NC", max_v=3.6, est_current_ma=0.0),
            },
        ),
        "SHT40_I2C": TileDef(
            part_id="SHT40_I2C",
            tile_type="1U-Small-IC",
            part_name="Sensirion SHT40 Temp/Humidity",
            preferred_zone="DIGITAL",
            v_supply_min=1.1,
            v_supply_max=3.6,
            apriltag_id=104,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=1.5,
            footprint_u=1,
            description="I2C precision temp/humidity sensor with dedicated VDD_DIG/GND pads",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                3: PinDef(3, "NC1", "NC", max_v=3.6, est_current_ma=0.0),
                4: PinDef(4, "NC2", "NC", max_v=3.6, est_current_ma=0.0),
                5: PinDef(5, "NC3", "NC", max_v=3.6, est_current_ma=0.0),
                6: PinDef(6, "NC4", "NC", max_v=3.6, est_current_ma=0.0),
                7: PinDef(7, "NC5", "NC", max_v=3.6, est_current_ma=0.0),
                8: PinDef(8, "NC6", "NC", max_v=3.6, est_current_ma=0.0),
            },
        ),
        "MCP3202_SPI_ADC": TileDef(
            part_id="MCP3202_SPI_ADC",
            tile_type="1U-Small-IC",
            part_name="MCP3202 12-bit SPI ADC",
            preferred_zone="DIGITAL",
            v_supply_min=2.7,
            v_supply_max=5.5,
            apriltag_id=105,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=2.0,
            footprint_u=1,
            description="Mixed-signal SPI ADC with digital bus on P1-P4 and analog VREF/CH0/CH1 on bridge pins P6-P8",
            pins={
                1: PinDef(1, "CS", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                2: PinDef(2, "CLK", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                3: PinDef(3, "DIN", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                4: PinDef(4, "DOUT", "DIG_OUT", max_v=5.5, est_current_ma=2.0),
                5: PinDef(5, "NC1", "NC", max_v=5.5, est_current_ma=0.0),
                6: PinDef(6, "VREF", "ANALOG_IN", max_v=5.5, est_current_ma=0.2),
                7: PinDef(7, "CH0", "ANALOG_IN", max_v=5.5, est_current_ma=0.2),
                8: PinDef(8, "CH1", "ANALOG_IN", max_v=5.5, est_current_ma=0.2),
            },
        ),
        "ADS1115_ADC": TileDef(
            part_id="ADS1115_ADC",
            tile_type="2U-Med-IC",
            part_name="TI ADS1115 16-bit I2C ADC",
            preferred_zone="DIGITAL",
            v_supply_min=2.0,
            v_supply_max=5.5,
            apriltag_id=106,
            power_pads=("VDD_DIG", "GND"),
            est_supply_ma=1.0,
            footprint_u=2,
            description="16-bit I2C ADC with analog inputs AIN2/AIN0/AIN1 on Digital bridge pins P6-P8",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=5.5, est_current_ma=3.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=5.5, est_current_ma=3.0),
                3: PinDef(3, "ADDR", "DIG_IN", max_v=5.5, est_current_ma=0.1),
                4: PinDef(4, "ALRT", "DIG_OUT", max_v=5.5, est_current_ma=1.0, allowed_roles=("DIG_OUT", "OPEN_DRAIN")),
                5: PinDef(5, "NC1", "NC", max_v=5.5, est_current_ma=0.0),
                6: PinDef(6, "AIN2", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
                7: PinDef(7, "AIN0", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
                8: PinDef(8, "AIN1", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
            },
        ),
        # ---------------------- ANALOG ZONE TILES ----------------------
        "OPA172_OPAMP": TileDef(
            part_id="OPA172_OPAMP",
            tile_type="1U-Small-IC",
            part_name="TI OPA172 36V 10MHz Op-Amp",
            preferred_zone="ANALOG",
            v_supply_min=4.5,
            v_supply_max=36.0,  # OPA172 4.5-36 V supply span; Analog bay pads cap it at +/-15 V (30 V)
            apriltag_id=201,
            power_pads=("VPOS", "VNEG", "GND"),
            est_supply_ma=5.0,
            footprint_u=1,
            header_class="OPAMP1",
            amp_channels=1,
            description=(
                "Precision dual-supply op-amp with VPOS/VNEG/GND on dedicated Analog bay power pads; "
                "universal IC tile with an OPAMP1 top header for a loop cell or blade (ADR-003 §4b)"
            ),
            pins={
                1: PinDef(1, "NC1", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0),
                2: PinDef(2, "IN_NEG", "ANALOG_IN", max_v=15.0, min_v=-15.0, est_current_ma=0.1),
                3: PinDef(3, "IN_POS", "ANALOG_IN", max_v=15.0, min_v=-15.0, est_current_ma=0.1),
                4: PinDef(4, "NC2", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0),
                5: PinDef(5, "NC3", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0),
                6: PinDef(6, "OUT", "ANALOG_OUT", max_v=15.0, min_v=-15.0, est_current_ma=10.0),
                7: PinDef(7, "NC4", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0),
                8: PinDef(8, "NC5", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0),
            },
        ),
        "LM358_DUAL_OPAMP": TileDef(
            part_id="LM358_DUAL_OPAMP",
            tile_type="1U-Small-IC",
            part_name="LM358 Dual Op-Amp",
            preferred_zone="ANALOG",
            v_supply_min=3.0,
            v_supply_max=12.0,
            apriltag_id=202,
            power_pads=("VPOS", "GND"),
            est_supply_ma=15.0,
            footprint_u=1,
            header_class="OPAMP2",
            amp_channels=2,
            description="Single-supply dual general-purpose op-amp with dedicated VPOS/GND pads; OPAMP2 top header",
            pins={
                1: PinDef(1, "OUT_A", "ANALOG_OUT", max_v=12.0, min_v=-0.3, est_current_ma=10.0),
                2: PinDef(2, "INA_NEG", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.1),
                3: PinDef(3, "INA_POS", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.1),
                4: PinDef(4, "NC1", "NC", max_v=12.0, min_v=-0.3, est_current_ma=0.0),
                5: PinDef(5, "INB_POS", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.1),
                6: PinDef(6, "INB_NEG", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.1),
                7: PinDef(7, "OUT_B", "ANALOG_OUT", max_v=12.0, min_v=-0.3, est_current_ma=10.0),
                8: PinDef(8, "NC2", "NC", max_v=12.0, min_v=-0.3, est_current_ma=0.0),
            },
        ),
        "INA219_CSA": TileDef(
            part_id="INA219_CSA",
            tile_type="1U-Small-IC",
            part_name="TI INA180 Analog Current Sense Amp (Tile Key: INA219_CSA)",
            preferred_zone="ANALOG",
            v_supply_min=2.7,
            v_supply_max=5.5,
            apriltag_id=203,
            power_pads=("VPOS", "GND"),
            est_supply_ma=2.0,
            footprint_u=1,
            description=(
                "Analog high-side current sense amplifier (INA180 topology; key INA219_CSA retained "
                "for backwards compatibility — distinct from baseboard I2C INA219 bay telemetry monitors)"
            ),
            pins={
                1: PinDef(1, "OUT", "ANALOG_OUT", max_v=5.5, min_v=-0.3, est_current_ma=5.0),
                2: PinDef(2, "NC1", "NC", max_v=5.5, min_v=-0.3, est_current_ma=0.0),
                3: PinDef(3, "IN_POS", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.2, overvoltage_tolerant=True, notes="High-CMVR sense input"),
                4: PinDef(4, "IN_NEG", "ANALOG_IN", max_v=12.0, min_v=-0.3, est_current_ma=0.2, overvoltage_tolerant=True, notes="High-CMVR sense input"),
                5: PinDef(5, "NC2", "NC", max_v=5.5, min_v=-0.3, est_current_ma=0.0),
                6: PinDef(6, "REF", "ANALOG_IN", max_v=5.5, min_v=-0.3, est_current_ma=0.1),
                7: PinDef(7, "NC3", "NC", max_v=5.5, min_v=-0.3, est_current_ma=0.0),
                8: PinDef(8, "NC4", "NC", max_v=5.5, min_v=-0.3, est_current_ma=0.0),
            },
        ),
        "PASSIVE_RC_PAIR": TileDef(
            part_id="PASSIVE_RC_PAIR",
            tile_type="1U-Passive",
            part_name="Dual Discrete R/C Network Tile",
            preferred_zone="ANALOG",
            v_supply_min=0.0,
            v_supply_max=15.0,
            apriltag_id=204,
            power_pads=(),
            est_supply_ma=0.0,
            footprint_u=1,
            description="2 independent resistors + 2 capacitors on 1U-Passive breakout (+/-15 V rated for HV_ABUS lanes)",
            pins={
                1: PinDef(1, "R1_A", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                2: PinDef(2, "R1_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                3: PinDef(3, "R2_A", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                4: PinDef(4, "R2_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                5: PinDef(5, "C1_A", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                6: PinDef(6, "C1_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                7: PinDef(7, "C2_A", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
                8: PinDef(8, "C2_B", "ANALOG_IO", max_v=15.0, min_v=-15.0, est_current_ma=5.0),
            },
        ),
        # ADR-003: universal op-amp tiles for loops with more than one amplifier
        "OPA2172_DUAL": TileDef(
            part_id="OPA2172_DUAL",
            tile_type="1U-Small-IC",
            part_name="TI OPA2172 Dual 36V 10MHz Op-Amp (universal, OPAMP2 header)",
            preferred_zone="ANALOG",
            v_supply_min=4.5,
            v_supply_max=36.0,
            apriltag_id=205,
            power_pads=("VPOS", "VNEG", "GND"),
            est_supply_ma=8.0,
            footprint_u=1,
            header_class="OPAMP2",
            amp_channels=2,
            description=(
                "Dual OPA172-class op-amp. Without a top board, channels A and B reach bay pins like the LM358 "
                "tile; with a loop cell or blade on its OPAMP2 header, the top board picks what the bay pins carry"
            ),
            pins=_opamp_tile_pins(),
        ),
        "OPA4172_QUAD": TileDef(
            part_id="OPA4172_QUAD",
            tile_type="1U-Small-IC",
            part_name="TI OPA4172 Quad 36V 10MHz Op-Amp (universal, OPAMP4 header)",
            preferred_zone="ANALOG",
            v_supply_min=4.5,
            v_supply_max=36.0,
            apriltag_id=206,
            power_pads=("VPOS", "VNEG", "GND"),
            est_supply_ma=12.0,
            footprint_u=1,
            header_class="OPAMP4",
            amp_channels=4,
            description=(
                "Quad OPA172-class op-amp (SOIC-14 fits 18 x 18 mm). All 14 IC pins go up to the OPAMP4 header; "
                "the 8 bay pins carry channels A and B without a top board, or whatever the loop cell or blade "
                "routes down (a 3-op-amp INA needs only IN+, IN-, REF, OUT)"
            ),
            pins=_opamp_tile_pins(),
        ),
        # ADR-003 §2: through-hole socketed passive tiles (four positions, analog bays only)
        "PT_Q4": _passive_tile(
            "PT_Q4", "Passive tile PT-Q4 Quad (4 independent socketed positions)", 207,
            ((1, 2), (6, 5), (7, 8), (3, 4)),
            "Four independent two-terminal THT positions in machined-pin sockets; any mix of R, C, L. "
            "Supersedes PASSIVE_RC_PAIR",
        ),
        "PT_S4": _passive_tile(
            "PT_S4", "Passive tile PT-S4 Strap (4 positions around a common node M)", 208,
            ((1, 6), (7, 6), (3, 6), (2, 6)),
            "Four THT positions whose A ends are strapped to the common node M on P6; each B end is jumpered "
            "to its own pin, the bay GND pad or the bay VPOS/VNEG rail pad. Dividers with their filter caps, RC low-pass to ground, star "
            "networks: the common node stays on the tile and needs no route of its own unless something "
            "else uses it",
        ),
        "PT_G4": _passive_tile(
            "PT_G4", "Passive tile PT-G4 Ground (4 positions to the GND pad)", 209,
            ((1, 0), (6, 0), (7, 0), (3, 0)),
            "Four THT positions, each from a pin to the bay GND pad: filter caps, pull-downs, divider bottoms",
        ),
        # ---------------------- POWER ZONE TILES ----------------------
        "TPS5430_BUCK": TileDef(
            part_id="TPS5430_BUCK",
            tile_type="1U-Power",
            part_name="TI TPS5430 3A Buck Converter Stage",
            preferred_zone="POWER",
            v_supply_min=5.5,
            v_supply_max=36.0,
            apriltag_id=301,
            power_pads=("VIN_PWR", "PGND"),
            est_supply_ma=3000.0,
            footprint_u=1,
            input_cap_uf=60.0,
            description=(
                "High-current buck converter IC + diode + bootstrap on 1U-Power carrier (5A/40V contacts on P1-P4); "
                "50 uF bulk + 10 uF ceramic input capacitance"
            ),
            pins={
                1: PinDef(1, "VIN", "PWR_HIGH_I", max_v=36.0, est_current_ma=3000.0),
                2: PinDef(2, "SW_OUT", "PWR_HIGH_I", max_v=36.0, est_current_ma=3000.0),
                3: PinDef(3, "PGND", "PWR_GND", max_v=0.3, est_current_ma=3000.0),
                4: PinDef(4, "VOUT_SENSE", "PWR_HIGH_I", max_v=24.0, est_current_ma=1.0, notes="Output voltage sense for the FB divider (carries no load current)"),
                5: PinDef(5, "ENA", "CTRL_FB", max_v=12.0, est_current_ma=0.5, overvoltage_tolerant=True),
                6: PinDef(6, "FB", "CTRL_FB", max_v=5.5, est_current_ma=0.2),
            },
        ),
        "INDUCTOR_10UH": TileDef(
            part_id="INDUCTOR_10UH",
            tile_type="1U-Power",
            part_name="10uH 4A Shielded Power Inductor",
            preferred_zone="POWER",
            v_supply_min=0.0,
            v_supply_max=40.0,
            apriltag_id=302,
            power_pads=(),
            est_supply_ma=0.0,
            footprint_u=1,
            description="Power inductor + output cap carrier for Power Zone (5A/40V contacts on P1-P4)",
            pins={
                1: PinDef(1, "L_IN", "PWR_HIGH_I", max_v=40.0, est_current_ma=4000.0),
                2: PinDef(2, "L_OUT", "PWR_HIGH_I", max_v=40.0, est_current_ma=4000.0),
                3: PinDef(3, "PGND", "PWR_GND", max_v=0.3, est_current_ma=4000.0),
                4: PinDef(4, "C_OUT", "PWR_HIGH_I", max_v=40.0, est_current_ma=4000.0),
                5: PinDef(5, "NC1", "NC", max_v=12.0, est_current_ma=0.0),
                6: PinDef(6, "TEMP_NTC", "CTRL_FB", max_v=5.5, est_current_ma=0.5),
            },
        ),
        "SHUNT_100MOHM": TileDef(
            part_id="SHUNT_100MOHM",
            tile_type="1U-Power",
            part_name="0.1 Ohm 2W Current Shunt + High-Side FET",
            preferred_zone="POWER",
            v_supply_min=0.0,
            v_supply_max=36.0,
            apriltag_id=303,
            power_pads=(),
            est_supply_ma=0.0,
            footprint_u=1,
            description="Power shunt & load switch carrier with Kelvin sense taps on CTRL_FB P5-P6",
            pins={
                1: PinDef(1, "I_IN", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                2: PinDef(2, "I_OUT", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                3: PinDef(3, "PGND", "PWR_GND", max_v=0.3, est_current_ma=3500.0),
                4: PinDef(4, "LOAD_RET", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                5: PinDef(5, "KELVIN_P", "CTRL_FB", max_v=12.0, est_current_ma=0.2, overvoltage_tolerant=True),
                6: PinDef(6, "KELVIN_N", "CTRL_FB", max_v=12.0, est_current_ma=0.2, overvoltage_tolerant=True),
            },
        ),
    }


#: Part identity of each catalog tile (docs/research/part-identity-in-eda.md §5.1):
#: part_id -> (form, fitted part, core chip, category). Package and pin count are filled in only
#: where the carrier fixes them; 0 / "" means "not fixed yet".
_TILE_IDENTITY: Dict[str, Tuple[str, Optional[PartRef], str, str]] = {
    "RP2040_XIAO": ("module", PartRef("Seeed Studio", "102010428", "MODULE-14", 14), "RP2040", "mcu"),
    "ESP32C3_MINI": ("module", PartRef("Espressif", "ESP32-C3-MINI-1", "MODULE"), "ESP32-C3", "mcu"),
    "BME280_I2C": ("chip", PartRef("Bosch Sensortec", "BME280", "LGA-8", 8), "BME280", "sensor"),
    "SHT40_I2C": ("chip", PartRef("Sensirion", "SHT40", "DFN-4", 4), "SHT40", "sensor"),
    "MCP3202_SPI_ADC": ("chip", PartRef("Microchip", "MCP3202", "", 8), "MCP3202", "adc"),
    "ADS1115_ADC": ("chip", PartRef("Texas Instruments", "ADS1115", "", 10), "ADS1115", "adc"),
    "OPA172_OPAMP": ("chip", PartRef("Texas Instruments", "OPA172"), "OPA172", "opamp"),
    "LM358_DUAL_OPAMP": ("chip", PartRef("", "LM358", "", 8), "LM358", "opamp"),
    "INA219_CSA": ("chip", PartRef("Texas Instruments", "INA180", "SOT-23-5", 5), "INA180", "csa"),
    "OPA2172_DUAL": ("chip", PartRef("Texas Instruments", "OPA2172", "", 8), "OPA2172", "opamp"),
    "OPA4172_QUAD": ("chip", PartRef("Texas Instruments", "OPA4172", "SOIC-14", 14), "OPA4172", "opamp"),
    "TPS5430_BUCK": ("stage", PartRef("Texas Instruments", "TPS5430", "", 8), "TPS5430", "buck"),
    "INDUCTOR_10UH": ("discrete", None, "", "inductor"),
    "SHUNT_100MOHM": ("discrete", None, "", "shunt"),
    "PASSIVE_RC_PAIR": ("socket", None, "", "passive"),
    "PT_Q4": ("socket", None, "", "passive"),
    "PT_S4": ("socket", None, "", "passive"),
    "PT_G4": ("socket", None, "", "passive"),
}


def _with_identity(lib: Dict[str, TileDef]) -> Dict[str, TileDef]:
    out = {}
    for pid, tile in lib.items():
        form, part, core, cat = _TILE_IDENTITY.get(pid, ("chip", None, "", ""))
        out[pid] = replace(tile, form=form, part=part, core_chip=core, category=cat)
    return out


TILE_LIBRARY: Dict[str, TileDef] = _with_identity(_make_tile_library())


def register_tile(tile: TileDef) -> TileDef:
    """Add a tile to the catalog at run time (ADR-003 project tiles); an existing ID is replaced."""
    TILE_LIBRARY[tile.part_id] = tile
    return tile


def unregister_tile(part_id: str) -> None:
    """Drop a run-time tile (project tile); catalog tiles cannot be removed."""
    if part_id in TILE_LIBRARY and TILE_LIBRARY[part_id].project_tile:
        del TILE_LIBRARY[part_id]


def export_tile_library_json() -> str:
    """Serialize TILE_LIBRARY as formatted JSON."""
    return json.dumps({k: v.to_dict() for k, v in TILE_LIBRARY.items()}, indent=2)


# ---------------------------------------------------------------------------
# Baseboard Bay & Architecture Specification
# ---------------------------------------------------------------------------

@dataclass
class BaySpec:
    """Specification of a single physical bay pocket on the Rev-1 baseboard."""

    bay_id: str
    zone: ZoneType
    num_pins: int
    power_pads: List[str] = field(default_factory=list)
    fpga_pins: List[int] = field(default_factory=list)
    od_pins: List[int] = field(default_factory=list)
    analog_pins: List[int] = field(default_factory=list)
    bridge_pins: List[int] = field(default_factory=list)
    power_relay_pins: List[int] = field(default_factory=list)
    power_ctrl_pins: List[int] = field(default_factory=list)
    rail_clamp_pins: List[int] = field(default_factory=list)
    hv_abus_pins: List[int] = field(default_factory=list)
    x_mm: float = 0.0
    y_mm: float = 0.0
    ina219_addr: Optional[int] = None
    span_2u_partner: Optional[str] = None
    module: int = 0


#: Rev-1 module layout: bay offsets (mm) inside one 3D + 3A + 2P module, INA219
#: address, and the 2U span partner (index within the zone, or None).
_MODULE_DIG_LAYOUT: Tuple[Tuple[float, float, int, Optional[int]], ...] = (
    (15.0, 20.0, 0x40, 1),
    (40.0, 20.0, 0x41, 0),
    (65.0, 20.0, 0x42, None),
)
_MODULE_ANA_LAYOUT: Tuple[Tuple[float, float, int, Optional[int]], ...] = (
    (15.0, 55.0, 0x44, 1),
    (40.0, 55.0, 0x45, 0),
    (65.0, 55.0, 0x46, None),
)
_MODULE_PWR_LAYOUT: Tuple[Tuple[float, float, int, Optional[int]], ...] = (
    (15.0, 90.0, 0x48, 1),
    (50.0, 90.0, 0x49, 0),
)
#: Horizontal pitch between module origins in the bay coordinate frame (mm).
#: Placeholder until the 24-bay physical build (one board vs. modules) is chosen.
MODULE_PITCH_MM: float = 100.0


def _build_bays(num_modules: int = 1, bridge_pins_per_digital_bay: int = 3) -> Dict[str, BaySpec]:
    """Construct ``num_modules`` copies of the Rev-1 ``3D + 3A + 2P`` bay group.

    Bays are numbered per zone across modules (``D0``-``D2`` in module 0, ``D3``-``D5``
    in module 1, ...), so Rev-1 bay IDs and presets stay valid on larger profiles.
    INA219 addresses repeat per module (one I2C segment per module).
    """
    bays: Dict[str, BaySpec] = {}
    bridge_pins_per_digital_bay = max(0, min(4, bridge_pins_per_digital_bay))
    digital_bridge = (
        list(range(8 - bridge_pins_per_digital_bay + 1, 9))
        if bridge_pins_per_digital_bay > 0
        else []
    )

    def _ids(prefix: str, layout: Sequence, m: int, i: int, partner: Optional[int]) -> Tuple[str, Optional[str]]:
        base = m * len(layout)
        return f"{prefix}{base + i}", (f"{prefix}{base + partner}" if partner is not None else None)

    for m in range(max(1, int(num_modules))):
        dx = m * MODULE_PITCH_MM
        for i, (x_mm, y_mm, addr, partner) in enumerate(_MODULE_DIG_LAYOUT):
            bid, pid = _ids("D", _MODULE_DIG_LAYOUT, m, i, partner)
            bays[bid] = BaySpec(
                bay_id=bid,
                zone="DIGITAL",
                num_pins=8,
                power_pads=["VDD_DIG", "GND"],
                fpga_pins=list(range(1, 9)),
                od_pins=[1, 2],
                bridge_pins=list(digital_bridge),
                rail_clamp_pins=[],
                x_mm=x_mm + dx,
                y_mm=y_mm,
                ina219_addr=addr,
                span_2u_partner=pid,
                module=m,
            )
        for i, (x_mm, y_mm, addr, partner) in enumerate(_MODULE_ANA_LAYOUT):
            bid, pid = _ids("A", _MODULE_ANA_LAYOUT, m, i, partner)
            bays[bid] = BaySpec(
                bay_id=bid,
                zone="ANALOG",
                num_pins=8,
                power_pads=["VPOS", "VNEG", "GND"],
                analog_pins=list(range(1, 9)),
                bridge_pins=list(range(1, 9)),
                rail_clamp_pins=[],
                hv_abus_pins=list(REV1_HV_ABUS_BAY_PINS),
                x_mm=x_mm + dx,
                y_mm=y_mm,
                ina219_addr=addr,
                span_2u_partner=pid,
                module=m,
            )
        for i, (x_mm, y_mm, addr, partner) in enumerate(_MODULE_PWR_LAYOUT):
            bid, pid = _ids("P", _MODULE_PWR_LAYOUT, m, i, partner)
            bays[bid] = BaySpec(
                bay_id=bid,
                zone="POWER",
                num_pins=6,
                power_pads=["VIN_PWR", "PGND"],
                power_relay_pins=[1, 2, 3, 4],
                power_ctrl_pins=[5, 6],
                bridge_pins=[5, 6],
                rail_clamp_pins=[],
                x_mm=x_mm + dx,
                y_mm=y_mm,
                ina219_addr=addr,
                span_2u_partner=pid,
                module=m,
            )

    return bays


def _build_default_bays(bridge_pins_per_digital_bay: int = 3) -> Dict[str, BaySpec]:
    """Construct the Rev-1 8-bay (3D + 3A + 2P) layout with dedicated fixed power pads."""
    return _build_bays(1, bridge_pins_per_digital_bay)


def _default_rc_block_values() -> Dict[str, dict]:
    return {
        "RC0": {
            "r_ohms": [100.0, 1000.0, 10000.0, 100000.0],
            "c_farads": [100e-12, 1e-9, 10e-9, 100e-9],
            "selected_r_ohm": 10000.0,
            "selected_c_f": 10e-9,
            "tolerance_pct": 1.0,
        },
        "RC1": {
            "r_ohms": [100.0, 1000.0, 10000.0, 100000.0],
            "c_farads": [100e-12, 1e-9, 10e-9, 100e-9],
            "selected_r_ohm": 1000.0,
            "selected_c_f": 1e-9,
            "tolerance_pct": 1.0,
        },
    }


# ---------------------------------------------------------------------------
# Frozen Rev-1 8-Bay Electrical Baseline Constants (ADR-001)
# ---------------------------------------------------------------------------

# CH446Q signal limit: VDD=+6 V / VEE=-6 V is a datasheet-recommended supply pair
# (VDD-VEE <= 13.2 V recommended, 16 V abs max), so any routed signal beyond +/-6 V
# must use the ADG1414 HV_ABUS lanes instead.
CH446Q_SIGNAL_LIMIT_V: float = 6.0

# CH446Q current: ``SWITCH_MODELS["CH446Q_PASS"].i_max`` (15 mA) is the datasheet absolute maximum per
# switch, so ERC refuses anything above it. Above the design limit (about two thirds of it, the usual
# derating) ERC warns. The chip total is the sum over every switch of one IC (audit SIM-02).
CH446Q_DESIGN_LIMIT_A: float = 0.010
CH446Q_CHIP_I_MAX: float = 0.100
ADG1414_SIGNAL_LIMIT_V: float = 15.0

REV1_ANALOG_BUS_COUNT: int = 12
REV1_OD_BUS_COUNT: int = 2
REV1_BRIDGE_LINE_COUNT: int = 4
REV1_DIGITAL_BRIDGE_PINS_PER_BAY: int = 3
REV1_ABUS_TRACE_C_PF: float = 8.0
REV1_BRIDGE_TRACE_C_PF: float = 10.0
REV1_OD_BUS_TRACE_C_PF: float = 5.0
REV1_POWER_BUS_TRACE_C_PF: float = 12.0

# Sparse +/-15 V ADG1414 HV_ABUS express lanes (ADR-001 Rev-1.1). Each tapped endpoint has
# one ADG1414 SPST per lane: 16 taps x 2 lanes = 32 switches = 4 x ADG1414 (8 SPST each).
REV1_HV_ABUS_COUNT: int = 2
# Output-capable primary analog bay pins (OPA172 OUT=P6, LM358 OUT_A/OUT_B=P1/P7,
# INA180 OUT=P1, RC pair R1_A=P1) -- the nodes that actually swing past +/-6 V.
REV1_HV_ABUS_BAY_PINS: Tuple[int, ...] = (1, 6, 7)
REV1_HV_ABUS_INSTRUMENTS: Tuple[str, ...] = ("SCOPE_CH1", "SCOPE_CH2", "AWG1")
REV1_HV_ABUS_TRACE_C_PF: float = 6.0
ADG1414_SWITCHES_PER_IC: int = 8


@dataclass
class GlobalLaneModel:
    """Global lanes of a hierarchical (module-style) fabric (ADR-004).

    A hierarchical board is ``num_modules`` copies of the Rev-1 module fabric (local ABUS, BRIDGE,
    HV_ABUS, OD_BUS, FPGA crossbar and RC banks), joined by a few **global lanes** that every module
    taps directly, plus the bench instruments. The same model serves both 24-bay builds:

    - three modules on a backplane: ``connector_*`` > 0 (one connector crossing per module tap);
    - one board with module-style wiring: ``connector_*`` = 0, lanes run on the same PCB.

    Capacitances are per lane. ``stub_c_pf_per_module`` is the lane trace inside one module,
    ``run_c_pf_per_pitch`` the trace between two adjacent modules (backplane or on-board), so one
    lane's trace C is ``N * stub + (N - 1) * run + N * connector_c``. Connector R/L sit in series on
    every module's branch onto a global lane; instruments sit on the lanes without a connector.
    """

    name: str = "backplane"
    num_abus: int = 16
    num_hv: int = 2
    num_od: int = 2
    stub_c_pf_per_module: float = 8.0
    run_c_pf_per_pitch: float = 8.0
    connector_c_pf: float = 1.0
    connector_r_ohm: float = 0.02
    connector_l_nh: float = 5.0
    #: Series R of the power-bus contacts per module (several pins in parallel at 5 A).
    power_connector_r_ohm: float = 0.005
    #: The bench instruments (scope, AWG, DMM) reach the board only through the global lanes.
    instruments_on_lanes: bool = True

    def trace_c_pf(self, num_modules: int) -> float:
        n = max(1, int(num_modules))
        return n * self.stub_c_pf_per_module + (n - 1) * self.run_c_pf_per_pitch + n * self.connector_c_pf

    def to_dict(self) -> dict:
        return asdict(self)


#: Three Rev-1 modules on a backplane (ADR-004 option B). Estimates until #15 measures a 2-slot
#: backplane: 100 mm module pitch at ~0.8 pF/cm, 2.54 mm box-header contacts ~1 pF / 20 mOhm / 5 nH.
BACKPLANE_LANES = GlobalLaneModel(name="backplane")
#: One board with module-style wiring (ADR-004 option A'): no connectors. Trace values are
#: placeholders for the one-board thread to replace from its A4 floorplan.
ONBOARD_LANES = GlobalLaneModel(
    name="onboard", connector_c_pf=0.0, connector_r_ohm=0.0, connector_l_nh=0.0, power_connector_r_ohm=0.0
)


@dataclass
class BoardSpec:
    """Parameterized architecture of the Rev-1 8-Bay Zoned Programmable Matrix."""

    name: str = "Rev-1 8-Bay Zoned Matrix"
    num_analog_buses: int = REV1_ANALOG_BUS_COUNT
    num_od_buses: int = REV1_OD_BUS_COUNT
    num_bridge_lines: int = REV1_BRIDGE_LINE_COUNT
    bridge_pins_per_digital_bay: int = REV1_DIGITAL_BRIDGE_PINS_PER_BAY
    bays: Dict[str, BaySpec] = field(default_factory=dict)
    rc_blocks: List[str] = field(default_factory=lambda: ["RC0", "RC1"])
    rc_block_values: Dict[str, dict] = field(default_factory=_default_rc_block_values)
    profile_id: str = "rev1"
    num_modules: int = 1
    scope_channels: List[str] = field(
        default_factory=lambda: ["SCOPE_CH1", "SCOPE_CH2", "SCOPE_CH3", "SCOPE_CH4"]
    )
    awg_channels: List[str] = field(default_factory=lambda: ["AWG1", "AWG2"])
    power_rails: List[str] = field(
        default_factory=lambda: [
            "GND",
            "PGND",
            "VDD_DIG",
            "VPOS",
            "VNEG",
            "VIN_PWR",
            "VOUT_PWR",
            "LOAD_BUS",
        ]
    )
    abus_trace_c_pf: float = REV1_ABUS_TRACE_C_PF
    bridge_trace_c_pf: float = REV1_BRIDGE_TRACE_C_PF
    od_bus_trace_c_pf: float = REV1_OD_BUS_TRACE_C_PF
    power_bus_trace_c_pf: float = REV1_POWER_BUS_TRACE_C_PF
    num_hv_abus: int = REV1_HV_ABUS_COUNT
    hv_abus_instruments: List[str] = field(default_factory=lambda: list(REV1_HV_ABUS_INSTRUMENTS))
    hv_abus_trace_c_pf: float = REV1_HV_ABUS_TRACE_C_PF
    #: ``flat``: one shared matrix, every pin reaches every lane (Rev-1, provisional tessera-24).
    #: ``hierarchical``: per-module local fabric plus ``global_lanes`` (ADR-004).
    fabric: str = "flat"
    global_lanes: Optional[GlobalLaneModel] = None
    #: Switches between the power-bay pins and the power buses, the same in every power bay.
    power_matrix: PowerMatrix = TRIMMED_POWER_MATRIX

    def __post_init__(self) -> None:
        self.bridge_pins_per_digital_bay = max(0, min(4, int(self.bridge_pins_per_digital_bay)))
        if not self.bays:
            self.bays = _build_default_bays(self.bridge_pins_per_digital_bay)
        for i, rc in enumerate(self.rc_blocks):
            if rc not in self.rc_block_values:
                template = _default_rc_block_values()[f"RC{i % 2}"]
                self.rc_block_values[rc] = dict(template)

    def zone_bays(self, zone: ZoneType) -> List[str]:
        """Bay IDs of one zone, in numeric order (``D0``, ``D1``, ... ``D8``)."""
        ids = [b.bay_id for b in self.bays.values() if b.zone == zone]
        return sorted(ids, key=lambda b: int(b[1:]) if b[1:].isdigit() else 0)

    # -- hierarchical fabric (ADR-004) ------------------------------------------------------
    @property
    def hierarchical(self) -> bool:
        return self.fabric == "hierarchical" and self.global_lanes is not None

    @property
    def local_analog_buses(self) -> List[str]:
        return [f"ABUS{i}" for i in range(self.num_analog_buses)]

    @property
    def global_analog_lanes(self) -> List[str]:
        return [f"ABUS_G{i}" for i in range(self.global_lanes.num_abus)] if self.hierarchical else []

    @property
    def global_hv_lanes(self) -> List[str]:
        return [f"HV_ABUS_G{i}" for i in range(self.global_lanes.num_hv)] if self.hierarchical else []

    @property
    def global_od_lanes(self) -> List[str]:
        return [f"OD_BUS_G{i}" for i in range(self.global_lanes.num_od)] if self.hierarchical else []

    @staticmethod
    def is_global_lane(bus_name: str) -> bool:
        return "_G" in bus_name and bus_name.split("_G")[-1].isdigit()

    def _per_module(self, total: int) -> int:
        return max(1, total // max(1, self.num_modules))

    def bus_module(self, bus_name: str) -> Optional[int]:
        """Module that owns a local lane, or None (flat fabric, global lanes, power buses)."""
        if not self.hierarchical or self.is_global_lane(bus_name):
            return None
        for prefix, total in (("HV_ABUS", self.num_hv_abus), ("ABUS", self.num_analog_buses),
                              ("BRIDGE", self.num_bridge_lines), ("OD_BUS", self.num_od_buses)):
            if bus_name.startswith(prefix):
                tail = bus_name[len(prefix):]
                if tail.isdigit():
                    return int(tail) // self._per_module(total)
                return None
        return None

    def node_module(self, node_id: str) -> Optional[int]:
        """Module of a bay pin or RC-bank terminal; None for instruments, rails and the flat fabric."""
        if not self.hierarchical:
            return None
        head = node_id.split(".")[0]
        if head in self.bays:
            return self.bays[head].module
        if head in self.rc_blocks:
            return self.rc_blocks.index(head) // self._per_module(len(self.rc_blocks))
        return None

    def bus_reaches(self, bus_name: str, node_id: str) -> bool:
        """Whether ``node_id`` has a switch onto ``bus_name`` (module locality; flat: always)."""
        if not self.hierarchical:
            return True
        owner = self.bus_module(bus_name)
        mod = self.node_module(node_id)
        if owner is None:  # global lane
            return True
        return mod is not None and mod == owner

    def fpga_hubs(self) -> List[str]:
        """FPGA crossbar hub node per module (one FPGA per module on a hierarchical board)."""
        if not self.hierarchical:
            return ["FPGA_CROSSBAR"]
        return [f"FPGA_CROSSBAR_M{m}" for m in range(self.num_modules)]

    def module_lanes(self, module: int) -> Dict[str, List[str]]:
        """Local lanes of one module."""
        def _own(names: List[str]) -> List[str]:
            return [b for b in names if self.bus_module(b) == module]
        return {
            "ABUS": _own(self.local_analog_buses),
            "BRIDGE": _own([f"BRIDGE{i}" for i in range(self.num_bridge_lines)]),
            "HV_ABUS": _own([f"HV_ABUS{i}" for i in range(self.num_hv_abus)]),
            "OD_BUS": _own([f"OD_BUS{i}" for i in range(self.num_od_buses)]),
        }

    @property
    def analog_buses(self) -> List[str]:
        """Local ABUS lanes, then global ABUS lanes (empty on a flat fabric)."""
        return self.local_analog_buses + self.global_analog_lanes

    @property
    def od_buses(self) -> List[str]:
        return [f"OD_BUS{i}" for i in range(self.num_od_buses)] + self.global_od_lanes

    @property
    def bridge_lines(self) -> List[str]:
        return [f"BRIDGE{i}" for i in range(self.num_bridge_lines)]

    @property
    def hv_abus_lanes(self) -> List[str]:
        return [f"HV_ABUS{i}" for i in range(self.num_hv_abus)] + self.global_hv_lanes

    def hv_lane_taps(self, lane: str) -> List[str]:
        """Graph nodes with an ADG1414 SPST onto one HV lane."""
        if not self.hierarchical:
            return self.hv_abus_taps()
        own = self.bus_module(lane)
        taps: List[str] = []
        for bay in self.bays.values():
            if own is None or bay.module == own:
                taps.extend(f"{bay.bay_id}.P{p}" for p in bay.hv_abus_pins)
        if own is not None:
            for rc in self.rc_blocks:
                if self.node_module(rc) == own:
                    taps.extend((f"{rc}.T1", f"{rc}.T2"))
        else:
            taps.extend(i for i in self.hv_abus_instruments
                        if i in self.scope_channels or i in self.awg_channels or i == "DMM_SMU")
        return taps

    def hv_lanes_per_pin(self) -> int:
        """HV lanes (ADG1414 switches) hanging on one HV-tapped bay pin."""
        if not self.hierarchical:
            return self.num_hv_abus
        return self._per_module(self.num_hv_abus) + len(self.global_hv_lanes)

    def hv_abus_taps(self) -> List[str]:
        """Graph node IDs with an ADG1414 SPST onto every ``HV_ABUS`` lane.

        Rev-1.1: A0-A2 output-capable primary pins (P1/P6/P7), RC0-RC1 terminals,
        SCOPE_CH1-CH2, and AWG1 (16 taps).
        """
        if self.hierarchical:
            seen: List[str] = []
            for lane in self.hv_abus_lanes:
                seen.extend(t for t in self.hv_lane_taps(lane) if t not in seen)
            return seen
        if self.num_hv_abus <= 0:
            return []
        taps: List[str] = []
        for bay in self.bays.values():
            for p in bay.hv_abus_pins:
                taps.append(f"{bay.bay_id}.P{p}")
        for rc in self.rc_blocks:
            taps.append(f"{rc}.T1")
            taps.append(f"{rc}.T2")
        for inst in self.hv_abus_instruments:
            if inst in self.scope_channels or inst in self.awg_channels or inst == "DMM_SMU":
                taps.append(inst)
        return taps

    def adg1414_switch_count(self) -> int:
        """Total ADG1414 SPST switches (one per HV tap per HV_ABUS lane)."""
        if self.hierarchical:
            return sum(len(self.hv_lane_taps(lane)) for lane in self.hv_abus_lanes)
        return len(self.hv_abus_taps()) * self.num_hv_abus

    def adg1414_ic_count(self) -> int:
        """ADG1414 octal SPST IC count (SPI daisy-chained).

        Hierarchical: packed per module (its local lanes plus its taps onto the global lanes) and
        once for the instrument taps on the global lanes.
        """
        if self.hierarchical:
            per_ic = ADG1414_SWITCHES_PER_IC
            n_global = len(self.global_hv_lanes)
            total = 0
            for m in range(self.num_modules):
                local = sum(len(self.hv_lane_taps(l)) for l in self.module_lanes(m)["HV_ABUS"])
                pins = sum(len(b.hv_abus_pins) for b in self.bays.values() if b.module == m)
                total += math.ceil((local + pins * n_global) / per_ic)
            n_inst = len([i for i in self.hv_abus_instruments
                          if i in self.scope_channels or i in self.awg_channels or i == "DMM_SMU"])
            return total + math.ceil(n_inst * n_global / per_ic)
        return math.ceil(self.adg1414_switch_count() / ADG1414_SWITCHES_PER_IC)

    def _hier_planes(self) -> List[Tuple[str, List[str], int]]:
        """Hierarchical CH446Q planes: ``(bank prefix, ports, bus count)`` per module and for instruments."""
        n_g = len(self.global_analog_lanes)
        planes: List[Tuple[str, List[str], int]] = []
        for m in range(self.num_modules):
            lanes = self.module_lanes(m)
            full: List[str] = []
            bridge_only: List[str] = []
            for bay in self.bays.values():
                if bay.module != m:
                    continue
                full.extend(f"{bay.bay_id}.P{p}" for p in bay.analog_pins)
                bridge_only.extend(f"{bay.bay_id}.P{p}" for p in bay.bridge_pins if p not in bay.analog_pins)
            for rc in self.rc_blocks:
                if self.node_module(rc) == m:
                    full.extend((f"{rc}.T1", f"{rc}.T2"))
            planes.append((f"U_CH446Q_M{m}_FULL", full, len(lanes["ABUS"]) + len(lanes["BRIDGE"]) + n_g))
            planes.append((f"U_CH446Q_M{m}_BR", bridge_only, len(lanes["BRIDGE"]) + n_g))
        inst = list(self.scope_channels) + list(self.awg_channels) + ["DMM_SMU", "GND"]
        planes.append(("U_CH446Q_INST", inst, n_g))
        return planes

    def total_crosspoint_switches(self) -> int:
        """Compute exact CH446Q switch crosspoints required for this configuration.

        Analog bay pins, RC terminals, and analog instruments connect to all
        ``(ABUS + BRIDGE)`` lines; non-analog bridge pins (Digital and Power
        CTRL_FB pins) connect only to ``BRIDGE`` lines (avoiding double-counting
        Analog pins). Hierarchical: per module, pins reach only their module's lanes plus
        the global lanes; instruments reach only the global lanes.
        """
        if self.hierarchical:
            # instrument plane counted like the flat fabric: scope + AWG ports (DMM/GND taps excluded)
            return sum(len([p for p in ports if p not in ("DMM_SMU", "GND")]) * n_bus
                       for _, ports, n_bus in self._hier_planes())
        analog_pin_count = sum(len(b.analog_pins) for b in self.bays.values())
        non_analog_bridge_pins = sum(
            len([p for p in b.bridge_pins if p not in b.analog_pins])
            for b in self.bays.values()
        )
        rc_pin_count = len(self.rc_blocks) * 2
        inst_pin_count = len(self.scope_channels) + len(self.awg_channels)
        return (analog_pin_count + rc_pin_count + inst_pin_count) * (
            self.num_analog_buses + self.num_bridge_lines
        ) + non_analog_bridge_pins * self.num_bridge_lines

    def ch446q_ic_count(self) -> int:
        """Estimate minimum WCH CH446Q (8x16 = 128-switch) IC count via real 2D packing.

        Tiles each independent crosspoint plane (full ABUS+BRIDGE plane and
        bridge-only plane) with 8x16 or 16x8 oriented CH446Q packages.
        """
        def _pack_plane(n_ports: int, n_buses: int) -> int:
            if n_ports <= 0 or n_buses <= 0:
                return 0
            # Bidirectional 8x16 switch array: choose lower IC count of (16x8) vs (8x16) tiling
            tile_16x8 = math.ceil(n_ports / 16) * math.ceil(n_buses / 8)
            tile_8x16 = math.ceil(n_ports / 8) * math.ceil(n_buses / 16)
            return min(tile_16x8, tile_8x16)

        if self.hierarchical:
            return sum(_pack_plane(len([p for p in ports if p not in ("DMM_SMU", "GND")]), n_bus)
                       for _, ports, n_bus in self._hier_planes())

        analog_pin_count = sum(len(b.analog_pins) for b in self.bays.values())
        non_analog_bridge_pins = sum(
            len([p for p in b.bridge_pins if p not in b.analog_pins])
            for b in self.bays.values()
        )
        rc_pin_count = len(self.rc_blocks) * 2
        inst_pin_count = len(self.scope_channels) + len(self.awg_channels)

        full_plane_ports = analog_pin_count + rc_pin_count + inst_pin_count
        full_plane_buses = self.num_analog_buses + self.num_bridge_lines
        return _pack_plane(full_plane_ports, full_plane_buses) + _pack_plane(
            non_analog_bridge_pins, self.num_bridge_lines
        )

    def _ch446q_plane_partitions(self) -> Tuple[Dict[str, str], List[str], List[str]]:
        """Map every CH446Q-connected graph node deterministically to its physical IC bank.

        Returns ``(port_to_bank, full_plane_banks, bridge_only_banks)``.
        For the frozen Rev-1 baseline (12 ABUS + 4 BRIDGE, 3 digital bridge pins/bay),
        this yields 5 full-plane 8x16 ICs (``U_CH446Q_FULL_0``..``4``) and 1 bridge-only
        16x8 IC (``U_CH446Q_BR_0``), matching ``ch446q_ic_count() == 6``.
        Hierarchical boards name banks per module (``U_CH446Q_M1_FULL_0``) plus the instrument
        plane on the global lanes (``U_CH446Q_INST_0``); the last two lists then hold every
        full-plane bank and every bridge/instrument bank.
        """
        if self.hierarchical:
            p2b: Dict[str, str] = {}
            fulls: List[str] = []
            others: List[str] = []
            for prefix, ports, n_bus in self._hier_planes():
                width = 8 if n_bus <= 16 else 16
                for idx, node_id in enumerate(ports):
                    bank = f"{prefix}_{idx // width}"
                    p2b[node_id] = bank
                    dest = fulls if "_FULL" in prefix else others
                    if bank not in dest:
                        dest.append(bank)
            return p2b, fulls, others

        full_ports: List[str] = []
        for bay in self.bays.values():
            for p in bay.analog_pins:
                full_ports.append(f"{bay.bay_id}.P{p}")
        for rc in self.rc_blocks:
            full_ports.append(f"{rc}.T1")
            full_ports.append(f"{rc}.T2")
        full_ports.extend(self.scope_channels)
        full_ports.extend(self.awg_channels)
        full_ports.append("DMM_SMU")
        if "GND" in self.power_rails:
            full_ports.append("GND")

        bridge_ports: List[str] = []
        for bay in self.bays.values():
            for p in bay.bridge_pins:
                if p not in bay.analog_pins:
                    bridge_ports.append(f"{bay.bay_id}.P{p}")

        full_buses = self.num_analog_buses + self.num_bridge_lines
        # Choose IC port-axis width consistent with ch446q_ic_count() tiling
        full_width = 8 if full_buses <= 16 else 16
        bridge_width = 16 if self.num_bridge_lines <= 8 else 8

        port_to_bank: Dict[str, str] = {}
        full_banks: List[str] = []
        for idx, node_id in enumerate(full_ports):
            bank = f"U_CH446Q_FULL_{idx // full_width}"
            port_to_bank[node_id] = bank
            if bank not in full_banks:
                full_banks.append(bank)

        bridge_banks: List[str] = []
        for idx, node_id in enumerate(bridge_ports):
            bank = f"U_CH446Q_BR_{idx // bridge_width}"
            port_to_bank[node_id] = bank
            if bank not in bridge_banks:
                bridge_banks.append(bank)

        return port_to_bank, full_banks, bridge_banks

    def ch446q_port_bank_id(self, node_id: str) -> Optional[str]:
        """Return the physical CH446Q IC bank ID serving ``node_id``, or None."""
        port_to_bank, _, _ = self._ch446q_plane_partitions()
        return port_to_bank.get(node_id)

    def ch446q_bus_banks(self, bus_name: str) -> List[str]:
        """Return all physical CH446Q IC banks whose bus pins tie onto ``bus_name``."""
        _, full_banks, bridge_banks = self._ch446q_plane_partitions()
        if self.hierarchical:
            if self.is_global_lane(bus_name) and bus_name.startswith("ABUS"):
                return list(full_banks) + list(bridge_banks)
            m = self.bus_module(bus_name)
            if m is None:
                return []
            if bus_name.startswith("ABUS"):
                return [b for b in full_banks if b.startswith(f"U_CH446Q_M{m}_")]
            if bus_name.startswith("BRIDGE"):
                return [b for b in list(full_banks) + list(bridge_banks) if b.startswith(f"U_CH446Q_M{m}_")]
            return []
        if bus_name.startswith("ABUS"):
            return list(full_banks)
        if bus_name.startswith("BRIDGE"):
            return list(full_banks) + list(bridge_banks)
        return []

    def bus_shunt_capacitance_pf(
        self,
        bus_name: str,
        active_endpoints: Sequence[str],
        total_bus_ports: int = 0,
    ) -> float:
        """Compute static shared-bus shunt capacitance in pF (PCB trace + inactive C_oss).

        - ``ABUS*`` / ``BRIDGE*``: PCB trace cap + inactive CH446Q IC bus pins * ``CH446Q_PASS.c_oss``
        - ``HV_ABUS*``: PCB trace cap + open ADG1414 taps * ``ADG1414_HV.c_oss``
        - ``OD_BUS*``: PCB trace cap + open SN74CB3Q bus ports * ``CB3Q_FET_BUS.c_oss``
        - ``PWR_*``: copper pour cap + ``c_oss`` of every open switch on the bus (``power_bus_ports``)
        - ``FPGA_CROSSBAR`` / ``RAIL_*``: 0.0 pF (active buffered or direct rail)
        """
        if self.hierarchical and self.is_global_lane(bus_name):
            lanes = self.global_lanes
            trace = lanes.trace_c_pf(self.num_modules)
            if bus_name.startswith("ABUS"):
                banks = self.ch446q_bus_banks(bus_name)
                port_to_bank, _, _ = self._ch446q_plane_partitions()
                active = {port_to_bank[ep] for ep in active_endpoints if ep in port_to_bank} & set(banks)
                return round(trace + max(0, len(banks) - len(active)) * SWITCH_MODELS["CH446Q_PASS"].c_oss * 1e12, 3)
            if bus_name.startswith("HV_ABUS"):
                n_total = total_bus_ports if total_bus_ports > 0 else len(self.hv_lane_taps(bus_name))
                n_inactive = max(0, n_total - len(active_endpoints))
                return round(trace + n_inactive * SWITCH_MODELS["ADG1414_HV"].c_oss * 1e12, 3)
            if bus_name.startswith("OD_BUS"):
                n_total = total_bus_ports if total_bus_ports > 0 else sum(len(b.od_pins) for b in self.bays.values())
                n_inactive = max(0, n_total - len(active_endpoints))
                return round(trace + n_inactive * SWITCH_MODELS["CB3Q_FET_BUS"].c_oss * 1e12, 3)

        if bus_name.startswith("ABUS"):
            banks = self.ch446q_bus_banks(bus_name)
            port_to_bank, _, _ = self._ch446q_plane_partitions()
            active_banks = {port_to_bank[ep] for ep in active_endpoints if ep in port_to_bank} & set(banks)
            n_inactive = max(0, len(banks) - len(active_banks))
            c_oss_pf = SWITCH_MODELS["CH446Q_PASS"].c_oss * 1e12
            return round(self.abus_trace_c_pf + n_inactive * c_oss_pf, 3)

        if bus_name.startswith("BRIDGE"):
            banks = self.ch446q_bus_banks(bus_name)
            port_to_bank, _, _ = self._ch446q_plane_partitions()
            active_banks = {port_to_bank[ep] for ep in active_endpoints if ep in port_to_bank} & set(banks)
            n_inactive = max(0, len(banks) - len(active_banks))
            c_oss_pf = SWITCH_MODELS["CH446Q_PASS"].c_oss * 1e12
            return round(self.bridge_trace_c_pf + n_inactive * c_oss_pf, 3)

        if bus_name.startswith("HV_ABUS"):
            # Every tap hangs one ADG1414 drain on the lane; open switches add C_D(off).
            n_total = total_bus_ports if total_bus_ports > 0 else len(self.hv_lane_taps(bus_name))
            n_inactive = max(0, n_total - len(active_endpoints))
            c_oss_pf = SWITCH_MODELS["ADG1414_HV"].c_oss * 1e12
            return round(self.hv_abus_trace_c_pf + n_inactive * c_oss_pf, 3)

        if bus_name.startswith("OD_BUS"):
            m = self.bus_module(bus_name)
            n_total = total_bus_ports if total_bus_ports > 0 else sum(
                len(b.od_pins) for b in self.bays.values() if m is None or b.module == m)
            n_inactive = max(0, n_total - len(active_endpoints))
            c_oss_pf = SWITCH_MODELS["CB3Q_FET_BUS"].c_oss * 1e12
            return round(self.od_bus_trace_c_pf + n_inactive * c_oss_pf, 3)

        if bus_name.startswith("PWR_LINK_"):
            return 0.0  # a wire between two pins of one module; its open switches count on the pins
        if bus_name.startswith("PWR_"):
            active = set(active_endpoints)
            c_open = sum(SWITCH_MODELS[sw].c_oss * 1e12 for ep, sw in self.power_bus_ports(bus_name) if ep not in active)
            return round(self.power_bus_trace_c_pf + c_open, 3)

        return 0.0

    def power_links(self) -> Dict[str, Tuple[str, str]]:
        """Partner links: lane name -> (switched pin, wired pin), e.g. ``P0.P2`` onto ``P1.P1``."""
        out: Dict[str, Tuple[str, str]] = {}
        link = self.power_matrix.link
        for bid in self.zone_bays("POWER"):
            mate = self.bays[bid].span_2u_partner
            if link is not None and mate is not None:
                out[f"PWR_LINK_{bid}_{mate}"] = (f"{bid}.P{link[0]}", f"{mate}.P{link[1]}")
        return out

    def power_sense_target(self, bay_id: str, pin_num: int) -> Optional[str]:
        """The partner-bay pin a sense pin reads (``P0.P4`` reads ``P1.P2``), or None."""
        sense, bay = self.power_matrix.sense, self.bays.get(bay_id)
        if bay is None or bay.zone != "POWER" or sense is None or pin_num != sense[0] or not bay.span_2u_partner:
            return None
        return f"{bay.span_2u_partner}.P{sense[1]}"

    def power_bus_ports(self, bus_name: str) -> List[Tuple[str, str]]:
        """Every switch that hangs on a shared power bus: (endpoint, switch model)."""
        pm = self.power_matrix
        out = [(f"{bid}.P{p}", "POWER_RELAY") for bid in self.zone_bays("POWER")
               for p, buses in sorted(pm.pin_buses.items()) if bus_name in buses]
        out += [(sc, pm.scope_switch) for sc in self.scope_channels]
        if bus_name in ("PWR_LOAD_BUS", "PWR_VOUT_BUS"):
            out.append(("ELOAD", "POWER_RELAY"))
        return out

    def pin_off_fabric_capacitance_pf(
        self,
        bay_id: str,
        pin_num: int,
        active_switches: Sequence[str],
    ) -> float:
        """Compute off-state capacitance (pF) from unused parallel switch fabrics wired to a bay pin."""
        bay = self.bays.get(bay_id)
        if bay is None:
            return 0.0

        attached_fabrics: List[str] = []
        if pin_num in bay.fpga_pins:
            attached_fabrics.append("FPGA_IO_BUFFER")
        if pin_num in bay.od_pins:
            attached_fabrics.append("CB3Q_FET_BUS")
        if pin_num in bay.analog_pins or pin_num in bay.bridge_pins:
            attached_fabrics.append("CH446Q_PASS")
        if pin_num in bay.rail_clamp_pins:
            attached_fabrics.append("PWR_CLAMP_FET")

        active_set = set(active_switches)
        c_off_pf = sum(
            SWITCH_MODELS[sw].c_oss * 1e12
            for sw in attached_fabrics
            if sw not in active_set
        )
        # HV_ABUS taps: one ADG1414 source per lane stays on the pin; all are open unless
        # this branch itself routes over an HV lane (then the other lane's switch is open).
        if pin_num in bay.hv_abus_pins and self.hv_lanes_per_pin() > 0:
            n_open = self.hv_lanes_per_pin() - (1 if "ADG1414_HV" in active_set else 0)
            c_off_pf += n_open * SWITCH_MODELS["ADG1414_HV"].c_oss * 1e12
        # Power matrix: every other switch on the pin is open and hangs its output capacitance there.
        if pin_num in bay.power_relay_pins:
            pm = self.power_matrix
            # a routed pin has one of them closed: onto its bus, or the partner link
            n_open = pm.power_switches_on_pin(pin_num) - (1 if "POWER_CONTACT" in active_set else 0)
            c_off_pf += max(0, n_open) * SWITCH_MODELS["POWER_RELAY"].c_oss * 1e12
            if pm.sense is not None and pin_num in pm.sense and "POWER_SENSE" not in active_set:
                c_off_pf += SWITCH_MODELS["POWER_SENSE"].c_oss * 1e12
        return round(c_off_pf, 3)


def build_default_board_spec(
    num_analog_buses: int = REV1_ANALOG_BUS_COUNT,
    num_od_buses: int = REV1_OD_BUS_COUNT,
    num_bridge_lines: int = REV1_BRIDGE_LINE_COUNT,
    bridge_pins_per_digital_bay: int = REV1_DIGITAL_BRIDGE_PINS_PER_BAY,
    num_hv_abus: int = REV1_HV_ABUS_COUNT,
) -> BoardSpec:
    """Create the parameterized Rev-1 8-bay zoned baseboard specification."""
    bridge_pins_per_digital_bay = max(0, min(4, bridge_pins_per_digital_bay))
    return BoardSpec(
        num_analog_buses=num_analog_buses,
        num_od_buses=num_od_buses,
        num_bridge_lines=num_bridge_lines,
        bridge_pins_per_digital_bay=bridge_pins_per_digital_bay,
        bays=_build_default_bays(bridge_pins_per_digital_bay),
        num_hv_abus=max(0, int(num_hv_abus)),
    )


# ---------------------------------------------------------------------------
# Board profiles
# ---------------------------------------------------------------------------

#: Rev-1 proof hardware: one 3D + 3A + 2P module (ADR-001, frozen for P0.1-P0.7 results).
PROFILE_REV1: str = "rev1"
#: 24 bays, 9D + 9A + 6P (ADR-002) on the provisional flat fabric. Studio default until the
#: dual-fan preset is re-seated for the chosen modular build (ADR-004 follow-up 6).
PROFILE_TESSERA24: str = "tessera-24"
#: ADR-004 option B, the chosen build (2026-12-13): three Rev-1 modules on a backplane.
PROFILE_TESSERA24_MODULAR: str = "tessera-24-modular"
#: ADR-004 option A', parked 2026-12-13: the same hierarchical fabric on one A4 PCB
#: (docs/designs/one-board-24). Kept selectable as the fallback.
PROFILE_TESSERA24_A4: str = "tessera-24-a4"
DEFAULT_STUDIO_PROFILE: str = PROFILE_TESSERA24

BOARD_PROFILES: Dict[str, str] = {
    PROFILE_REV1: "Rev-1 8-bay proof board (3D + 3A + 2P)",
    PROFILE_TESSERA24: "Tessera 24-bay board (9D + 9A + 6P, flat placeholder)",
    PROFILE_TESSERA24_MODULAR: "Tessera 24-bay, 3 modules on a backplane (chosen build, ADR-004)",
    PROFILE_TESSERA24_A4: "Tessera 24-bay, one A4 board (parked, ADR-004 option A')",
}


def build_tessera24_board_spec(
    bridge_pins_per_digital_bay: int = REV1_DIGITAL_BRIDGE_PINS_PER_BAY,
) -> BoardSpec:
    """Create the 24-bay ``9D + 9A + 6P`` target board.

    PROVISIONAL flat fabric (ADR-002): the Rev-1 module's fabric, taps and RC banks scaled by 3
    on one shared matrix. ADR-004 dropped this fabric and chose three modules on a backplane
    (``build_tessera24_modular_board_spec``); this profile stays as Studio's default and as the
    record of the first study until the dual-fan preset is re-seated for modules.
    """
    n = 3
    return BoardSpec(
        name="Tessera 24-Bay Zoned Matrix (provisional fabric)",
        num_analog_buses=REV1_ANALOG_BUS_COUNT * n,
        num_od_buses=REV1_OD_BUS_COUNT * n,
        num_bridge_lines=REV1_BRIDGE_LINE_COUNT * n,
        bridge_pins_per_digital_bay=bridge_pins_per_digital_bay,
        bays=_build_bays(n, bridge_pins_per_digital_bay),
        rc_blocks=[f"RC{i}" for i in range(2 * n)],
        scope_channels=[f"SCOPE_CH{i}" for i in range(1, 4 * n + 1)],
        awg_channels=[f"AWG{i}" for i in range(1, 2 * n + 1)],
        num_hv_abus=REV1_HV_ABUS_COUNT * n,
        hv_abus_instruments=[f"SCOPE_CH{4 * m + c}" for m in range(n) for c in (1, 2)]
        + [f"AWG{2 * m + 1}" for m in range(n)],
        profile_id=PROFILE_TESSERA24,
        num_modules=n,
    )


def build_hierarchical_board_spec(
    num_modules: int = 3,
    lanes: Optional[GlobalLaneModel] = None,
    *,
    profile_id: str = "hierarchical",
    name: Optional[str] = None,
    bridge_pins_per_digital_bay: int = REV1_DIGITAL_BRIDGE_PINS_PER_BAY,
) -> BoardSpec:
    """Build ``num_modules`` Rev-1 modules joined by global lanes (ADR-004 hierarchical fabric).

    Each module keeps the Rev-1 local fabric (12 ABUS, 4 BRIDGE, 2 HV_ABUS, 2 OD_BUS, its own
    FPGA crossbar and two RC banks). ``lanes`` adds global ``ABUS_G*``/``HV_ABUS_G*``/``OD_BUS_G*``
    lanes that every module taps directly (a cross-module path is still two switches) and that
    carry the bench instruments: one 4-channel scope, a 2-channel AWG and the DMM, as on Rev-1.
    The same builder makes both 24-bay builds; only ``lanes`` differs
    (``BACKPLANE_LANES`` vs. ``ONBOARD_LANES``).
    """
    n = max(1, int(num_modules))
    lanes = lanes or BACKPLANE_LANES
    return BoardSpec(
        name=name or f"{8 * n}-bay hierarchical ({n} x Rev-1 module, {lanes.name} lanes)",
        num_analog_buses=REV1_ANALOG_BUS_COUNT * n,
        num_od_buses=REV1_OD_BUS_COUNT * n,
        num_bridge_lines=REV1_BRIDGE_LINE_COUNT * n,
        bridge_pins_per_digital_bay=bridge_pins_per_digital_bay,
        bays=_build_bays(n, bridge_pins_per_digital_bay),
        rc_blocks=[f"RC{i}" for i in range(2 * n)],
        num_hv_abus=REV1_HV_ABUS_COUNT * n,
        hv_abus_instruments=list(REV1_HV_ABUS_INSTRUMENTS),
        profile_id=profile_id,
        num_modules=n,
        fabric="hierarchical",
        global_lanes=lanes,
    )


def build_tessera24_modular_board_spec() -> BoardSpec:
    """ADR-004 option B, the chosen 24-bay build: three Rev-1 modules on a backplane."""
    return build_hierarchical_board_spec(
        3, BACKPLANE_LANES, profile_id=PROFILE_TESSERA24_MODULAR,
        name="Tessera 24-Bay, 3 modules on a backplane",
    )


#: One-board geometry (``scripts/one_board_a4.py``, docs/designs/one-board-24): three Rev-1 module
#: frames side by side on A4 at a 95 mm pitch. The global lanes run as one inner-layer spine past
#: every analog bay: ~50 mm inside each module (the analog row) and ~45 mm between modules, at an
#: estimated 0.12 pF/mm (calibrate in A' bring-up step 3). No connector anywhere.
A4_MODULE_PITCH_MM: float = 95.0
A4_LANE_C_PF_PER_MM: float = 0.12
A4_LANES = replace(
    ONBOARD_LANES,
    name="onboard-a4",
    stub_c_pf_per_module=round(50.0 * A4_LANE_C_PF_PER_MM, 2),
    run_c_pf_per_pitch=round((A4_MODULE_PITCH_MM - 50.0) * A4_LANE_C_PF_PER_MM, 2),
)


def build_tessera24_a4_board_spec() -> BoardSpec:
    """ADR-004 option A' (parked): three Rev-1 module regions on one A4 PCB (no connectors)."""
    spec = build_hierarchical_board_spec(
        3, A4_LANES, profile_id=PROFILE_TESSERA24_A4,
        name="Tessera 24-Bay, one A4 board (module-style wiring)",
    )
    # Module regions sit closer than modules on a backplane: move each one to the A4 pitch.
    for bay in spec.bays.values():
        bay.x_mm += bay.module * (A4_MODULE_PITCH_MM - MODULE_PITCH_MM)
    return spec


def build_board_spec(profile: str = PROFILE_REV1) -> BoardSpec:
    """Build a board spec by profile ID (see ``BOARD_PROFILES``)."""
    if profile == PROFILE_REV1:
        return build_default_board_spec()
    if profile == PROFILE_TESSERA24:
        return build_tessera24_board_spec()
    if profile == PROFILE_TESSERA24_MODULAR:
        return build_tessera24_modular_board_spec()
    if profile == PROFILE_TESSERA24_A4:
        return build_tessera24_a4_board_spec()
    raise ValueError(f"Unknown board profile '{profile}'. Available: {list(BOARD_PROFILES)}")
