import type { CatalogResponse, ZoneType } from '../types/bench'

/**
 * Board profile helpers (ADR-002). Bay lists, zone budgets and tap counts come from
 * the backend's board profile, never from hard-coded Rev-1 constants.
 */

export const ZONES: ZoneType[] = ['DIGITAL', 'ANALOG', 'POWER']

const bayNum = (id: string) => Number(id.slice(1)) || 0

export function zoneBays(catalog: CatalogResponse, zone: ZoneType): string[] {
  const listed = catalog.board_spec.zone_bays?.[zone]
  if (listed) return listed
  return Object.values(catalog.board_spec.bays)
    .filter((b) => b.zone === zone)
    .map((b) => b.bay_id)
    .sort((a, b) => bayNum(a) - bayNum(b))
}

/** "D0–D8" style label for a list of bay IDs. */
export function bayRange(ids: string[]): string {
  if (!ids.length) return 'none'
  return ids.length === 1 ? ids[0] : `${ids[0]}–${ids[ids.length - 1]}`
}

export function zoneBudget(catalog: CatalogResponse): Record<ZoneType, number> {
  return {
    DIGITAL: zoneBays(catalog, 'DIGITAL').length,
    ANALOG: zoneBays(catalog, 'ANALOG').length,
    POWER: zoneBays(catalog, 'POWER').length,
  }
}

/** Physical instrument taps one board offers (AWG inputs, scope outputs). */
export function tapBudget(catalog: CatalogResponse): { awg: number; scope: number } {
  return { awg: catalog.board_spec.awg_channels.length, scope: catalog.board_spec.scope_channels.length }
}

export function profileLabel(catalog: CatalogResponse): string {
  const b = zoneBudget(catalog)
  return `${b.DIGITAL + b.ANALOG + b.POWER}-bay board (${b.DIGITAL}D + ${b.ANALOG}A + ${b.POWER}P)`
}

export function fabricSummary(catalog: CatalogResponse): string {
  const s = catalog.board_spec
  return `${s.num_analog_buses} ABUS, ${s.num_bridge_lines} BRIDGE, ${s.num_od_buses} OD_BUS, ${s.total_crosspoint_switches} switches (${s.ch446q_ic_count}× CH446Q ±6 V), ${s.num_hv_abus} HV_ABUS (${s.adg1414_ic_count}× ADG1414 ±15 V)`
}
