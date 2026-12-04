"""Hardware architecture specification, switch parasitic models, and 1U/2U tile schema."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Literal, Optional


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


@dataclass(frozen=True)
class SwitchModel:
    """Electrical & parasitic parameters of a switching or contact element."""

    name: str
    r_on: float          # Series on-resistance in Ohms
    c_gnd: float         # Parasitic capacitance to ground per port in Farads
    i_max: float         # Maximum safe continuous current in Amps
    v_min: float         # Minimum safe voltage in Volts
    v_max: float         # Maximum safe voltage in Volts
    t_pd_ns: float = 0.0 # Active propagation delay in nanoseconds (if buffered)
    description: str = ""


SWITCH_MODELS: Dict[str, SwitchModel] = {
    "PWR_CLAMP_FET": SwitchModel(
        name="PWR_CLAMP_FET",
        r_on=0.05,
        c_gnd=18e-12,
        i_max=2.0,
        v_min=-15.0,
        v_max=15.0,
        description="Per-pin low-Rds(on) MOSFET clamping tile pin to bay power rail or GND",
    ),
    "POGO_CONTACT": SwitchModel(
        name="POGO_CONTACT",
        r_on=0.03,
        c_gnd=1.5e-12,
        i_max=3.0,
        v_min=-36.0,
        v_max=36.0,
        description="Gold-plated spring leaf / pogo contact between baseboard and tile",
    ),
    "CH446Q_PASS": SwitchModel(
        name="CH446Q_PASS",
        r_on=65.0,
        c_gnd=22e-12,
        i_max=0.025,
        v_min=-12.0,
        v_max=12.0,
        description="8x16 analog crosspoint switch pass element (one switch hop)",
    ),
    "CB3Q_FET_BUS": SwitchModel(
        name="CB3Q_FET_BUS",
        r_on=5.0,
        c_gnd=6e-12,
        i_max=0.064,
        v_min=0.0,
        v_max=5.0,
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
        description="100 Ohm protection + 3.3V clamped FPGA IOB with 5ns crossbar delay",
    ),
    "POWER_RELAY": SwitchModel(
        name="POWER_RELAY",
        r_on=0.015,
        c_gnd=5e-12,
        i_max=5.0,
        v_min=-40.0,
        v_max=40.0,
        description="Low-resistance Power Zone electromechanical / heavy MOSFET relay",
    ),
}


@dataclass(frozen=True)
class PinDef:
    """Definition of a single pin on a standardized 1U/2U carrier tile."""

    pin_num: int
    name: str
    role: PinRole
    max_v: float
    min_v: float = -0.3
    est_current_ma: float = 1.0
    notes: str = ""


@dataclass(frozen=True)
class TileDef:
    """Standardized 1U/2U carrier tile definition."""

    part_id: str
    tile_type: Literal["1U-Passive", "1U-Small-IC", "2U-Med-IC", "1U-Power", "2U-Proto"]
    part_name: str
    preferred_zone: ZoneType
    v_supply_min: float
    v_supply_max: float
    pins: Dict[int, PinDef]
    apriltag_id: int
    description: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pins"] = {str(k): asdict(v) for k, v in self.pins.items()}
        return d


def _make_tile_library() -> Dict[str, TileDef]:
    return {
        "RP2040_XIAO": TileDef(
            part_id="RP2040_XIAO",
            tile_type="2U-Proto",
            part_name="Seeed XIAO RP2040 Carrier",
            preferred_zone="DIGITAL",
            v_supply_min=1.8,
            v_supply_max=3.6,
            apriltag_id=101,
            description="Dual-core MCU carrier with I2C on P1-P2, SPI on P3-P5, PWM/ADC bridge on P7-P8",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0),
                3: PinDef(3, "SCK", "DIG_OUT", max_v=3.6, est_current_ma=4.0),
                4: PinDef(4, "MOSI", "DIG_OUT", max_v=3.6, est_current_ma=4.0),
                5: PinDef(5, "MISO", "DIG_IN", max_v=3.6, est_current_ma=1.0),
                6: PinDef(6, "CS_GPIO", "DIG_OUT", max_v=3.6, est_current_ma=2.0),
                7: PinDef(7, "ADC0", "ANALOG_IN", max_v=3.6, est_current_ma=0.5),
                8: PinDef(8, "PWM_CTRL", "ANALOG_IO", max_v=3.6, est_current_ma=2.0),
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
            description="RISC-V Wi-Fi/BLE MCU carrier",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=4.0),
                3: PinDef(3, "UART_TX", "DIG_OUT", max_v=3.6, est_current_ma=4.0),
                4: PinDef(4, "UART_RX", "DIG_IN", max_v=3.6, est_current_ma=1.0),
                5: PinDef(5, "VDD", "PWR_POS", max_v=3.6, est_current_ma=80.0),
                6: PinDef(6, "GND", "PWR_GND", max_v=0.3, est_current_ma=80.0),
                7: PinDef(7, "ADC1", "ANALOG_IN", max_v=3.3, est_current_ma=0.5),
                8: PinDef(8, "GPIO_DAC", "ANALOG_IO", max_v=3.6, est_current_ma=2.0),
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
            description="3.3V max I2C/SPI environmental sensor on 1U-Small-IC carrier",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                3: PinDef(3, "CSB", "DIG_IN", max_v=3.6, est_current_ma=0.1),
                4: PinDef(4, "SDO_ADDR", "DIG_IN", max_v=3.6, est_current_ma=0.1),
                5: PinDef(5, "NC1", "NC", max_v=3.6, est_current_ma=0.0),
                6: PinDef(6, "NC2", "NC", max_v=3.6, est_current_ma=0.0),
                7: PinDef(7, "GND", "PWR_GND", max_v=0.3, est_current_ma=2.0),
                8: PinDef(8, "VDD", "PWR_POS", max_v=3.6, est_current_ma=2.0),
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
            description="I2C precision temp/humidity sensor",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=3.6, est_current_ma=3.0),
                3: PinDef(3, "VDD", "PWR_POS", max_v=3.6, est_current_ma=1.5),
                4: PinDef(4, "GND", "PWR_GND", max_v=0.3, est_current_ma=1.5),
                5: PinDef(5, "NC1", "NC", max_v=3.6, est_current_ma=0.0),
                6: PinDef(6, "NC2", "NC", max_v=3.6, est_current_ma=0.0),
                7: PinDef(7, "NC3", "NC", max_v=3.6, est_current_ma=0.0),
                8: PinDef(8, "NC4", "NC", max_v=3.6, est_current_ma=0.0),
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
            description="Mixed-signal SPI ADC with digital bus on P1-P4 and analog inputs on P7-P8",
            pins={
                1: PinDef(1, "CS", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                2: PinDef(2, "CLK", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                3: PinDef(3, "DIN", "DIG_IN", max_v=5.5, est_current_ma=0.5),
                4: PinDef(4, "DOUT", "DIG_OUT", max_v=5.5, est_current_ma=2.0),
                5: PinDef(5, "VDD", "PWR_POS", max_v=5.5, est_current_ma=2.0),
                6: PinDef(6, "GND", "PWR_GND", max_v=0.3, est_current_ma=2.0),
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
            description="16-bit I2C ADC with analog inputs on bridge pins",
            pins={
                1: PinDef(1, "SDA", "OPEN_DRAIN", max_v=5.5, est_current_ma=3.0),
                2: PinDef(2, "SCL", "OPEN_DRAIN", max_v=5.5, est_current_ma=3.0),
                3: PinDef(3, "ADDR", "DIG_IN", max_v=5.5, est_current_ma=0.1),
                4: PinDef(4, "ALRT", "DIG_OUT", max_v=5.5, est_current_ma=1.0),
                5: PinDef(5, "GND", "PWR_GND", max_v=0.3, est_current_ma=1.0),
                6: PinDef(6, "VDD", "PWR_POS", max_v=5.5, est_current_ma=1.0),
                7: PinDef(7, "AIN0", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
                8: PinDef(8, "AIN1", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
            },
        ),
        "OPA172_OPAMP": TileDef(
            part_id="OPA172_OPAMP",
            tile_type="1U-Small-IC",
            part_name="TI OPA172 36V 10MHz Op-Amp",
            preferred_zone="ANALOG",
            v_supply_min=4.5,
            v_supply_max=12.0,  # Clamped to matrix ±12V limit when on crosspoint
            apriltag_id=201,
            description="Precision single op-amp in standard SOIC-8 1-to-1 pinout",
            pins={
                1: PinDef(1, "NC1", "NC", max_v=12.0, min_v=-12.0, est_current_ma=0.0),
                2: PinDef(2, "IN_NEG", "ANALOG_IN", max_v=12.0, min_v=-12.0, est_current_ma=0.1),
                3: PinDef(3, "IN_POS", "ANALOG_IN", max_v=12.0, min_v=-12.0, est_current_ma=0.1),
                4: PinDef(4, "V_NEG", "PWR_NEG", max_v=0.3, min_v=-12.0, est_current_ma=5.0),
                5: PinDef(5, "NC2", "NC", max_v=12.0, min_v=-12.0, est_current_ma=0.0),
                6: PinDef(6, "OUT", "ANALOG_OUT", max_v=12.0, min_v=-12.0, est_current_ma=10.0),
                7: PinDef(7, "V_POS", "PWR_POS", max_v=12.0, min_v=-0.3, est_current_ma=5.0),
                8: PinDef(8, "NC3", "NC", max_v=12.0, min_v=-12.0, est_current_ma=0.0),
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
            description="Dual general-purpose op-amp in SOIC-8 1-to-1 pinout",
            pins={
                1: PinDef(1, "OUT_A", "ANALOG_OUT", max_v=12.0, est_current_ma=10.0),
                2: PinDef(2, "INA_NEG", "ANALOG_IN", max_v=12.0, est_current_ma=0.1),
                3: PinDef(3, "INA_POS", "ANALOG_IN", max_v=12.0, est_current_ma=0.1),
                4: PinDef(4, "GND", "PWR_GND", max_v=0.3, est_current_ma=15.0),
                5: PinDef(5, "INB_POS", "ANALOG_IN", max_v=12.0, est_current_ma=0.1),
                6: PinDef(6, "INB_NEG", "ANALOG_IN", max_v=12.0, est_current_ma=0.1),
                7: PinDef(7, "OUT_B", "ANALOG_OUT", max_v=12.0, est_current_ma=10.0),
                8: PinDef(8, "VCC", "PWR_POS", max_v=12.0, est_current_ma=15.0),
            },
        ),
        "INA219_CSA": TileDef(
            part_id="INA219_CSA",
            tile_type="1U-Small-IC",
            part_name="INA180 / Current Sense Amp",
            preferred_zone="ANALOG",
            v_supply_min=2.7,
            v_supply_max=5.5,
            apriltag_id=203,
            description="Analog current sense amplifier",
            pins={
                1: PinDef(1, "OUT", "ANALOG_OUT", max_v=5.5, est_current_ma=5.0),
                2: PinDef(2, "GND", "PWR_GND", max_v=0.3, est_current_ma=2.0),
                3: PinDef(3, "IN_POS", "ANALOG_IN", max_v=12.0, est_current_ma=0.2),
                4: PinDef(4, "IN_NEG", "ANALOG_IN", max_v=12.0, est_current_ma=0.2),
                5: PinDef(5, "VS", "PWR_POS", max_v=5.5, est_current_ma=2.0),
                6: PinDef(6, "REF", "ANALOG_IN", max_v=5.5, est_current_ma=0.1),
                7: PinDef(7, "NC1", "NC", max_v=5.5, est_current_ma=0.0),
                8: PinDef(8, "NC2", "NC", max_v=5.5, est_current_ma=0.0),
            },
        ),
        "PASSIVE_RC_PAIR": TileDef(
            part_id="PASSIVE_RC_PAIR",
            tile_type="1U-Passive",
            part_name="Dual Discrete R/C Network Tile",
            preferred_zone="ANALOG",
            v_supply_min=0.0,
            v_supply_max=25.0,
            apriltag_id=204,
            description="2 independent resistors + 2 capacitors on 1U-Passive breakout",
            pins={
                1: PinDef(1, "R1_A", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                2: PinDef(2, "R1_B", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                3: PinDef(3, "R2_A", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                4: PinDef(4, "R2_B", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                5: PinDef(5, "C1_A", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                6: PinDef(6, "C1_B", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                7: PinDef(7, "C2_A", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
                8: PinDef(8, "C2_B", "ANALOG_IO", max_v=12.0, min_v=-12.0, est_current_ma=5.0),
            },
        ),
        "TPS5430_BUCK": TileDef(
            part_id="TPS5430_BUCK",
            tile_type="1U-Power",
            part_name="TI TPS5430 3A Buck Converter Stage",
            preferred_zone="POWER",
            v_supply_min=5.5,
            v_supply_max=36.0,
            apriltag_id=301,
            description="High-current buck converter IC + diode + bootstrap on 1U-Power carrier",
            pins={
                1: PinDef(1, "VIN", "PWR_HIGH_I", max_v=36.0, est_current_ma=3000.0),
                2: PinDef(2, "SW_OUT", "PWR_HIGH_I", max_v=36.0, est_current_ma=3000.0),
                3: PinDef(3, "PGND", "PWR_GND", max_v=0.3, est_current_ma=3000.0),
                4: PinDef(4, "VOUT_SENSE", "PWR_HIGH_I", max_v=24.0, est_current_ma=3000.0),
                5: PinDef(5, "ENA", "CTRL_FB", max_v=12.0, est_current_ma=0.5),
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
            description="Power inductor + output cap carrier for Power Zone",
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
            description="Power shunt & load switch carrier with Kelvin sense taps on CTRL_FB",
            pins={
                1: PinDef(1, "I_IN", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                2: PinDef(2, "I_OUT", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                3: PinDef(3, "PGND", "PWR_GND", max_v=0.3, est_current_ma=3500.0),
                4: PinDef(4, "LOAD_RET", "PWR_HIGH_I", max_v=36.0, est_current_ma=3500.0),
                5: PinDef(5, "KELVIN_P", "CTRL_FB", max_v=12.0, est_current_ma=0.2),
                6: PinDef(6, "KELVIN_N", "CTRL_FB", max_v=12.0, est_current_ma=0.2),
            },
        ),
    }


TILE_LIBRARY: Dict[str, TileDef] = _make_tile_library()


def export_tile_library_json() -> str:
    """Serialize TILE_LIBRARY as formatted JSON."""
    return json.dumps({k: v.to_dict() for k, v in TILE_LIBRARY.items()}, indent=2)


@dataclass
class BaySpec:
    """Specification of a single physical bay pocket on the baseboard."""

    bay_id: str
    zone: ZoneType
    num_pins: int
    fpga_pins: List[int] = field(default_factory=list)
    od_pins: List[int] = field(default_factory=list)
    analog_pins: List[int] = field(default_factory=list)
    bridge_pins: List[int] = field(default_factory=list)
    power_relay_pins: List[int] = field(default_factory=list)
    power_ctrl_pins: List[int] = field(default_factory=list)
    rail_clamp_pins: List[int] = field(default_factory=list)


@dataclass
class BoardSpec:
    """Parameterized architecture of the 8-Bay Zoned Programmable Matrix."""

    name: str = "Rev-0.1 8-Bay Zoned Matrix"
    num_analog_buses: int = 12
    num_od_buses: int = 2
    num_bridge_lines: int = 4
    bridge_pins_per_digital_bay: int = 2
    bays: Dict[str, BaySpec] = field(default_factory=dict)
    rc_blocks: List[str] = field(default_factory=lambda: ["RC0", "RC1"])
    scope_channels: List[str] = field(
        default_factory=lambda: ["SCOPE_CH1", "SCOPE_CH2", "SCOPE_CH3", "SCOPE_CH4"]
    )
    awg_channels: List[str] = field(default_factory=lambda: ["AWG1", "AWG2"])
    power_rails: List[str] = field(
        default_factory=lambda: ["GND", "PGND", "VDD_DIG", "VPOS", "VNEG", "VIN_PWR", "VOUT_PWR", "LOAD_BUS"]
    )

    @property
    def analog_buses(self) -> List[str]:
        return [f"ABUS{i}" for i in range(self.num_analog_buses)]

    @property
    def od_buses(self) -> List[str]:
        return [f"OD_BUS{i}" for i in range(self.num_od_buses)]

    @property
    def bridge_lines(self) -> List[str]:
        return [f"BRIDGE{i}" for i in range(self.num_bridge_lines)]

    def total_crosspoint_switches(self) -> int:
        """Estimate total CH446Q switch crosspoints required for this configuration."""
        analog_pin_count = sum(len(b.analog_pins) for b in self.bays.values())
        bridge_pin_count = sum(len(b.bridge_pins) for b in self.bays.values())
        rc_pin_count = len(self.rc_blocks) * 2
        inst_pin_count = len(self.scope_channels) + len(self.awg_channels)
        # Analog bay pins + RC + Instruments connect to (ABUS + BRIDGE); Digital/Power bridge pins connect to BRIDGE
        return (analog_pin_count + rc_pin_count + inst_pin_count) * (
            self.num_analog_buses + self.num_bridge_lines
        ) + bridge_pin_count * self.num_bridge_lines


def build_default_board_spec(
    num_analog_buses: int = 12,
    num_od_buses: int = 2,
    num_bridge_lines: int = 4,
    bridge_pins_per_digital_bay: int = 2,
) -> BoardSpec:
    """Create the parameterized 8-bay zoned baseboard specification."""
    bays: Dict[str, BaySpec] = {}
    bridge_pins_per_digital_bay = max(0, min(4, bridge_pins_per_digital_bay))
    digital_bridge = list(range(8 - bridge_pins_per_digital_bay + 1, 9)) if bridge_pins_per_digital_bay > 0 else []

    for i in range(3):
        bid = f"D{i}"
        bays[bid] = BaySpec(
            bay_id=bid,
            zone="DIGITAL",
            num_pins=8,
            fpga_pins=list(range(1, 9)),
            od_pins=[1, 2],
            bridge_pins=digital_bridge,
            rail_clamp_pins=list(range(1, 9)),
        )

    for i in range(3):
        bid = f"A{i}"
        bays[bid] = BaySpec(
            bay_id=bid,
            zone="ANALOG",
            num_pins=8,
            analog_pins=list(range(1, 9)),
            bridge_pins=list(range(1, 9)),
            rail_clamp_pins=list(range(1, 9)),
        )

    for i in range(2):
        bid = f"P{i}"
        bays[bid] = BaySpec(
            bay_id=bid,
            zone="POWER",
            num_pins=6,
            power_relay_pins=[1, 2, 3, 4],
            power_ctrl_pins=[5, 6],
            bridge_pins=[5, 6],
            rail_clamp_pins=[3, 5, 6],
        )

    return BoardSpec(
        num_analog_buses=num_analog_buses,
        num_od_buses=num_od_buses,
        num_bridge_lines=num_bridge_lines,
        bridge_pins_per_digital_bay=bridge_pins_per_digital_bay,
        bays=bays,
    )
