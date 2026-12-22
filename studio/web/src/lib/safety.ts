import type { BoardStateSnapshot } from '../types/bench'

/** The one system state the header pill shows. Order of precedence: unknown, E-STOP, live, ERC, idle. */
export type SystemStatus = 'UNKNOWN' | 'ESTOP_LATCHED' | 'ENERGIZED' | 'ERC_BLOCKED' | 'DE_ENERGIZED'

/** `linkUp` is false until the daemon's stream has sent its state, and again as soon as it drops. */
export function systemStatus(state: BoardStateSnapshot | null, linkUp: boolean): SystemStatus {
  if (!state || !linkUp) return 'UNKNOWN'
  if (state.estop_latched) return 'ESTOP_LATCHED'
  if (state.power_enabled) return 'ENERGIZED'
  if (state.erc.errors.length > 0) return 'ERC_BLOCKED'
  return 'DE_ENERGIZED'
}

/** Circuit-mutating actions are refused (HTTP 409) while rails are live or E-STOP is latched. */
export function isCircuitLocked(state: Pick<BoardStateSnapshot, 'power_enabled' | 'estop_latched'> | null): boolean {
  return !!state && (state.power_enabled || state.estop_latched)
}

/** Why Energize is not allowed right now, or null when it is. */
export function energizeBlockReason(state: BoardStateSnapshot | null, linkUp: boolean): string | null {
  if (!state) return 'Not connected to the bench'
  if (!linkUp) return 'Link to the bench lost'
  if (state.estop_latched) return 'Clear the E-STOP first'
  if (state.power_enabled) return 'Already energized'
  if (Object.keys(state.seated_tiles).length === 0) return 'Place a tile first'
  const errors = state.erc.errors.length
  if (errors > 0) return errors === 1 ? 'Blocked by 1 ERC error' : `Blocked by ${errors} ERC errors`
  return null
}

export type StepId = 'place' | 'route' | 'check' | 'energize' | 'measure'
export type StepState = 'done' | 'active' | 'blocked' | 'locked'

export interface BringUpStep {
  id: StepId
  label: string
  state: StepState
  detail?: string
}

/**
 * Bring-up sequence: Place, Route, Check, Energize, Measure.
 * Each step is derived from the backend snapshot, so the bar can never
 * claim a step the daemon has not actually reached.
 */
export function bringUpSteps(state: BoardStateSnapshot | null, linkUp: boolean): BringUpStep[] {
  const tiles = state ? Object.keys(state.seated_tiles).length : 0
  const nets = state?.nets.length ?? 0
  const routing = state?.routing ?? null
  const failed = routing?.failed_nets.length ?? 0
  const errors = state?.erc.errors.length ?? 0
  const live = state?.power_enabled ?? false
  const estop = state?.estop_latched ?? false

  const place: BringUpStep =
    tiles > 0
      ? { id: 'place', label: 'Place', state: 'done', detail: `${tiles} tile${tiles === 1 ? '' : 's'}` }
      : { id: 'place', label: 'Place', state: 'active', detail: 'no tiles' }

  let route: BringUpStep
  if (tiles === 0) route = { id: 'route', label: 'Route', state: 'locked' }
  else if (nets === 0) route = { id: 'route', label: 'Route', state: 'active', detail: 'no nets' }
  else if (failed > 0) route = { id: 'route', label: 'Route', state: 'blocked', detail: `${failed} unrouted` }
  else if (routing) route = { id: 'route', label: 'Route', state: 'done', detail: `${nets} nets` }
  else route = { id: 'route', label: 'Route', state: 'active', detail: 'not routed' }

  let check: BringUpStep
  if (errors > 0) check = { id: 'check', label: 'Check', state: 'blocked', detail: `${errors} error${errors === 1 ? '' : 's'}` }
  else if (route.state === 'done' || live) check = { id: 'check', label: 'Check', state: 'done' }
  else check = { id: 'check', label: 'Check', state: 'locked' }

  let energize: BringUpStep
  if (state && !linkUp) energize = { id: 'energize', label: 'Energize', state: 'blocked', detail: 'unknown' }
  else if (estop) energize = { id: 'energize', label: 'Energize', state: 'blocked', detail: 'E-STOP' }
  else if (live) energize = { id: 'energize', label: 'Energized', state: 'done' }
  else if (check.state === 'done') energize = { id: 'energize', label: 'Energize', state: 'active' }
  else energize = { id: 'energize', label: 'Energize', state: 'locked' }

  const measure: BringUpStep =
    live && linkUp ? { id: 'measure', label: 'Measure', state: 'active' } : { id: 'measure', label: 'Measure', state: 'locked' }

  return [place, route, check, energize, measure]
}
