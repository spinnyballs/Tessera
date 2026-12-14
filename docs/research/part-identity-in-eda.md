# How EDA tools keep track of parts, and what Tessera's tile catalog should copy

Status: research note, 2026-12-14. Sections 5.1-5.6 are implemented in the same PR (130), and
section 5.5 says where the code differs from the first proposal. Section 6 (the staged import) is the
next PR. This note started as the research before the tile matcher fix for the bare-RP2040 bug
(KEY_N_DOCK trial, gap 4). It ends with a proposed `TileDef` / `TilePinMap` schema, a
matching order (section 5) and a staged import flow (section 6).

## 0. Summary

- Every mature tool splits a part into three layers. The **logical part** is the symbol and its pins:
  names, numbers and electrical types. The **package** is the footprint and its pads. The
  **orderable part** is a manufacturer plus an MPN, and below that the distributor SKUs. A pin-to-pad
  map joins the layers. Tessera's catalog folds all three into a `match` substring list.
- An orderable part is identified by the **(manufacturer, MPN) pair**, with a table of aliases that
  turns spellings like "Raspberry Pi(树莓派)" into one canonical manufacturer. Company databases add
  an **internal part number** that maps to 1..n approved manufacturer parts (the AVL, or Part
  Choices). Each of those maps to 1..n supplier SKUs, such as LCSC `C2040`.
- **No tool has a "module vs bare chip" flag.** A module is simply a different orderable part: a
  different manufacturer and MPN (Seeed `102010428` against Raspberry Pi `RP2040`), a different
  category ("IoT/Communication Modules"), a different footprint (castellated module against
  QFN-56), and by standard a different designator class (A, a separable assembly, against U, an IC).
  "This module contains that chip" lives nowhere in EDA databases. Tessera has to store it itself,
  and `core_chip` is the right field for it.
- **Pins are matched by number within a known package. Names are only labels.** Multi-function MCU
  pins carry their alternates as data (KiCad pin alternates, Horizon unit pins). Converted libraries
  often have wrong pin types. The KEY_N_DOCK RP2040 marks `IOVDD` as `bidirectional`, so the type
  alone cannot keep power pins out of the GPIO pool.
- **The KiCad netlist already held what was needed to reject the bad match**, and Studio drops it.
  U101 had `footprint "…LQFN-56…"`, `description "Bare RP2040 Dock MCU"`, `Manufacturer`, `MPN
  "RP2040"`, `LCSC "C2040"`, and pin types in `libparts`.
- **Recommendation:** add `form`, `part` (manufacturer, MPN, package, pin count, SKUs), `core_chip`
  and `equivalents` to `TileDef`. Give `TilePinMap` per-package pad maps, core-chip pin names, and an
  `absorbed` list for module tiles. Replace substring matching with token matching that gives a
  ranked result (`EXACT` > `EQUIVALENT` > `CORE_SUBSTITUTE` > none). Only `EXACT` and `EQUIVALENT`
  place a tile without asking the user.
- **Import flow (Roshan, 2026-12-14):** importing only reads the netlist. The user checks it and
  confirms it. Then tile making runs: every part is matched to the tile library, and a part with no
  tile gets a warning and is skipped. Studio-ising (split, place, route, evaluate) is a separate,
  later step. Section 6 maps this onto today's wizard and API.

## 1. The case that started this

KEY_N_DOCK `U101` in `hardware/dev_board/fab/key_n_dock_dev.net` (read-only, nothing written there).
These are the facts Studio received:

| Netlist item | Value | Used by Studio today? |
|---|---|---|
| `value` | `RP2040` | yes, the only match key |
| `footprint` | `knd_lcsc:LQFN-56_L7.0-W7.0-P0.4-EP` | stored in `Element.footprint`, not used for matching |
| `description` | `Bare RP2040 Dock MCU` | no |
| `libsource` | `knd_lcsc:RP2040` | only to look up pin names |
| fields `Manufacturer` / `MPN` | `Raspberry Pi(树莓派)` / `RP2040` | no |
| fields `LCSC`, `LCSC Part` | `C2040` | no |
| `libparts` pin types | 33 `bidirectional` (IOVDD and DVDD included), 18 `bidirectional+no_connect`, 2 `input`, 2 `output`, 2 `unspecified` | no |
| net `pinfunction` | `IOVDD_1`, `GPIO15_18`, `DVDD_23`, `VREG_VOUT_45` … (name + `_` + pin number, as EasyEDA/LCSC converted symbols write them) | yes, normalised to `iovdd1` and so on, which then matches no alias |

