# Concept: a rack-style electronic design library

- **Status:** Idea only (2026-12-14). Not scheduled, not decided. A possible long-term fork of Tessera.
- **First target stays the desk bench:** three Rev-1 modules on a backplane ([ADR-004](../ADR-004-24-bay-board-build.md),
  `tessera-24-modular`, #83), then the P2 MCP bench (#16-19) and the P3 tile robot (#20-23). Nothing here changes that plan.
- **Origin:** Roshan's question about linking the backplane to the modules by ribbon cable, and his follow-up
  that without the robot side the same parts could form a server-rack "electronic design library".

## The idea

Take the tile robot out. Instead of one bench where tiles are swapped in and out, build a rack of **sleds**. Each sled
is a Tessera board with its circuits already built up from tiles and left seated. The rack becomes a library of real,
powered-down circuits that people or agents call up remotely: pick an entry, the fabric routes it, the bench checks it,
powers it and measures it, and the results come back with the twin's prediction next to them.

It sits between two things that already exist. Remote labs such as VISIR share one relay-matrix rig among many users,
but only with fixed, pre-wired component sets. Hardware-in-the-loop test farms keep many real boards racked and
scheduled, but each board is one fixed design. A Tessera rack would keep many circuits seated and reconfigurable,
and add the twin, ERC and the import pipeline in front of them.

## Sled form factor

- **One sled is roughly today's 24-bay build.** A 19-inch rack has about 450 mm between the rails. Three modules at
  the concept render's 128 mm pitch take about 384 mm, so the ADR-004 build (three modules and a backplane) fits across one
  sled. A rack holds many such sleds, so "more bays" becomes "more sleds", and the 48-96 bay goal of ADR-002 is two to four sleds.
- **Height is set by the tallest tile.** Tiles stand on the bays and project tiles (IC plus preset cell or blade,
  ADR-003) are taller still. Expect a few rack units (RU) per sled; the real number waits on tile heights from #11/#12.
  "RU" is used here so it does not clash with the 2U/3U tile widths.
- **Ribbon inside a sled is fine for lanes and control, not power.** An IDC header can sit anywhere on a module, so two
  headers per module also solve the ~124 mm shroud width problem of a 2x46 box header on a 120 mm module edge (see
  the board concept render). A 10-15 cm ribbon adds roughly 5-8 pF to lanes that already idle around 160 pF. Use
  ground-signal-ground wire order to keep analog lanes from coupling. Power and relay buses stay off ribbon: 28 AWG
  is good for about 1 A per wire, so each module gets its own power cable and connector (Mini-Fit class or screw terminals).
- **Each sled is self-contained:** its own per-module RP2040s and FPGAs (as ADR-004 already plans), its own power entry
  and eFuses, its own host link (USB or Ethernet) to a rack controller, and its own golden reference resistor and self-test.

## Links between sleds

Passive global lanes do not scale past one sled. ADR-004 already shows one lane set idling at about 322 pF at 48 bays
and 640 pF at 96 bays, and cross-module loops are the weak spot (about 43 % op-amp overshoot against 22 % for local
loops). Between sleds, use three kinds of link instead:

| Link | Carries | Notes |
| --- | --- | --- |
| **Digital** (USB/Ethernet per sled, plus differential pairs for DUT signals) | Control, data, DUT digital buses | Each sled is a node, not part of one big fabric. |
| **Buffered analog trunk** | One-way signals with a clear driver: a stage output feeding the next stage, an AWG feed | A buffer has a direction, so a feedback loop can never cross it. This extends ADR-003's loop-local rule to "loops stay inside one sled". |
| **Switched instrument trunk** | Scope, DMM and AWG from a shared instrument sled | Low-capacitance relays, measurement only, each path calibrated like the golden resistor today. VISIR's "concealed nodes only sources can reach" is this idea. |

Power is never shared through signal links: a rack supply feeds each sled through its own connector and fuse, and a
hard-wired rack E-stop loops through every sled's `SAFE_TRISTATE_N` chain.

## The library model

- **Circuits stay seated; the fabric selects.** Without a robot, a library entry is a set of tiles that stays in
  place. Running an entry means routing it, not building it. That favours many sleds with circuits left built over
  frequent rebuilding.
- **An entry** is: sled, bays, the project tiles in them (ADR-003 project tile records), the routing preset, the
  twin's prediction, and a golden measurement taken when the entry was registered.
- **ID chips are the catalog.** Every tile, cell and blade already carries an `AT21CS01` ID EEPROM (ADR-003). The rack
  controller reads every sled at start-up and rebuilds the inventory from the chips, so the catalog cannot drift
  from what is physically seated. Before ENERGIZE, the existing check (read the ID chip, measure the combination)
  runs as it does on the desk bench.
- **Health over time.** Each run re-measures the entry's paths, and a drifting resistance retires a tile or bay before it
  fails (the Pickering BIRST lesson in the similar-projects survey).
- **Re-stocking is manual.** A person swaps tiles to add or change entries, then registers them. A robot could come back
  later as a "librarian", but the library works without one.

## Scheduling, leases and the MCP

In a rack, the P2 pieces stop being add-ons and become the core:

- **Leases.** A user or agent leases an entry (or a whole sled, or an instrument) for a time window. Entries on
  different sleds run in parallel; entries that share a sled's lanes or instruments queue. VISIR time-shares one rig
  among up to 16 users this way.
- **Allow-lists per session** (#17/#18). ERC checks physics; a lease adds intent: which entries, rails, limits and
  instruments this session may use. The hardware supervisor (#17) still enforces limits per sled, independent of the
  scheduler.
- **MCP tools** (#18) grow library verbs next to the bench ones: list entries, lease, run with stimulus, fetch
  results, release. Every agent run is logged in an attempt ledger and must be rehearsed in the twin first, as the
  survey recommends for #18/#19.
- **Run-engine semantics.** Long and queued runs need pause, suspend and halt states (the Bluesky lesson, #67).
- **Instrument drivers** (#16) are shared resources with their own leases; an Analog Discovery-class instrument per
  sled is a cheap way to avoid queuing on one shared scope.

## Prior art (from [the similar-projects survey](../research/similar-projects.md))

- **VISIR remote lab (§3.1):** stacked component boards with a small MCU each, shared and concealed nodes, allow-lists
  checked before any relay closes, one rig shared by many users. The closest existing shape, minus reconfigurable
  circuits and a twin.
- **NI ELVIS / Analog Discovery (§3.3):** instruments and board as one product with one software stack.
- **Pickering ATE matrices and BIRST (§5.1):** rack-mounted switching with built-in path tests and condition-based
  maintenance.
- **LoopHIL and JARVIS (§6):** agents do better with real hardware in the loop but must be made to prove their claims.
- **Bluesky (§7.2):** queued, interruptible runs on shared equipment.

## What keeps the door open now (cheap, no change of plan)

These are already planned or nearly free in the ADR-004 build, and they are what a rack would need later:

1. Keep a small MCU and a slot ID per module (ADR-004), and give each sled a host link of its own rather than one
   shared USB hub.
2. In the #83 connector pin plan, keep a ground next to each analog lane and keep power on its own pins, so a ribbon
   or cable variant of the backplane stays possible.
3. Keep bay count, lanes and instrument taps as board-profile parameters (ADR-002), so "a rack of N sleds" is a
   profile of profiles, not new code.
4. Store the project tile record and the golden measurement with every registered project tile, so entries can be
   reused without re-characterising them.

## Open questions

- Sled height and airflow once tile heights are known (#11/#12).
- Which signals need to cross sleds at all for real designs (check against the dual-fan demo and KEY_N_DOCK imports).
- Buffer choice for analog trunks: bandwidth, offset and how the twin models them.
- Whether the rack controller is a separate computer or one of the sleds.
- Remote access and authentication, which the audit's Gate 1 (auth token) already starts.
