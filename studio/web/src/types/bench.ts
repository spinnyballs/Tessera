export type BackendMode = 'SIMULATED' | 'HYBRID' | 'HARDWARE'
export type ZoneType = 'DIGITAL' | 'ANALOG' | 'POWER'
export type EventSeverity = 'INFO' | 'WARN' | 'ERC_BLOCK' | 'SOA_TRIP' | 'ESTOP' | 'SIM' | 'ERROR'
export type ScopeMode = 'opamp_parasitics' | 'i2c' | 'psrr_replay' | 'cosim'
export type EndpointTuple = [string, number | string]

export interface PinDef {
  pin_num: number
  name: string
  role: string
  max_v: number
  min_v: number
  est_current_ma: number
  notes?: string
  allowed_roles: string[]
  /** Label stored with the tile itself (a project tile's ID chip). Display only. */
  label?: string
}

export interface TileDef {
  part_id: string
  tile_type: string
  part_name: string
  preferred_zone: ZoneType
  v_supply_min: number
  v_supply_max: number
  pins: Record<string, PinDef>
  apriltag_id: number
  description: string
  power_pads: string[]
  est_supply_ma: number
  footprint_u: number
  input_cap_uf?: number
  /** ADR-003: header class of a universal IC tile (OPAMP1/2/4, INA) */
  header_class?: string
  height_mm?: number
  /** ADR-003 passive tiles: (A pin, B pin) per position, B pin 0 = GND pad */
  positions?: Array<[number, number]>
  /** ADR-003 project tiles: the registered ID, or 'planned' before registration; empty for catalog tiles */
  project_tile?: string
}

export interface BaySpecInfo {
  bay_id: string
  zone: ZoneType
  num_pins: number
  power_pads: string[]
  fpga_pins: number[]
  od_pins: number[]
  analog_pins: number[]
  bridge_pins: number[]
  power_relay_pins: number[]
  power_ctrl_pins: number[]
  has_od_bus: boolean
  has_fpga: boolean
  has_analog_matrix: boolean
  hv_abus_pins: number[]
  has_power_relays: boolean
  ina219_addr: number | null
  /** Module index within the board profile (0 on Rev-1). */
  module?: number
  x_mm?: number
  y_mm?: number
  allowed_rails: string[]
  voltage_limits: [number, number]
}

export interface PresetSummary {
  id: string
  name: string
  description: string
  has_intentional_fault: boolean
}

export interface CatalogResponse {
  backend_mode: BackendMode
  board_spec: {
    name: string
    profile_id?: string
    num_modules?: number
    profiles?: Array<{ id: string; name: string }>
    zone_bays?: Record<ZoneType, string[]>
    bays: Record<string, BaySpecInfo>
    num_analog_buses: number
    num_bridge_lines: number
    num_od_buses: number
    bridge_pins_per_digital_bay: number
    rc_blocks: string[]
    scope_channels: string[]
    awg_channels: string[]
    instruments: string[]
    total_crosspoint_switches: number
    ch446q_ic_count: number
    num_hv_abus: number
    hv_abus_taps: string[]
    adg1414_ic_count: number
  }
  zone_allowed_rails: Record<ZoneType, string[]>
  zone_voltage_limits: Record<ZoneType, [number, number]>
  zone_default_ocp_a: Record<ZoneType, number>
  zone_max_ocp_a: Record<ZoneType, number>
  net_classes: string[]
  tiles: TileDef[]
  presets: PresetSummary[]
}

export interface LogicalNetItem {
  name: string
  endpoints: EndpointTuple[]
  net_class: string
  est_current_ma: number
  max_voltage_v: number
  min_voltage_v: number
  /** Parallel fabric paths wanted (1 = never stack); null/absent = the stacking policy decides. */
  stack?: number | null
}

export interface RouteBranch {
  endpoint: string
  target_bus: string
  switches: string[]
  r_ohm: number
  c_pf: number
  l_nh: number
  t_pd_ns: number
  c_switch_pf: number
  c_off_pf: number
  c_load_pf: number
  /** Parallel fabric paths from this endpoint; r_ohm already includes them. */
  paths?: number
  /** Branch R with one path only. */
  r_single_ohm?: number
}

export interface RouteAllocation {
  net_name: string
  resolved_class: string
  resource: string
  buses_allocated: string[]
  switches_used: string[]
  r_series_ohm: number
  c_total_pf: number
  c_bus_shunt_pf: number
  t_pd_ns: number
  l_series_nh: number
  branches: RouteBranch[]
  /** Spare lanes stacked in parallel with `resource` (path stacking). */
  stack_buses?: string[]
  paths?: number
  /** Worst-case R with one path only (what stacking saved). */
  r_series_single_ohm?: number
}

