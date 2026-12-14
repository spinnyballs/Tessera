"""Part identity for tile matching: package, MPN, manufacturer, supplier SKU and form.

EDA tools tell parts apart by orderable identity (manufacturer + MPN, supplier SKUs) and by
package, never by a substring of the symbol's value. This module reads those facts from an
imported part so ``pin_maps.rank_tile`` can match it to a catalog tile, and so a bare chip is
never mistaken for a module that carries the same chip. See
``docs/research/part-identity-in-eda.md`` (sections 4-5).

Everything here is pure string handling; it imports nothing from the rest of the twin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = [
    "TILE_FORMS", "PartRef", "PackageInfo", "PartFacts", "parse_package", "mpn_key", "mpn_matches",
    "canonical_manufacturer", "split_pin_suffix", "is_supply_pin",
]

#: What a tile physically carries (``TileDef.form``).
TILE_FORMS = ("chip", "module", "discrete", "socket", "stage")


@dataclass(frozen=True)
class PartRef:
    """An orderable part: manufacturer + base MPN, its package and supplier SKUs."""

    manufacturer: str = ""
    #: Base MPN without packing / reel / temperature suffix ("OPA2172", not "OPA2172IDR").
    mpn: str = ""
    #: Normalised package ("SOIC-8", "QFN-56", "MODULE-14"); see ``parse_package``.
    package: str = ""
    #: Physical pins or pads of the part (exposed pad not counted); 0 = unknown.
    pin_count: int = 0
    #: Supplier SKUs: (("LCSC", "C2040"), ("DigiKey", "...")).
    skus: Tuple[Tuple[str, str], ...] = ()

    def to_dict(self) -> dict:
        return {"manufacturer": self.manufacturer, "mpn": self.mpn, "package": self.package,
                "pin_count": self.pin_count, "skus": [list(s) for s in self.skus]}

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["PartRef"]:
        if not d:
            return None
        return cls(manufacturer=str(d.get("manufacturer", "")), mpn=str(d.get("mpn", "")),
                   package=str(d.get("package", "")), pin_count=int(d.get("pin_count", 0) or 0),
                   skus=tuple((str(a), str(b)) for a, b in d.get("skus", ())))


# ---------------------------------------------------------------------------
# packages
# ---------------------------------------------------------------------------

#: Package family spellings -> one family name. Standard 8-pin op-amp, ADC... pinouts are the
#: same across SOIC/DIP/MSOP, but tiles list each family they accept explicitly.
_FAMILY = {
    "SO": "SOIC", "SOP": "SOIC", "SOIC": "SOIC", "SOICW": "SOIC",
    "DIP": "DIP", "PDIP": "DIP", "CDIP": "DIP",
    "MSOP": "MSOP", "VSSOP": "MSOP", "TSSOP": "TSSOP", "SSOP": "SSOP", "HTSSOP": "TSSOP",
    "QFN": "QFN", "VQFN": "QFN", "WQFN": "QFN", "UQFN": "QFN", "TQFN": "QFN", "LQFN": "QFN", "PQFN": "QFN",
    "DFN": "DFN", "SON": "DFN", "VSON": "DFN", "WSON": "DFN", "USON": "DFN", "PSON": "DFN", "UDFN": "DFN",
    "QFP": "QFP", "LQFP": "QFP", "TQFP": "QFP",
    "BGA": "BGA", "LGA": "LGA", "WLCSP": "CSP", "CSP": "CSP",
    "SOT-23": "SOT-23", "SOT23": "SOT-23", "TSOT-23": "SOT-23", "SC-70": "SC-70", "SC70": "SC-70",
    "SOT-223": "SOT-223", "SOT-89": "SOT-89", "SOT-353": "SC-70", "SOT-363": "SC-70",
    "TO-220": "TO-220", "TO-263": "TO-263", "TO-252": "TO-252", "DDPAK": "TO-263", "SO-POWERPAD": "SOIC",
    "X2QFN": "QFN",
}
#: Families that only ever hold a bare IC (used to infer form = chip).
IC_FAMILIES = frozenset({"SOIC", "DIP", "MSOP", "TSSOP", "SSOP", "QFN", "DFN", "QFP", "BGA", "LGA", "CSP",
                         "SOT-23", "SC-70"})
#: IPC-7351 names count the thermal pad in the pin count for these families.
_EP_IN_COUNT = frozenset({"QFN", "DFN"})
_MODULE_WORDS = re.compile(
    r"(^|[^a-z])(module|modules|rf_module|xiao|wroom|wrover|mini-1|castellat\w*|devkit\w*|dev[ _-]?board|breakout|"
    r"arduino|feather|qt[ _-]?py|pico)([^a-z]|$)", re.I)


@dataclass(frozen=True)
class PackageInfo:
    family: str = ""  # "SOIC", "QFN", "SOT-23", "MODULE"... "" = unknown
    pins: int = 0  # signal pins, exposed pad not counted; 0 = unknown
    ep: bool = False

    @property
    def key(self) -> str:
        if not self.family:
            return ""
        return f"{self.family}-{self.pins}" if self.pins else self.family

    @property
    def is_module(self) -> bool:
        return self.family == "MODULE"

    def to_dict(self) -> dict:
        return {"family": self.family, "pins": self.pins, "ep": self.ep, "key": self.key}


def parse_package(footprint: str) -> PackageInfo:
    """Family and pin count from a footprint name in any of the common styles.

    KiCad KLC (``Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm``), LCSC/EasyEDA
    (``LQFN-56_L7.0-W7.0-P0.4-EP``) and IPC-7351 (``QFN40P700X700X90-57N``) all give the family
    and the pin count, which is enough to tell a 56-pin chip from a 14-pad module.
    """
    if not footprint:
        return PackageInfo()
    lib, _, name = footprint.strip().rpartition(":")
    if _MODULE_WORDS.search(lib) or _MODULE_WORDS.search(name):
        m = re.search(r"(\d+)\s*(?:pins?|pads?)", name, re.I)
        return PackageInfo("MODULE", int(m.group(1)) if m else 0)
    up = name.upper()
    ep = bool(re.search(r"(^|[-_\d])EP(\d|[-_]|$)|EXPOSED|THERMAL", up))
    # IPC-7351: QFN40P700X700X90-57N, SOIC127P600X175-8N, SOT95P237X117-3N
    m = re.match(r"^([A-Z]+?)(\d+)P\d+X\d+(?:X\d+)?-(\d+)[A-Z]?\b", up)
    if m:
        fam = _FAMILY.get(m.group(1), m.group(1))
        if fam == "SOT":
            fam = "SOT-23"
        pins = int(m.group(3))
        if fam in _EP_IN_COUNT and pins % 2 == 1:
            pins, ep = pins - 1, True
        return PackageInfo(fam, pins, ep)
    head = re.split(r"[_\s]", up, maxsplit=1)[0]
    m = re.match(r"^([A-Z0-9]*[A-Z](?:-\d+)?)-(\d+)(?!\d*EP)", head)
    if m:
        fam, pins = m.group(1), int(m.group(2))
    else:
        m = re.match(r"^([A-Z][A-Z0-9]*(?:-\d+)?)", head)
        fam, pins = (m.group(1) if m else ""), 0
    fam = _FAMILY.get(fam, _FAMILY.get(fam.replace("-", ""), fam))
    if fam == "SOT-23" and not pins:
        pins = 3
    return PackageInfo(fam, pins, ep)


# ---------------------------------------------------------------------------
# MPNs, manufacturers, fields
# ---------------------------------------------------------------------------


def mpn_key(s: str) -> str:
    """Upper case with separators removed: ``ESP32-C3-MINI-1`` -> ``ESP32C3MINI1``."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def mpn_matches(design: str, tile: str) -> bool:
    """``design`` names the part ``tile`` names, allowing an orderable suffix.

    ``OPA2172IDR`` and ``LM358DR2G`` match ``OPA2172`` / ``LM358``; ``LM3580`` and ``TPS54302``
    do not (a digit after the base number makes it a different part).
    """
    d, t = mpn_key(design), mpn_key(tile)
    if not d or not t:
        return False
    if d == t:
        return True
    return len(t) >= 3 and d.startswith(t) and 0 < len(d) - len(t) <= 8 and d[len(t)].isalpha()


