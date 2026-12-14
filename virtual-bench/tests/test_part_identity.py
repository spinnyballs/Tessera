"""Part identity and ranked tile matching (docs/research/part-identity-in-eda.md §5).

The regression case is KEY_N_DOCK U101: a bare RP2040 (LQFN-56, EasyEDA-converted symbol with
``NAME_<number>`` pin names and IOVDD typed bidirectional) that the old substring matcher put on
the XIAO RP2040 module tile, with IOVDD (3.3 V) wired to SCK.
"""

from __future__ import annotations

import pytest

from virtual_bench.design_ir import Element, parse_kicad_design
from virtual_bench.design_map import map_design
from virtual_bench.part_identity import (
    PartFacts,
    PartRef,
    canonical_manufacturer,
    is_supply_pin,
    mpn_matches,
    parse_package,
    split_pin_suffix,
)
from virtual_bench.pin_maps import TILE_PIN_MAPS, map_pins, match_tile, rank_tile
from virtual_bench.spec import TILE_LIBRARY, TileDef

# --------------------------------------------------------------------------- helpers


@pytest.mark.parametrize("footprint, family, pins, ep", [
    ("knd_lcsc:LQFN-56_L7.0-W7.0-P0.4-EP", "QFN", 56, True),  # LCSC / EasyEDA
    ("Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm", "QFN", 56, True),  # KiCad KLC
    ("QFN40P700X700X90-57N", "QFN", 56, True),  # IPC-7351 counts the thermal pad
    ("SOIC127P600X175-8N", "SOIC", 8, False),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC", 8, False),
    ("Package_DIP:DIP-8_W7.62mm", "DIP", 8, False),
    ("Package_TO_SOT_SMD:SOT-23-5", "SOT-23", 5, False),
    ("Package_SO:TSSOP-14_4.4x5mm_P0.65mm", "TSSOP", 14, False),
    ("Module:Seeed_XIAO_RP2040", "MODULE", 0, False),
    ("RF_Module:ESP32-C3-MINI-1", "MODULE", 0, False),
])
def test_parse_package_reads_all_three_naming_styles(footprint, family, pins, ep):
    pkg = parse_package(footprint)
    assert (pkg.family, pkg.pins, pkg.ep) == (family, pins, ep)


def test_mpn_matching_allows_orderable_suffixes_only():
    assert mpn_matches("OPA2172IDR", "OPA2172")
    assert mpn_matches("LM358DR2G", "LM358")
    assert mpn_matches("ina180a2", "INA180")
    assert mpn_matches("ESP32-C3-MINI-1U", "ESP32-C3-MINI-1")
    assert not mpn_matches("LM3580", "LM358")  # a digit after the base number is another part
    assert not mpn_matches("TPS54302", "TPS5430")
    assert not mpn_matches("XRP2040", "RP2040")  # never a substring


def test_manufacturer_aliases():
    assert canonical_manufacturer("Raspberry Pi(树莓派)") == "Raspberry Pi"
    assert canonical_manufacturer("TI") == "Texas Instruments"
    assert canonical_manufacturer("Texas Instruments Inc.") == "Texas Instruments"
    assert canonical_manufacturer("Seeed Technology Co., Ltd") == "Seeed Studio"


def test_pin_suffix_and_supply_pins():
    assert split_pin_suffix("IOVDD_1", "1") == "IOVDD"
    assert split_pin_suffix("GPIO15_18", "18") == "GPIO15"
    assert split_pin_suffix("GPIO15", "18") == "GPIO15"
    assert split_pin_suffix("IN_1", "3") == "IN_1"
    for name in ("IOVDD", "DVDD", "VREG_VOUT", "USB_VDD", "ADC_AVDD", "GND", "3V3", "VBUS", "EP"):
        assert is_supply_pin(name, "bidirectional"), name
    for name in ("GPIO6", "SDA", "RUN", "OUT", "VOUT"):
        assert not is_supply_pin(name, "bidirectional"), name
    assert is_supply_pin("GPIO2", "bidirectional+no_connect")
    assert is_supply_pin("FOO", "power_in")


# --------------------------------------------------------------------------- ranking

KND = dict(ref="U101", value="RP2040", lib_part="knd_lcsc:RP2040", footprint="knd_lcsc:LQFN-56_L7.0-W7.0-P0.4-EP",
           description="Bare RP2040 Dock MCU",
           fields={"Manufacturer": "Raspberry Pi(树莓派)", "MPN": "RP2040", "LCSC": "C2040"}, pin_count=57)


def test_bare_rp2040_is_only_a_substitute_for_the_xiao_tile():
    m = rank_tile(PartFacts(**KND))
    assert m is not None and m.part_id == "RP2040_XIAO"
    assert m.level == "CORE_SUBSTITUTE" and m.needs_confirm
    assert "bare RP2040" in m.evidence
    # without the footprint and description the 57 pins still give it away
    m2 = rank_tile(PartFacts(value="RP2040", pin_count=57))
    assert m2 is not None and m2.level == "CORE_SUBSTITUTE"