export interface RoutingSnapshot {
  success: boolean
  allocations: RouteAllocation[]
  failed_nets: string[]
  bus_utilization: Record<string, number>
  /** Sticky re-route: nets that had to leave their previous lane. */
  moved_nets?: string[]
  /** Lanes left free after routing and stacking, by tier. */
  spare_lanes?: Record<string, number>
}

/** One way to fix a force/sense finding (FORCE_SENSE_SHARED). */
export interface ForceSenseOption {
  id: 'rail_pad' | 'gnd_pad' | 'stack' | 'kelvin' | 'move_meter'
  label: string
  detail: string
  error_mv_after: number | null
  /** Needs a hardware change (Kelvin taps, #13); not something Studio can do now. */
  hardware?: boolean
  action?: { id: 'stack_net'; arg: string; paths: number }
}

export interface ForceSenseFix {
  kind: 'force_sense'
  force: string
  taps: string[]
  current_ma: number
  shared_r_ohm: number
  error_mv: number
  error_pct: number | null
  paths: number
  pad: string | null
  options: ForceSenseOption[]
}

export interface ERCIssue {
  code: string
  severity: string
  message: string
  bay_id: string | null
  net_name: string | null
  /** Finding-specific suggested fix (overrides the generic hint for the code). */
  hint?: string | null
  fix?: ForceSenseFix | null
}

/** Per-board fabric calibration in use (virtual_bench/calibration.py). */
export interface CalibrationSummary {
  profile_id: string
  board_serial: string
  revision: string
  source: 'datasheet' | 'measured' | (string & {})
  measured_at: string | null
  switches: number
  lanes: number
  hops: number
  load_error?: string | null
}

export interface CalibrationTable {
  format?: string
  version?: number
  profile_id: string
  board_serial?: string
  revision?: string
  source?: string
  measured_at?: string | null
  notes?: string
  switch_r_on?: Record<string, number>
  lane_r_on?: Record<string, number>
  hop_r_on?: Record<string, number>
}

export type StackPreset = 'off' | 'dc' | 'all' | 'custom'

export interface StackPolicyInfo {
  preset: StackPreset
  enabled: boolean
  per_class: Record<string, number>
  dc_feed_paths: number
  max_paths: number
  reserve_global_lanes: number
}

export interface ERCReport {
  passed: boolean
  errors: ERCIssue[]
  warnings: ERCIssue[]
}

export interface RailTelemetry {
  set_v: number
  measured_v: number
  current_ma: number
  power_mw: number
  ocp_limit_a: number
}

/** Where a reading comes from. SIMULATED echoes the set voltage and the tile's typical supply current. */
export type ReadingSource = 'SIMULATED' | 'MEASURED'

export interface BayTelemetry {
  source: ReadingSource
  zone: ZoneType
  energized: boolean
  total_power_mw: number
  rails: Record<string, RailTelemetry>
}

export interface EventRecord {
  id: number
  timestamp: string
  severity: EventSeverity
  source: string
  message: string
  data: Record<string, unknown>
}

export interface ExpectedTransient {
  name: string
  /** `SUPPLY`, a bay ID, or a net name. */
  target: string
  max_cc_ms: number
  window_start_ms: number
  window_end_ms: number
  reason: string
}

export interface SupplySettings {
  current_limit_a: number
  soft_start: boolean
  ramp_ms: number
  hard_ramp_ms: number
  bulk_cap_uf: number
  steady_load_a: number
  expected_transients: ExpectedTransient[]
}

export interface OvercurrentEvent {
  target: string
  start_ms: number
  end_ms: number
  duration_ms: number
  peak_a: number
  limit_a: number
}

export interface PowerUpResult {
  supply_v: number
  current_limit_a: number
  soft_start: boolean
  ramp_ms: number
  load_cap_uf: number
  steady_load_a: number
  peak_a: number
  peak_demand_a: number
  cc_ms: number
  t_95pct_ms: number | null
  bay_peak_a: Record<string, number>
  events: OvercurrentEvent[]
  waveform: { t_ms: number[]; v: number[]; i_a: number[] }
  transient_warnings: ERCIssue[]
  trips: ERCIssue[]
}

export interface SupplyState {
  settings: SupplySettings
  power_up: PowerUpResult | null
  mode: 'OFF' | 'CV' | 'CC'
}

