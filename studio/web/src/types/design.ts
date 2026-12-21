/** Imported-design pipeline types (ADR-002, issues #44-#48), mirroring the daemon's JSON. */

export type PartClass = 'TILE' | 'PASSIVE' | 'ABSORBED' | 'PARASITIC' | 'SOURCE' | 'OFFBOARD' | 'SKIPPED' | 'BLANK' | 'SIM_ONLY' | 'SUPPLY'

export const PART_CLASSES: PartClass[] = [
  'TILE',
  'PASSIVE',
  'ABSORBED',
  'PARASITIC',
  'SOURCE',
  'OFFBOARD',
  'SKIPPED',
  'BLANK',
  'SIM_ONLY',
  'SUPPLY',
]

export const PART_CLASS_INFO: Record<PartClass, { label: string; hint: string }> = {
  TILE: { label: 'Tile', hint: 'A catalog tile; pins wired through its pin map' },
  PASSIVE: { label: 'Passive', hint: 'R or C on an RC bank (decade values) or a passive pair tile' },
  ABSORBED: { label: 'On tile', hint: "Already on a tile's carrier board (buck diode, input/output caps, FB divider)" },
  PARASITIC: { label: 'Parasitic', hint: 'ESR, DCR, 0 V ammeter or stray C: simulation keeps it, no hardware' },
  SOURCE: { label: 'Instrument', hint: 'An AWG, SMU or the bench supply stands in for this source' },
  OFFBOARD: { label: 'Off-board', hint: 'Sensor or load model; an instrument stands in on the bench' },
  SKIPPED: { label: 'Skipped', hint: 'No tile in the library: stays in simulation, not on the board (set Blank tile to reserve a bay)' },
  BLANK: { label: 'Blank tile', hint: 'Real part with no tile yet: a bay is reserved for a blank tile (P1.2)' },
  SIM_ONLY: { label: 'Sim only', hint: 'Behavioural model, test fixture or stimulus: simulation only' },
  SUPPLY: { label: 'Supply', hint: 'Rail conditioning; the bay rails supply it on the bench' },
}

export interface ImportIssue {
  severity: 'error' | 'warning' | 'info'
  message: string
  where: string
}

export interface PinAssignment {
  part_id: string
  functions: Array<string | null>
  method: string
  virtual: string[]
  notes: string[]
}

export interface MappedPart {
  ref: string
  cls: PartClass
  kind: string
  label: string
  nodes: string[]
  pins: string[]
  top_ref: string
  tile: string | null
  assignment: PinAssignment | null
  zone: 'DIGITAL' | 'ANALOG' | 'POWER' | null
  value: number | null
  absorbed_by: string | null
  instrument: string | null
  reason: string
  override: boolean
  directions: string[]
  /** How the tile was found (part-identity matcher); null for parts that are not tiles. */
  match?: TileMatch | null
  /** A module tile built around this bare chip: set the part to Tile to use it (needs your OK). */
  substitute?: string | null
}

export type MatchLevel = 'EXACT' | 'EQUIVALENT' | 'CORE' | 'CORE_SUBSTITUTE'

export interface TileMatch {
  part_id: string
  level: MatchLevel
  evidence: string
  needs_confirm: boolean
}

export interface ENet {
  name: string
  members: string[]
  kind: 'ground' | 'rail' | 'power' | 'signal' | 'virtual'
  voltage: number | null
  pins: Array<[string, number]>
}

export interface DesignSummary {
  title: string
  source_kind: 'spice' | 'kicad'
  files: string[]
  top_level_parts: number
  subckts: number
  models: number
  params: number
  nets: number
  analyses: string[]
  meas: number
  element_kinds: Record<string, number>
  errors: number
  warnings: number
}

export interface PlacementNet {
  name: string
  endpoints: Array<[string, string | number]>
  net_class: string
  est_current_ma: number
  max_voltage_v: number
  min_voltage_v: number
  design_net: string
}

export interface Placement {
  profile: string
  parts: string[]
  tiles: Record<string, string>
  spans: Record<string, string>
  sites: Record<
    string,
    {
      type: string
      bay?: string
      channel?: number
      rc?: string
      pins?: number[]
      part_id?: string
      zone?: string
      group?: string
      layer?: number
      position?: number
      jumper?: string
    }
  >
  rails: Record<string, Record<string, number>>
  nets: PlacementNet[]
  taps: Array<{ net: string; role: string; instrument: string | null; sim_only: boolean; reason: string }>
  unplaced: Array<{ ref: string; reason: string }>
  sim_links: Array<{ ref?: string; net?: string; reason: string }>
  issues: ImportIssue[]
  /** ADR-003 project tiles in this placement, by loop group. */
  project_tiles?: Record<
    string,
    {
      part_id: string
      bay: string
      status: 'planned' | 'registered'
      pins: Record<string, number>
      amps: string[]
      passives: string[]
      base_tile: string
      board: string
      topology: string
    }
  >
}

