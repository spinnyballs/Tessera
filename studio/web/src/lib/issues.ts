/**
 * One shape for "something was refused or is wrong": a daemon error, an ERC finding, or a control
 * that is locked right now. Studio shows an Issue as a dialog (blocking) or a banner, with a
 * suggested fix, one-click actions, and "show on board" chips that highlight the bay, pin or net.
 */
import { ApiError } from '../api/client'
import type { ERCIssue } from '../types/bench'

export interface IssueRefs {
  bays: string[]
  /** "A1.P3" */
  pins: string[]
  nets: string[]
}

/** Fix actions Studio knows how to run. The daemon names them by id in its structured errors. */
export type IssueActionId =
  | 'de_energize'
  | 'de_energize_retry'
  | 'clear_estop'
  | 'cancel_sim'
  | 'open_design'
  | 'open_import'
  | 'route_all'
  | 'move_net_hv'
  | 'stack_net'
  | 'show_erc'
  | 'undo'
  | 'load_subcct'

export interface IssueAction {
  id: IssueActionId
  label: string
  /** e.g. the net for move_net_hv / stack_net */
  arg?: string
  /** stack_net: parallel paths to ask for */
  paths?: number
}

export interface Issue {
  code: string
  title: string
  message: string
  hint?: string
  refs: IssueRefs
  actions: IssueAction[]
  /** Refused because of bench state (live rails, a running job): shown as a dialog. */
  blocking: boolean
  /** What the user was trying to do, e.g. "set A1.VPOS". */
  attempted?: string
  /** Findings that together explain the refusal, e.g. the ERC errors that block Energize. */
  findings?: Issue[]
  severity?: 'error' | 'warning'
}

export const emptyRefs = (): IssueRefs => ({ bays: [], pins: [], nets: [] })

export function hasRefs(r: IssueRefs): boolean {
  return r.bays.length + r.pins.length + r.nets.length > 0
}