export interface BoardStateSnapshot {
  backend_mode: BackendMode
  board_profile?: string
  power_enabled: boolean
  estop_latched: boolean
  estop_reason: string | null
  active_preset: string | null
  /** Imported design (and Sub-CCT) loaded on the board, if any. */
  active_design?: string | null
  sim_busy: boolean
  sim_active_job: string | null
  /** Long ngspice job in progress (simulate as-is, Δ audit by Sub-CCT, recombine), if any. */
  sim_job?: SimJob | null
  seated_tiles: Record<string, TileDef>
  /** Per-design pin aliases: bay -> pin number -> label. Display only; nets use pin numbers. */
  pin_labels?: Record<string, Record<string, string>>
  bay_rails: Record<string, Record<string, number>>
  bay_ocp_limits: Record<string, Record<string, number>>
  nets: LogicalNetItem[]
  routing: RoutingSnapshot | null
  erc: ERCReport
  supply?: SupplyState
  /** Fabric calibration the router and twin use (absent from older daemons). */
  calibration?: CalibrationSummary
  /** Parallel-path stacking policy (absent from older daemons). */
  stack_policy?: StackPolicyInfo
  telemetry: Record<string, BayTelemetry>
  recent_events: EventRecord[]
  /** Undo/redo history (absent from daemons older than the history feature). */
  history?: HistoryInfo
}

/** One undoable edit, as the daemon names it ("Place OPA172_OPAMP in A0"). */
export interface HistoryStep {
  label: string
  domains: string[]
  /** Allowed while energized (pin renames, design-only edits). */
  live_ok: boolean
  at: string
}

/** Undo/redo state for the toolbar. Lists are newest first. */
export interface HistoryInfo {
  can_undo: boolean
  can_redo: boolean
  undo: HistoryStep[]
  redo: HistoryStep[]
  undo_count: number
  redo_count: number
  /** Why the next undo would be refused right now (energized, simulation running), else null. */
  undo_blocked: string | null
  redo_blocked: string | null
  /** Label of an open group (a project being opened), else null. */
  grouping: string | null
  /** What is never undoable, said in one sentence. */
  not_undoable: string
}

export interface SpiceExportResponse {
  top_subckt_name: string
  net_count: number
  failed_nets: string[]
  port_map: Record<string, string>
  nets?: Array<{
    net_name: string
    subckt_name: string
    resource: string
    total_c_pf: number
    c_bus_shunt_pf: number
    max_pair_r_ohm: number
    max_pair_l_nh: number
  }>
  spice_text: string
}

export interface OpAmpMetrics {
  dc_gain_db: number
  peaking_db: number
  bw_3db_mhz: number
  overshoot_pct: number
  settle_ns: number
  settled: boolean
  freq_hz: number[]
  gain_db: number[]
  phase_deg: number[]
  time_ns: number[]
  v_step: number[]
}

export interface OpAmpCaptureResponse {
  experiment: string
  topology: string
  elapsed_ms: number
  captured_at: string
  sourced_parasitics: Record<string, number | string>
  cases: Array<{
    rf_ohm: number
    rg_ohm: number
    ideal: OpAmpMetrics
    matrix: OpAmpMetrics
    dc_gain_error_db: number
    passes_dc_gain: boolean
    passes_stability: boolean
    safe_for_matrix: boolean
  }>
  engineering_rule: string
}

export interface I2CSwitchResult {
  v_ol_mcu_v: number
  v_ol_sensor_ack_v: number
  v_ol_v: number
  t_rise_30_70_ns: number
  total_bus_c_pf: number
  r_series_ohm: number
  passes_timing: boolean
  passes_vol: boolean
  passes_i2c_spec: boolean
  time_ns: number[]
  v_sda: number[]
  v_mcu: number[]
}

export interface I2CCaptureResponse {
  experiment: string
  rise_time_thresholds: string
  elapsed_ms: number
  captured_at: string
  sourced_parasitics: Record<string, number | string>
  scenarios: Array<{
    mode: string
    freq_hz: number
    pullup_ohm: number
    tr_limit_ns: number
    vol_limit_v: number
    sensor_ack_model: string
    CH446Q: I2CSwitchResult
    CB3Q: I2CSwitchResult
  }>
}

