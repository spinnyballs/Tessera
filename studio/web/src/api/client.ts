import type {
  BoardStateSnapshot,
  CalibrationTable,
  StackPolicyInfo,
  StackPreset,
  HistoryInfo,
  CatalogResponse,
  CosimCaptureResponse,
  EndpointTuple,
  FuzzerCaptureResponse,
  I2CCaptureResponse,
  LogicAnalyzerResponse,
  OpAmpCaptureResponse,
  PsrrCaptureResponse,
  ScopeMode,
  SimJob,
  SpiceExportResponse,
  SpiceRunResponse,
  SupplySettings,
} from '../types/bench'
import type {
  BandSettings,
  DesignPlaceResponse,
  DesignView,
  EvaluationInfo,
  ProjectTileRecord,
  RecombinationInfo,
  SubCctDeckInfo,
  SubCctLoadResponse,
} from '../types/design'

// Optional daemon session token (TESSERA_API_TOKEN); baked in at build time via VITE_TESSERA_API_TOKEN.
const API_TOKEN: string | undefined = import.meta.env.VITE_TESSERA_API_TOKEN || undefined

/** The daemon's structured error (studio/backend/errors.py): what was refused, why, and how to fix it. */
export interface ApiErrorInfo {
  code: string
  title: string
  message: string
  hint?: string
  refs?: { bays?: string[]; pins?: string[]; nets?: string[] }
  actions?: Array<{ id: string; label: string }>
  blocking?: boolean
}

/** A failed API call. `cancelled` is set when the user cancelled the simulation it was waiting for. */
export class ApiError extends Error {
  status: number
  cancelled: boolean
  info?: ApiErrorInfo
  /** The request was aborted because the daemon did not answer in time. */
  timedOut = false
  constructor(message: string, status: number, cancelled = false, info?: ApiErrorInfo) {
    super(message)
    this.status = status
    this.cancelled = cancelled
    this.info = info
  }
}

export function isCancelled(err: unknown): boolean {
  return err instanceof ApiError && err.cancelled
}

/**
 * How a request is scheduled (audit FE-03).
 *
 * - `control`: ordinary edits and reads. Times out after CONTROL_TIMEOUT_MS so a hung daemon
 *   cannot leave the UI busy forever.
 * - `long`: simulations and other jobs that can run for minutes (they have Cancel instead of a
 *   timeout). At most LONG_SLOTS run at once; the rest wait in a queue, so long jobs can never
 *   take every one of the browser's ~6 HTTP/1.1 connections to the daemon.
 * - `estop`: never queued, sent at once with high fetch priority on a connection the long lane
 *   cannot exhaust, with a short timeout so the UI learns quickly if it did not land.
 */
export type RequestLane = 'control' | 'long' | 'estop'

export const CONTROL_TIMEOUT_MS = 30_000
export const ESTOP_TIMEOUT_MS = 5_000
export const LONG_SLOTS = 2

let longActive = 0
const longQueue: Array<() => void> = []

function acquireLongSlot(): Promise<void> {
  if (longActive < LONG_SLOTS) {
    longActive++
    return Promise.resolve()
  }
  return new Promise<void>((resolve) => longQueue.push(resolve))
}

function releaseLongSlot() {
  const next = longQueue.shift()
  // hand the slot straight to the next waiter; the count stays the same
  if (next) next()
  else longActive = Math.max(0, longActive - 1)
}

/** For tests: how many long requests are running and waiting. */
export function longLaneStats() {
  return { active: longActive, queued: longQueue.length }
}

interface ApiInit extends RequestInit {
  lane?: RequestLane
  /** Override the lane's timeout (ms); 0 = none. */
  timeoutMs?: number
}

async function apiFetch<T>(path: string, init?: ApiInit): Promise<T> {
  const { lane = 'control', timeoutMs, ...rest } = init ?? {}
  if (lane === 'long') await acquireLongSlot()
  try {
    return await sendRequest<T>(
      path,
      rest,
      lane,
      timeoutMs ?? (lane === 'estop' ? ESTOP_TIMEOUT_MS : lane === 'long' ? 0 : CONTROL_TIMEOUT_MS),
    )
  } finally {
    if (lane === 'long') releaseLongSlot()
  }
}