/** A net where a Sub-CCT meets another one (ADR-002 §5, #45). */
export interface BoundaryPortInfo {
  net: string
  /** drive: replayed into this Sub-CCT; observe: measured out of it; bidir: a bus that cannot be replayed */
  direction: 'drive' | 'observe' | 'bidir'
  /** coupling: the far end of a stray coupling capacitor, replayed in simulation only (never an instrument) */
  kind: 'signal' | 'power' | 'virtual' | 'bus' | 'rail' | 'coupling'
  weight: number
  from: number[]
  to: number[]
  tap: string | null
  sim_only: boolean
  /** the model (off-board part or coupling capacitor) whose net this port replays */
  model?: string
}

export interface SubCctInfo {
  index: number
  name: string
  refs: string[]
  attached: string[]
  bays: Record<string, number>
  ports: BoundaryPortInfo[]
  fits: boolean
  unplaced: Array<{ ref: string; reason: string }>
  upstream: number[]
  routing: { success: boolean; failed: Array<[string, string]>; routed: number } | null
  erc: { passed: boolean; errors: unknown[]; warnings: unknown[] } | null
}

export interface PartitionInfo {
  format: 'tessera.partition'
  profile: string
  method: 'auto' | 'manual'
  summary: {
    profile: string
    method: string
    subccts: number
    boundary_nets: number
    ports: number
    sim_only_ports: number
    loops: number
    cost: number
    feasible: boolean
    verified: boolean
  }
  subccts: SubCctInfo[]
  assign: Record<string, number>
  cut_nets: Array<{ net: string; weight: number; subccts: number[]; kind: string; bus: boolean }>
  loops: Array<{ refs: string[]; kept: boolean; subccts: number[] }>
  cost: number
  feasible: boolean
  verified: boolean
  budget: Record<string, number>
  issues: ImportIssue[]
}

/** Import stages: the netlist is read, the user confirms it, then tiles are made (Studio-ise needs 'tiled'). */
export type DesignStage = 'read' | 'confirmed' | 'tiled'

/** One top-level part as read from the netlist (before any tile matching). */
export interface NetlistPart {
  ref: string
  kind: string
  value: string
  model: string | null
  footprint: string
  lib_part: string
  description: string
  mpn: string
  manufacturer: string
  skus: Array<[string, string]>
  pins: number
  pin_names: string[]
  nodes: string[]
}

export interface NetlistNet {
  name: string
  ground: boolean
  /** "ref.pin" members */
  pins: string[]
}

export interface DesignView {
  name: string
  /** Import stage; designs saved before the stages existed come back as 'tiled'. */
  stage: DesignStage
  summary: DesignSummary
  report: ImportIssue[]
  /** The netlist as parsed (import stage 1). */
  netlist: { parts: NetlistPart[]; nets: NetlistNet[] }
  /** Parts matched to tiles: null until the tiles are made. */
  map: {
    summary: { parts: number; classes: Record<PartClass, number>; tiles: Record<string, number>; nets: Record<string, number> }
    parts: MappedPart[]
    nets: ENet[]
    issues: ImportIssue[]
  } | null
  overrides: Record<string, string>
  rail_voltages: Record<string, number>
  placement: Placement | null
  partition: PartitionInfo | null
  /** Last Sub-CCT evaluation (stage 5), kept in the project until the design is split again. */
  evaluation?: EvaluationInfo | null
  /** Last recombined run (stage 6). */
  recombination?: RecombinationInfo | null
  /** ADR-003 §4b: loop ICs that need a project tile, their build sheet and registration. */
  project_tiles?: ProjectTilesView
  /** The Δ audit's ripple band filter, kept with the design. */
  band?: BandSettings
  /** PP/RMS .meas rows the band filter can apply to. */
  band_rows?: string[]
}

/** A ripple band in Hz: high-pass corner f_lo (null = DC), low-pass corner f_hi (null = no limit). */
export interface BandSpec {
  f_lo: number | null
  f_hi: number | null
}