export interface PsrrCaptureResponse {
  experiment: string
  elapsed_ms: number
  captured_at: string
  stage1_settle_us: number
  stage1_startup_drift_mv: number
  pwl_num_points: number
  pwl_dt_ns: number
  stage2_load_ma: number
  stage1_vdc_v: number
  stage1_ripple_vpp_mv: number
  awg_biast_unbuffered_rail_mvpp: number
  awg_biast_attenuation_db: number
  awg_buffer_required: boolean
  rc_filter_dc_drop_mv: number
  naive_dc_output_noise_mvpp: number
  awg_biast_output_noise_mvpp: number
  injected_raw_output_noise_mvpp: number
  filtered_output_noise_mvpp: number
  attenuation_db: number
  waveforms: {
    time_us: number[]
    stage1_rail_v: number[]
    awg_biast_rail_v: number[]
    filtered_rail_v: number[]
    naive_amp_out_v: number[]
    raw_amp_out_v: number[]
    filtered_amp_out_v: number[]
  }
}

export interface CosimCaptureResponse {
  experiment: string
  elapsed_ms: number
  captured_at: string
  naive_max_mag_error_pct: number
  naive_mean_mag_error_pct: number
  naive_max_complex_error_pct: number
  cosim_max_mag_error_pct: number
  cosim_mean_mag_error_pct: number
  cosim_max_complex_error_pct: number
  freq_hz: number[]
  true_mag_db: number[]
  naive_mag_db: number[]
  cosim_mag_db: number[]
  true_phase_deg: number[]
  naive_phase_deg: number[]
  cosim_phase_deg: number[]
}

export interface FuzzerSample {
  i_load_a: number
  v_ideal_v: number
  v_real_v: number
  ripple_ideal_mvpp: number
  ripple_real_mvpp: number
  droop_pct: number
  divergence_score: number
  phase?: 'coarse' | 'zoom'
  zoom_step?: number
}

export interface FuzzerCaptureResponse {
  experiment: string
  soa_tripped: boolean
  blocked?: boolean
  probe_current_a?: number
  reason?: string
  elapsed_ms: number
  captured_at: string
  budget?: number
  eval_count?: number
  soa_max_a: number
  soa_clamp_verified?: boolean
  adaptive_icrit_a?: number
  detected_knee_a?: number
  adaptive_samples?: FuzzerSample[]
  opamp_phase_reversal_corner?: {
    threshold_v: number
    detected_threshold_v: number
    sweep_mode: string
    points: Array<{ v_in: number; v_ideal: number; v_real: number }>
  }
}

export interface LogicAnalyzerSample {
  cycle: number
  sck_in: number
  mosi_in: number
  cs_in: number
  sck_out: number
  mosi_out: number
  cs_out: number
  fanout_clk2: number
  fanout_clk3: number
  glitch_p5: number
  ext_fight_p5: number
  fault_p5: number
  la_capturing: number
  la_done: number
}

export interface LogicAnalyzerResponse {
  experiment: string
  elapsed_ms: number
  captured_at: string
  compile_warnings: string
  stdout_lines: string[]
  trace: LogicAnalyzerSample[]
  summary: Record<string, number | string>
  active_fpga_nets: RouteAllocation[]
  yosys_ice40_synth?: {
    target_fpga: string
    total_ios: number
    sb_io: number
    sb_ram40_4k: number
    sb_lut4: number
    sb_dff_total: number
  }
}

// ---------- Imported deck run (ADR-002 stage 1, POST /api/spice/run) ----------

export interface DeckVector {
  name: string
  unit: string
  x: Array<number | null>
  y: Array<number | null>
  /** AC analyses return magnitude in `y` and phase here. */
  phase_deg?: Array<number | null>
  y_kind: 'real' | 'magnitude'
}

export interface DeckAnalysisResult {
  analysis: string
  plot: string
  points_total: number
  scale?: { name: string; unit: string }
  vectors: DeckVector[]
  /** Operating point: one value per vector. */
  values?: Record<string, { value: number; unit: string }>
}

export interface SpiceRunResponse {
  deck: string
  files: string[]
  ngspice: string
  ngspice_version: string
  elapsed_s: number
  analyses_in_deck: string[]
  signals: string[]
  available_nodes: string[]
  measurements: Record<string, number | null>
  results: DeckAnalysisResult[]
  warnings: string[]
  log_tail: string
  captured_at?: string
}

/** A long ngspice job with live progress and a cancel (issue #67). `done`/`total` count ngspice runs. */
export interface SimJob {
  id: string
  kind: 'deck' | 'evaluate' | 'recombine' | (string & {})
  title: string
  state: 'running' | 'cancelling' | 'done' | 'cancelled' | 'failed'
  /** The run in progress, e.g. "whole design" or "S1 matrix". */
  label: string
  done: number
  total: number
  started_at: string
  elapsed_s: number
  step_elapsed_s: number
  message: string | null
}