async function sendRequest<T>(path: string, init: RequestInit, lane: RequestLane, timeoutMs: number): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init.headers as Record<string, string> | undefined) ?? {}),
  }
  if (API_TOKEN) headers['X-Tessera-Token'] = API_TOKEN
  const ctrl = timeoutMs > 0 ? new AbortController() : null
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null
  let res: Response
  try {
    res = await fetch(path, {
      ...init,
      headers,
      ...(ctrl ? { signal: ctrl.signal } : {}),
      ...(lane === 'estop' ? { priority: 'high', keepalive: true } : {}),
    })
  } catch (err) {
    if (ctrl?.signal.aborted) {
      const e = new ApiError(
        `The daemon did not answer within ${Math.round(timeoutMs / 1000)} s (${init.method ?? 'GET'} ${path.split('?')[0]}).`,
        0,
      )
      e.timedOut = true
      throw e
    }
    throw err
  } finally {
    if (timer !== null) clearTimeout(timer)
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    let info: ApiErrorInfo | undefined
    try {
      const body = (await res.json()) as { detail?: unknown; error?: ApiErrorInfo }
      if (typeof body?.detail === 'string') detail = body.detail
      else if (Array.isArray(body?.detail)) {
        // FastAPI request validation: [{loc, msg}, ...]
        detail = (body.detail as Array<{ loc?: unknown[]; msg?: string }>)
          .map((d) => `${(d.loc ?? []).filter((x) => x !== 'body').join('.')}: ${d.msg ?? ''}`)
          .join('; ')
      }
      if (body?.error && typeof body.error.code === 'string') info = body.error
    } catch {
      // ignore json parse failure
    }
    throw new ApiError(detail, res.status, res.headers.get('X-Tessera-Cancelled') === '1', info)
  }
  return (await res.json()) as T
}