def test_spice_model_named_after_the_core_chip_still_places():
    # A SPICE behavioural MCU (.subckt rp2040 with a handful of ports) is how decks model the tile.
    m = rank_tile(PartFacts(model="rp2040", pin_count=8))
    assert m is not None and (m.part_id, m.level) == ("RP2040_XIAO", "CORE")
    assert match_tile(kind="X", name="rp2040") == "RP2040_XIAO"


def test_module_and_equivalent_and_exact_levels():
    xiao = rank_tile(PartFacts(value="XIAO RP2040", footprint="Module:Seeed_XIAO_RP2040", pin_count=14))
    assert xiao is not None and (xiao.part_id, xiao.level) == ("RP2040_XIAO", "EQUIVALENT")
    eq = rank_tile(PartFacts(value="OPA2171IDR", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", pin_count=8))
    assert eq is not None and (eq.part_id, eq.level) == ("OPA2172_DUAL", "EQUIVALENT")
    ex = rank_tile(PartFacts(value="quad amp", fields={"MPN": "OPA4172IDR", "Manufacturer": "TI"}, pin_count=14))
    assert ex is not None and (ex.part_id, ex.level) == ("OPA4172_QUAD", "EXACT")
    assert rank_tile(PartFacts(value="LM3580", pin_count=8)) is None


def test_other_module_with_the_same_core_needs_confirmation():
    m = rank_tile(PartFacts(value="ESP32-C3-WROOM-02", footprint="RF_Module:ESP32-C3-WROOM-02", pin_count=19))
    assert m is not None and m.part_id == "ESP32C3_MINI" and m.level == "CORE_SUBSTITUTE"


def test_breakout_module_does_not_match_a_chip_tile():
    assert rank_tile(PartFacts(value="BME280 breakout module", footprint="Module:BME280_Breakout", pin_count=6)) is None


def test_supplier_sku_is_an_exact_match():
    import virtual_bench.spec as spec

    tile = TILE_LIBRARY["SHT40_I2C"]
    try:
        spec.TILE_LIBRARY["SHT40_I2C"] = TileDef.from_dict({
            **tile.to_dict(), "part": {**tile.part.to_dict(), "skus": [["LCSC", "C2759134"]]}})  # type: ignore[union-attr]
        m = rank_tile(PartFacts(value="humidity", fields={"LCSC Part #": "c2759134"}, pin_count=4))
        assert m is not None and (m.part_id, m.level) == ("SHT40_I2C", "EXACT") and "C2759134" in m.evidence
    finally:
        spec.TILE_LIBRARY["SHT40_I2C"] = tile


def test_every_catalog_tile_has_an_identity():
    for pid, tile in TILE_LIBRARY.items():
        if tile.project_tile:
            continue
        assert tile.form in ("chip", "module", "discrete", "socket", "stage"), pid
        pm = TILE_PIN_MAPS.get(pid)
        if tile.form in ("chip", "module", "stage"):
            assert tile.part is not None and tile.part.mpn and tile.core_chip, pid
            assert pm is not None and pm.mpns, pid
    assert TileDef.from_dict(TILE_LIBRARY["RP2040_XIAO"].to_dict()) == TILE_LIBRARY["RP2040_XIAO"]
    assert PartRef.from_dict(PartRef("TI", "OPA172", skus=(("LCSC", "C1"),)).to_dict()) == PartRef(
        "TI", "OPA172", skus=(("LCSC", "C1"),))


# --------------------------------------------------------------------------- pins


def test_xiao_core_and_module_pin_names():
    asg = map_pins("RP2040_XIAO", ["GPIO6", "GP7", "D8", "GPIO4", "D10", "GPIO26"], pool=False)
    assert asg.functions == ["SDA", "SCL", "SCK", "MISO", "MOSI", "ADC0"]


def test_supply_pins_never_take_a_gpio():
    asg = map_pins("RP2040_XIAO", ["IOVDD_1", "IOVDD_10", "DVDD_23", "FOO_5", "BAR_6"],
                   pin_numbers=["1", "10", "23", "5", "6"],
                   pin_types=["bidirectional", "bidirectional", "bidirectional", "bidirectional", "bidirectional"])
    assert asg.functions[0] == "VDD"  # first IOVDD feeds the tile's VDD pad
    assert asg.functions[1] is None and asg.functions[2] is None  # never SCK/MOSI...
    assert asg.functions[3] == "SCK" and asg.functions[4] == "MOSI"  # real signals still pool
    assert {"IOVDD_10", "DVDD_23"} <= set(asg.absorbed)


def test_pad_map_fills_pins_names_do_not_explain():
    asg = map_pins("OPA172_OPAMP", ["1", "2", "3", "4", "5", "6", "7", "8"],
                   pin_numbers=[str(i) for i in range(1, 9)], footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    assert asg.functions == [None, "IN_NEG", "IN_POS", "V-", None, "OUT", "V+", None]
    assert asg.method == "numbers"
    # names win over the table, and the disagreement is reported
    asg2 = map_pins("OPA172_OPAMP", ["OUT", "V-", "+IN", "-IN", "V+"], pin_numbers=["1", "2", "3", "4", "5"],
                    footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    assert asg2.functions == ["OUT", "V-", "IN_POS", "IN_NEG", "V+"]
    assert any("disagree" in n for n in asg2.notes)


# --------------------------------------------------------------------------- import


def _knd_like_netlist() -> str:
    """A KEY_N_DOCK-shaped bare RP2040 (pin names NAME_<number>, IOVDD typed bidirectional)."""
    pins = [("1", "IOVDD", "+3V3"), ("2", "GPIO0", "TX"), ("3", "GPIO1", "RX"), ("8", "GPIO6", "SDA"),
            ("9", "GPIO7", "SCL"), ("10", "IOVDD", "+3V3"), ("23", "DVDD", "DVDD"), ("45", "VREG_VOUT", "DVDD"),
            ("57", "GND", "GND")]
    lib_pins = "".join(f'(pin (num "{n}") (name "{nm}") (type "bidirectional"))' for n, nm, _ in pins)
    nets: dict = {}
    for n, nm, net in pins:
        nets.setdefault(net, []).append(f'(node (ref "U101") (pin "{n}") (pinfunction "{nm}_{n}") (pintype "bidirectional"))')
    nets.setdefault("SDA", []).append('(node (ref "R1") (pin "1"))')
    nets.setdefault("+3V3", []).append('(node (ref "R1") (pin "2"))')
    net_txt = "".join(f'(net (code "{i}") (name "{k}") {"".join(v)})' for i, (k, v) in enumerate(nets.items(), 1))
    return f"""(export (version "E")
  (components
    (comp (ref "U101") (value "RP2040") (footprint "knd_lcsc:LQFN-56_L7.0-W7.0-P0.4-EP")
      (description "Bare RP2040 Dock MCU")
      (fields (field (name "LCSC") "C2040"))
      (libsource (lib "knd_lcsc") (part "RP2040") (description "")))
    (comp (ref "R1") (value "4k7") (libsource (lib "Device") (part "R")))
  )
  (libparts
    (libpart (lib "knd_lcsc") (part "RP2040")
      (fields (field (name "Manufacturer") "Raspberry Pi(树莓派)") (field (name "MPN") "RP2040"))
      (pins {lib_pins})))
  (nets {net_txt}))"""


def test_kicad_import_keeps_identity_fields():
    d = parse_kicad_design("dock.net", _knd_like_netlist())
    el = d.element("XU101")
    assert el is not None
    assert el.description == "Bare RP2040 Dock MCU" and el.lib_part == "knd_lcsc:RP2040"
    assert el.fields["MPN"] == "RP2040" and el.fields["LCSC"] == "C2040"
    assert el.fields["Manufacturer"].startswith("Raspberry Pi")
    assert el.pin_numbers[0] == "1" and el.pin_types[0] == "bidirectional"
    assert Element.from_dict(el.to_dict()) == el


def test_knd_bare_rp2040_is_not_put_on_the_xiao_tile():
    m = map_design(parse_kicad_design("dock.net", _knd_like_netlist()))
    u = m.part("XU101")
    assert u is not None
    assert u.cls == "SKIPPED" and u.tile is None
    assert u.match is not None and u.match.level == "CORE_SUBSTITUTE"
    assert u.substitute == "RP2040_XIAO" and "bare RP2040" in u.reason


def test_accepting_the_substitute_maps_by_core_pin_names():
    m = map_design(parse_kicad_design("dock.net", _knd_like_netlist()), overrides={"XU101": "TILE"})
    u = m.part("XU101")
    assert u is not None and u.cls == "TILE" and u.tile == "RP2040_XIAO"
    fn = dict(zip(u.pins, u.assignment.functions))  # type: ignore[union-attr]
    assert fn["GPIO6_8"] == "SDA" and fn["GPIO7_9"] == "SCL"
    assert fn["IOVDD_1"] == "VDD" and fn["GND_57"] == "GND"
    # IOVDD, DVDD and the regulator output never land on a signal pin
    for name in ("IOVDD_10", "DVDD_23", "VREG_VOUT_45"):
        assert fn[name] is None
    assert {"IOVDD_10", "DVDD_23", "VREG_VOUT_45"} <= set(u.assignment.absorbed)  # type: ignore[union-attr]
    assert "stands in" in u.reason
