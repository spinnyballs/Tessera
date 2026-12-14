/**
 * Real responses from the simulated BenchBackend, captured by
 * `python studio/web/scripts/capture_fixtures.py` (CI checks they still match the backend).
 * Each getter returns a fresh deep copy, so a test can change one without leaking into the next.
 */
import type { BoardStateSnapshot, CatalogResponse } from '../types/bench'
import type { DesignView } from '../types/design'
import catalogJson from './fixtures/catalog.json'
import stateEmpty from './fixtures/state-empty.json'
import stateErcFault from './fixtures/state-erc-fault.json'
import stateReady from './fixtures/state-ready.json'
import stateEnergized from './fixtures/state-energized.json'
import stateEstop from './fixtures/state-estop.json'
import designRead from './fixtures/design-read.json'
import designTiles from './fixtures/design-tiles.json'
import designImported from './fixtures/design-imported.json'
import designPartitioned from './fixtures/design-partitioned.json'
import designMismatch from './fixtures/design-mismatch.json'
import stateForceSense from './fixtures/state-force-sense.json'

const copy = <T>(v: unknown): T => structuredClone(v) as T

export const fx = {
  /** 24-bay `tessera-24` profile (9D / 9A / 6P). */
  catalog: () => copy<CatalogResponse>(catalogJson),
  /** Nothing seated. */
  empty: () => copy<BoardStateSnapshot>(stateEmpty),
  /** `erc_fault_demo` preset: routed, 10 ERC errors, Energize must stay blocked. */
  ercFault: () => copy<BoardStateSnapshot>(stateErcFault),
  /** `opamp_feedback_lab` preset: routed, ERC clean, ready to energize. */
  ready: () => copy<BoardStateSnapshot>(stateReady),
  /** DMM/SMU feeding two PT-S4 reference legs over the matrix: V3V3 on 2 paths, FORCE_SENSE_SHARED warning. */
  forceSense: () => copy<BoardStateSnapshot>(stateForceSense),
  /** Same bench, rails live. */
  energized: () => copy<BoardStateSnapshot>(stateEnergized),
  /** Same bench after an E-STOP. */
  estop: () => copy<BoardStateSnapshot>(stateEstop),
  /** sensor_node.net (KiCad) just read: stage 'read', netlist only, no tiles. */
  designRead: () => copy<DesignView>(designRead),
  /** Same board after Netlist is correct + Make tiles: XU1 (bare RP2040, XIAO substitute) and XU4 (flash) SKIPPED. */
  designTiles: () => copy<DesignView>(designTiles),
  /** dual_fan_demo.cir imported with tiles made: no split yet, project tiles XINA/XTIA planned. */
  designImported: () => copy<DesignView>(designImported),
  /** Same design split into S1/S2. */
  designPartitioned: () => copy<DesignView>(designPartitioned),
  /** XINA registered with RG = 330 Ω (design: 150 Ω): its loop check fails. */
  designMismatch: () => copy<DesignView>(designMismatch),
}