export const benchApi = {
  getCatalog: () => apiFetch<CatalogResponse>('/api/catalog'),
  getState: () => apiFetch<BoardStateSnapshot>('/api/state'),

  placeTile: (bay_id: string, part_id: string) =>
    apiFetch<{ state: BoardStateSnapshot }>('/api/tiles', {
      method: 'POST',
      body: JSON.stringify({ bay_id, part_id }),
    }),

  removeTile: (bay_id: string) =>
    apiFetch<{ state: BoardStateSnapshot }>(`/api/tiles/${encodeURIComponent(bay_id)}`, {
      method: 'DELETE',
    }),

  /** Rename pins for this design (display only). A blank label goes back to the pin's own name. */
  setPinLabels: (bay_id: string, labels: Record<string, string>) =>
    apiFetch<{ state: BoardStateSnapshot }>(`/api/tiles/${encodeURIComponent(bay_id)}/pin-labels`, {
      method: 'PUT',
      body: JSON.stringify({ labels }),
    }),

  setRail: (bay_id: string, rail_name: string, voltage_v: number, current_limit_a?: number) =>
    apiFetch<{ state: BoardStateSnapshot }>('/api/rails', {
      method: 'POST',
      body: JSON.stringify({
        bay_id,
        rail_name,
        voltage_v,
        ...(current_limit_a !== undefined ? { current_limit_a } : {}),
      }),
    }),

  clearRail: (bay_id: string, rail_name?: string) => {
    const q = rail_name ? `?rail_name=${encodeURIComponent(rail_name)}` : ''
    return apiFetch<{ state: BoardStateSnapshot }>(`/api/rails/${encodeURIComponent(bay_id)}${q}`, { method: 'DELETE' })
  },

  connectNet: (payload: {
    name: string
    endpoints: EndpointTuple[]
    net_class?: string
    est_current_ma?: number
    max_voltage_v?: number
    min_voltage_v?: number
  }) =>
    apiFetch<{ state: BoardStateSnapshot }>('/api/nets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  disconnectNet: (net_name: string) =>
    apiFetch<{ state: BoardStateSnapshot }>(`/api/nets/${encodeURIComponent(net_name)}`, {
      method: 'DELETE',
    }),

  /** Sticky by default (nets keep their lanes); `fresh` routes from scratch. */
  routeAll: (fresh = false) => apiFetch<{ state: BoardStateSnapshot }>(fresh ? '/api/route?fresh=true' : '/api/route', { method: 'POST' }),
  /** Parallel fabric paths for one net (1-4); null = back to the stacking policy's default. */
  setNetStack: (net_name: string, paths: number | null) =>
    apiFetch<{ result: { net_name: string; stack: number | null; paths_routed: number | null }; state: BoardStateSnapshot }>(
      `/api/nets/${encodeURIComponent(net_name)}/stack`,
      { method: 'PUT', body: JSON.stringify({ paths }) },
    ),
  setStackPolicy: (policy: { preset?: StackPreset } & Partial<Omit<StackPolicyInfo, 'preset' | 'enabled'>>) =>
    apiFetch<{ stack_policy: StackPolicyInfo; state: BoardStateSnapshot }>('/api/routing/stacking', {
      method: 'PUT',
      body: JSON.stringify(policy),
    }),
  getCalibration: () => apiFetch<{ calibration: CalibrationTable; path: string; load_error: string | null }>('/api/calibration'),
  setCalibration: (table: CalibrationTable) =>
    apiFetch<{ calibration: CalibrationTable; state: BoardStateSnapshot }>('/api/calibration', {
      method: 'PUT',
      body: JSON.stringify({ table }),
    }),
  resetCalibration: () => apiFetch<{ calibration: CalibrationTable; state: BoardStateSnapshot }>('/api/calibration', { method: 'DELETE' }),
  runErc: () => apiFetch<{ state: BoardStateSnapshot }>('/api/erc', { method: 'POST' }),
  energize: () =>
    apiFetch<{ result: Record<string, unknown>; state: BoardStateSnapshot }>('/api/energize', {
      method: 'POST',
    }),
  deEnergize: () =>
    apiFetch<{ result: Record<string, unknown>; state: BoardStateSnapshot }>('/api/de-energize', {
      method: 'POST',
    }),
  estop: (reason = 'operator_estop') =>
    apiFetch<{ result: Record<string, unknown>; state: BoardStateSnapshot }>('/api/estop', {
      lane: 'estop',
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  clearEstop: () => apiFetch<{ state: BoardStateSnapshot }>('/api/estop/clear', { method: 'POST' }),
  setSupply: (settings: Partial<SupplySettings>) =>
    apiFetch<{ result: SupplySettings; state: BoardStateSnapshot }>('/api/supply', {
      method: 'POST',
      body: JSON.stringify(settings),
    }),

  // ---- Undo / redo (board and design edits; never power, E-STOP or simulations) ----
  getHistory: () => apiFetch<HistoryInfo>('/api/history'),
  undo: () =>
    apiFetch<{ undone: string; state: BoardStateSnapshot; design: DesignView | null; history: HistoryInfo }>('/api/history/undo', {
      method: 'POST',
    }),
  redo: () =>
    apiFetch<{ redone: string; state: BoardStateSnapshot; design: DesignView | null; history: HistoryInfo }>('/api/history/redo', {
      method: 'POST',
    }),
  /** Every edit between begin and end becomes one undo step (opening a project). */
  historyGroup: (action: 'begin' | 'end', label = '') =>
    apiFetch<{ history: HistoryInfo }>('/api/history/group', { method: 'POST', body: JSON.stringify({ action, label }) }),

  resetBoard: () => apiFetch<{ state: BoardStateSnapshot }>('/api/reset', { method: 'POST' }),
  setBoardProfile: (profile_id: string) =>
    apiFetch<{ state: BoardStateSnapshot }>('/api/board-profile', {
      method: 'POST',
      body: JSON.stringify({ profile_id }),
    }),
  loadPreset: (preset_id: string) =>
    apiFetch<{ state: BoardStateSnapshot }>(`/api/presets/${encodeURIComponent(preset_id)}`, {
      method: 'POST',
    }),

  exportSpice: (include_inductance = true, include_instrument_loads = true) =>
    apiFetch<SpiceExportResponse>('/api/spice/export', {
      method: 'POST',
      body: JSON.stringify({ include_inductance, include_instrument_loads, allow_partial: true }),
    }),

  /** Run an imported SPICE deck as it is (batch ngspice, sandboxed). Whole designs can take minutes. */
  runSpiceDeck: (payload: { deck_name: string; files: Record<string, string>; signals?: string[]; max_points?: number }) =>
    apiFetch<SpiceRunResponse>('/api/spice/run', { lane: 'long', method: 'POST', body: JSON.stringify(payload) }),

  captureScope: <T = OpAmpCaptureResponse | I2CCaptureResponse | PsrrCaptureResponse | CosimCaptureResponse>(payload: {
    mode: ScopeMode
    rf_ohms_list?: number[]
    pullup_ohms?: number
    bus_freq_hz?: number
  }) => apiFetch<T>('/api/instruments/scope', { lane: 'long', method: 'POST', body: JSON.stringify(payload) }),

  runFuzzer: (payload: {
    i_min?: number
    i_max?: number
    coarse_points?: number
    zoom_points?: number
    soa_max_a?: number
    knee_current_a?: number
    test_soa_trip?: boolean
  }) => apiFetch<FuzzerCaptureResponse>('/api/instruments/fuzzer', { lane: 'long', method: 'POST', body: JSON.stringify(payload) }),

  // ---- Design import pipeline (ADR-002) ----
  /** Import stage 1: parse the netlist only (stage 'read'). */
  importDesign: (main: string, files: Record<string, string>, kind?: 'spice' | 'kicad') =>
    apiFetch<{ design: DesignView }>('/api/design/import', { lane: 'long', method: 'POST', body: JSON.stringify({ main, files, kind }) }),
  /** Import stage 2: the netlist is correct (or, with false, go back to checking it; tiles are dropped). */
  confirmDesign: (confirmed = true) =>
    apiFetch<{ design: DesignView }>('/api/design/confirm', { method: 'POST', body: JSON.stringify({ confirmed }) }),
  /** Import stage 3: match parts to tiles; parts with no tile are skipped with a warning. */
  makeDesignTiles: () => apiFetch<{ design: DesignView }>('/api/design/tiles', { lane: 'long', method: 'POST' }),
  getDesign: () => apiFetch<{ design: DesignView | null }>('/api/design'),
  clearDesign: () => apiFetch<{ design: null }>('/api/design', { method: 'DELETE' }),
  updateDesignSettings: (payload: { overrides?: Record<string, string>; rail_voltages?: Record<string, number> }) =>
    apiFetch<{ design: DesignView }>('/api/design/settings', { method: 'POST', body: JSON.stringify(payload) }),
  placeDesign: (refs?: string[]) =>
    apiFetch<DesignPlaceResponse>('/api/design/place', {
      lane: 'long',
      method: 'POST',
      body: JSON.stringify({ refs: refs ?? null, apply: true }),
    }),
  partitionDesign: (assign?: Record<string, number>, verify = true, project_tiles?: boolean) =>
    apiFetch<{ design: DesignView }>('/api/design/partition', {
      lane: 'long',
      method: 'POST',
      body: JSON.stringify({ assign: assign ?? null, verify, project_tiles: project_tiles ?? null }),
    }),
  // ---- ADR-003 project tiles ----
  getBuildSheet: () => apiFetch<{ name: string; markdown: string }>('/api/design/project-tiles/build-sheet'),
  registerProjectTile: (payload: {
    group: string
    values?: Record<string, number>
    height_mm?: number
    board?: 'preset_cell' | 'blade'
    note?: string
  }) =>
    apiFetch<{ record: ProjectTileRecord; design: DesignView }>('/api/design/project-tiles', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  /** Store pin labels on a registered project tile (its ID chip); the tile keeps its ID. */
  setProjectTilePinLabels: (id: string, labels: Record<string, string>) =>
    apiFetch<{ record: ProjectTileRecord; design: DesignView }>(`/api/design/project-tiles/${encodeURIComponent(id)}/pin-labels`, {
      method: 'PUT',
      body: JSON.stringify({ labels }),
    }),
  removeProjectTile: (id: string) =>
    apiFetch<{ design: DesignView }>(`/api/design/project-tiles/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  evaluateDesign: (opts: { subccts?: number[]; analyses?: string[]; band?: BandSettings; corners?: boolean } = {}) =>
    apiFetch<{ evaluation: EvaluationInfo; design: DesignView }>('/api/design/evaluate', {
      lane: 'long',
      method: 'POST',
      body: JSON.stringify({
        subccts: opts.subccts ?? null,
        analyses: opts.analyses ?? null,
        band: opts.band ?? null,
        corners: opts.corners ?? false,
      }),
    }),
  recombineDesign: (analyses?: string[]) =>
    apiFetch<{ recombination: RecombinationInfo; design: DesignView }>('/api/design/recombine', {
      lane: 'long',
      method: 'POST',
      body: JSON.stringify({ analyses: analyses ?? null }),
    }),
  cancelSim: (jobId?: string) =>
    apiFetch<{ cancelled: boolean; detail?: string; job?: SimJob }>('/api/sim/cancel', {
      lane: 'estop',
      timeoutMs: CONTROL_TIMEOUT_MS,
      method: 'POST',
      body: JSON.stringify({ job_id: jobId ?? null }),
    }),
  getDesignReport: () => apiFetch<{ name: string; markdown: string }>('/api/design/report'),
  loadSubcct: (index: number) => apiFetch<SubCctLoadResponse>(`/api/design/subcct/${index}/load`, { lane: 'long', method: 'POST' }),
  getSubcctDeck: (index: number, mode: 'matrix' | 'ideal' = 'matrix') =>
    apiFetch<SubCctDeckInfo>(`/api/design/subcct/${index}/deck?mode=${mode}`),
  getDesignDeck: () => apiFetch<{ name: string; deck: string }>('/api/design/deck'),
  exportDesign: () => apiFetch<{ workspace: Record<string, unknown> | null }>('/api/design/workspace'),
  restoreDesign: (workspace: Record<string, unknown>) =>
    apiFetch<{ design: DesignView; notices?: string[] }>('/api/design/workspace', { method: 'PUT', body: JSON.stringify({ workspace }) }),

  captureLogicAnalyzer: (include_yosys_stats = false) =>
    apiFetch<LogicAnalyzerResponse>('/api/instruments/logic-analyzer', {
      lane: 'long',
      method: 'POST',
      body: JSON.stringify({ include_yosys_stats }),
    }),
}

export function getWebSocketUrl(): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const query = API_TOKEN ? `?token=${encodeURIComponent(API_TOKEN)}` : ''
  return `${proto}//${window.location.host}/ws/events${query}`
}
