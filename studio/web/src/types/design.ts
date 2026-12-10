/** Imported-design pipeline types (ADR-002, issues #44-#48), mirroring the daemon's JSON. */

export type PartClass = 'TILE' | 'PASSIVE' | 'ABSORBED' | 'PARASITIC' | 'SOURCE' | 'OFFBOARD' | 'BLANK' | 'SIM_ONLY' | 'SUPPLY'

export const PART_CLASSES: PartClass[] = ['TILE', 'PASSIVE', 'ABSORBED', 'PARASITIC', 'SOURCE', 'OFFBOARD', 'BLANK', 'SIM_ONLY', 'SUPPLY']

export const PART_CLASS_INFO: Record<PartClass, { label: string; hint: string }> = {
  TILE: { label: 'Tile', hint: 'A catalog tile; pins wired through its pin map' },
  PASSIVE: { label: 'Passive', hint: 'R or C on an RC bank (decade values) or a passive pair tile' },
  ABSORBED: { label: 'On tile', hint: "Already on a tile's carrier board (buck diode, input/output caps, FB divider)" },
  PARASITIC: { label: 'Parasitic', hint: 'ESR, DCR, 0 V ammeter or stray C: simulation keeps it, no hardware' },
  SOURCE: { label: 'Instrument', hint: 'An AWG, SMU or the bench supply stands in for this source' },
  OFFBOARD: { label: 'Off-board', hint: 'Sensor or load model; an instrument stands in on the bench' },
  BLANK: { label: 'Blank tile', hint: 'Real part with no tile yet: needs a blank tile (P1.2)' },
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
  sites: Record<string, { type: string; bay?: string; channel?: number; rc?: string; pins?: number[]; part_id?: string; zone?: string }>
  rails: Record<string, Record<string, number>>
  nets: PlacementNet[]
  taps: Array<{ net: string; role: string; instrument: string | null; sim_only: boolean; reason: string }>
  unplaced: Array<{ ref: string; reason: string }>
  sim_links: Array<{ ref?: string; net?: string; reason: string }>
  issues: ImportIssue[]
}

export interface DesignView {
  name: string
  summary: DesignSummary
  report: ImportIssue[]
  map: {
    summary: { parts: number; classes: Record<PartClass, number>; tiles: Record<string, number>; nets: Record<string, number> }
    parts: MappedPart[]
    nets: ENet[]
    issues: ImportIssue[]
  }
  overrides: Record<string, string>
  rail_voltages: Record<string, number>
  placement: Placement | null
}

export interface DesignPlaceResponse {
  placement: Placement
  routing?: { success: boolean; failed: Array<[string, string]>; routed: number }
  erc?: { passed: boolean; errors: unknown[]; warnings: unknown[] }
  state: import('./bench').BoardStateSnapshot
  design: DesignView
}
