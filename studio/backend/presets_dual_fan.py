"""Dual-fan demo preset: the 24-bay seating of ``docs/designs/dual-fan-demo``.

The reference design is ``docs/designs/dual-fan-demo/dual_fan_demo.cir``. This preset seats
every part of it that has a catalog tile onto the ``tessera-24`` board and wires the main
signal and power nets. Parts without a tile (LDOs, level shifter, fan drivers, fans,
thermocouple, photodiode, some precision passives) are listed in the design doc; the
instruments stand in for the off-board sensors and loads:

- ``AWG1``/``AWG2`` drive the thermocouple's two leads (mV differential stimulus).
- ``DMM_SMU`` forces the photodiode current into the TIA input.
- ``ELOAD`` stands in for fan 2 on the 12 V rail.
- ``LOGIC_ANALYZER`` taps the fan-1 PWM line.
"""

from __future__ import annotations

from typing import Any, Dict

# Analog-zone bays that hold an active part run single-supply from the filtered 5 V rail.
_A5V = {"VPOS": 5.0, "VNEG": 0.0, "GND": 0.0}

DUAL_FAN_DEMO_PRESET: Dict[str, Any] = {
    "name": "Demo: Dual-Fan Thermal + Light PWM Controller (24-bay)",
    "description": (
        "Reference design for the 0.10 import pipeline: 24 V in, 12 V + 5 V bucks, thermocouple "
        "(mV path) through a 3-op-amp instrumentation amp, photodiode TIA, ADS1115 + RP2040 fan "
        "curve, 25 kHz PWM, and a 1.8 V SHT40 cold-junction sensor. Uses 20 of 24 bays (D5-D8 free). "
        "Expected ERC warnings are explained in docs/designs/dual-fan-demo/README.md."
    ),
    "has_intentional_fault": False,
    # Needs the 24-bay board (bays D3+, A3+, P2+). Hidden from the catalog on smaller profiles.
    "board_profile": "tessera-24",
    # Bench supply on VIN_PWR: 5 A CV/CC, soft start off. Energizing charges both bucks'
    # input caps (2 x 60 uF) in 0.5 ms, which needs ~5.9 A, so the supply sits in current
    # limit for ~0.6 ms. That is marked as an expected transient (a warning); turn soft start
    # on (5 ms ramp) and the peak drops to ~0.65 A with no warning. Remove the rule and the
    # same power-up trips the supply.
    "supply": {
        "current_limit_a": 5.0,
        "soft_start": False,
        "ramp_ms": 5.0,
        "steady_load_a": 0.07,
        "expected_transients": [
            {
                "name": "Buck input-cap inrush",
                "target": "SUPPLY",
                "max_cc_ms": 1.0,
                "window_start_ms": 0.0,
                "window_end_ms": 5.0,
                "reason": "TPS5430 tiles' 60 uF input caps charging at power-up",
            }
        ],
    },
    "tiles": {
        # Digital zone: MCU (2U), 1.8 V cold-junction sensor, 16-bit ADC (2U)
        "D0": "RP2040_XIAO",  # 2U, spans D0+D1
        "D2": "SHT40_I2C",  # 1.8 V domain
        "D3": "ADS1115_ADC",  # 2U, spans D3+D4
        # Analog zone: instrumentation amp, TIA, references, fan current sense
        "A0": "OPA172_OPAMP",  # U1 INA input buffer (+)
        "A1": "OPA172_OPAMP",  # U2 INA input buffer (-)
        "A2": "OPA172_OPAMP",  # U3 INA difference stage
        "A3": "PASSIVE_RC_PAIR",  # thermocouple RF/anti-alias filter (2 x 1k, 100n diff)
        "A4": "OPA172_OPAMP",  # U4 photodiode TIA
        "A5": "PASSIVE_RC_PAIR",  # TIA Rf/Cf + light anti-alias RC
        "A6": "LM358_DUAL_OPAMP",  # U5A VCM 2.5 V buffer, U5B REF 0.25 V buffer
        "A7": "PASSIVE_RC_PAIR",  # INA stage-1 feedback resistors (2 x 49.9k)
        "A8": "INA219_CSA",  # INA180A2 fan-1 current sense (50 V/V)
        # Power zone: two buck stages and two fan shunts
        "P0": "TPS5430_BUCK",  # 24 V -> 12 V (fan 2)
        "P1": "INDUCTOR_10UH",  # 12 V L + Cout
        "P2": "TPS5430_BUCK",  # 24 V -> 5 V (fan 1, LDOs, analog)
        "P3": "INDUCTOR_10UH",  # 5 V L + Cout
        "P4": "SHUNT_100MOHM",  # fan 2 shunt
        "P5": "SHUNT_100MOHM",  # fan 1 shunt
    },
    "rails": {
        "D0": {"VDD_DIG": 3.3, "GND": 0.0},
        "D2": {"VDD_DIG": 1.8, "GND": 0.0},
        "D3": {"VDD_DIG": 3.3, "GND": 0.0},
        "A0": dict(_A5V),
        "A1": dict(_A5V),
        "A2": dict(_A5V),
        "A4": dict(_A5V),
        "A6": dict(_A5V),
        "A8": {"VPOS": 3.3, "VNEG": 0.0, "GND": 0.0},  # INA180 at 3.3 V so IMON can't overdrive the ADC
        "P0": {"VIN_PWR": 24.0, "PGND": 0.0},
        "P2": {"VIN_PWR": 24.0, "PGND": 0.0},
    },
    "nets": [
        # ---------------- Digital: I2C (3.3 V MCU/ADC + 1.8 V SHT40) ----------------
        {"name": "I2C_SDA", "endpoints": [("D0", 1), ("D3", 1), ("D2", 1)], "net_class": "OPEN_DRAIN", "est_current_ma": 3.0, "max_voltage_v": 3.3},
        {"name": "I2C_SCL", "endpoints": [("D0", 2), ("D3", 2), ("D2", 2)], "net_class": "OPEN_DRAIN", "est_current_ma": 3.0, "max_voltage_v": 3.3},
        # ---------------- Digital: PWM out, buck sequencing ----------------
        {"name": "PWM_FAN1", "endpoints": [("D0", 3), ("LOGIC_ANALYZER", "CH0")], "est_current_ma": 4.0, "max_voltage_v": 3.3},
        {"name": "BUCK12_EN", "endpoints": [("D0", 8), ("P0", 5)], "est_current_ma": 1.0, "max_voltage_v": 3.3},
        # ---------------- Analog: thermocouple -> INA ----------------
        {"name": "TC_P", "endpoints": [("AWG1", "OUT"), ("A3", 1)], "max_voltage_v": 2.6, "min_voltage_v": 2.4},
        {"name": "TC_N", "endpoints": [("AWG2", "OUT"), ("A3", 3)], "max_voltage_v": 2.6, "min_voltage_v": 2.4},
        {"name": "TC_P_F", "endpoints": [("A3", 2), ("A3", 5), ("A0", 3)], "max_voltage_v": 2.6, "min_voltage_v": 2.4},
        {"name": "TC_N_F", "endpoints": [("A3", 4), ("A3", 6), ("A1", 3)], "max_voltage_v": 2.6, "min_voltage_v": 2.4},
        # Gain resistor Rg between the two inverting inputs (RC bank, nearest decade)
        {"name": "INA_RG_P", "endpoints": [("A0", 2), ("A7", 2), ("RC0", "T1")], "max_voltage_v": 5.0},
        {"name": "INA_RG_N", "endpoints": [("A1", 2), ("A7", 4), ("RC0", "T2")], "max_voltage_v": 5.0},
        {"name": "INA_S1_P", "endpoints": [("A0", 6), ("A7", 1), ("RC1", "T1")], "max_voltage_v": 5.0},
        {"name": "INA_S1_N", "endpoints": [("A1", 6), ("A7", 3), ("RC2", "T1")], "max_voltage_v": 5.0},
        {"name": "INA_DIFF_N", "endpoints": [("RC1", "T2"), ("A2", 2), ("RC3", "T1")], "max_voltage_v": 5.0},
        {"name": "INA_DIFF_P", "endpoints": [("RC2", "T2"), ("A2", 3), ("RC4", "T1")], "max_voltage_v": 5.0},
        {"name": "TEMP_AMP", "endpoints": [("A2", 6), ("RC3", "T2"), ("RC5", "T1"), ("SCOPE_CH1", "IN")], "max_voltage_v": 5.0},
        # 1k series + 100n anti-alias RC also limits clamp current into the 3.3 V ADC
        {"name": "TEMP_OUT", "endpoints": [("RC5", "T2"), ("D3", 7)], "max_voltage_v": 3.3},
        # References from the LM358 (VCM 2.5 V for the thermocouple, REF 0.25 V for the INA)
        {"name": "VCM_2V5", "endpoints": [("A6", 1), ("A6", 2)], "max_voltage_v": 2.6},
        {"name": "INA_REF", "endpoints": [("A6", 7), ("A6", 6), ("RC4", "T2")], "max_voltage_v": 0.5},
        # ---------------- Analog: photodiode TIA ----------------
        # DMM_SMU forces the photodiode current into the TIA's virtual-ground input
        {"name": "PD_IN", "endpoints": [("DMM_SMU", "OUT"), ("A4", 2), ("A5", 2), ("A5", 6)], "max_voltage_v": 0.5},
        {"name": "LIGHT_TIA", "endpoints": [("A4", 6), ("A5", 1), ("A5", 5), ("A5", 3), ("SCOPE_CH2", "IN")], "max_voltage_v": 3.3},
        {"name": "LIGHT_OUT", "endpoints": [("A5", 4), ("A5", 7), ("D3", 8)], "max_voltage_v": 3.3},
        # ---------------- Analog: fan-1 current sense ----------------
        {"name": "FAN1_ISNS_P", "endpoints": [("P5", 5), ("A8", 3)], "max_voltage_v": 5.5},
        {"name": "FAN1_ISNS_N", "endpoints": [("P5", 6), ("A8", 4)], "max_voltage_v": 5.5},
        {"name": "FAN1_IMON", "endpoints": [("A8", 1), ("D3", 6)], "max_voltage_v": 3.3},
        # ---------------- Power: 12 V stage -> fan 2 (ELOAD) ----------------
        {"name": "BUCK12_SW", "endpoints": [("P0", 2), ("P1", 1)], "est_current_ma": 600.0, "max_voltage_v": 24.0},
        {"name": "V12", "endpoints": [("P1", 2), ("P4", 1)], "est_current_ma": 400.0, "max_voltage_v": 12.5},
        {"name": "FAN2_LOAD", "endpoints": [("P4", 2), ("ELOAD", "IN")], "est_current_ma": 400.0, "max_voltage_v": 12.5},
        # ---------------- Power: 5 V stage -> fan 1 ----------------
        {"name": "BUCK5_SW", "endpoints": [("P2", 2), ("P3", 1)], "est_current_ma": 700.0, "max_voltage_v": 24.0},
        {"name": "V5", "endpoints": [("P3", 2), ("P5", 1)], "est_current_ma": 500.0, "max_voltage_v": 5.5},
        {"name": "FAN1_LOAD", "endpoints": [("P5", 2), ("VOUT_PWR", "RAIL")], "est_current_ma": 300.0, "max_voltage_v": 5.5},
    ],
}
