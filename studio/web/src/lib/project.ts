import { benchApi } from '../api/client'
import type { BoardStateSnapshot, EndpointTuple, SupplySettings } from '../types/bench'
import type { PartitionState } from '../hooks/usePartitions'

/** On-disk project format (`*.tessera.json`). Bump `version` on breaking changes. */
export interface TesseraProject {
  format: 'tessera.project'
  version: 1
  saved_at: string
  name: string
  base_preset: string | null
  tiles: Record<string, string>
  rails: Record<string, Record<string, { v: number; ocp_a?: number }>>
  nets: Array<{
    name: string
    endpoints: EndpointTuple[]
    net_class: string
    est_current_ma: number
    max_voltage_v: number
    min_voltage_v: number
  }>
  partitions?: PartitionState
  /** Bench supply (current limit, soft start, expected transients). A bench setting, not circuit. */
  supply?: SupplySettings
  /** Board profile the project was built on (`tessera-24`, `rev1`); restored before the tiles. */
  board_profile?: string
  /** Per-design pin aliases (bay -> pin number -> label); display only, restored after the tiles. */
  pin_labels?: Record<string, Record<string, string>>
  /** Imported design pipeline workspace: design IR, part-class overrides, rails, placement (ADR-002). */
  design?: Record<string, unknown> | null
}

export function buildProject(
  state: BoardStateSnapshot,
  name: string,
  partitions?: PartitionState,
  design?: Record<string, unknown> | null,
): TesseraProject {
  const rails: TesseraProject['rails'] = {}
  for (const [bay, map] of Object.entries(state.bay_rails)) {
    rails[bay] = {}
    for (const [rail, v] of Object.entries(map)) {
      const ocp = state.bay_ocp_limits[bay]?.[rail]
      rails[bay][rail] = ocp !== undefined ? { v, ocp_a: ocp } : { v }
    }
  }
  return {
    format: 'tessera.project',
    version: 1,
    saved_at: new Date().toISOString(),
    name,
    base_preset: state.active_preset,
    tiles: Object.fromEntries(Object.entries(state.seated_tiles).map(([bay, t]) => [bay, t.part_id])),
    rails,
    nets: state.nets.map((n) => ({ ...n })),
    partitions,
    supply: state.supply?.settings,
    board_profile: state.board_profile,
    ...(state.pin_labels && Object.keys(state.pin_labels).length ? { pin_labels: state.pin_labels } : {}),
    ...(design ? { design } : {}),
  }
}

export function parseProject(text: string): TesseraProject {
  const data = JSON.parse(text) as Partial<TesseraProject>
  if (data.format !== 'tessera.project') throw new Error('Not a Tessera project file (missing "format": "tessera.project").')
  if (data.version !== 1) throw new Error(`Unsupported project version ${String(data.version)}; this Studio reads version 1.`)
  if (!data.tiles || !data.nets || !data.rails) throw new Error('Project file is missing tiles, rails or nets.')
  return data as TesseraProject
}

/**
 * Rebuild the board from a project through the normal API, so every step
 * passes the same backend checks as a manual build. Refused while energized.
 *
 * Returns what the daemon did not take over from the saved design, in words for the user: it keeps
 * a saved verdict only when it computed it itself (ADR-005).
 */
export async function applyProject(p: TesseraProject, state: BoardStateSnapshot | null): Promise<string[]> {
  if (state?.power_enabled || state?.estop_latched) throw new Error('De-energize before opening a project.')
  // The whole open is one undo step, so Ctrl+Z puts back the bench you had before.
  await benchApi.historyGroup('begin', `Open project ${p.name || 'file'}`).catch(() => undefined)
  try {
    return await rebuild(p, state)
  } finally {
    await benchApi.historyGroup('end').catch(() => undefined)
  }
}

async function rebuild(p: TesseraProject, state: BoardStateSnapshot | null): Promise<string[]> {
  // Older projects carry no profile: they were built on whatever board was active, so keep it.
  if (p.board_profile && p.board_profile !== state?.board_profile) await benchApi.setBoardProfile(p.board_profile)
  await benchApi.resetBoard()
  const notices = p.design ? ((await benchApi.restoreDesign(p.design)).notices ?? []) : []
  for (const [bay, part] of Object.entries(p.tiles)) await benchApi.placeTile(bay, part)
  for (const [bay, labels] of Object.entries(p.pin_labels ?? {})) {
    if (p.tiles[bay] && Object.keys(labels).length) await benchApi.setPinLabels(bay, labels)
  }
  for (const [bay, map] of Object.entries(p.rails)) {
    for (const [rail, r] of Object.entries(map)) await benchApi.setRail(bay, rail, r.v, r.ocp_a)
  }
  if (p.supply) await benchApi.setSupply(p.supply)
  for (const n of p.nets) await benchApi.connectNet(n)
  if (p.nets.length) await benchApi.routeAll()
  return notices
}

export function partitionsKey(projectKey: string) {
  return `tessera.subcct.v1:${projectKey}`
}

export function downloadText(filename: string, text: string) {
  const blob = new Blob([text], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