`match_tile()` checks `any(m in name.lower() for m in pm.match)`. Since `"rp2040" in "rp2040"` is true,
the result is `RP2040_XIAO`. `map_pins(..., pool=False)` in `design_map.py` then finds no names, and
the GPIO pool hands out pins in order: IOVDD → SCK.

There is a second data bug in the same map, worth fixing along with the matcher. The XIAO RP2040's
`SDA` function lists the alias `gp4`, and `SCL` lists `gp5`. On the XIAO, D4/D5 are SDA/SCL, but they
are RP2040 GPIO6/GPIO7, and GPIO4 is MISO (D9) ([NuttX XIAO RP2040 pin map][nuttx-xiao]). The
aliases mix the module's labels (D*n*) with the core chip's GPIO numbers. That mix is the reason for
the "core pin" vs "module pin" columns recommended below.

## 2. How each tool models a part

### KiCad (7-10)

- **Symbol** (`.kicad_sym`): pins with *number*, *name* and an **electrical type**. The types are
  input, output, bidirectional, tri-state, passive, free (`NIC`), unspecified, power input, power
  output, open collector, open emitter and not connected ([pin_type.h][kicad-pintype]). The library
  convention says power and ground pins must be Power Input or Power Output, and programmable MCU
  I/O must be Bidirectional ([KLC S4.4][klc-s44]).
- **Alternate pin functions**: each pin can carry a list of alternates, each with its own name,
  electrical type and graphic shape (`SCH_PIN::ALT` = `m_Name`, `m_Type`, `m_Shape`)
  ([doxygen][kicad-alt]). The user picks one per placed pin in the schematic. SOM/module symbols with
  ~400 pins still often fall back to slash-joined names like `GPIO4/UART2_TX/I2C_SCL`
  ([forum][kicad-som]).
- **Footprint**: a separate library. The symbol's pin *number* is the pad *number*, so there is no
  separate pin map. The symbol carries a `Footprint` field plus `ki_fp_filters` patterns. KiCad's
  footprint names encode the package in a fixed order: type, pin count, special pads (`EP`, `MP`),
  body size, pitch, modifiers ([KLC F2.1][klc-f21]), e.g. `QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm`.
  Modules have their own footprint libraries (`RF_Module`, `Module`) ([RF_Module][kicad-rfmod]).
- **Fields**: `Reference`, `Value`, `Footprint`, `Datasheet`, `Description`, plus any user fields
  (`Manufacturer`, `MPN`, `LCSC` …). KiCad fixes no names for manufacturer or MPN fields, so every
  library spells them differently. KEY_N_DOCK has `LCSC` *and* `LCSC Part`, and JLCPCB's own guide
  asks for `LCSC Part #` ([JLC KiCad BOM][jlc-bom]).
- **Simulation**: `Sim.Device`, `Sim.Type`, `Sim.Library`, `Sim.Name`, `Sim.Params` and
  **`Sim.Pins`**, which maps symbol pin numbers to model node names ([sim_model.h][kicad-sim]). This
  is a second pin map, symbol → SPICE subcircuit. It is the same job as Tessera's `positional` pass.
- **Database libraries** (`.kicad_dbl`, ODBC): one row per orderable part. Each library entry names a
  `table`, a `key` column, a `symbols` column and a `footprints` column. `fields` maps further columns
  to symbol fields ([eeschema advanced][kicad-dbl]). **HTTP libraries** (`.kicad_httplib`) do the
  same against a REST API, such as an ERP or InvenTree. Both put the symbol and footprint *on the
  part row*, which turns the library into a part catalog.

### Altium Designer

- A **component** is a schematic symbol plus linked models: footprint(s), simulation and 3D. It also
  has parameters and a *Component Type*: Standard, Mechanical, Graphical, Net Tie, Standard (No BOM)
  or Jumper ([component types][altium-ctype]).
- Pins have a designator, an optional name, and an electrical type: Input, I/O, Output, Open
  Collector, Passive, HiZ, Open Emitter or Power ([schematic pin][altium-pin]). Multi-part
  components put shared power pins in "Part Zero".
- The **Model Map** dialog maps symbol pin designators to footprint pad designators, and one pin can
  map to several pads ([Model Map][altium-map]). The simulation model has its own port map
  (`[Sim Port Map]`).
- **DbLib**: one database row per part. `[Library Ref]` and `[Footprint Ref]` (plus `Footprint Ref
  n`) point at the symbol and footprint. Sim fields are `[Sim Model Name]` and so on. Other columns
  become parameters. A placed part keeps its link to the row through a **key field**, usually Part
  Number, or through a SQL where clause for parametric lookups ([DbLib][altium-dblib]).