/** Pull bay / pin / net names out of a message, for errors that do not carry refs. */
export function refsFromText(text: string): IssueRefs {
  const refs = emptyRefs()
  const add = (k: keyof IssueRefs, v: string) => {
    if (!refs[k].includes(v)) refs[k].push(v)
  }
  for (const m of text.matchAll(/\b([A-Z]{1,2}\d{1,2})\.P(\d+)\b/g)) add('pins', `${m[1]}.P${m[2]}`)
  for (const m of text.matchAll(/(?:empty bay|in bay|in) '([A-Z]{1,2}\d{1,2})'(?: pin| via)? P(\d+)/g)) add('pins', `${m[1]}.P${m[2]}`)
  for (const m of text.matchAll(/P(\d+) on '[^']+' in '([A-Z]{1,2}\d{1,2})'/g)) add('pins', `${m[2]}.P${m[1]}`)
  for (const m of text.matchAll(/[Bb]ay '([A-Z]{1,2}\d{1,2})'/g)) add('bays', m[1])
  for (const m of text.matchAll(/[Nn]et '([^']+)'/g)) add('nets', m[1])
  for (const p of refs.pins) {
    const bay = p.split('.')[0]
    if (!refs.bays.includes(bay)) refs.bays.push(bay)
  }
  return refs
}

function mergeRefs(a: IssueRefs, b: IssueRefs): IssueRefs {
  const u = (x: string[], y: string[]) => Array.from(new Set([...x, ...y]))
  return { bays: u(a.bays, b.bays), pins: u(a.pins, b.pins), nets: u(a.nets, b.nets) }
}

interface ErcHint {
  title: string
  hint: string
  action?: DaemonActionId
}

/** Plain-language title and suggested fix for every ERC code the daemon emits. */
export const ERC_HINTS: Record<string, ErcHint> = {
  UNKNOWN_BAY: { title: 'Bay not on this board', hint: 'Remove what refers to it, or switch to a board profile that has this bay.' },
  WRONG_ZONE_POWER: {
    title: 'Power tile in the wrong zone',
    hint: 'Move the tile to a Power bay (P…): signal-zone contacts are not rated for its current.',
  },
  SUBOPTIMAL_ZONE: {
    title: 'Tile outside its preferred zone',
    hint: 'It works, but the tile is meant for another zone. Move it there for the best fabric.',
  },
  NON_FINITE_VALUE: { title: 'Value is not a number', hint: 'Re-enter the rail voltage or the net limits as plain numbers.' },
  UNKNOWN_RAIL: { title: 'Unknown rail name', hint: 'Clear this rail and pick one from the bay inspector list.' },
  INVALID_ZONE_RAIL: { title: 'Rail not available in this zone', hint: 'Clear it; each zone only has the rails listed in its inspector.' },
  NONZERO_GND: { title: 'Ground rail is not 0 V', hint: 'Set the ground rail back to 0 V.' },
  RAIL_POLARITY_ERROR: {
    title: 'Rail has the wrong polarity',
    hint: 'Positive rails need a voltage ≥ 0 V and VNEG needs ≤ 0 V. Flip the sign in the bay inspector.',
  },
  ZONE_VOLTAGE_LIMIT: {
    title: 'Rail beyond the zone limit',
    hint: 'Lower the rail into the zone limit shown in the message, or move the tile to a zone that allows it.',
  },
  OVERVOLTAGE_RAIL: {
    title: 'Rail above the tile rating',
    hint: "Lower the rail to the tile's max supply (shown in the message), or seat a tile rated for that voltage.",
  },
  UNDERVOLTAGE_RAIL: { title: 'Rail below the tile minimum', hint: "Raise the rail to at least the tile's minimum supply." },
  NEGATIVE_RAIL_UNSUPPORTED: {
    title: 'Negative rail on a single-supply tile',
    hint: 'Clear VNEG in this bay: the tile has no negative supply pin.',
  },
  SUPPLY_SPAN_EXCEEDED: {
    title: 'VPOS to VNEG span too wide',
    hint: 'Reduce VPOS or bring VNEG closer to 0 V so the total span is within the tile rating.',
  },
  INVALID_VOLTAGE_RANGE: { title: 'Net limits are reversed', hint: 'Disconnect the net and reconnect it with min voltage ≤ max voltage.' },
  INVALID_CURRENT: { title: 'Negative net current', hint: 'Reconnect the net with a current estimate ≥ 0 mA.' },
  UNKNOWN_ENDPOINT: { title: 'Net points at nothing', hint: 'Disconnect the net and rewire it to pins that exist.' },
  EMPTY_BAY_NET: { title: 'Net wired to an empty bay', hint: 'Seat a tile in that bay, or disconnect the net from it.' },
  INVALID_PIN: { title: 'Net uses a missing pin', hint: 'The seated tile has fewer pins. Rewire the net or seat the intended tile.' },
  PIN_OVERVOLTAGE: {
    title: 'Net swings past a pin rating',
    hint: "Reduce the net's max/min voltage, or connect it to a pin rated for that swing.",
  },
  BACKPOWER_UNPOWERED_TILE: {
    title: 'Net back-powers an unpowered tile',
    hint: "Set the tile's supply rail, or disconnect the net from it, so its ESD diodes are not powering it.",
  },
  PIN_ESD_OVERVOLTAGE: {
    title: 'Net beyond ESD clamp range',
    hint: "Keep the net within the tile's supply rails ±0.3 V, or raise the tile's rail.",
  },
  RAIL_TO_RAIL_SHORT: { title: 'Net shorts two rails', hint: 'Disconnect the net: it ties two different supply rails together.' },
  RAIL_TO_GND_SHORT: { title: 'Rail shorted to ground', hint: 'Disconnect the net: it connects a supply directly to GND.' },
  PIN_RAIL_GND_SHORT: { title: 'Supply pin shorted to ground', hint: 'Disconnect the net: a positive supply pin is wired to GND.' },
  NEG_RAIL_GND_SHORT: { title: 'VNEG shorted to ground', hint: 'Disconnect the net: the negative supply is wired to GND.' },
  POS_NEG_RAIL_SHORT: { title: 'Positive and negative supply shorted', hint: 'Disconnect the net: it ties PWR_POS to PWR_NEG.' },
  DIG_MULTI_DRIVER: { title: 'Two outputs drive one net', hint: 'Leave one DIG_OUT on the net, or use open-drain pins with a pull-up.' },
  OD_PUSHPULL_CONFLICT: {
    title: 'Open-drain mixed with push-pull',
    hint: 'Use only open-drain pins on this bus, or move the push-pull pin to its own net.',
  },
  ANALOG_MULTI_DRIVER: {
    title: 'Two analog drivers fight',
    hint: 'Keep one low-impedance analog output on the net; add a resistor tile between drivers if you need both.',
  },
  UNROUTED_NET: {
    title: 'Net is not routed',
    hint: 'Run Route all. If it still fails, the fabric is full: free a lane or move a tile.',
    action: 'route_all',
  },
  ANALOG_ON_FPGA: {
    title: 'Analog signal on the FPGA fabric',
    hint: 'Set the net class to ANALOG so it routes through the CH446Q matrix instead.',
  },
  OD_ON_FPGA_PUSHPULL: {
    title: 'Open-drain net on push-pull FPGA lane',
    hint: 'Set the net class to OPEN_DRAIN so it uses the SN74CB3Q OD bus.',
  },
  LIVE_RAIL_SHORT: {
    title: 'Net shorted to a live rail',
    hint: 'Route again. If it stays, free a power bus: seat the converter and its inductor in a partner pair of Power bays.',
  },
  GROUND_TIED_PIN: {
    title: 'Tile drives a grounded pin',
    hint: 'P3 of every Power bay is wired to power ground. Use a tile with ground (or nothing) on P3.',
  },
  BUS_COLLISION: {
    title: 'Two nets share one bus lane',
    hint: 'Run Route all again; if it repeats, remove one of the nets from that lane.',
    action: 'route_all',
  },
  CROSSPOINT_OVERVOLTAGE: {
    title: 'Net exceeds the CH446Q ±6 V limit',
    hint: 'Move the net to an ADG1414 HV_ABUS lane (±15 V).',
    action: 'move_net_hv',
  },
  CROSSPOINT_VNEG_LIMIT: {
    title: 'Net below the crosspoint negative limit',
    hint: 'Move the net to an HV_ABUS lane, or keep it above the CH446Q negative limit.',
    action: 'move_net_hv',
  },
  CROSSPOINT_OVERCURRENT: {
    title: 'Too much current through a crosspoint',
    hint: 'Lower the current estimate or move the load to a Power bay with heavy contacts.',
  },
  CROSSPOINT_DERATING: {
    title: 'CH446Q switch above its design limit',
    hint: 'The current is under the 15 mA absolute maximum but above the 10 mA design limit. Use a larger resistor or a Power Zone path.',
  },
  CROSSPOINT_CHIP_OVERCURRENT: {
    title: 'CH446Q chip over its 100 mA total',
    hint: 'Too much current through one crosspoint IC. Spread the nets over other bays or lanes, or move loads to the Power Zone.',
  },
  SWITCH_OVERCURRENT_RISK: {
    title: 'Power load on a signal switch',
    hint: 'A low-ohm resistor on this net can draw far more than the switch rating. Put the load on a Power Zone relay path or a project tile.',
  },
  SWITCH_CURRENT_UNVERIFIED: {
    title: 'Switch current may exceed its rating',
    hint: 'Run Evaluate: the board run reports each switch current. Or use a larger resistor.',
  },
  SWITCH_OVERVOLTAGE: {
    title: 'Net exceeds its switch rating',
    hint: "Reduce the net's declared swing, or for an analog net move it to an HV_ABUS lane (±15 V).",
  },
  SWITCH_OVERCURRENT: { title: 'Net current above switch rating', hint: 'Reduce the current or route through Power-zone relays.' },
  OCP_LIMIT_EXCEEDED: { title: 'Load above the current limit', hint: 'Raise the rail OCP limit in the bay inspector, or reduce the load.' },
  SUPPLY_OCP_TRIP: {
    title: 'Bench supply tripped at power-up',
    hint: 'Raise the supply current limit or soft-start time, or add an expected-transient rule (Instruments, Bench Supply).',
  },
  ESTOP_LATCHED: { title: 'E-STOP is latched', hint: 'Inspect the board, then Clear E-STOP in the header.', action: 'clear_estop' },
  PROJECT_TILE_UNREGISTERED: {
    title: 'Project tile not registered',
    hint: 'Assemble the tile and register it in the Design tab before energizing.',
    action: 'open_design',
  },
  PROJECT_TILE_UNKNOWN: {
    title: 'Unknown project tile',
    hint: 'Register the tile in the Design tab, or seat the planned one.',
    action: 'open_design',
  },
  PROJECT_TILE_UNCHECKED: {
    title: 'Project tile not checked',
    hint: 'Confirm the netlist and make tiles again in the Import window, or take the tile out of its bay.',
    action: 'open_import',
  },
  FORCE_SENSE_SHARED: {
    title: 'Current and measurement share switches',
    hint: 'Give the current path and the measurement or reference separate paths that meet only at the pad: feed from the bay pad, stack the path, or use a Kelvin pair.',
  },
}

// Actions the daemon may name in a structured error. Local-only actions (load_subcct) are left out.
type DaemonActionId = Exclude<IssueActionId, 'load_subcct'>
const ACTION_LABELS: Record<DaemonActionId, string> = {
  de_energize: 'De-energize',
  de_energize_retry: 'De-energize and retry',
  clear_estop: 'Clear E-STOP',
  cancel_sim: 'Cancel running simulation',
  open_design: 'Open Design tab',
  open_import: 'Import a design',
  route_all: 'Route all',
  move_net_hv: 'Move to HV_ABUS',
  stack_net: 'Stack on parallel paths',
  show_erc: 'Open ERC panel',
  undo: 'Undo last change',
}

export function issueFromErc(e: ERCIssue): Issue {
  const h = ERC_HINTS[e.code]
  const refs = refsFromText(e.message)
  if (e.bay_id && !refs.bays.includes(e.bay_id)) refs.bays.unshift(e.bay_id)
  if (e.net_name && !refs.nets.includes(e.net_name)) refs.nets.unshift(e.net_name)
  const actions: IssueAction[] = []
  if (h?.action === 'move_net_hv') {
    if (e.net_name) actions.push({ id: 'move_net_hv', label: `Move ${e.net_name} to HV_ABUS`, arg: e.net_name })
  } else if (h?.action) actions.push({ id: h.action, label: ACTION_LABELS[h.action] })
  for (const o of e.fix?.options ?? []) {
    if (o.action?.id === 'stack_net')
      actions.push({ id: 'stack_net', label: `Stack ${o.action.arg} on ${o.action.paths} paths`, arg: o.action.arg, paths: o.action.paths })
  }
  return {
    code: e.code,
    title:
      h?.title ??
      e.code
        .replace(/_/g, ' ')
        .toLowerCase()
        .replace(/^./, (c) => c.toUpperCase()),
    message: e.message,
    hint: e.hint ?? h?.hint,
    refs,
    actions,
    blocking: false,
    severity: e.severity === 'WARNING' ? 'warning' : 'error',
  }
}

/** Turn any thrown error into an Issue. Uses the daemon's structured error when it sent one. */
export function issueFromError(err: unknown, attempted?: string): Issue {
  const message = err instanceof Error ? err.message : String(err)
  if (err instanceof ApiError && err.info) {
    const i = err.info
    return {
      code: i.code,
      title: i.title,
      message: i.message || message,
      hint: i.hint,
      refs: mergeRefs({ bays: i.refs?.bays ?? [], pins: i.refs?.pins ?? [], nets: i.refs?.nets ?? [] }, refsFromText(message)),
      actions: (i.actions ?? []).filter((a) => a.id in ACTION_LABELS) as IssueAction[],
      blocking: !!i.blocking,
      attempted,
    }
  }
  if (err instanceof ApiError && err.timedOut) {
    return {
      code: 'TIMEOUT',
      title: 'The daemon did not answer',
      message,
      hint: 'Check that the Tessera daemon is still running (the link lamp in the header). The action may still finish; the board view updates when it does.',
      refs: emptyRefs(),
      actions: [],
      blocking: false,
      attempted,
    }
  }
  const status = err instanceof ApiError ? err.status : 0
  return {
    code: status ? `HTTP_${status}` : 'ERROR',
    title: status === 409 ? 'Refused by the bench' : 'Something went wrong',
    message,
    refs: refsFromText(message),
    actions: [],
    blocking: false,
    attempted,
  }
}

/** Offer to undo the last edit (e.g. the one that broke ERC or routing), when the daemon has one. */
export function withUndo(issue: Issue, history: { can_undo: boolean; undo: Array<{ label: string }> } | undefined): Issue {
  if (!history?.can_undo || !history.undo[0]) return issue
  return { ...issue, actions: [...issue.actions, { id: 'undo', label: `Undo “${history.undo[0].label}”` }] }
}

/** The local "this control is locked" issue, shown before anything is sent to the daemon. */
export function lockedIssue(
  state: { power_enabled: boolean; estop_latched: boolean },
  attempted: string,
  refs?: Partial<IssueRefs>,
): Issue {
  const r = { ...emptyRefs(), ...refs }
  if (state.estop_latched && !state.power_enabled) {
    return {
      code: 'ESTOP_LATCHED',
      title: 'Locked while E-STOP is latched',
      message: `Can't ${attempted}: the emergency stop is latched.`,
      hint: 'Check the board is safe, then clear the E-STOP. Nothing is energized while it is latched.',
      refs: r,
      actions: [{ id: 'clear_estop', label: 'Clear E-STOP' }],
      blocking: true,
      attempted,
    }
  }
  return {
    code: 'INTERLOCK_ENERGIZED',
    title: 'Locked while the board is energized',
    message: `Can't ${attempted} while rails are live.`,
    hint: 'Tiles, rails, nets, routes and supply settings only change with the bench de-energized. De-energize, make the change, then energize again.',
    refs: r,
    actions: [
      { id: 'de_energize_retry', label: 'De-energize and continue' },
      { id: 'de_energize', label: 'De-energize' },
    ],
    blocking: true,
    attempted,
  }
}

/** Energize came back refused (ERC, project-tile gate, supply trip, E-STOP): one dialog for all of it. */
export function energizeRefusal(result: Record<string, unknown>): Issue | null {
  if (result.energized !== false) return null
  const errors = (result.erc_errors as ERCIssue[] | undefined) ?? []
  const failedNets = (result.failed_nets as string[] | undefined) ?? []
  const findings = errors.map(issueFromErc)
  for (const n of failedNets) {
    if (!findings.some((f) => f.refs.nets.includes(n)))
      findings.push(
        issueFromErc({ code: 'UNROUTED_NET', severity: 'ERROR', message: `Net '${n}' did not route.`, bay_id: null, net_name: n }),
      )
  }
  const refs = findings.reduce((acc, f) => mergeRefs(acc, f.refs), emptyRefs())
  const estop = !!result.blocked_by_estop
  const trip = !!result.supply_trip
  const n = findings.length
  return {
    code: estop ? 'ESTOP_LATCHED' : trip ? 'SUPPLY_OCP_TRIP' : 'ENERGIZE_BLOCKED',
    title: estop
      ? 'Energize blocked by E-STOP'
      : trip
        ? 'Supply tripped at power-up'
        : `Energize blocked by ${n} ${n === 1 ? 'problem' : 'problems'}`,
    message: estop
      ? 'The emergency stop is latched.'
      : trip
        ? 'Inrush pushed the bench supply or a bay eFuse past its limit outside an expected-transient rule, so the rails were switched off again.'
        : 'Nothing was powered. Fix each problem below, then press Energize again.',
    hint: findings.length > 1 ? 'Click a problem to see it on the board.' : findings[0]?.hint,
    refs,
    actions: estop ? [{ id: 'clear_estop', label: 'Clear E-STOP' }] : [{ id: 'show_erc', label: 'Open ERC panel' }],
    blocking: true,
    attempted: 'energize',
    findings,
  }
}

/**
 * Banner for nets the router could not place. The hint comes from the router's own reasons: "the
 * fabric ran out of lanes" is only right when it says so (an HV net on a pin with no HV tap is a
 * placement problem, not a full fabric; audit RT-04). The router reports a full fabric only after
 * its rip-up and reroute pass found no lane assignment, and says "placement problem" when no lane
 * reaches all of a net's pins at all.
 */
export function unroutedIssue(what: string, failed: Array<[string, string]>): Issue {
  const nets = failed.map(([net]) => net)
  const reasons = failed.map(([, why]) => why ?? '')
  const noHvTap = reasons.some((r) => /no HV tap|HV_ANALOG net needs/i.test(r))
  const unreachable = reasons.some((r) => /placement problem/i.test(r))
  const exhausted = reasons.some((r) => /exhaustion|occupied|no free|compete for/i.test(r))
  let hint: string
  if (noHvTap)
    hint =
      'These nets swing past the ±6 V signal fabric, so they need an ADG1414 HV lane, and the pins they landed on have no HV tap. ' +
      'Move the part to a bay pin with an HV tap, or run the circuit from ±6 V supplies or lower.'
  else if (unreachable)
    hint =
      'No single lane reaches all the pins of these nets, so freeing lanes will not help. ' +
      'Move a part so the net joins pins that share a lane (for example a digital bridge pin P6-P8 instead of a power pin).'
  else if (exhausted)
    hint = 'The fabric ran out of lanes for these nets. Free a lane (remove or move a tile), or split the design into smaller Sub-CCTs.'
  else hint = reasons.find((r) => r) ?? 'Run Route all again; the router gave no reason.'
  const detail = failed
    .slice(0, 3)
    .map(([net, why]) => (why ? `${net}: ${why}` : net))
    .join(' · ')
  return {
    code: 'UNROUTED_NET',
    title: 'Routing incomplete',
    message: `${what}: ${nets.slice(0, 6).join(', ')}${nets.length > 6 ? ', …' : ''}.${detail ? ` ${detail}` : ''}`,
    hint,
    refs: { bays: [], pins: [], nets: nets.slice(0, 6) },
    actions: [{ id: 'route_all', label: 'Route all again' }],
    blocking: false,
  }
}
