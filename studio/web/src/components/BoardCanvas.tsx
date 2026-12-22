import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { NumberInput } from './NumberInput'
import {
  Activity,
  AlertTriangle,
  Cable,
  Crosshair,
  Lightbulb,
  Pencil,
  Redo2,
  Route,
  Undo2,
  Unlink,
  CheckCircle2,
  Code2,
  Copy,
  Cpu,
  GripVertical,
  Plus,
  ShieldAlert,
  Sliders,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import { benchApi } from '../api/client'
import { ABUS_LIMIT_V, FABRIC_ORDER, FABRIC_STYLES, fabricClass, type FabricClass } from '../lib/fabric'
import { bayRange, fabricSummary, profileLabel, zoneBays } from '../lib/board'
import { endpointText, isRenamed, pinLabel } from '../lib/pinLabels'
import { PinLabelEditor } from './PinLabelEditor'
import { FabricPanel, NetPathsSelect } from './FabricPanel'
import { ContextMenu, type MenuItem, type MenuState } from './ContextMenu'
import { useLinkUp } from '../lib/link'
import { LockShield, useLock } from '../lib/lock'
import { READING_SOURCE } from '../lib/readings'
import { ERC_HINTS, type IssueRefs } from '../lib/issues'
import { moveNetToHv as moveNetToHvApi } from '../lib/boardActions'
import type { DesignView } from '../types/design'
import type {
  BaySpecInfo,
  BoardStateSnapshot,
  CatalogResponse,
  EndpointTuple,
  LogicalNetItem,
  RouteAllocation,
  SpiceExportResponse,
  TileDef,
  ZoneType,
} from '../types/bench'

interface BoardCanvasProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
  onAction: (label: string, fn: () => Promise<void>) => void
  /** Saving pin names on a project tile refreshes the design view. */
  onDesign?: (d: DesignView) => void
  /** Jump to and highlight what an error is about (from an error banner or the blocked-action dialog). */
  focus?: BoardFocus | null
  /** Undo / redo one step (the daemon's history); absent while another action runs. */
  onHistory?: (verb: 'undo' | 'redo') => void
}

/** A request to show bays / pins / nets on the floorplan. A new `nonce` re-runs it. */
export type BoardFocus = IssueRefs & { nonce: number; tab?: 'erc' | 'nets' }

const FLASH_MS = 3600

const ZONE_STYLE: Record<ZoneType, { border: string; header: string; pill: string; accent: string; stripe: string; label: string }> = {
  DIGITAL: {
    stripe: 'bg-signal-400',
    label: 'text-signal-300',
    border: 'border-signal-500/40',
    header: 'text-signal-300',
    pill: 'bg-signal-500/15 text-signal-300 border-signal-500/40',
    accent: '#4fb3da',
  },
  ANALOG: {
    stripe: 'bg-zone-analog',
    label: 'text-zone-analog',
    border: 'border-zone-analog/40',
    header: 'text-zone-analog',
    pill: 'bg-zone-analog/15 text-zone-analog border-zone-analog/40',
    accent: '#b49cff',
  },
  POWER: {
    stripe: 'bg-zone-power',
    label: 'text-zone-power',
    border: 'border-zone-power/40',
    header: 'text-zone-power',
    pill: 'bg-zone-power/15 text-zone-power border-zone-power/40',
    accent: '#f0839a',
  },
}

function fabricColor(resource: string): string {
  return FABRIC_STYLES[fabricClass(resource)].color
}

interface RailDraft {
  v: number
  ocp: number
  /** the daemon's values when the user started editing */
  fromV: number
  fromOcp: number
}

function refsBay(refs: IssueRefs): string | undefined {
  return refs.bays[0] ?? refs.pins[0]?.split('.')[0]
}

function scrollToBay(bay: string | undefined) {
  if (!bay) return
  document.querySelector<HTMLElement>(`[data-testid="bay-card-${bay}"]`)?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
}

function sameCoords(a: Record<string, { x: number; y: number }>, b: Record<string, { x: number; y: number }>): boolean {
  const ka = Object.keys(a)
  if (ka.length !== Object.keys(b).length) return false
  for (const k of ka) {
    const p = a[k]
    const q = b[k]
    if (!q || Math.abs(p.x - q.x) > 0.25 || Math.abs(p.y - q.y) > 0.25) return false
  }
  return true
}

function endpointKey(ep: EndpointTuple): string {
  const [target, port] = ep
  if (typeof port === 'number') return `${target}.P${port}`
  if (/^\d+$/.test(String(port))) return `${target}.P${port}`
  if (target.startsWith('RC')) return `${target}.${String(port).toUpperCase()}`
  return target.toUpperCase()
}