/** One band for every PP/RMS row, plus per-row overrides (both corners null = full band for that row). */
export interface BandSettings {
  default: BandSpec
  rows: Record<string, BandSpec>
}

export interface ProjectTilePart {
  ref: string
  kind: string
  value: number | null
  tolerance: number
  layer: number
  between?: string[]
  label?: string
}

export interface ProjectTileGain {
  from: string
  to: string
  gain: number
  tol: number
  via_test_r?: boolean
}

export interface ProjectTileRecord {
  id: string
  group: string
  base_tile: string
  header_class: string
  board: 'preset_cell' | 'blade'
  topology: string
  parts: ProjectTilePart[]
  pins: Record<string, { net: string; role: string; name: string; label?: string }>
  height_mm: number
  footprint_u: number
  expected: ProjectTileGain[]
  registered_at: string
  design: string
  supersedes: string | null
  note: string
}

export interface ProjectTileGroup {
  group: string
  planned_id: string
  amps: string[]
  base_tile: string | null
  base_tile_name: string | null
  header_class: string
  board: 'preset_cell' | 'blade'
  topology: string
  topology_name: string
  parts: ProjectTilePart[]
  pins: Record<string, { net: string; role: string; name: string; label?: string }>
  internal_nets: string[]
  height_mm: number
  expected: ProjectTileGain[]
  feasible: boolean
  reason: string
  /** planned: not registered yet · ok: registered and matches the design · mismatch: registered but its check fails */
  status: 'planned' | 'ok' | 'mismatch' | 'unavailable'
  record: ProjectTileRecord | null
  check: {
    ok: boolean
    problems: string[]
    gains: Array<{ from: string; to: string; design: number; measured: number; error: number; tol: number; ok: boolean }>
  } | null
}

export interface ProjectTilesView {
  enabled: boolean
  groups: ProjectTileGroup[]
  records: ProjectTileRecord[]
}

/** The whole design rebuilt from its Sub-CCTs, each on its own routed board (ADR-002 §8, #48). */
export interface RecombinationInfo {
  format: 'tessera.recombination'
  profile: string
  subccts: number[]
  boundary_nets: string[]
  /** nets wired only so a stray coupling capacitor sees both ends (simulation only, no cable) */
  coupling_nets?: string[]
  ports: Record<string, Record<string, string>>
  rows: Array<{
    id: string
    label: string
    whole: number | null
    recombined: number | null
    delta_pct: number | null
    verdict: EvalVerdict
    verdict_range?: [EvalVerdict, EvalVerdict]
    nominal_verdict?: EvalVerdict
    uncertainty?: Uncertainty
    note?: string
    band?: BandSpec | null
    raw?: { whole: number | null; recombined: number | null }
    spike?: SpikeFlag
  }>
  dropped: string[]
  band?: BandSettings | null
  decision_rule?: DecisionRule
  uncertainty?: UncertaintySources
  verdict: EvalVerdict
  verdict_range?: [EvalVerdict, EvalVerdict]
  analyses: string[]
  elapsed_s: number
  recombined_s: number
  whole_s: number | null
}

export type EvalVerdict = 'PASS' | 'WARN' | 'FAIL' | 'INCONCLUSIVE' | 'N/A'

/** One source in a row's uncertainty budget (percentage points of Δ). */
export interface UncertaintyComponent {
  /** cut, switch_r, solver or spike */
  source: string
  half_width_pct: number
  /** standard uncertainty */
  u_pct: number
  distribution: string
  basis: string
  /** switch_r from corner runs: what the linear estimate alone would have said */
  estimate_half_width_pct?: number
}

/** A row's uncertainty (ADR-005): U = k · u_c, the guard band of the decision rule. */
export interface Uncertainty {
  U_pct: number
  u_c_pct: number
  k: number
  components: UncertaintyComponent[]
  /** sources that apply but could not be estimated (e.g. "cut" with no isolated run) */
  missing?: string[]
}

/** The rule the daemon used for every verdict, stated with the report. */
export interface DecisionRule {
  name: string
  k: number
  pass_pct: number
  warn_pct: number
  text: string
}

/** Where a Sub-CCT's or recombination's uncertainty comes from. */
export interface UncertaintySources {
  switch: { frac: number; switch: string; basis: string } | null
  reltol: number
  corners?: string[]
}