#: Canonical manufacturer -> lower-case aliases (punctuation and legal suffixes are stripped first).
MANUFACTURERS: Dict[str, Tuple[str, ...]] = {
    "Raspberry Pi": ("raspberry pi", "raspberrypi", "raspberry pi ltd", "raspberry pi trading", "rpi"),
    "Seeed Studio": ("seeed studio", "seeed", "seeed technology", "seeedstudio"),
    "Espressif": ("espressif", "espressif systems", "espressif systems shanghai"),
    "Texas Instruments": ("texas instruments", "ti", "texasinstruments", "burr-brown", "burr brown"),
    "Bosch Sensortec": ("bosch sensortec", "bosch", "robert bosch"),
    "Sensirion": ("sensirion",),
    "Microchip": ("microchip", "microchip technology", "atmel"),
    "onsemi": ("onsemi", "on semiconductor", "on semi", "fairchild"),
    "STMicroelectronics": ("stmicroelectronics", "st", "st microelectronics"),
    "Analog Devices": ("analog devices", "adi", "linear technology", "maxim integrated", "maxim"),
}
_ALIAS_TO_MFR = {a: k for k, v in MANUFACTURERS.items() for a in v}


def canonical_manufacturer(name: str) -> str:
    """``Raspberry Pi(树莓派)`` -> ``Raspberry Pi``; unknown names come back cleaned, not empty."""
    s = re.sub(r"[(（].*?[)）]", " ", name or "")
    s = re.sub(r"[^\w\s-]", " ", s.lower())
    s = re.sub(r"\b(inc|incorporated|ltd|limited|co|corp|corporation|llc|gmbh|ag|plc|semiconductors?)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return _ALIAS_TO_MFR.get(s, _ALIAS_TO_MFR.get(s.replace(" ", ""), s.title() if s else ""))


def _field_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


_SKU_FIELDS = {
    "LCSC": {"lcsc", "lcscpart", "lcscpartnumber", "lcscpn", "lcscno", "jlcpcbpart", "jlcpart", "jlcpcbpartnumber",
             "jlcpcb", "jlcpn"},
    "DigiKey": {"digikey", "digikeypn", "digikeypartnumber", "digikeypart"},
    "Mouser": {"mouser", "mouserpn", "mouserpartnumber", "mouserpart"},
}
_MPN_FIELDS = {"mpn", "mfrpn", "mfrpart", "mfrpartnumber", "manufacturerpartnumber", "manufacturerpn",
               "manufacturerpart", "mfgpn", "mfgpartnumber", "mfgpart"}
_MFR_FIELDS = {"manufacturer", "mfr", "mfg", "manufacturername", "mfrname", "mfgname"}


# ---------------------------------------------------------------------------
# pins
# ---------------------------------------------------------------------------


def split_pin_suffix(name: str, number: str) -> str:
    """Drop the ``_<pin number>`` that converted libraries (EasyEDA/LCSC) append to every pin name:
    ``IOVDD_1`` (pin 1) -> ``IOVDD``, ``GPIO15_18`` (pin 18) -> ``GPIO15``. Other names are kept."""
    if number and name and name != number:
        for sep in ("_", "-", "."):
            suffix = f"{sep}{number}"
            if name.endswith(suffix) and len(name) > len(suffix):
                return name[: -len(suffix)]
    return name


_SUPPLY_NAME = re.compile(
    r"^(?:(?:a|d|io|p|usb|adc|core|analog|digital)?(?:vdd|vcc|vss|vee|gnd|vpp)\w*|\w*(?:vdd|vcc)|"
    r"vreg\w*|vbus\w*|vsys|vbat\w*|vin|v\d+v\d*|\d+v\d*|v[+-]|vs[+-]?|vcap\w*|ep|epad|pad|thermal\w*|tab)$",
    re.I,
)
_SUPPLY_TYPES = {"power_in", "power_out", "powerin", "powerout", "pwr", "sup"}
_NC_TYPES = {"no_connect", "nc", "notconnected"}


def is_supply_pin(name: str, pin_type: str = "") -> bool:
    """A supply, ground or not-connected pin: never a general-purpose signal.

    The type alone is not trusted to say "signal" (converted libraries mark IOVDD bidirectional),
    so the name is checked as well.
    """
    t = (pin_type or "").lower()
    if t in _SUPPLY_TYPES or t in _NC_TYPES or t.endswith("+no_connect"):
        return True
    n = re.sub(r"[\s/.]", "", name or "")
    return bool(_SUPPLY_NAME.match(n)) or n.lower() in ("nc", "dnc", "n/c")


# ---------------------------------------------------------------------------
# facts about an imported part
# ---------------------------------------------------------------------------


@dataclass
class PartFacts:
    """Everything the importer knows about one part that bears on which tile it is."""

    ref: str = ""
    value: str = ""
    lib_part: str = ""  # KiCad libsource "lib:part"
    model: str = ""  # SPICE subcircuit / model name
    footprint: str = ""
    description: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    pin_count: int = 0

    @property
    def package(self) -> PackageInfo:
        return parse_package(self.footprint)

    def _field(self, keys: set) -> str:
        for k, v in self.fields.items():
            if _field_key(k) in keys and v and v.strip() not in ("~", "-"):
                return v.strip()
        return ""

    @property
    def mpn(self) -> str:
        return self._field(_MPN_FIELDS)

    @property
    def manufacturer(self) -> str:
        return canonical_manufacturer(self._field(_MFR_FIELDS))

    @property
    def skus(self) -> List[Tuple[str, str]]:
        out = []
        for supplier, keys in _SKU_FIELDS.items():
            v = self._field(keys)
            if v:
                out.append((supplier, v.upper() if supplier == "LCSC" else v))
        return out

    @property
    def form(self) -> str:
        """``chip``, ``module`` or ``""`` (unknown: SPICE behavioural models, bare KiCad values)."""
        pkg = self.package
        if pkg.is_module:
            return "module"
        words = " ".join([self.description, self.value, self.lib_part.rpartition(":")[2]])
        if _MODULE_WORDS.search(words):
            return "module"
        if re.search(r"\bbare\b", self.description, re.I) or pkg.family in IC_FAMILIES:
            return "chip"
        if re.match(r"^A\d", self.ref or ""):
            return "module"  # IEEE 315 / ASME Y14.44: A = separable assembly
        return ""

    def identifiers(self) -> List[Tuple[str, str]]:
        """(where it came from, text) candidates for MPN matching, strongest first."""
        out: List[Tuple[str, str]] = []
        seen = set()

        def add(src: str, text: str) -> None:
            k = mpn_key(text)
            if len(k) >= 3 and k not in seen:
                seen.add(k)
                out.append((src, text))

        for src, text in (("MPN", self.mpn), ("value", self.value), ("library part", self.lib_part.rpartition(":")[2]),
                          ("model", self.model)):
            if not text:
                continue
            add(src, text)
            for tok in re.split(r"[\s_,:;/()]+", text):
                add(src, tok)
        return out

    def to_dict(self) -> dict:
        return {"mpn": self.mpn, "manufacturer": self.manufacturer, "skus": [list(s) for s in self.skus],
                "package": self.package.to_dict(), "form": self.form, "pin_count": self.pin_count}


def first_match(cands: Sequence[Tuple[str, str]], targets: Sequence[str]) -> Optional[Tuple[str, str, str]]:
    """First (source, design text, tile text) where a design identifier names a tile MPN."""
    for src, text in cands:
        for t in targets:
            if mpn_matches(text, t):
                return src, text, t
    return None