export function BoardCanvas({ catalog, state, onAction, onDesign, focus, onHistory }: BoardCanvasProps) {
  const { block } = useLock()
  // The board only locks while rails are live (fixing things with E-STOP latched is allowed).
  const locked = state.power_enabled
  // Rail readings only mean something while the bench is on and the daemon is telling us about it.
  const linkUp = useLinkUp()
  const showReadings = state.power_enabled && linkUp
  const [menu, setMenu] = useState<MenuState | null>(null)
  // what is highlighted after "show on board"; cleared after a few seconds
  const [flash, setFlash] = useState<IssueRefs | null>(null)
  const [zoneFilter, setZoneFilter] = useState<'ALL' | ZoneType>('ALL')
  const [pickedTile, setPickedTile] = useState<string | null>(null)
  const [selectedBay, setSelectedBay] = useState<string>('D1')
  const [inspectorTab, setInspectorTab] = useState<'erc' | 'nets' | 'spice'>('erc')
  const [hoveredNet, setHoveredNet] = useState<string | null>(null)
  const [selectedNet, setSelectedNet] = useState<string | null>(null)
  const [hiddenFabric, setHiddenFabric] = useState<Partial<Record<FabricClass, boolean>>>({})

  // Interactive pin-to-pin net builder state
  const [draftEndpoints, setDraftEndpoints] = useState<EndpointTuple[]>([])
  const [draftNetName, setDraftNetName] = useState<string>('NET_1')
  const [draftNetClass, setDraftNetClass] = useState<string>('AUTO')
  const [draftMaxV, setDraftMaxV] = useState<number>(3.3)
  const [draftCurrentMa, setDraftCurrentMa] = useState<number>(3.0)

  // Live SPICE preview
  // The export belongs to one board revision (nets + routing); it is "loading" until it matches.
  const spiceFor = useMemo(() => ({ nets: state.nets, routing: state.routing }), [state.nets, state.routing])
  const [spiceResult, setSpiceResult] = useState<{ for: typeof spiceFor; data: SpiceExportResponse | null } | null>(null)
  const spiceExport = spiceResult?.data ?? null
  const spiceLoading = spiceResult?.for !== spiceFor
  const [copiedSpice, setCopiedSpice] = useState(false)

  // Rail editor drafts (audit FE-05). Only fields the user has edited are kept, together with the
  // daemon value they were edited from. A snapshot that leaves that value alone keeps the draft;
  // when the daemon's value really changes (Apply, undo, another tab) the draft gives way to it.
  const [railDrafts, setRailDrafts] = useState<Record<string, RailDraft>>({})

  /** Select and highlight what refs name (state only; scrolling is separate). */
  const selectRefs = (refs: IssueRefs, tab?: 'erc' | 'nets') => {
    const bay = refsBay(refs)
    if (bay) setSelectedBay(bay)
    if (refs.nets[0]) setSelectedNet(refs.nets[0])
    setInspectorTab(tab ?? (bay || !refs.nets.length ? 'erc' : 'nets'))
    setFlash(refs)
  }
  const showRefs = (refs: IssueRefs, tab?: 'erc' | 'nets') => {
    selectRefs(refs, tab)
    scrollToBay(refsBay(refs))
  }

  // A new "show on board" request from the parent: select during render, scroll after commit.
  const [seenFocus, setSeenFocus] = useState<BoardFocus | null | undefined>(null)
  if (focus && focus !== seenFocus) {
    setSeenFocus(focus)
    selectRefs(focus, focus.tab)
  }
  useEffect(() => {
    if (focus) scrollToBay(refsBay(focus))
  }, [focus])

  useEffect(() => {
    if (!flash) return
    const t = window.setTimeout(() => setFlash(null), FLASH_MS)
    return () => window.clearTimeout(t)
  }, [flash])

  // SVG overlay coordinate measurement
  const boardRef = useRef<HTMLDivElement | null>(null)
  const pinRefs = useRef<Map<string, HTMLElement>>(new Map())
  const [pinCoords, setPinCoords] = useState<Record<string, { x: number; y: number }>>({})

  const registerPinRef = useCallback(
    (key: string) => (el: HTMLElement | null) => {
      if (el) pinRefs.current.set(key, el)
      else pinRefs.current.delete(key)
    },
    [],
  )

  const recomputeCoords = useCallback(() => {
    const container = boardRef.current
    if (!container) return
    const cRect = container.getBoundingClientRect()
    const next: Record<string, { x: number; y: number }> = {}
    pinRefs.current.forEach((el, key) => {
      const r = el.getBoundingClientRect()
      next[key] = {
        x: r.left - cRect.left + r.width / 2,
        y: r.top - cRect.top + r.height / 2,
      }
    })
    // only commit when a pin actually moved (identical snapshots used to cost a second render)
    setPinCoords((prev) => (sameCoords(prev, next) ? prev : next))
  }, [])

  useLayoutEffect(() => {
    recomputeCoords()
    const el = boardRef.current
    if (!el) return
    const ro = new ResizeObserver(() => recomputeCoords())
    ro.observe(el)
    window.addEventListener('resize', recomputeCoords)
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', recomputeCoords)
    }
    // snapshots are structurally shared (lib/shareStructure), so these change only on real edits
  }, [recomputeCoords, state.seated_tiles, state.nets, state.routing, state.bay_rails, state.pin_labels])

  const railServer = useCallback(
    (bid: string, rname: string): { v: number; ocp: number } => {
      const bay = catalog.board_spec.bays[bid]
      const rails = state.bay_rails[bid] ?? {}
      const ocps = state.bay_ocp_limits[bid] ?? {}
      const gnd = rname === 'GND' || rname === 'PGND'
      const v = rname in rails ? rails[rname] : gnd ? 0.0 : rname === 'VNEG' ? -12.0 : bay?.zone === 'DIGITAL' ? 3.3 : 12.0
      const ocp = rname in ocps ? ocps[rname] : gnd || !bay ? 0.0 : catalog.zone_default_ocp_a[bay.zone]
      return { v, ocp }
    },
    [catalog, state.bay_rails, state.bay_ocp_limits],
  )

  /** The value shown in the rail editor: the user's draft if it is still current, else the daemon's. */
  const railValue = (bid: string, rname: string): { v: number; ocp: number; dirty: boolean } => {
    const server = railServer(bid, rname)
    const d = railDrafts[`${bid}:${rname}`]
    if (d && d.fromV === server.v && d.fromOcp === server.ocp) {
      return { v: d.v, ocp: d.ocp, dirty: d.v !== server.v || d.ocp !== server.ocp }
    }
    return { ...server, dirty: false }
  }

  const editRail = (bid: string, rname: string, patch: Partial<{ v: number; ocp: number }>) => {
    const server = railServer(bid, rname)
    const cur = railValue(bid, rname)
    setRailDrafts((prev) => ({
      ...prev,
      [`${bid}:${rname}`]: { v: cur.v, ocp: cur.ocp, ...patch, fromV: server.v, fromOcp: server.ocp },
    }))
  }

  const dropRailDraft = (key: string) =>
    setRailDrafts((prev) => {
      if (!(key in prev)) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })

  // Refresh SPICE export whenever SPICE tab is open and nets/routing change
  useEffect(() => {
    if (inspectorTab !== 'spice') return
    let cancelled = false
    benchApi
      .exportSpice(true, true)
      .then((res) => {
        if (!cancelled) setSpiceResult({ for: spiceFor, data: res })
      })
      .catch(() => {
        if (!cancelled) setSpiceResult({ for: spiceFor, data: null })
      })
    return () => {
      cancelled = true
    }
  }, [inspectorTab, spiceFor])

  const filteredTiles = useMemo(
    () =>
      // planned project tiles exist only on a placement until they are assembled and registered
      catalog.tiles.filter((t) => t.project_tile !== 'planned' && (zoneFilter === 'ALL' || t.preferred_zone === zoneFilter)),
    [catalog.tiles, zoneFilter],
  )

  const errorBays = useMemo(() => new Set(state.erc.errors.map((e) => e.bay_id).filter(Boolean) as string[]), [state.erc.errors])

  const allocByNet = useMemo(() => {
    const m: Record<string, RouteAllocation> = {}
    for (const a of state.routing?.allocations ?? []) m[a.net_name] = a
    return m
  }, [state.routing])

  const toggleDraftEndpoint = (ep: EndpointTuple) => {
    const key = endpointKey(ep)
    if (locked) {
      block(`wire ${key} into a new net`, typeof ep[1] === 'number' ? { pins: [key], bays: [ep[0]] } : undefined)
      return
    }
    setDraftEndpoints((prev) => {
      const exists = prev.some((p) => endpointKey(p) === key)
      if (exists) return prev.filter((p) => endpointKey(p) !== key)
      return [...prev, ep]
    })
  }

  const commitDraftNet = () => {
    if (draftEndpoints.length < 2 || !draftNetName.trim()) return
    const name = draftNetName.trim()
    onAction(`connect ${name}`, async () => {
      await benchApi.connectNet({
        name,
        endpoints: draftEndpoints,
        net_class: draftNetClass,
        est_current_ma: draftCurrentMa,
        max_voltage_v: draftMaxV,
      })
      setDraftEndpoints([])
      setDraftNetName(`NET_${state.nets.length + 2}`)
    })
  }

  const handleDropTile = (bayId: string, partId: string) => {
    if (locked) {
      block(`place ${partId} in ${bayId}`, { bays: [bayId] })
      return
    }
    setSelectedBay(bayId)
    setPickedTile(null)
    onAction(`place ${partId} in ${bayId}`, async () => {
      await benchApi.placeTile(bayId, partId)
    })
  }

  const activeNetName = hoveredNet ?? selectedNet
  const activeAlloc = activeNetName ? allocByNet[activeNetName] : null

  // Nets named by an ERC error: drawn in the locked warn colour with a flag on the wire.
  const ercNetCodes = useMemo(() => {
    const m: Record<string, string> = {}
    for (const e of state.erc.errors) if (e.net_name && !m[e.net_name]) m[e.net_name] = e.code
    return m
  }, [state.erc.errors])

  // Analog bays whose rails exceed the CH446Q limit while some of their nets ride ABUS.
  // `over` marks nets whose declared swing itself exceeds the limit (what ERC blocks);
  // the rest are safe only as long as they stay inside their declared envelope.
  const abusOverrides = useMemo(() => {
    const out: Record<string, { rails: number; nets: Array<{ name: string; over: boolean }> }> = {}
    for (const bayId of zoneBays(catalog, 'ANALOG')) {
      const rails = state.bay_rails[bayId] ?? {}
      const swing = Math.max(Math.abs(rails.VPOS ?? 0), Math.abs(rails.VNEG ?? 0))
      if (swing <= ABUS_LIMIT_V) continue
      const nets = (state.routing?.allocations ?? [])
        .filter((a) => fabricClass(a.resource) === 'ABUS')
        .map((a) => state.nets.find((n) => n.name === a.net_name))
        .filter((n): n is LogicalNetItem => !!n && n.endpoints.some((ep) => ep[0] === bayId))
        .map((n) => ({
          name: n.name,
          over: Math.max(Math.abs(n.max_voltage_v), Math.abs(n.min_voltage_v)) > ABUS_LIMIT_V || !!ercNetCodes[n.name],
        }))
      if (nets.length) out[bayId] = { rails: swing, nets }
    }
    return out
  }, [catalog, state.bay_rails, state.routing, state.nets, ercNetCodes])

  const moveNetToHv = (netName: string) => {
    if (locked) {
      block(`move ${netName} to HV_ABUS`, { nets: [netName] })
      return
    }
    onAction(`move ${netName} to HV_ABUS`, () => moveNetToHvApi(state, netName))
  }

  const digitalBays = zoneBays(catalog, 'DIGITAL')
  const analogBays = zoneBays(catalog, 'ANALOG')
  const powerBays = zoneBays(catalog, 'POWER')
  const profiles = catalog.board_spec.profiles ?? []
  const profileId = catalog.board_spec.profile_id ?? ''
  const changeProfile = (id: string) => {
    if (id === profileId) return
    if (locked) {
      block('change the board profile')
      return
    }
    onAction(`board profile ${id}`, async () => {
      await benchApi.setBoardProfile(id)
    })
  }

  // ---- Right-click menus ------------------------------------------------------------------------
  const [renameTarget, setRenameTarget] = useState<{ bay: string; pin: number; n: number } | null>(null)
  useEffect(() => {
    if (!renameTarget) return
    const t = window.setTimeout(() => {
      const el = document.querySelector<HTMLInputElement>(`input[aria-label="Name for ${renameTarget.bay} pin ${renameTarget.pin}"]`)
      el?.scrollIntoView?.({ block: 'center' })
      el?.focus()
    }, 0)
    return () => window.clearTimeout(t)
  }, [renameTarget])

  const openMenu = (e: React.MouseEvent, items: MenuItem[]) => {
    e.preventDefault()
    e.stopPropagation()
    setMenu({ x: e.clientX, y: e.clientY, items })
  }

  /** A menu entry for a change the energized lock refuses: selecting it explains the lock. */
  const guarded = (label: string, what: string, run: () => void, extra: Partial<MenuItem> = {}, refs?: Partial<IssueRefs>): MenuItem => ({
    label,
    locked,
    onSelect: () => (locked ? block(what, refs) : run()),
    ...extra,
  })

  const issuesFor = (pred: (e: { bay_id: string | null; net_name: string | null; message: string }) => boolean) =>
    state.erc.errors.filter(pred)

  const netItems = (netName: string): MenuItem[] => {
    const net = state.nets.find((n) => n.name === netName)
    const alloc = allocByNet[netName]
    const errs = issuesFor((er) => er.net_name === netName)
    const items: MenuItem[] = [
      { kind: 'header', label: netName, detail: alloc ? `${alloc.resource}` : 'not routed' },
      {
        label: 'Highlight net',
        icon: <Crosshair className="h-3.5 w-3.5" />,
        onSelect: () => {
          setSelectedNet(netName)
          setFlash({ bays: [], nets: [netName], pins: (net?.endpoints ?? []).filter((ep) => typeof ep[1] === 'number').map(endpointKey) })
        },
      },
      {
        label: 'Inspect in Nets panel',
        icon: <Cable className="h-3.5 w-3.5" />,
        onSelect: () => {
          setSelectedNet(netName)
          setInspectorTab('nets')
        },
      },
    ]
    if (errs.length)
      items.push({
        label: `Show ERC ${errs.length === 1 ? 'error' : `errors (${errs.length})`}`,
        icon: <ShieldAlert className="h-3.5 w-3.5 text-safety-warn" />,
        onSelect: () => showRefs({ bays: [], pins: [], nets: [netName] }, 'erc'),
      })
    if (alloc && fabricClass(alloc.resource) === 'ABUS')
      items.push(
        guarded(
          'Move to HV_ABUS (±15 V)',
          `move ${netName} to HV_ABUS`,
          () => moveNetToHv(netName),
          { icon: <Zap className="h-3.5 w-3.5" /> },
          { nets: [netName] },
        ),
      )
    items.push(
      guarded(
        'Disconnect net',
        `disconnect ${netName}`,
        () =>
          onAction(`disconnect ${netName}`, async () => {
            await benchApi.disconnectNet(netName)
          }),
        { icon: <Unlink className="h-3.5 w-3.5" />, danger: true },
        { nets: [netName] },
      ),
    )
    return items
  }

  const openNetMenu = (e: React.MouseEvent, netName: string) => openMenu(e, netItems(netName))

  const openBayMenu = (e: React.MouseEvent, bayId: string) => {
    const bay = catalog.board_spec.bays[bayId]
    if (!bay) return
    const tile = state.seated_tiles[bayId]
    const hasRails = Object.keys(state.bay_rails[bayId] ?? {}).length > 0
    const errs = issuesFor((er) => er.bay_id === bayId)
    const items: MenuItem[] = [
      { kind: 'header', label: `Bay ${bayId}`, detail: tile ? tile.part_id : `${bay.zone.toLowerCase()}, empty` },
      {
        label: 'Rails and current limits',
        icon: <Sliders className="h-3.5 w-3.5" />,
        onSelect: () => {
          setSelectedBay(bayId)
          setInspectorTab('erc')
        },
      },
    ]
    if (errs.length)
      items.push({
        label: `Show ERC ${errs.length === 1 ? 'error' : `errors (${errs.length})`}`,
        icon: <ShieldAlert className="h-3.5 w-3.5 text-safety-warn" />,
        onSelect: () => showRefs({ bays: [bayId], pins: [], nets: [] }, 'erc'),
      })
    items.push({ kind: 'separator' })
    if (pickedTile)
      items.push(
        guarded(
          `Place ${pickedTile} here`,
          `place ${pickedTile} in ${bayId}`,
          () => handleDropTile(bayId, pickedTile),
          { icon: <Plus className="h-3.5 w-3.5" /> },
          { bays: [bayId] },
        ),
      )
    if (!tile)
      items.push({
        label: `Show ${bay.zone.toLowerCase()} tiles`,
        hint: 'Filter the tile library to tiles for this zone, then click one and click the bay',
        icon: <Cpu className="h-3.5 w-3.5" />,
        onSelect: () => {
          setZoneFilter(bay.zone)
          setSelectedBay(bayId)
        },
      })
    if (tile) {
      items.push({
        label: 'Rename pins…',
        icon: <Pencil className="h-3.5 w-3.5" />,
        onSelect: () => {
          setSelectedBay(bayId)
          setInspectorTab('erc')
          setRenameTarget({ bay: bayId, pin: 1, n: Date.now() })
        },
      })
    }
    if (hasRails)
      items.push(
        guarded(
          'Clear rails',
          `clear the rails on ${bayId}`,
          () =>
            onAction(`clear rails ${bayId}`, async () => {
              await benchApi.clearRail(bayId)
            }),
          { icon: <X className="h-3.5 w-3.5" />, danger: true },
          { bays: [bayId] },
        ),
      )
    if (tile)
      items.push(
        guarded(
          `Remove ${tile.part_id}`,
          `remove the tile from ${bayId}`,
          () =>
            onAction(`remove ${bayId}`, async () => {
              await benchApi.removeTile(bayId)
            }),
          { icon: <Trash2 className="h-3.5 w-3.5" />, danger: true },
          { bays: [bayId] },
        ),
      )
    openMenu(e, items)
  }

  const openPinMenu = (e: React.MouseEvent, bayId: string, pnum: number) => {
    const tile = state.seated_tiles[bayId]
    const pinDef = tile?.pins[String(pnum)]
    const ep: EndpointTuple = [bayId, pnum]
    const key = endpointKey(ep)
    const inDraft = draftEndpoints.some((d) => endpointKey(d) === key)
    const nets = state.nets.filter((n) => n.endpoints.some((x) => endpointKey(x) === key))
    const usedTaps = new Set(state.nets.flatMap((n) => n.endpoints.map((x) => String(x[0]))))
    const probes = catalog.board_spec.instruments.filter((i) => i.startsWith('SCOPE') && !usedTaps.has(i)).slice(0, 1)
    if (catalog.board_spec.bays[bayId]?.zone === 'DIGITAL' && catalog.board_spec.instruments.includes('LOGIC_ANALYZER'))
      probes.push('LOGIC_ANALYZER')
    const items: MenuItem[] = [
      { kind: 'header', label: key, detail: pinDef ? `${pinLabel(state, bayId, pnum)} · ${pinDef.role}` : 'no tile' },
      guarded(
        inDraft ? 'Remove from new net' : 'Add to new net',
        `wire ${key} into a new net`,
        () => toggleDraftEndpoint(ep),
        { icon: <Cable className="h-3.5 w-3.5" /> },
        { pins: [key], bays: [bayId] },
      ),
      ...probes.map((inst) =>
        guarded(
          `Probe with ${inst}`,
          `probe ${key}`,
          () => {
            setDraftEndpoints([ep, [inst, 'IN']])
            setDraftNetName(`PROBE_${bayId}_P${pnum}`)
          },
          {
            icon: <Activity className="h-3.5 w-3.5" />,
            hint: 'Starts a new net from this pin to the instrument tap; press Connect to wire it',
          },
          { pins: [key], bays: [bayId] },
        ),
      ),
    ]
    if (pinDef)
      items.push({
        label: 'Rename pin…',
        icon: <Pencil className="h-3.5 w-3.5" />,
        onSelect: () => {
          setSelectedBay(bayId)
          setInspectorTab('erc')
          setRenameTarget({ bay: bayId, pin: pnum, n: Date.now() })
        },
      })
    for (const n of nets) {
      items.push({ kind: 'separator' })
      items.push(...netItems(n.name))
    }
    openMenu(e, items)
  }

  const openBoardMenu = (e: React.MouseEvent) => {
    const items: MenuItem[] = [
      { kind: 'header', label: profileLabel(catalog), detail: `${state.nets.length} nets` },
      guarded(
        'Route all',
        'route the board',
        () =>
          onAction('route', async () => {
            await benchApi.routeAll()
          }),
        { icon: <Route className="h-3.5 w-3.5" /> },
      ),
      {
        label: state.erc.errors.length ? `Show ERC errors (${state.erc.errors.length})` : 'Show ERC and rails',
        icon: <ShieldAlert className="h-3.5 w-3.5" />,
        onSelect: () => showRefs({ bays: [], pins: [], nets: [] }, 'erc'),
      },
    ]
    const hist = state.history
    if (onHistory && hist && (hist.can_undo || hist.can_redo)) {
      items.push({ kind: 'separator' })
      const step = (verb: 'undo' | 'redo') => {
        const top = verb === 'undo' ? hist.undo[0] : hist.redo[0]
        const can = verb === 'undo' ? hist.can_undo : hist.can_redo
        const label = `${verb === 'undo' ? 'Undo' : 'Redo'}${top ? ` “${top.label}”` : ''}`
        const keys = verb === 'undo' ? 'Ctrl+Z' : 'Ctrl+Shift+Z'
        if (!can)
          return {
            label,
            icon: verb === 'undo' ? <Undo2 className="h-3.5 w-3.5" /> : <Redo2 className="h-3.5 w-3.5" />,
            disabled: `Nothing to ${verb}`,
            onSelect: () => undefined,
          } as MenuItem
        // steps that change the circuit are refused while energized; the lock explains it
        const live = !!top?.live_ok
        return guarded(label, `${verb} “${top?.label ?? ''}”`, () => onHistory(verb), {
          icon: verb === 'undo' ? <Undo2 className="h-3.5 w-3.5" /> : <Redo2 className="h-3.5 w-3.5" />,
          hint: keys,
          ...(live ? { locked: false, onSelect: () => onHistory(verb) } : {}),
        })
      }
      items.push(step('undo'), step('redo'))
    }
    if (draftEndpoints.length)
      items.push({ label: 'Clear new-net selection', icon: <X className="h-3.5 w-3.5" />, onSelect: () => setDraftEndpoints([]) })
    if (Object.values(hiddenFabric).some(Boolean))
      items.push({ label: 'Show all routing layers', icon: <Cable className="h-3.5 w-3.5" />, onSelect: () => setHiddenFabric({}) })
    openMenu(e, items)
  }

  const flashBays = new Set([...(flash?.bays ?? []), ...(flash?.pins ?? []).map((p) => p.split('.')[0])])
  const flashPins = new Set(flash?.pins ?? [])

  const renderBayCard = (bayId: string) => {
    const bay: BaySpecInfo | undefined = catalog.board_spec.bays[bayId]
    if (!bay) return null
    const zStyle = ZONE_STYLE[bay.zone]
    const tile: TileDef | undefined = state.seated_tiles[bayId]
    const rails = state.bay_rails[bayId] ?? {}
    const telem = state.telemetry[bayId]
    const hasErr = errorBays.has(bayId)
    const isSelected = selectedBay === bayId

    return (
      // eslint-disable-next-line jsx-a11y/no-static-element-interactions, jsx-a11y/click-events-have-key-events -- mouse and drag target; keyboard uses the bay-select button in the header
      <div
        key={bayId}
        data-testid={`bay-card-${bayId}`}
        onDragOver={(e) => {
          if (!state.power_enabled) e.preventDefault()
        }}
        onDrop={(e) => {
          e.preventDefault()
          const pid = e.dataTransfer.getData('text/plain')
          if (pid) handleDropTile(bayId, pid)
        }}
        onContextMenu={(e) => openBayMenu(e, bayId)}
        data-flash={flashBays.has(bayId) || undefined}
        onClick={() => {
          if (pickedTile) {
            handleDropTile(bayId, pickedTile)
          } else {
            setSelectedBay(bayId)
          }
        }}
        className={`relative rounded-md border transition-colors flex flex-col justify-between px-2.5 pt-3 pb-2 cursor-pointer ${
          flashBays.has(bayId) ? 'issue-flash' : ''
        } ${tile ? 'bezel' : 'bg-panel-925/80 border-dashed'} ${
          hasErr
            ? 'border-safety-warn border-solid ring-2 ring-safety-warn/30'
            : isSelected
              ? 'border-signal-400 border-solid ring-1 ring-signal-400/40'
              : 'border-panel-800 hover:border-panel-600'
        }`}
      >
        {/* Zone keying stripe, like the coloured edge on a seated tile */}
        <span
          aria-hidden
          className={`absolute left-2.5 right-2.5 top-0 h-[3px] rounded-b-sm ${zStyle.stripe} ${tile ? '' : 'opacity-30'}`}
        />
        {/* Bay Header */}
        <div className="flex items-center justify-between gap-1 mb-1.5">
          <button
            type="button"
            data-testid={`bay-select-${bayId}`}
            aria-pressed={isSelected}
            aria-label={
              pickedTile
                ? `Place ${pickedTile} in bay ${bayId}`
                : `Bay ${bayId}, ${bay.zone.toLowerCase()}, ${tile ? tile.part_id : 'empty'}${isSelected ? ', selected' : ''}`
            }
            onClick={(e) => {
              e.stopPropagation()
              if (pickedTile) handleDropTile(bayId, pickedTile)
              else setSelectedBay(bayId)
            }}
            className="flex items-center gap-1.5 min-w-0 text-left cursor-pointer rounded-sm"
          >
            <span className={`text-[12px] font-mono font-bold ${zStyle.header}`}>{bayId}</span>
            <span className={`text-[14px] font-semibold truncate ${tile ? 'text-panel-50' : 'text-panel-500 font-medium'}`}>
              {tile ? tile.part_id : 'Empty'}
            </span>
          </button>
          <div className="flex items-center gap-1 shrink-0">
            {hasErr && <ShieldAlert className="h-3.5 w-3.5 text-safety-warn" />}
            {tile && !state.power_enabled && (
              <button
                type="button"
                title={`Remove tile from ${bayId}`}
                onClick={(e) => {
                  e.stopPropagation()
                  onAction(`remove ${bayId}`, async () => {
                    await benchApi.removeTile(bayId)
                  })
                }}
                className="p-0.5 rounded text-panel-500 hover:text-rose-400 hover:bg-panel-800 cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {/* Dedicated rail badges: the set voltage, plus the current while energized */}
        <div className="flex flex-wrap gap-1 mb-2 min-h-[20px]">
          {Object.keys(rails).length === 0 ? (
            <span className="text-[11px] text-panel-500">No rails set</span>
          ) : (
            Object.entries(rails).map(([rname, v]) => {
              const rTelem = telem?.rails?.[rname]
              const isOver = tile && rname !== 'GND' && rname !== 'PGND' && rname !== 'VNEG' && v > tile.v_supply_max
              return (
                <span
                  key={rname}
                  className={`readout px-1.5 py-0.5 rounded-sm text-[11px] font-mono tabular-nums ${
                    isOver ? 'text-rose-300 font-bold ring-1 ring-rose-500/70' : showReadings ? 'text-emerald-300' : 'text-panel-300'
                  }`}
                >
                  <span className="text-panel-500">{rname}</span> {v.toFixed(2)} V
                  {showReadings && rTelem && rTelem.current_ma > 0 ? ` · ${rTelem.current_ma.toFixed(0)}mA` : ''}
                </span>
              )
            })
          )}
        </div>

        {/* Signal / Power Pins Grid */}
        <div className="grid grid-cols-2 gap-1">
          {Array.from({ length: bay.num_pins }, (_, idx) => {
            const pnum = idx + 1
            const pinDef = tile?.pins[String(pnum)]
            const ep: EndpointTuple = [bayId, pnum]
            const eKey = endpointKey(ep)
            const inDraft = draftEndpoints.some((d) => endpointKey(d) === eKey)
            const isBridge = bay.bridge_pins.includes(pnum) && bay.zone === 'DIGITAL'
            const isOd = bay.od_pins.includes(pnum)
            const shown = pinDef ? pinLabel(state, bayId, pnum) : '—'
            const renamed = !!pinDef && isRenamed(state, bayId, pnum)
            return (
              <button
                key={pnum}
                ref={registerPinRef(eKey)}
                type="button"
                data-pin={eKey}
                aria-label={`Bay ${bayId} pin ${pnum}${pinDef ? `, ${shown}, ${pinDef.role}` : ', no tile'}${inDraft ? ', in new net' : ''}`}
                aria-pressed={inDraft}
                onClick={(e) => {
                  e.stopPropagation()
                  toggleDraftEndpoint(ep)
                }}
                onContextMenu={(e) => openPinMenu(e, bayId, pnum)}
                title={
                  pinDef
                    ? `${bayId}.P${pnum} ${renamed ? `${shown} (pin ${pinDef.name}, ` : `${pinDef.name} (`}${pinDef.role}, max ${pinDef.max_v}V)`
                    : `${bayId}.P${pnum}`
                }
                data-flash={flashPins.has(eKey) || undefined}
                className={`px-1.5 py-[3px] rounded-sm border text-left text-[11px] font-mono flex items-center justify-between gap-1 transition-colors cursor-pointer ${
                  flashPins.has(eKey) ? 'issue-flash-pin' : ''
                } ${
                  inDraft
                    ? 'bg-signal-500/25 border-signal-400 text-signal-50'
                    : `bg-panel-950 border-panel-850 hover:border-signal-500/60 ${pinDef ? 'text-panel-200' : 'text-panel-500'}`
                }`}
              >
                <span className="text-panel-500 shrink-0">{pnum}</span>
                <span className={`truncate ${renamed ? 'italic text-signal-200' : ''}`} data-renamed={renamed || undefined}>
                  {shown}
                </span>
                {isOd && <span className="text-[10px] text-emerald-400">OD</span>}
                {isBridge && <span className="text-[10px] text-purple-400">BR</span>}
              </button>
            )
          })}
        </div>

        {/* Tile Footer Meta */}
        <div className="mt-2 flex items-center justify-between text-[11px] text-panel-500">
          <span>{tile ? `${tile.tile_type}, max ${tile.v_supply_max} V` : 'Drop a tile here'}</span>
          <span className="font-mono text-[11px]">
            {showReadings && telem && Object.keys(rails).length > 0 && (
              <span data-testid={`reading-source-${bayId}`} title={READING_SOURCE[telem.source].title} className="text-emerald-300">
                {READING_SOURCE[telem.source].tag}{' '}
              </span>
            )}
            {bay.ina219_addr !== null && `INA 0x${bay.ina219_addr.toString(16).toUpperCase()}`}
          </span>
        </div>
      </div>
    )
  }

  const selBaySpec = catalog.board_spec.bays[selectedBay]
  const selTile = state.seated_tiles[selectedBay]

  return (
    <div className="flex-1 min-h-0 flex overflow-hidden">
      {menu && <ContextMenu menu={menu} onClose={() => setMenu(null)} />}
      {/* LEFT: Tile Library Palette */}
      <aside className="w-60 shrink-0 border-r border-panel-975 bg-panel-900 flex flex-col">
        <div className="p-2.5 border-b border-panel-800">
          <div className="text-[13px] font-semibold text-panel-200 flex items-center gap-1.5 mb-2">
            <Cpu className="h-3.5 w-3.5 text-signal-400" />
            Tile library
            <span className="ml-auto font-mono text-[11px] font-normal text-panel-500">
              {catalog.tiles.filter((t) => t.project_tile !== 'planned').length}
            </span>
          </div>
          <div className="readout rounded-md p-[3px] grid grid-cols-4 gap-0.5" role="group" aria-label="Filter tiles by zone">
            {(['ALL', 'DIGITAL', 'ANALOG', 'POWER'] as const).map((z) => (
              <button
                key={z}
                type="button"
                onClick={() => setZoneFilter(z)}
                aria-pressed={zoneFilter === z}
                className={`h-6 rounded-[4px] text-[12px] cursor-pointer ${
                  zoneFilter === z ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
                }`}
              >
                {z === 'ALL' ? 'All' : z.charAt(0) + z.slice(1, 3).toLowerCase()}
              </button>
            ))}
          </div>
          {pickedTile && (
            <div className="mt-2 px-2 py-1 rounded bg-signal-950/70 border border-signal-500/50 text-[11px] text-signal-200 flex items-center justify-between">
              <span>Click a bay to place {pickedTile}</span>
              <button type="button" onClick={() => setPickedTile(null)} className="cursor-pointer">
                <X className="h-3 w-3" />
              </button>
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
          {filteredTiles.map((tile) => {
            const zStyle = ZONE_STYLE[tile.preferred_zone]
            const active = pickedTile === tile.part_id
            return (
              <button
                type="button"
                key={tile.part_id}
                data-testid={`tile-card-${tile.part_id}`}
                aria-pressed={active}
                aria-label={`${tile.part_id}, ${tile.part_name}, ${tile.preferred_zone.toLowerCase()} tile${active ? ', picked: choose a bay to place it' : ''}`}
                draggable={!state.power_enabled}
                onDragStart={(e) => e.dataTransfer.setData('text/plain', tile.part_id)}
                onClick={() => {
                  if (locked) block(`place ${tile.part_id} on the board`)
                  else setPickedTile((prev) => (prev === tile.part_id ? null : tile.part_id))
                }}
                className={`relative block w-full text-left pl-3 pr-2 py-2 rounded-md border bg-panel-875 transition-colors cursor-grab active:cursor-grabbing ${
                  active ? 'border-signal-400 ring-1 ring-signal-400/50' : 'border-panel-800 hover:border-panel-600'
                } ${state.power_enabled ? 'opacity-50 cursor-not-allowed' : ''}`}
              >
                <span aria-hidden className={`absolute left-0 top-2 bottom-2 w-[3px] rounded-r-sm ${zStyle.stripe}`} />
                <span className="flex items-center justify-between gap-1">
                  <span className="flex items-center gap-1 min-w-0">
                    <GripVertical className="h-3 w-3 text-panel-500 shrink-0" aria-hidden />
                    <span className="text-[11px] font-mono font-bold text-panel-100 truncate">{tile.part_id}</span>
                  </span>
                  <span className={`text-[11px] ${zStyle.label}`}>
                    {tile.preferred_zone.charAt(0) + tile.preferred_zone.slice(1).toLowerCase()}
                  </span>
                </span>
                <span className="block text-[11px] text-panel-400 truncate mt-0.5">{tile.part_name}</span>
                <span className="text-[11px] font-mono text-panel-500 mt-1 flex items-center justify-between">
                  <span>{tile.tile_type}</span>
                  <span>
                    {tile.v_supply_max > 0 ? `≤${tile.v_supply_max} V` : 'Passive'} #{tile.apriltag_id}
                  </span>
                </span>
              </button>
            )
          })}
        </div>
      </aside>

      {/* CENTER: Interactive baseboard (bays from the board profile) + Live SVG Net/Parasitic Overlay */}
      <section aria-label="Board" className="flex-1 min-w-0 overflow-y-auto p-3 bg-panel-950 flex flex-col gap-2.5">
        {/* Draft Wire Builder Bar */}
        <div className="bezel rounded-md border border-panel-800 px-3 py-2 flex items-center justify-between gap-2 flex-wrap min-h-11">
          <div className="flex items-center gap-2 flex-wrap text-[13px]">
            <Cable className="h-3.5 w-3.5 text-signal-400 shrink-0" />
            <span className="font-semibold text-panel-100">New net</span>
            {draftEndpoints.length === 0 ? (
              <span className="text-panel-400 text-[12px]">
                Click two or more pins, RC terminals or instrument taps to wire them together.
              </span>
            ) : (
              draftEndpoints.map((ep) => {
                const k = endpointKey(ep)
                return (
                  <span
                    key={k}
                    className="px-1.5 py-0.5 rounded bg-signal-500/20 border border-signal-500/50 text-signal-200 font-mono text-[11px]"
                  >
                    {k}
                  </span>
                )
              })
            )}
          </div>

          {draftEndpoints.length >= 2 && (
            <div className="flex items-center gap-1.5 flex-wrap">
              <input
                type="text"
                value={draftNetName}
                onChange={(e) => setDraftNetName(e.target.value)}
                placeholder="Net Name"
                className="w-28 bg-panel-900 border border-panel-700 rounded px-2 py-1 text-[11px] font-mono text-panel-100"
              />
              <select
                value={draftNetClass}
                onChange={(e) => setDraftNetClass(e.target.value)}
                className="bg-panel-900 border border-panel-700 rounded px-1.5 py-1 text-[11px] font-mono text-panel-200"
              >
                {catalog.net_classes.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <NumberInput
                step="0.5"
                value={draftMaxV}
                onChange={setDraftMaxV}
                title="Max Voltage (V)"
                className="w-16 bg-panel-900 border border-panel-700 rounded px-1.5 py-1 text-[11px] font-mono text-panel-200"
              />
              <span className="text-[11px] text-panel-400">V</span>
              <NumberInput
                step="1"
                value={draftCurrentMa}
                onChange={setDraftCurrentMa}
                title="Est Current (mA)"
                className="w-16 bg-panel-900 border border-panel-700 rounded px-1.5 py-1 text-[11px] font-mono text-panel-200"
              />
              <span className="text-[11px] text-panel-400">mA</span>
              <button
                type="button"
                onClick={commitDraftNet}
                className="px-2.5 py-1 rounded bg-signal-600 hover:bg-signal-500 text-white text-[12px] font-semibold flex items-center gap-1 cursor-pointer"
              >
                <Plus className="h-3 w-3" />
                Connect
              </button>
              <button
                type="button"
                onClick={() => setDraftEndpoints([])}
                className="px-2 py-1 rounded bg-panel-800 hover:bg-panel-700 text-panel-300 text-[12px] cursor-pointer"
              >
                Cancel
              </button>
            </div>
          )}
        </div>

        {/* Interactive Board Surface with SVG Overlay */}
        <div
          ref={boardRef}
          onContextMenu={openBoardMenu}
          className="baseboard relative rounded-lg border border-panel-800 shadow-[inset_0_0_0_1px_rgb(0_0_0/0.4)] p-4 flex flex-col gap-4"
        >
          {/* Floating Parasitic Overlay Banner */}
          <div className="flex items-center justify-between gap-2 flex-wrap text-[11px] font-mono z-10">
            <div className="flex items-center gap-2 text-panel-300">
              {profiles.length > 1 ? (
                <LockShield inline locked={locked} what="change the board profile">
                  <label className="flex items-center gap-1.5 font-sans">
                    <span className="sr-only">Board profile</span>
                    <select
                      data-testid="board-profile"
                      value={profileId}
                      disabled={state.power_enabled}
                      title={state.power_enabled ? 'De-energize to change the board' : 'Changing the board clears tiles, rails and nets'}
                      onChange={(e) => changeProfile(e.target.value)}
                      className="bg-panel-900 border border-panel-700 rounded-md px-2 py-1 text-[14px] font-semibold text-panel-50 cursor-pointer disabled:cursor-not-allowed"
                    >
                      {profiles.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                  </label>
                </LockShield>
              ) : (
                <span className="font-sans text-[15px] font-semibold text-panel-50 whitespace-nowrap">{profileLabel(catalog)}</span>
              )}
              <span className="text-panel-500 text-[11px]">{fabricSummary(catalog)}</span>
            </div>
            {activeAlloc && (
              <div
                data-testid="net-callout"
                className="px-2.5 py-1 rounded-md bg-panel-900/95 border border-signal-500/60 text-signal-200 flex items-center gap-2.5 shadow-lg"
              >
                <strong>{activeAlloc.net_name}</strong>
                <span className="text-panel-400">
                  {activeAlloc.resource} · {FABRIC_STYLES[fabricClass(activeAlloc.resource)].spec}
                </span>
                <span>R={activeAlloc.r_series_ohm.toFixed(1)}Ω</span>
                <span>C={activeAlloc.c_total_pf.toFixed(1)}pF</span>
                <span>L={activeAlloc.l_series_nh.toFixed(1)}nH</span>
                {activeAlloc.t_pd_ns > 0 && <span>t_pd={activeAlloc.t_pd_ns.toFixed(1)}ns</span>}
              </div>
            )}
          </div>

          <div className="flex items-center gap-1.5 flex-wrap z-10" role="group" aria-label="Routing overlay layers">
            <span className="text-[11px] font-semibold tracking-[0.1em] uppercase text-panel-400 mr-1">Routing overlay</span>
            {FABRIC_ORDER.map((fc) => {
              const st = FABRIC_STYLES[fc]
              const on = !hiddenFabric[fc]
              const used = (state.routing?.allocations ?? []).filter((a) => fabricClass(a.resource) === fc).length
              return (
                <button
                  key={fc}
                  type="button"
                  aria-pressed={on}
                  data-testid={`fabric-toggle-${fc}`}
                  onClick={() => setHiddenFabric((prev) => ({ ...prev, [fc]: on }))}
                  className={`h-7 pl-2 pr-2.5 rounded-full border flex items-center gap-1.5 font-mono text-[11px] cursor-pointer ${
                    on ? 'bg-panel-900 border-panel-700 text-panel-100' : 'border-panel-850 text-panel-500'
                  }`}
                >
                  <svg width="22" height="8" aria-hidden>
                    <line x1="1" y1="4" x2="21" y2="4" stroke={st.color} strokeWidth={st.width} strokeDasharray={st.dash} />
                    {st.core && <line x1="1" y1="4" x2="21" y2="4" stroke="#0c0d0b" strokeWidth="1.4" />}
                  </svg>
                  {st.label}
                  <span className="text-panel-500">{st.spec}</span>
                  {used > 0 && <span className="text-panel-300">{used}</span>}
                </button>
              )
            })}
          </div>

          {/* Instrument Taps & RC Bank Strip */}
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-2 z-10">
            <div className="bezel rounded-md border border-panel-800 px-2.5 py-1.5 flex items-center gap-1.5 flex-wrap">
              <span className="text-[12px] text-panel-400 mr-1">Instrument taps</span>
              {catalog.board_spec.instruments.map((inst) => {
                const port = inst.startsWith('AWG') ? 'OUT' : 'IN'
                const ep: EndpointTuple = [inst, port]
                const k = endpointKey(ep)
                const inDraft = draftEndpoints.some((d) => endpointKey(d) === k)
                return (
                  <button
                    key={inst}
                    ref={registerPinRef(k)}
                    type="button"
                    onClick={() => toggleDraftEndpoint(ep)}
                    className={`px-2 py-0.5 rounded border text-[11px] font-mono cursor-pointer ${
                      inDraft
                        ? 'bg-signal-500/30 border-signal-400 text-signal-100'
                        : 'bg-panel-950 border-panel-800 hover:border-signal-400 text-panel-200'
                    }`}
                  >
                    {inst}
                  </button>
                )
              })}
            </div>

            <div className="bezel rounded-md border border-panel-800 px-2.5 py-1.5 flex items-center gap-2 flex-wrap">
              <span className="text-[12px] text-panel-400">RC decade banks</span>
              {catalog.board_spec.rc_blocks.map((rc) => (
                <div key={rc} className="inline-flex items-center gap-1">
                  <span className="text-[11px] font-mono text-amber-300">{rc}</span>
                  {(['T1', 'T2'] as const).map((t) => {
                    const ep: EndpointTuple = [rc, t]
                    const k = endpointKey(ep)
                    const inDraft = draftEndpoints.some((d) => endpointKey(d) === k)
                    return (
                      <button
                        key={k}
                        ref={registerPinRef(k)}
                        type="button"
                        onClick={() => toggleDraftEndpoint(ep)}
                        className={`px-1.5 py-0.5 rounded border text-[11px] font-mono cursor-pointer ${
                          inDraft
                            ? 'bg-amber-500/30 border-amber-400 text-amber-100'
                            : 'bg-panel-950 border-panel-800 hover:border-amber-400 text-panel-200'
                        }`}
                      >
                        {t}
                      </button>
                    )
                  })}
                </div>
              ))}
            </div>
          </div>

          {/* Zone Rows */}
          <div className="space-y-4 z-10">
            {/* Digital Zone */}
            <div>
              <ZoneHeading
                tone="bg-signal-400"
                label="Digital"
                bays={bayRange(digitalBays)}
                detail="−0.3 to +3.6 V, FPGA soft crossbar, SN74CB3Q OD_BUS, P6–P8 bridge"
              />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">{digitalBays.map(renderBayCard)}</div>
            </div>

            {/* Analog Zone */}
            <div>
              <ZoneHeading
                tone="bg-zone-analog"
                label="Analog"
                bays={bayRange(analogBays)}
                detail={`±15 V rail pads, ${catalog.board_spec.ch446q_ic_count}× CH446Q ±6 V matrix, ${catalog.board_spec.num_analog_buses} ABUS + ${catalog.board_spec.num_bridge_lines} BRIDGE, ${catalog.board_spec.num_hv_abus} HV_ABUS ±15 V`}
              />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">{analogBays.map(renderBayCard)}</div>
            </div>

            {/* Power Zone */}
            <div>
              <ZoneHeading
                tone="bg-zone-power"
                label="Power"
                bays={bayRange(powerBays)}
                detail="±40 V / 3 A MOSFET switches, P3 wired to ground, P5–P6 bridged CTRL_FB"
              />
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">{powerBays.map(renderBayCard)}</div>
            </div>
          </div>

          {/* Live SVG Routed Net Paths Overlay */}
          <svg className="pointer-events-none absolute inset-0 w-full h-full z-20 overflow-visible">
            {(state.routing?.allocations ?? []).map((alloc, netIdx) => {
              const netObj = state.nets.find((n) => n.name === alloc.net_name)
              if (!netObj) return null
              const pts = netObj.endpoints.map((ep) => pinCoords[endpointKey(ep)]).filter((p): p is { x: number; y: number } => Boolean(p))
              if (pts.length < 2) return null

              const fc = fabricClass(alloc.resource)
              if (hiddenFabric[fc] && !ercNetCodes[alloc.net_name]) return null
              const st = FABRIC_STYLES[fc]
              const ercCode = ercNetCodes[alloc.net_name]
              const color = ercCode ? '#f5a524' : st.color
              const isFocus = activeNetName === alloc.net_name
              const dimmed = activeNetName !== null && !isFocus
              const hubX = pts.reduce((a, p) => a + p.x, 0) / pts.length
              const hubY = pts.reduce((a, p) => a + p.y, 0) / pts.length + ((netIdx % 5) - 2) * 8
              const w = st.width + (isFocus ? 1 : 0)

              return (
                <g key={alloc.net_name} opacity={dimmed ? 0.16 : isFocus || ercCode ? 1 : 0.8} data-fabric={fc}>
                  {pts.map((pt, i) => {
                    const mx = (pt.x + hubX) / 2
                    const d = `M ${pt.x.toFixed(1)} ${pt.y.toFixed(1)} C ${mx.toFixed(1)} ${pt.y.toFixed(1)}, ${mx.toFixed(1)} ${hubY.toFixed(1)}, ${hubX.toFixed(1)} ${hubY.toFixed(1)}`
                    return (
                      <g key={i}>
                        {ercCode && <path d={d} fill="none" stroke="#f5a524" strokeOpacity="0.25" strokeWidth={w + 6} />}
                        <path d={d} fill="none" stroke={color} strokeWidth={w} strokeDasharray={ercCode ? '7 4' : st.dash} />
                        {st.core && !ercCode && <path d={d} fill="none" stroke="#0c0d0b" strokeWidth={1.4} />}
                      </g>
                    )
                  })}
                  {ercCode && (
                    <g transform={`translate(${hubX + 8}, ${hubY + 14})`} data-testid={`erc-flag-${alloc.net_name}`}>
                      <rect
                        x={0}
                        y={-10}
                        width={ercCode.length * 6 + alloc.net_name.length * 6 + 30}
                        height={18}
                        rx={3}
                        fill="#2b2110"
                        stroke="#f5a524"
                      />
                      <text x={6} y={3} fill="#f5a524" fontSize="10" fontFamily="JetBrains Mono Variable, monospace">
                        ⚠ {alloc.net_name} · {ercCode}
                      </text>
                    </g>
                  )}
                  <circle cx={hubX} cy={hubY} r={isFocus ? 4.5 : 3} fill={color} stroke="#111210" strokeWidth="1" />
                  {/* a larger invisible target on the hub: click selects the net, right-click opens its menu */}
                  <circle
                    cx={hubX}
                    cy={hubY}
                    r={9}
                    fill="transparent"
                    data-testid={`net-hub-${alloc.net_name}`}
                    style={{ pointerEvents: 'auto', cursor: 'pointer' }}
                    onClick={() => setSelectedNet((prev) => (prev === alloc.net_name ? null : alloc.net_name))}
                    onContextMenu={(e) => openNetMenu(e, alloc.net_name)}
                  >
                    <title>{alloc.net_name}: right-click for actions</title>
                  </circle>
                  {isFocus && (
                    <g transform={`translate(${hubX + 6}, ${hubY - 10})`}>
                      <rect x={0} y={-10} width={175} height={20} rx={4} fill="#111210" fillOpacity="0.92" stroke={color} strokeWidth="1" />
                      <text x={6} y={3} fill="#f2f3ef" fontSize="9.5" fontFamily="monospace">
                        {alloc.net_name}: {alloc.r_series_ohm.toFixed(0)}Ω · {alloc.c_total_pf.toFixed(1)}pF
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
          </svg>
        </div>
      </section>

      {/* RIGHT: Inspector (ERC + Bay Rails | Nets & Parasitics | SPICE .subckt) */}
      <aside className="w-80 xl:w-96 shrink-0 border-l border-panel-975 bg-panel-900 flex flex-col">
        <div className="p-2 border-b border-panel-800">
          <div className="readout rounded-md p-[3px] grid grid-cols-3 gap-0.5">
            <button
              type="button"
              onClick={() => setInspectorTab('erc')}
              className={`h-7 rounded-[4px] text-[13px] font-medium flex items-center justify-center gap-1.5 cursor-pointer ${
                inspectorTab === 'erc' ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
              }`}
            >
              <Sliders className="h-3.5 w-3.5" />
              ERC & Rails
              {state.erc.errors.length > 0 && (
                <span className="px-1.5 rounded-full bg-rose-600 text-white text-[11px] font-mono leading-4">
                  {state.erc.errors.length}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={() => setInspectorTab('nets')}
              className={`h-7 rounded-[4px] text-[13px] font-medium flex items-center justify-center gap-1.5 cursor-pointer ${
                inspectorTab === 'nets' ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
              }`}
            >
              <Cable className="h-3.5 w-3.5" />
              Nets ({state.nets.length})
            </button>
            <button
              type="button"
              onClick={() => setInspectorTab('spice')}
              className={`h-7 rounded-[4px] text-[13px] font-medium flex items-center justify-center gap-1.5 cursor-pointer ${
                inspectorTab === 'spice' ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              SPICE
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-3">
          {inspectorTab === 'erc' && (
            <>
              {/* Live ERC Banner & Issues */}
              <div className="space-y-2">
                <div
                  data-testid="erc-status-card"
                  className={`p-2.5 rounded-lg border flex items-center justify-between ${
                    state.erc.passed
                      ? 'bg-emerald-950/40 border-emerald-700/60 text-emerald-200'
                      : 'bg-safety-warn-bg border-safety-warn text-safety-warn'
                  }`}
                >
                  <div className="flex items-center gap-2 text-[13px] font-semibold">
                    {state.erc.passed ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <ShieldAlert className="h-4 w-4 text-safety-warn" />
                    )}
                    <span>
                      {state.erc.passed
                        ? 'ERC passed, safe to energize'
                        : `ERC failed: ${state.erc.errors.length} blocking ${state.erc.errors.length === 1 ? 'error' : 'errors'}`}
                    </span>
                  </div>
                </div>

                {state.erc.errors.map((err, i) => (
                  /* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- mouse shortcut; the keyboard path is the button inside */
                  <div
                    key={`err-${i}`}
                    data-testid={`erc-item-${err.code}`}
                    title="Click to show it on the board"
                    onClick={() =>
                      showRefs(
                        {
                          bays: err.bay_id ? [err.bay_id] : [],
                          pins: [],
                          nets: err.net_name ? [err.net_name] : [],
                        },
                        'erc',
                      )
                    }
                    onContextMenu={(e) => {
                      if (err.net_name) openNetMenu(e, err.net_name)
                      else if (err.bay_id) openBayMenu(e, err.bay_id)
                    }}
                    className="relative pl-3 pr-2.5 py-2 rounded-md bg-panel-875 border border-panel-800 hover:border-safety-warn/60 cursor-pointer space-y-1"
                  >
                    <span aria-hidden className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-sm bg-safety-warn" />
                    <div className="flex items-center justify-between text-[11px] font-mono">
                      <button
                        type="button"
                        className="font-bold text-safety-warn text-left cursor-pointer hover:underline"
                        aria-label={`Show ${err.code} on the board`}
                        onClick={(e) => {
                          e.stopPropagation()
                          showRefs({ bays: err.bay_id ? [err.bay_id] : [], pins: [], nets: err.net_name ? [err.net_name] : [] }, 'erc')
                        }}
                      >
                        ERROR · {err.code}
                      </button>
                      <span className="text-panel-400">{err.bay_id ?? err.net_name ?? 'BOARD'}</span>
                    </div>
                    {ERC_HINTS[err.code] && (
                      <div className="text-[12.5px] font-semibold text-panel-50 leading-snug">{ERC_HINTS[err.code].title}</div>
                    )}
                    <p className="text-[13px] text-panel-200 leading-snug">{err.message}</p>
                    {ERC_HINTS[err.code] && (
                      <p data-testid="erc-hint" className="text-[12.5px] text-signal-100 leading-snug flex gap-1.5">
                        <Lightbulb className="h-3.5 w-3.5 text-signal-300 shrink-0 mt-0.5" aria-hidden />
                        <span>{ERC_HINTS[err.code].hint}</span>
                      </p>
                    )}
                    {err.code === 'CROSSPOINT_OVERVOLTAGE' && err.net_name && (
                      <button
                        type="button"
                        data-testid={`fix-hv-${err.net_name}`}
                        onClick={(e) => {
                          e.stopPropagation()
                          moveNetToHv(err.net_name as string)
                        }}
                        className="mt-1 h-7 px-2.5 rounded border border-safety-warn text-safety-warn text-[12px] font-semibold cursor-pointer hover:bg-safety-warn-bg"
                      >
                        Move {err.net_name} to HV_ABUS
                      </button>
                    )}
                  </div>
                ))}

                {state.erc.warnings.map((w, i) => (
                  /* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- mouse shortcut; the keyboard path is the button inside */
                  <div
                    key={`warn-${i}`}
                    onClick={() => {
                      if (w.bay_id) setSelectedBay(w.bay_id)
                    }}
                    className="relative pl-3 pr-2.5 py-2 rounded-md bg-panel-875 border border-panel-800 hover:border-amber-500/60 cursor-pointer space-y-0.5"
                  >
                    <span aria-hidden className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-sm bg-amber-400" />
                    <div className="flex items-center gap-1.5 text-[11px] font-mono text-amber-300">
                      <AlertTriangle className="h-3 w-3" />
                      <span className="font-bold">{w.code}</span>
                      {w.bay_id && (
                        <button
                          type="button"
                          className="ml-auto cursor-pointer hover:underline"
                          aria-label={`Select bay ${w.bay_id}`}
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedBay(w.bay_id as string)
                          }}
                        >
                          {w.bay_id}
                        </button>
                      )}
                    </div>
                    <p className="text-[13px] text-panel-200 leading-snug">{w.message}</p>
                    {(w.hint || ERC_HINTS[w.code]) && (
                      <p className="text-[12px] text-panel-300 leading-snug flex gap-1.5">
                        <Lightbulb className="h-3 w-3 text-amber-300 shrink-0 mt-0.5" aria-hidden />
                        <span>{w.hint ?? ERC_HINTS[w.code].hint}</span>
                      </p>
                    )}
                    {w.fix?.options && w.fix.options.length > 1 && (
                      <ul className="text-[11px] text-panel-400 leading-snug list-disc pl-4" data-testid="fix-options">
                        {w.fix.options.slice(1).map((o) => (
                          <li key={o.id}>
                            <span className="text-panel-300">{o.label}</span>
                            {o.hardware ? ' (hardware, #13)' : ''}
                            {o.error_mv_after != null ? `: ~${o.error_mv_after.toFixed(1)} mV` : ''}
                          </li>
                        ))}
                      </ul>
                    )}
                    {!state.power_enabled &&
                      w.fix?.options
                        .filter((o) => o.action?.id === 'stack_net')
                        .map((o) => (
                          <button
                            key={o.id}
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              const act = o.action!
                              onAction(`stack ${act.arg}`, async () => void (await benchApi.setNetStack(act.arg, act.paths)))
                            }}
                            className="mt-1 h-6 px-2 rounded border border-amber-500/50 bg-panel-800 text-[11px] text-amber-200 cursor-pointer"
                          >
                            {o.label}
                          </button>
                        ))}
                  </div>
                ))}
              </div>

              {/* Selected Bay Per-Rail & OCP Controls */}
              {selBaySpec && (
                <div className="bezel rounded-md border border-panel-800 p-3 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="text-[13px] font-bold text-panel-100 flex items-center gap-1.5">
                        <Zap className="h-3.5 w-3.5 text-amber-400" />
                        Bay {selectedBay} rails and current limits
                      </div>
                      <div className="text-[11px] font-mono text-panel-400">
                        {selTile
                          ? `${selTile.part_id} (V_sup: ${selTile.v_supply_min}–${selTile.v_supply_max}V)`
                          : `${selBaySpec.zone} Zone (empty)`}
                      </div>
                    </div>
                    {!state.power_enabled && Object.keys(state.bay_rails[selectedBay] ?? {}).length > 0 && (
                      <button
                        type="button"
                        onClick={() =>
                          onAction(`clear rails ${selectedBay}`, async () => {
                            await benchApi.clearRail(selectedBay)
                          })
                        }
                        className="text-[11px] text-panel-400 hover:text-rose-300 cursor-pointer"
                      >
                        Clear All
                      </button>
                    )}
                  </div>

                  {abusOverrides[selectedBay] &&
                    (() => {
                      const info = abusOverrides[selectedBay]
                      const hard = info.nets.some((n) => n.over)
                      return (
                        <div
                          data-testid="abus-rail-warning"
                          data-severity={hard ? 'error' : 'note'}
                          className={`rounded-md border p-2.5 space-y-2 ${
                            hard ? 'border-safety-warn bg-safety-warn-bg' : 'border-panel-700 bg-panel-900'
                          }`}
                        >
                          <div className={`text-[13px] font-semibold ${hard ? 'text-safety-warn' : 'text-panel-100'}`}>
                            Rails at ±{info.rails.toFixed(1)} V with {info.nets.length === 1 ? 'a net' : 'nets'} on ABUS (±{ABUS_LIMIT_V} V)
                          </div>
                          <p className="text-[12.5px] text-panel-200 leading-snug">
                            {hard
                              ? 'At least one net can swing past the CH446Q limit, so Energize stays blocked until it moves to an ADG1414 HV_ABUS lane (±15 V, 9.5 Ω).'
                              : 'These nets are declared within the CH446Q limit. If they can swing further, move them to an HV_ABUS lane.'}
                          </p>
                          <div className="flex flex-wrap gap-1.5">
                            {info.nets.map((n) => (
                              <button
                                key={n.name}
                                type="button"
                                onClick={() => moveNetToHv(n.name)}
                                className={`h-7 px-2.5 rounded border text-[12px] font-semibold cursor-pointer disabled:opacity-40 ${
                                  n.over
                                    ? 'border-safety-warn text-safety-warn hover:bg-black/20'
                                    : 'border-panel-600 text-panel-200 hover:bg-panel-800'
                                }`}
                              >
                                Move {n.name} to HV_ABUS
                              </button>
                            ))}
                          </div>
                        </div>
                      )
                    })()}

                  <LockShield locked={locked} what={`change ${selectedBay} rails`} refs={{ bays: [selectedBay] }} className="space-y-2.5">
                    {selBaySpec.allowed_rails.map((rname) => {
                      const key = `${selectedBay}:${rname}`
                      const draft = railValue(selectedBay, rname)
                      const isConfigured = rname in (state.bay_rails[selectedBay] ?? {})
                      const isGnd = rname === 'GND' || rname === 'PGND'
                      const [zMin, zMax] = selBaySpec.voltage_limits
                      const sliderMin = isGnd ? 0 : rname === 'VNEG' ? zMin : 0
                      const sliderMax = isGnd ? 0 : rname === 'VNEG' ? 0 : Math.max(zMax, 12)
                      const maxOcp = catalog.zone_max_ocp_a[selBaySpec.zone]
                      const bayTelem = state.telemetry[selectedBay]
                      const railTelem = bayTelem?.rails?.[rname]

                      return (
                        <div
                          key={rname}
                          className={`p-2 rounded-lg border space-y-1.5 ${
                            isConfigured ? 'border-panel-700 bg-panel-900/80' : 'border-panel-800/70 bg-panel-950/40'
                          }`}
                        >
                          <div className="flex items-center justify-between text-[11px] font-mono">
                            <span className="font-bold text-panel-200">{rname}</span>
                            <div className="flex items-center gap-1.5">
                              {isConfigured && (
                                <span className="text-[11px] text-emerald-400">SET {state.bay_rails[selectedBay][rname].toFixed(2)}V</span>
                              )}
                              {isConfigured && !state.power_enabled && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    onAction(`clear ${selectedBay}.${rname}`, async () => {
                                      await benchApi.clearRail(selectedBay, rname)
                                    })
                                  }
                                  className="text-panel-500 hover:text-rose-400 cursor-pointer"
                                >
                                  <X className="h-3 w-3" />
                                </button>
                              )}
                            </div>
                          </div>

                          <div className="flex items-center gap-2">
                            {!isGnd && (
                              <input
                                type="range"
                                min={sliderMin}
                                max={sliderMax}
                                step={0.1}
                                disabled={state.power_enabled}
                                value={draft.v}
                                aria-label={`${selectedBay} ${rname} voltage`}
                                onChange={(e) => editRail(selectedBay, rname, { v: Number(e.target.value) })}
                                className="flex-1 accent-signal-400"
                              />
                            )}
                            <NumberInput
                              step="0.1"
                              data-testid={`rail-input-${selectedBay}-${rname}`}
                              aria-label={`${selectedBay} ${rname} voltage (V)`}
                              data-dirty={draft.dirty || undefined}
                              disabled={state.power_enabled}
                              value={draft.v}
                              onChange={(v) => editRail(selectedBay, rname, { v })}
                              className={`w-20 bg-panel-950 border ${draft.dirty ? 'border-safety-warn' : 'border-panel-700'} rounded px-1.5 py-0.5 text-[11px] font-mono text-panel-100`}
                            />
                            <span className="text-[11px] text-panel-400">V</span>
                          </div>

                          <div className="flex items-center justify-between gap-2">
                            {!isGnd ? (
                              <label className="flex items-center gap-1 text-[11px] font-mono text-panel-400">
                                OCP:
                                <NumberInput
                                  min={0.01}
                                  max={maxOcp}
                                  step={0.05}
                                  disabled={state.power_enabled}
                                  value={draft.ocp}
                                  aria-label={`${selectedBay} ${rname} current limit (A)`}
                                  onChange={(v) => editRail(selectedBay, rname, { ocp: v })}
                                  className="w-16 bg-panel-950 border border-panel-700 rounded px-1 py-0.5 text-[11px] text-panel-200"
                                />
                                A
                              </label>
                            ) : (
                              <span className="text-[11px] font-mono text-panel-500">0.00V Reference</span>
                            )}

                            <button
                              type="button"
                              data-testid={`apply-rail-${selectedBay}-${rname}`}
                              disabled={state.power_enabled}
                              onClick={() =>
                                onAction(`set ${selectedBay}.${rname}`, async () => {
                                  await benchApi.setRail(selectedBay, rname, draft.v, isGnd ? undefined : draft.ocp)
                                  dropRailDraft(key)
                                })
                              }
                              className="px-2 py-0.5 rounded bg-signal-600/80 hover:bg-signal-500 text-white text-[11px] font-semibold disabled:opacity-40 cursor-pointer"
                            >
                              {draft.dirty ? 'Apply •' : 'Apply'}
                            </button>
                          </div>

                          {showReadings && bayTelem && railTelem && (
                            <div
                              data-testid={`rail-reading-${rname}`}
                              title={READING_SOURCE[bayTelem.source].title}
                              className="pt-1 border-t border-panel-800 text-[11px] font-mono text-emerald-300 flex justify-between"
                            >
                              <span>
                                {READING_SOURCE[bayTelem.source].tag} {railTelem.measured_v.toFixed(2)} V
                              </span>
                              <span>{railTelem.current_ma.toFixed(1)} mA</span>
                              <span>{railTelem.power_mw.toFixed(1)} mW</span>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </LockShield>
                </div>
              )}

              {selTile && <PinLabelEditor state={state} bay={selectedBay} onAction={onAction} onDesign={onDesign} />}
            </>
          )}

          {inspectorTab === 'nets' && (
            <div className="space-y-2">
              <FabricPanel state={state} onAction={onAction} />
              {state.routing && !state.routing.success && state.routing.failed_nets.length > 0 && (
                <div className="p-2 rounded-lg border border-rose-500/60 bg-rose-950/40 text-[11px] font-mono text-rose-200">
                  <div className="font-bold mb-1">Unrouted Nets:</div>
                  {state.routing.failed_nets.map((fn, idx) => (
                    <div key={idx}>{fn}</div>
                  ))}
                </div>
              )}

              {state.nets.length === 0 ? (
                <div className="text-[13px] text-panel-500 text-center py-8">
                  No nets wired yet. Click pins on the board or load a preset.
                </div>
              ) : (
                state.nets.map((n) => {
                  const alloc = allocByNet[n.name]
                  const color = alloc ? fabricColor(alloc.resource) : '#696d63'
                  const isSel = selectedNet === n.name
                  return (
                    /* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- mouse shortcut; the keyboard path is the button inside */
                    <div
                      key={n.name}
                      onMouseEnter={() => setHoveredNet(n.name)}
                      onMouseLeave={() => setHoveredNet(null)}
                      onClick={() => setSelectedNet((prev) => (prev === n.name ? null : n.name))}
                      onContextMenu={(e) => openNetMenu(e, n.name)}
                      data-testid={`net-item-${n.name}`}
                      className={`p-2.5 rounded-lg border transition-colors cursor-pointer space-y-1 ${
                        isSel ? 'border-signal-400 bg-panel-900' : 'border-panel-800 bg-panel-875 hover:border-panel-600'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: color }} />
                          <button
                            type="button"
                            aria-pressed={isSel}
                            aria-label={`Net ${n.name}${isSel ? ', selected' : ''}`}
                            onFocus={() => setHoveredNet(n.name)}
                            onBlur={() => setHoveredNet(null)}
                            onClick={(e) => {
                              e.stopPropagation()
                              setSelectedNet((prev) => (prev === n.name ? null : n.name))
                            }}
                            className="text-xs font-mono font-bold text-panel-100 truncate text-left cursor-pointer"
                          >
                            {n.name}
                          </button>
                        </div>
                        {!state.power_enabled && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              onAction(`disconnect ${n.name}`, async () => {
                                await benchApi.disconnectNet(n.name)
                              })
                            }}
                            className="text-panel-500 hover:text-rose-400 cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>

                      <div className="text-[11px] font-mono text-panel-400">
                        {n.endpoints.map((ep) => endpointText(state, ep)).join(' ↔ ')}
                      </div>

                      {alloc ? (
                        <div className="grid grid-cols-2 gap-1 pt-1 text-[11px] font-mono text-panel-300">
                          <span>Fabric: {alloc.resource}</span>
                          <span title={(alloc.paths ?? 1) > 1 ? `One path: ${alloc.r_series_single_ohm?.toFixed(1)} Ω` : undefined}>
                            R_ser: {alloc.r_series_ohm.toFixed(1)} Ω
                            {(alloc.paths ?? 1) > 1 && alloc.r_series_single_ohm != null && (
                              <span className="text-panel-500"> (was {alloc.r_series_single_ohm.toFixed(0)})</span>
                            )}
                          </span>
                          <span className="col-span-2 flex items-center gap-1.5" data-testid={`net-paths-${n.name}`}>
                            Paths: {alloc.paths ?? 1}
                            {(alloc.stack_buses ?? []).length > 0 && (
                              <span className="text-panel-500">+{(alloc.stack_buses ?? []).join(', ')}</span>
                            )}
                            <span className="ml-auto">
                              <NetPathsSelect state={state} net={n} onAction={onAction} />
                            </span>
                          </span>
                          <span>C_tot: {alloc.c_total_pf.toFixed(1)} pF</span>
                          <span>L_ser: {alloc.l_series_nh.toFixed(1)} nH</span>
                          <span>C_shunt: {alloc.c_bus_shunt_pf.toFixed(1)} pF</span>
                          <span>t_pd: {alloc.t_pd_ns.toFixed(1)} ns</span>
                        </div>
                      ) : (
                        <div className="text-[11px] font-mono text-amber-400">Unrouted</div>
                      )}
                    </div>
                  )
                })
              )}
            </div>
          )}

          {inspectorTab === 'spice' && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold text-panel-200">Back-Annotated SPICE</span>
                <button
                  type="button"
                  disabled={!spiceExport}
                  onClick={() => {
                    if (!spiceExport) return
                    void navigator.clipboard?.writeText(spiceExport.spice_text)
                    setCopiedSpice(true)
                    setTimeout(() => setCopiedSpice(false), 1500)
                  }}
                  className="px-2 py-1 rounded border border-panel-700 bg-panel-800 text-[11px] font-mono text-panel-200 flex items-center gap-1 cursor-pointer"
                >
                  <Copy className="h-3 w-3" />
                  {copiedSpice ? 'Copied!' : 'Copy .subckt'}
                </button>
              </div>
              {spiceLoading ? (
                <div className="text-xs font-mono text-panel-400 py-6 text-center">Generating live back-annotated SPICE netlist...</div>
              ) : (
                <pre className="p-2.5 rounded-lg border border-panel-800 bg-panel-975 text-[11px] font-mono text-signal-200/90 overflow-x-auto max-h-[520px] whitespace-pre leading-relaxed">
                  {spiceExport?.spice_text ?? '* No routed nets yet.'}
                </pre>
              )}
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}

/** Silkscreen-style zone label: keyed colour bar, zone name, bay range, then the electrical envelope. */
function ZoneHeading({ tone, label, bays, detail }: { tone: string; label: string; bays: string; detail: string }) {
  return (
    <div className="mb-2 flex items-baseline gap-2.5 min-w-0">
      <span aria-hidden className={`self-center h-3.5 w-1 rounded-sm ${tone}`} />
      <span className="text-[14px] font-semibold text-panel-50">{label} zone</span>
      <span className="font-mono text-[11px] text-panel-400">{bays}</span>
      <span className="text-[12px] text-panel-500 truncate">{detail}</span>
    </div>
  )
}