- **Managed components (Altium 365)**: revisioned items with lifecycle states. **Part Choices** list
  the approved manufacturer parts (manufacturer + MPN, linked to Octopart) for one component. Each
  manufacturer part has **supplier part numbers** with stock and price ([part choices][altium-pc]).
  That gives three levels: design component → manufacturer part → supplier SKU.

### Eagle / Fusion Electronics

- A library holds **symbols**, **packages** and **device sets**. A device set has a `prefix` and one
  or more **gates**, each a symbol, with `swaplevel` for gate swapping. It also has **devices**, one
  per package variant. Each device has **connects** (`gate`, `pin`, `pad`, where the pad can be a
  list) and **technologies** that carry **attributes**, which is where MPN and manufacturer go
  ([KiCad's Eagle import notes][kicad-eagle]).
- Pin `direction` values are `nc`, `in`, `out`, `io`, `oc`, `hiz`, `pas`, `pwr` and `sup`. `sup` is
  for supply symbols such as GND flags, and `pwr` is for power pins on a part ([same][kicad-eagle]).
- The device set (one function, many packages, many technologies) is close to Tessera's need: one
  tile function set that serves several packages and part numbers.

### OrCAD / Allegro with CIS

- The **CIS database** has one row per company **internal part number**, the key field. Typical
  columns are Part Type (table or subtable), Value, Description, **Schematic Part** (the Capture
  symbol), **PCB Footprint** (the Allegro footprint), Manufacturer / Manufacturer PN, distributor PNs,
  lifecycle and datasheet. It is relational: one internal PN maps to *n* (MFG, MFG PN) rows, which is
  the **AVL** ([EMA CIS guide][ema-cis]). The Part Manager checks every placed symbol against its row
  by Part Number and flags any mismatch.
- Pin-to-pad mapping lives in the Capture part (pin numbers) and the Allegro device file. The CIP
  add-on fills rows from vendor data and verified models.

### Horizon EDA (small, but the cleanest model)

**Unit** (pins with name, direction and *alternate names*) → **Entity** (one or more units, the
netlist view) → **Symbol** (drawing of one unit) → **Package** (footprint) → **Part**: one entity
plus one package plus a **pad map**. A part can **inherit from a base part**, for families that
differ in one value, and can carry parametric data ([Horizon pool elements][horizon]). This is a
clean version of "function set + per-package pin map + orderable variants".

### Part databases and suppliers

- **Octopart / Nexar**: `Part` has `mpn`, `manufacturer` (a `Company` with **`aliases`**), `category`
  (a tree with `path`/`ancestors`), `specs`, `series`, `similar_parts`, `companion_products`,
  `best_datasheet` and `cad`. SKUs sit on seller **offers**, not on the part. Lookups go by
  `(manufacturer, mpn)` pairs or `search_mpn` ([Octopart API reference][octopart-ref]). There is no
  "contains chip" relation. Modules and dev boards are told apart only by category.
- **SnapEDA / Ultra Librarian**: model providers. One symbol + footprint + 3D bundle per
  **(manufacturer, MPN)**. SnapEDA URLs are `/parts/<MPN>/<Manufacturer>/`. UL footprints follow
  IPC-7351B at three density levels, symbols ANSI Y32.2, and 3D as STEP ([UL standards][ul-std]).
  Their exports are where KiCad users get `Manufacturer` and `MPN` fields, and also wrong pin types.
- **LCSC / JLCPCB**: every stocked item has an **LCSC "C-number"** (RP2040 = `C2040`). It is a
  supplier SKU, unique and stable, and JLCPCB's assembly BOM is keyed on it ([JLC KiCad BOM][jlc-bom]).
  A part detail page shows manufacturer, MFR part number, package and category. For example,
  ESP32-WROOM-32-N8 is `C529582`, package "SMD, 25.5x18mm", category "IoT/Communication Modules /
  WiFi Modules" ([JLC part page][jlc-esp]). The Basic / Preferred / Extended tiers only affect the
  feeder fee ([JLC FAQ][jlc-faq]).
- **InvenTree** (open-source inventory, the usual KiCad HTTP-library backend): internal **Part** →
  **Manufacturer Part** (manufacturer + MPN) → **Supplier Part** (supplier + SKU)
  ([InvenTree purchasing][inventree]). This is the same three levels as Altium and CIS.

### Package naming (IPC-7351 and others)

IPC-7351B names a land pattern from its geometry: family + pitch + body + height + pin count +
density level. Examples are `QFN50P500X500X100-29N` (0.50 mm pitch, 5×5×1.0 mm body, 28 pins plus
the thermal pad), `SOIC127P600X175-8N` and `SOT95P237X117-3N`. Chips use body size only, e.g.
`RESC2012X65N` for 0805 ([pcb-3d naming][ipc-names], [Altium IPC-7351B][altium-ipc]). There are
at least three naming styles in the wild: IPC (`QFN40P700X700X90-57N`), KiCad KLC
(`QFN-56-1EP_7x7mm_P0.4mm…`) and LCSC/EasyEDA (`LQFN-56_L7.0-W7.0-P0.4-EP`). All three include the
**family** and the **pin count**, and those two fields are enough to tell a 56-pin QFN chip from a
14-pad module.

### Reference designators

IEEE 315 / ASME Y14.44 use **A** for a separable assembly (a module or board) and **U** for an
inseparable assembly (an IC) ([reference designator][refdes]). Many schematics use U for modules
anyway, so this is a weak hint, never a rule.

## 3. Comparison

| | Logical part / pins | Package | Pin ↔ pad map | Orderable part | Supplier | Module vs chip |
|---|---|---|---|---|---|---|
| KiCad | symbol; 12 pin types; alternates | footprint lib, KLC names | pin number = pad number | user fields / DB row | user fields (`LCSC` …) | none (footprint lib, category) |
| Altium | symbol; 8 pin types | footprint model(s) | Model Map | DbLib row / managed component | Part Choices → SPNs | Component Type is about BOM, not form |
| Eagle/Fusion | gates (symbols); 9 directions | package variants | `connect` per device | technology attributes | attributes | none |
| OrCAD CIS | Capture part | Allegro footprint | part pins / device file | internal PN → AVL rows | distributor PN columns | none (Part Type tables) |
| Horizon | unit (pins, alt names) → entity | package | part pad map | part (+ base part) | — | none |
| Octopart/Nexar | — | specs | — | (manufacturer, mpn) | offers / SKU | category only |
| LCSC/JLC | — | package text | — | MFR part # | C-number | category only |
| **Tessera today** | `TilePinMap` functions + aliases | not stored | not stored | substring `match` | not stored | not stored |

## 4. Patterns Tessera should copy

1. **Split "what the tile is" from "what the tile can stand in for".** EDA tools keep the fitted part
   (one MPN) apart from its approved alternates (AVL, Part Choices). The tile's fitted part goes in
   `TileDef`. Equivalents and pin data that help *matching* go in `TilePinMap`, which is already the
   matching file.
2. **Key on identifiers before names.** The order is: a supplier SKU (exact), then (manufacturer,
   MPN), then MPN alone, then a value or library-part token. Every tool links a placed part to its
   record by a key field, and none of them searches substrings.
3. **Normalise manufacturers through an alias table**, as Octopart's `Company.aliases` does.
4. **Treat "module containing chip X" as a relation, not a match.** A module tile can *substitute*
   for a bare chip, but its power, crystal, flash and USB pins are handled on the module. That is a
   design change, so the user should confirm it, much like CIS flagging a part-number mismatch.
5. **Map pins by number when the package is known, and by name only after that.** Store the
   per-package pin table (Eagle `connect`, Horizon pad map). Strip the `NAME_<number>` suffix that
   converted libraries add. Keep core-chip names (`GPIO6`) and module labels (`D4`) in separate
   columns.
6. **Trust pin types only in one direction.** A pin typed `power_in`, `power_out` or `no_connect` is
   never pooled. A pin typed `bidirectional` is *not* proof that it is a signal, as KEY_N_DOCK's
   IOVDD shows, so supply-name patterns still apply.
7. **Parse packages loosely.** From any of the three naming styles, take `family` + `pin_count`,
   plus pitch and body size when present. Do not demand a canonical name.

## 5. Recommendation

### 5.1 `TileDef` (spec.py): what is physically on the tile

```python
TileForm = Literal["chip", "module", "discrete", "socket", "stage"]
# chip     : one bare IC on the tile carrier (OPA2172, BME280)
# module   : a vendor module/board carrying its own core chip, regulator, crystal... (XIAO RP2040)
# discrete : one power or passive part (10 uH inductor, 0.1 ohm shunt)
# socket   : user-loaded positions (PT-Q4/S4/G4)
# stage    : an IC plus its required companions on the carrier (TPS5430 + diode + caps)

@dataclass(frozen=True)
class PartRef:
    manufacturer: str                 # canonical name from MANUFACTURERS ("Raspberry Pi", "Texas Instruments")
    mpn: str                          # base MPN without packing/reel suffix ("OPA2172", "102010428")
    package: str = ""                 # normalised "QFN-56-EP", "SOIC-8", "MODULE-14" (family-pins[-EP])
    pin_count: int = 0                # physical pins/pads of the part, incl. EP
    skus: Tuple[Tuple[str, str], ...] = ()  # (("LCSC", "C2040"), ("DigiKey", "...")), optional

class TileDef:  # new fields, all defaulted so existing tiles and saved projects still load
    form: TileForm = "chip"
    part: Optional[PartRef] = None    # the fitted part; None for socket tiles
    core_chip: str = ""               # base MPN of the main IC: "RP2040" on the XIAO tile; == part.mpn on chip tiles
    category: str = ""                # coarse: "mcu", "opamp", "adc", "sensor", "csa", "buck", "inductor", "shunt"
```

- `part_name` and `description` stay for display. `project_tile` records (ADR-003 §4b) should store
  the same `PartRef` on the ID chip, so that registered tiles match the same way catalog tiles do.
- The manufacturer table is a small `MANUFACTURERS: Dict[str, Tuple[str, ...]]` in `pin_maps.py`
  (canonical → aliases, lower case, with any `(…)` suffix and punctuation stripped). Seed it with the
  ~10 manufacturers the catalog uses plus common forms ("TI", "Raspberry Pi Ltd", "Seeed Studio",
  "Seeed Technology").

### 5.2 `TilePinMap` (pin_maps.py): how a design part reaches the tile

```python
@dataclass(frozen=True)
class PinFn:                      # existing fields kept
    ...
    core_pin: str = ""            # the core chip's own name for this function ("GPIO6"); module tiles only
    module_pin: str = ""          # the module's printed label ("D4")

class TilePinMap:                 # existing fields kept; `match` deprecated
    mpns: Tuple[str, ...] = ()            # base MPNs this tile serves as-is: fitted part + drop-in equivalents
                                           # (LM358 tile: "LM358", "LM2904"; OPA2172: "OPA2172", "OPA2171", "OPA2192")
    pad_maps: Tuple[Tuple[str, Tuple[Tuple[str, str], ...]], ...] = ()
                                           # package -> ((pin number, function), ...):
                                           # ("SOIC-8", (("1","OUT_A"), ("2","IN_NEG_A"), ("3","IN_POS_A"), ("4","V-"), ("8","V+")))
    absorbed: Tuple[str, ...] = ()        # module tiles: core-chip pins the module itself handles
                                           # (RP2040: "IOVDD", "DVDD", "VREG_*", "XIN", "XOUT", "QSPI_*", "USB_*", "TESTEN", ...)
```

- `mpns` replaces `match` and is compared by **token equality after normalisation** (upper case,
  orderable suffix stripped against the list, e.g. `OPA2172IDR` → `OPA2172`), never by substring.
  `match` is removed outright, because every deck in the repo still matches through `mpns` or `core_chip`.
- The `core_pin` + `module_pin` columns replace the mixed `gp4` / `d4` aliases. Aliases are then
  generated: `GPIO6`, `GP6`, `IO6` from `core_pin`, and `D4` from `module_pin`.

### 5.3 Matching order (`match_tile` returns a ranked result, not a bare id)

```python
@dataclass
class TileMatch:
    part_id: str
    level: Literal["EXACT", "EQUIVALENT", "CORE_SUBSTITUTE"]
    evidence: str            # "LCSC C2040", "MPN OPA2172IDR -> OPA2172", "value RP2040 = core_chip of XIAO"
    needs_confirm: bool      # True for CORE_SUBSTITUTE
```

1. **Gather facts** about the design part from the KiCad netlist, which `design_ir` reads today and
   drops: value, `libsource` part, footprint, description, and fields under any spelling
   (`MPN`/`Manufacturer Part Number`/`MFR Part #`, `Manufacturer`/`MFR`, `LCSC`/`LCSC Part`/`LCSC
   Part #`, `DigiKey`…), plus the per-pin types from `libparts`. Then infer `form` and `pin_count`:
   the netlist pin count; the footprint family and pin count from any of the three naming styles;
   `module`/`xiao`/`wroom`/`mini-1`/castellated in the footprint or library name; the description;
   and the designator `A`. SPICE decks have only the subcircuit name and port count, so they skip to
   step 3.
2. **EXACT**: a supplier SKU equals a tile `part.skus` entry, or the (manufacturer, MPN) / MPN equals
   the tile's fitted part. **EQUIVALENT**: the MPN or value token is in `mpns`, *and* the design form
   is the tile form or unknown. Both place the tile automatically.
3. **CORE_SUBSTITUTE**: the design part is (or looks like) a chip whose MPN equals a module tile's
   `core_chip`. This never places automatically. The part is skipped (section 6) with the reason "bare RP2040
   (56 pins); XIAO RP2040 module tile can substitute", and the wizard offers the swap. If the user
   accepts, pins map by `core_pin`, pins in `absorbed` are reported as "handled by the module", and
   anything left over stays virtual.
4. **Form gate**: a match with design form `chip` and tile form `module` (or the reverse) can never
   be EXACT or EQUIVALENT. The same goes for a design pin count that differs from every package in
   the tile's `pad_maps` when the form is `chip`.
5. Nothing found → `SKIPPED` with a warning (section 6). A user override can still reserve a blank tile.

### 5.4 Pin mapping order (`map_pins`)

1. **By name** after stripping a trailing `_<n>` when `<n>` is that pin's own number (`IOVDD_1` →
   `IOVDD`, `GPIO15_18` → `GPIO15`). Splitting slash-joined alternates (`GPIO4/UART2_TX`) is not
   done yet.
2. **By number** for pins the names did not explain, when the design footprint family + pin count
   matches a `pad_maps` entry. EDA tools trust numbers first, but Tessera's tables are generic
   pinouts, so here they fill gaps and flag disagreements (5.5).
3. **Positional** (SPICE decks), as today.
4. **Pool**: only pins that are not supply/ground by type (`power_in`, `power_out`), by name
   (`VDD*`, `VCC*`, `*VDD`, `VREG*`, `VBUS`, `VSYS`, `GND*`, `VSS*`, `AGND`, `DGND`, `EP`) or by being
   `no_connect`, and never on a CORE_SUBSTITUTE unless the user accepted it.

### 5.5 What the code does differently from the proposal above

- **A fourth level, `CORE`.** SPICE decks model the MCU tile as `.subckt rp2040` with a few ports, and
  they carry no footprint or description. A part named after a module tile's core chip, with an
  unknown form and no more pins than the module has pads, is placed automatically as `CORE`. A
  KiCad part with 57 pins named `RP2040` is still `CORE_SUBSTITUTE`, even without its footprint.
- **The pad map fills gaps; it doesn't overrule names.** The package tables in the catalog are
  hand-written generic pinouts, so pins first match by name (with the `_<n>` suffix stripped). Only
  pins the names leave unmatched take their function from the package's pin number. A named pin
  that disagrees with the table keeps its name, and the disagreement goes into the assignment notes.
- **Until the staged import (PR 2), a `CORE_SUBSTITUTE` part is `BLANK`, not `SKIPPED`.** Its
  reason names the module, and `MappedPart.substitute` holds the tile. Setting the part's class to
  TILE (Design tab, `POST /api/design/settings`) puts the module in its place. Pins then map by
  `core_pin`, and the module's `absorbed` pins are listed as handled on the module.
- Package and pin count are filled in only where the carrier fixes them (XIAO 14 pads, OPA4172
  SOIC-14, INA180 SOT-23-5, BME280 LGA-8, SHT40 DFN-4). The rest stay empty until the tile
  boards are drawn.

### 5.6 Catalog values (as coded; confirm each tile when its board is drawn)

| Tile | form | manufacturer / MPN (fitted) | core_chip | notes |
|---|---|---|---|---|
| RP2040_XIAO | module | Seeed Studio / 102010428 | RP2040 | 14 pads; fix the SDA/SCL `gp4`/`gp5` aliases (GPIO6/7) |
| ESP32C3_MINI | module | Espressif / ESP32-C3-MINI-1 (confirm which board) | ESP32-C3 | |
| BME280_I2C, SHT40_I2C | chip | Bosch BME280; Sensirion SHT40 | same | sensors on a carrier are still `chip`: the carrier is Tessera's, not a vendor breakout |
| MCP3202, ADS1115, OPA172, OPA2172, OPA4172, LM358, INA180 | chip | per part | same | `mpns` keeps today's equivalents (LM2904, OPA2171/2192, INA181/240 …) |
| TPS5430_BUCK | stage | TI / TPS5430 | TPS5430 | `carries` stays as is |
| INDUCTOR_10UH, SHUNT_100MOHM | discrete | (part to pick) | — | still matched by value (`primitive`) |
| PT_Q4 / S4 / G4, PASSIVE_RC_PAIR | socket | — | — | no part matching |

## 6. Import flow: read, confirm, make tiles, then Studio-ise

Roshan's proposal (2026-12-14) splits today's one-shot import into explicit stages. EDA tools work
the same way: the netlist is the source of truth, and the part-to-library binding is its own
reviewed step. Examples are CIS's Part Manager check and KiCad's "Update symbols from library".

### Today

`POST /api/design/import` parses the file *and* runs `map_design` in one call. The wizard opens
straight onto the classified table (TILE / PASSIVE / BLANK …), with **Simulate as-is**, **Place on
board** and **Open Design view**. Parts without a tile become `BLANK`. `partitioner.PLACEABLE` and
the placer give each one a bay, which is how KEY_N_DOCK ended up with 65 blank tiles eating the board.

### Proposed stages

| Stage | What it does | API | Wizard / Design view |
|---|---|---|---|
| 1. Read | Parse only: parts with value, footprint, MPN / manufacturer / SKU fields, pin names, numbers and types, nets, and parse issues (missing includes, unconnected pins, duplicate refs). **No tile matching, no classes.** | `POST /api/design/import` returns the IR view only; `design.stage = "read"` | Netlist review: a parts table (ref, value, footprint, MPN, pin count), a nets table, issues. **Simulate as-is** stays here, since it is part of checking the netlist. |
| 2. Confirm | The user says the netlist is correct. | new `POST /api/design/confirm` (undoable, `design` domain); `stage = "confirmed"` | "Netlist is correct" button. Re-importing goes back to stage 1. |
| 3. Make tiles | Ranked matcher (section 5.3) and pin assignment (5.4) per part. Passives, instruments, absorbed and sim-only parts are classed as today. **A part with no tile gets a warning and is skipped** (new class `SKIPPED`), with its reason and any CORE_SUBSTITUTE hint. | new `POST /api/design/tiles` (runs `map_design`; undoable); `stage = "tiled"`. `POST /api/design/settings` overrides still work here, plus "accept substitute" and "reserve a blank tile" per part. | Tile-making report: matched (level + evidence), skipped (warning list), substitutes to accept. |
| 4. Studio-ise | Split into Sub-CCTs, place, route, evaluate, recombine: the existing pipeline. | existing `partition` / `place` / `evaluate` / `recombine`; each refuses with a structured error (`code: design_not_tiled`) until stage 3 has run | **Place on board** and the Design view unlock after stage 3. |

### What changes

- **`BLANK` stops being the default.** A part with no tile becomes `SKIPPED`: it gets no bay and
  appears in the import report as a warning. "Reserve a blank tile" becomes a per-part override for
  someone who means to build a custom tile. That fixes KEY_N_DOCK gap 6 (connectors and headers
  eating bays) as a side effect.
- **Skipped parts still exist in simulation.** The whole-design deck keeps them, so Simulate as-is
  and the recombine reference are unchanged. On the board they are missing, so a Sub-CCT that
  touches a skipped part shows it as "not on the board" (as blank tiles are reported today), and its
  Δ audit rows carry that flag rather than a silent FAIL.
- The wizard becomes three panes (Read → Make tiles → Studio-ise) instead of one, and the Design view
  shows which stage the design is at.
- Saved workspaces from before this change load as `stage = "tiled"`, so nothing is lost. The
  frontend fixtures and the user guide's import section need regenerating.
- SPICE decks follow the same stages. Their stage 1 is the deck view and Simulate as-is, exactly as
  today.

### Build order (approved 2026-12-14: steps 1-3 are PR 130, step 4 is the follow-up PR)

1. `design_ir` keeps fields, description, `libsource` and pin types (stage 1 needs them to show).
2. Schema and catalog data (5.1, 5.2), plus the XIAO SDA/SCL alias fix.
3. Ranked matcher, form gate and pin-assignment fixes (5.3, 5.4), with the KEY_N_DOCK U101 regression test.
4. Staged import: `stage` on the workspace, the `confirm` and `tiles` endpoints, the `SKIPPED` class,
   Studio-ise refusals, the wizard panes, fixtures and the user guide.

Steps 1-3 are backend only and can be one PR. Step 4 touches the daemon, the web UI and the docs,
and is a second PR based on `main` after the first merges.

**Built as specified, with these differences (step 4):** `POST /api/design/confirm` takes
`confirmed: false` to go back to the netlist check (tiles, placement and Sub-CCTs are dropped,
undo restores them), and `/api/design/import` takes `make_tiles: true` so scripts and tests can do
all three steps in one call. Changing part classes in the netlist-check stage is allowed; it takes
effect when tiles are made. The dual-fan reference reserves blank tiles for its five parts with no
tile, so its published two-Sub-CCT results still hold; left as SKIPPED it fits one 24-bay board.

### Not in scope

Don't build a full parts database or call Octopart/LCSC from Studio. The catalog
has 18 tiles, and the identifiers only need to be *read* from designs and *compared*. Don't treat
KiCad pin types as reliable on their own.

## Sources

- KiCad: [database & HTTP libraries][kicad-dbl], [pin types (pin_type.h)][kicad-pintype],
  [KLC S4.4 pin types][klc-s44], [pin alternates (SCH_PIN::ALT)][kicad-alt],
  [SOM multifunction pins thread][kicad-som], [KLC F2.1 footprint naming][klc-f21],
  [RF_Module footprints][kicad-rfmod], [Sim.* fields (sim_model.h)][kicad-sim],
  [Eagle format as imported by KiCad][kicad-eagle]
- Altium: [DbLib][altium-dblib], [Part Choices / supply chain][altium-pc], [Model Map][altium-map],
  [schematic pin types][altium-pin], [component types][altium-ctype], [IPC-7351B compliance][altium-ipc]
- OrCAD CIS: [EMA, component library management in OrCAD X][ema-cis]
- Horizon EDA: [pool elements][horizon]
- Octopart / Nexar: [API v4 reference][octopart-ref]
- Ultra Librarian: [standards][ul-std]
- JLCPCB / LCSC: [KiCad BOM guide][jlc-bom], [ESP32-WROOM part page][jlc-esp], [assembly FAQ][jlc-faq]
- InvenTree: [purchasing: parts, manufacturer parts, supplier parts][inventree]
- IPC-7351 naming: [pcb-3d.com][ipc-names]
- Reference designators: [Wikipedia][refdes]
- XIAO RP2040 pin map: [Apache NuttX board page][nuttx-xiao]
- KEY_N_DOCK netlist (read-only): `hardware/dev_board/fab/key_n_dock_dev.net`, U101

[kicad-dbl]: https://docs.kicad.org/master/en/eeschema/eeschema_advanced.html
[kicad-pintype]: https://docs.kicad.org/doxygen/pin__type_8h_source.html
[klc-s44]: https://klc.kicad.org/symbol/s4/s4.4.html
[kicad-alt]: https://docs.kicad.org/doxygen/structSCH__PIN_1_1ALT.html
[kicad-som]: https://forum.kicad.info/t/symbols-with-multifunction-pins-for-som-and-related-symbols/70297
[klc-f21]: https://klc.kicad.org/footprint/f2/f2.1.html
[kicad-rfmod]: https://kicad.github.io/footprints/RF_Module
[kicad-sim]: https://docs.kicad.org/doxygen/sim__model_8h_source.html
[kicad-eagle]: https://dev-docs.kicad.org/en/import-formats/eagle/index.html
[altium-dblib]: https://www.altium.com/documentation/altium-designer/creating-defining-database-library
[altium-pc]: https://altium.com/documentation/altium-designer/adding-supply-chain-information-to-component?version=19
[altium-map]: https://altium.com/documentation/altium-designer/sch-dlg-implementationmapformmodel-map-ad
[altium-pin]: https://www.altium.com/documentation/altium-circuitmaker/schematic-pin?version=7.2
[altium-ctype]: https://www.altium.com/documentation/altium-nexus/pcb-component-properties
[altium-ipc]: https://techdocs.altium.com/display/ADOH1/IPC-7351B+Compliance
[ema-cis]: https://www.ema-eda.com/wp-content/uploads/2024/11/Component-Library-Management-in-OrCAD-X-How-to-Setup-Your-Designs-for-Success.pdf
[horizon]: https://docs.horizon-eda.org/en/latest/pool-elements.html
[octopart-ref]: https://octopart.com/api/v4/reference
[ul-std]: https://ultralibrarian.com/about/standards
[jlc-bom]: https://jlcpcb.com/help/article/81-How-to-generate-the-BOM-and-Centroid-file-from-KiCAD
[jlc-esp]: https://jlcpcb.com/partdetail/EspressifSystems-ESP32_WROOM_32N8/C529582
[jlc-faq]: https://jlcpcb.com/help/article/PCB-Assembly-FAQs
[inventree]: https://docs.inventree.org/en/stable/purchasing/
[ipc-names]: https://www.pcb-3d.com/wordpress/tutorials/ipc-7351b-naming-convention-for-surface-mount-device-3d-models-and-footprints/
[refdes]: https://en.wikipedia.org/wiki/Reference_designator
[nuttx-xiao]: https://nuttx.apache.org/docs/latest/platforms/arm/rp2040/boards/seeed-xiao-rp2040/index.html