/**
 * One scorecard row: a kept .meas, the waveform a Sub-CCT hands on (Δ = RMS error, % of swing), a
 * switch current over its rating, or a run (isolated or board) that did not finish (always FAIL).
 */
export interface EvalRow {
  id: string
  label: string
  kind: 'meas' | 'port' | 'stress' | 'run'
  unit?: string
  whole: number | null
  isolated: number | null
  matrix: number | null
  iso_delta_pct: number | null
  delta_pct: number | null
  verdict: EvalVerdict
  /** INCONCLUSIVE rows: the verdicts the true Δ may lie between */
  verdict_range?: [EvalVerdict, EvalVerdict]
  /** what the bare 2 % / 10 % band says, ignoring the uncertainty */
  nominal_verdict?: EvalVerdict
  uncertainty?: Uncertainty
  /** opt-in switch corners: the board run again at typical and hot R_on */
  corners?: Record<string, { value: number | null; delta_pct: number | null }>
  note?: string
  /** Scored through this band (null: full band); ngspice's own values are under ``raw``. */
  band?: BandSpec | null
  raw?: { whole: number | null; isolated: number | null; matrix: number | null }
  /** A fast spike the board model cannot be trusted with: check it on the real board. */
  spike?: SpikeFlag
}

/** A PP row whose full-band value is well above its value below ``limit_hz`` (a nanosecond event). */
export interface SpikeFlag {
  run: string
  /** when (s) and how wide (s) */
  t: number
  width_s: number
  full_band: number
  at_limit: number
  limit_hz: number
  unit?: string
}

export interface EvalPort {
  net: string
  direction: 'drive' | 'observe' | 'bidir'
  kind: string
  tap: string | null
  sim_only: boolean
  replay?: 'missing' | { points: number; model?: string }
  load?: {
    model: 'rc' | 'current' | 'none'
    R?: number | null
    Rs?: number | null
    Cs?: number | null
    C?: number | null
    I0?: number
    fit_nrmse?: number
    points?: number
    note?: string
  }
}

export interface SubCctEvaluation {
  index: number
  name: string
  verdict: EvalVerdict
  verdict_range?: [EvalVerdict, EvalVerdict]
  uncertainty?: UncertaintySources
  rows: EvalRow[]
  ports: EvalPort[]
  notes: string[]
  runs: Record<string, { ok: boolean; elapsed_s?: number; error?: string; meas_kept?: string[]; dropped?: string[] }>
}

/** Sub-CCT by Sub-CCT replay against the whole design (ADR-002 §7, #47). */
export interface EvaluationInfo {
  format: 'tessera.evaluation'
  profile: string
  bands: { pass_pct: number; warn_pct: number }
  decision_rule?: DecisionRule
  /** the board decks were also run at the switch corners */
  corners?: boolean
  whole: { elapsed_s: number; measurements: Record<string, number | null>; ngspice?: string }
  /** The band filter the PP/RMS rows were scored through (null: full band, ngspice's own values). */
  band?: BandSettings | null
  analyses: string[]
  subccts: SubCctEvaluation[]
  /** Sub-CCTs a partial run left out; the overall verdict counts them as unknown (never a PASS). */
  not_evaluated?: string[]
  verdict: EvalVerdict
  verdict_range?: [EvalVerdict, EvalVerdict]
  elapsed_s: number
}

export interface DesignPlaceResponse {
  placement: Placement
  routing?: { success: boolean; failed: Array<[string, string]>; routed: number }
  erc?: { passed: boolean; errors: unknown[]; warnings: unknown[] }
  state: import('./bench').BoardStateSnapshot
  design: DesignView
}

/** A SPICE deck for one Sub-CCT: its parts, boundary sources and (matrix mode) the routed board. */
export interface SubCctDeckInfo {
  name: string
  subcct: number
  mode: 'matrix' | 'ideal'
  text: string
  probe: Record<string, string>
  sources: Array<{ net: string; node: string; source: string; tap: string | null; kind: string }>
  loads: Array<{ net: string; node: string; lines: string[] }>
  dropped: string[]
  meas: string[]
  routing: { success: boolean; failed: Array<[string, string]>; routed: number } | null
  erc: { passed: boolean; errors: unknown[]; warnings: unknown[] } | null
}

export interface SubCctLoadResponse {
  placement: Placement
  routing?: { success: boolean; failed: Array<[string, string]>; routed: number }
  erc?: { passed: boolean; errors: unknown[]; warnings: unknown[] }
  state: import('./bench').BoardStateSnapshot
  design: DesignView
}
