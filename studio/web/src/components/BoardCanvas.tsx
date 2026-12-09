import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Cable,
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
import type {
  BaySpecInfo,
  BoardStateSnapshot,
  CatalogResponse,
  EndpointTuple,
  RouteAllocation,
  SpiceExportResponse,
  TileDef,
  ZoneType,
} from '../types/bench'

interface BoardCanvasProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
  onAction: (label: string, fn: () => Promise<void>) => void
}

const ZONE_STYLE: Record<
  ZoneType,
  { border: string; header: string; pill: string; accent: string }
> = {
  DIGITAL: {
    border: 'border-cyan-500/40',
    header: 'bg-cyan-950/50 text-cyan-300',
    pill: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40',
    accent: '#22d3ee',
  },
  ANALOG: {
    border: 'border-amber-500/40',
    header: 'bg-amber-950/50 text-amber-300',
    pill: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    accent: '#f59e0b',
  },
  POWER: {
    border: 'border-rose-500/40',
    header: 'bg-rose-950/50 text-rose-300',
    pill: 'bg-rose-500/15 text-rose-300 border-rose-500/40',
    accent: '#f43f5e',
  },
}

function fabricColor(resource: string): string {
  if (resource.startsWith('FPGA')) return '#22d3ee'
  if (resource.startsWith('OD_BUS')) return '#34d399'
  if (resource.startsWith('BRIDGE')) return '#c084fc'
  if (resource.startsWith('HV_ABUS')) return '#fb923c'
  if (resource.startsWith('ABUS')) return '#f59e0b'
  if (resource.startsWith('PWR_') || resource.startsWith('POWER')) return '#f43f5e'
  return '#94a3b8'
}

function endpointKey(ep: EndpointTuple): string {
  const [target, port] = ep
  if (typeof port === 'number') return `${target}.P${port}`
  if (/^\d+$/.test(String(port))) return `${target}.P${port}`
  if (target.startsWith('RC')) return `${target}.${String(port).toUpperCase()}`
  return target.toUpperCase()
}

export function BoardCanvas({ catalog, state, onAction }: BoardCanvasProps) {
  const [zoneFilter, setZoneFilter] = useState<'ALL' | ZoneType>('ALL')
  const [pickedTile, setPickedTile] = useState<string | null>(null)
  const [selectedBay, setSelectedBay] = useState<string>('D1')
  const [inspectorTab, setInspectorTab] = useState<'erc' | 'nets' | 'spice'>('erc')
  const [hoveredNet, setHoveredNet] = useState<string | null>(null)
  const [selectedNet, setSelectedNet] = useState<string | null>(null)

  // Interactive pin-to-pin net builder state
  const [draftEndpoints, setDraftEndpoints] = useState<EndpointTuple[]>([])
  const [draftNetName, setDraftNetName] = useState<string>('NET_1')
  const [draftNetClass, setDraftNetClass] = useState<string>('AUTO')
  const [draftMaxV, setDraftMaxV] = useState<number>(3.3)
  const [draftCurrentMa, setDraftCurrentMa] = useState<number>(3.0)

  // Live SPICE preview
  const [spiceExport, setSpiceExport] = useState<SpiceExportResponse | null>(null)
  const [spiceLoading, setSpiceLoading] = useState(false)
  const [copiedSpice, setCopiedSpice] = useState(false)

  // Local rail editor drafts for smooth sliders
  const [railDrafts, setRailDrafts] = useState<Record<string, { v: number; ocp: number }>>({})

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
    setPinCoords(next)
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
  }, [recomputeCoords, state.seated_tiles, state.nets, state.routing])

  // Sync rail drafts whenever state changes
  useEffect(() => {
    const next: Record<string, { v: number; ocp: number }> = {}
    for (const [bid, bay] of Object.entries(catalog.board_spec.bays)) {
      const rails = state.bay_rails[bid] ?? {}
      const ocps = state.bay_ocp_limits[bid] ?? {}
      for (const rname of bay.allowed_rails) {
        const key = `${bid}:${rname}`
        const defV =
          rname in rails
            ? rails[rname]
            : rname === 'GND' || rname === 'PGND'
              ? 0.0
              : rname === 'VNEG'
                ? -12.0
                : bay.zone === 'DIGITAL'
                  ? 3.3
                  : 12.0
        const defOcp =
          rname in ocps
            ? ocps[rname]
            : rname === 'GND' || rname === 'PGND'
              ? 0.0
              : catalog.zone_default_ocp_a[bay.zone]
        next[key] = { v: defV, ocp: defOcp }
      }
    }
    setRailDrafts(next)
  }, [catalog, state.bay_rails, state.bay_ocp_limits])

  // Refresh SPICE export whenever SPICE tab is open and nets/routing change
  useEffect(() => {
    if (inspectorTab !== 'spice') return
    let cancelled = false
    setSpiceLoading(true)
    benchApi
      .exportSpice(true, true)
      .then((res) => {
        if (!cancelled) setSpiceExport(res)
      })
      .catch(() => {
        if (!cancelled) setSpiceExport(null)
      })
      .finally(() => {
        if (!cancelled) setSpiceLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [inspectorTab, state.nets, state.routing])

  const filteredTiles = useMemo(
    () =>
      zoneFilter === 'ALL'
        ? catalog.tiles
        : catalog.tiles.filter((t) => t.preferred_zone === zoneFilter),
    [catalog.tiles, zoneFilter],
  )

  const errorBays = useMemo(
    () => new Set(state.erc.errors.map((e) => e.bay_id).filter(Boolean) as string[]),
    [state.erc.errors],
  )

  const allocByNet = useMemo(() => {
    const m: Record<string, RouteAllocation> = {}
    for (const a of state.routing?.allocations ?? []) m[a.net_name] = a
    return m
  }, [state.routing])

  const toggleDraftEndpoint = (ep: EndpointTuple) => {
    if (state.power_enabled) return
    const key = endpointKey(ep)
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
    if (state.power_enabled) return
    setSelectedBay(bayId)
    setPickedTile(null)
    onAction(`place ${partId} in ${bayId}`, async () => {
      await benchApi.placeTile(bayId, partId)
    })
  }

  const activeNetName = hoveredNet ?? selectedNet
  const activeAlloc = activeNetName ? allocByNet[activeNetName] : null

  const digitalBays = ['D0', 'D1', 'D2']
  const analogBays = ['A0', 'A1', 'A2']
  const powerBays = ['P0', 'P1']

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
        onClick={() => {
          if (pickedTile && !state.power_enabled) {
            handleDropTile(bayId, pickedTile)
          } else {
            setSelectedBay(bayId)
          }
        }}
        className={`relative rounded-xl border bg-[#0e1526]/95 transition-all flex flex-col justify-between p-2.5 cursor-pointer ${
          hasErr
            ? 'border-rose-500 ring-2 ring-rose-500/40 shadow-lg shadow-rose-950/50'
            : isSelected
              ? 'border-cyan-400 ring-1 ring-cyan-400/50'
              : `${zStyle.border} hover:border-slate-500`
        }`}
      >
        {/* Bay Header */}
        <div className="flex items-center justify-between gap-1 mb-1.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className={`px-1.5 py-0.5 rounded text-[11px] font-mono font-bold ${zStyle.header}`}>
              {bayId}
            </span>
            <span className="text-[11px] font-semibold text-slate-200 truncate">
              {tile ? tile.part_id : 'Empty Bay'}
            </span>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            {hasErr && <ShieldAlert className="h-3.5 w-3.5 text-rose-400" />}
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
                className="p-0.5 rounded text-slate-500 hover:text-rose-400 hover:bg-slate-800 cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {/* Dedicated Rail Badges + Live Telemetry */}
        <div className="flex flex-wrap gap-1 mb-2 min-h-[20px]">
          {Object.keys(rails).length === 0 ? (
            <span className="text-[10px] font-mono text-slate-500">Rails OFF</span>
          ) : (
            Object.entries(rails).map(([rname, v]) => {
              const rTelem = telem?.rails?.[rname]
              const isOver =
                tile &&
                rname !== 'GND' &&
                rname !== 'PGND' &&
                rname !== 'VNEG' &&
                v > tile.v_supply_max
              return (
                <span
                  key={rname}
                  className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${
                    isOver
                      ? 'bg-rose-950/90 border-rose-500 text-rose-200 font-bold'
                      : state.power_enabled
                        ? 'bg-emerald-950/70 border-emerald-600/60 text-emerald-200'
                        : 'bg-slate-900 border-slate-700 text-slate-300'
                  }`}
                >
                  {rname}:{v.toFixed(1)}V
                  {state.power_enabled && rTelem && rTelem.current_ma > 0
                    ? ` · ${rTelem.current_ma.toFixed(0)}mA`
                    : ''}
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
            return (
              <button
                key={pnum}
                ref={registerPinRef(eKey)}
                type="button"
                disabled={state.power_enabled}
                onClick={(e) => {
                  e.stopPropagation()
                  toggleDraftEndpoint(ep)
                }}
                title={
                  pinDef
                    ? `${bayId}.P${pnum} ${pinDef.name} (${pinDef.role}, max ${pinDef.max_v}V)`
                    : `${bayId}.P${pnum}`
                }
                className={`px-1.5 py-0.5 rounded border text-left text-[10px] font-mono flex items-center justify-between gap-1 transition-colors cursor-pointer ${
                  inDraft
                    ? 'bg-cyan-500/30 border-cyan-400 text-cyan-100'
                    : 'bg-slate-900/90 border-slate-800 hover:border-cyan-500/60 text-slate-300'
                }`}
              >
                <span className="text-slate-500 shrink-0">P{pnum}</span>
                <span className="truncate">{pinDef ? pinDef.name : '—'}</span>
                {isOd && <span className="text-[8px] text-emerald-400">OD</span>}
                {isBridge && <span className="text-[8px] text-purple-400">BR</span>}
              </button>
            )
          })}
        </div>

        {/* Tile Footer Meta */}
        <div className="mt-1.5 pt-1 border-t border-slate-800/70 flex items-center justify-between text-[9px] font-mono text-slate-500">
          <span>{tile ? `${tile.tile_type} · Vmax ${tile.v_supply_max}V` : 'Drop or click tile'}</span>
          {bay.ina219_addr !== null && (
            <span>INA 0x{bay.ina219_addr.toString(16).toUpperCase()}</span>
          )}
        </div>
      </div>
    )
  }

  const selBaySpec = catalog.board_spec.bays[selectedBay]
  const selTile = state.seated_tiles[selectedBay]

  return (
    <div className="flex-1 min-h-0 flex overflow-hidden">
      {/* LEFT: Tile Library Palette */}
      <aside className="w-60 shrink-0 border-r border-slate-800 bg-[#0b101d] flex flex-col">
        <div className="p-2.5 border-b border-slate-800">
          <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5 mb-2">
            <Cpu className="h-3.5 w-3.5 text-cyan-400" />
            1U / 2U Tile Library ({catalog.tiles.length})
          </div>
          <div className="grid grid-cols-4 gap-1">
            {(['ALL', 'DIGITAL', 'ANALOG', 'POWER'] as const).map((z) => (
              <button
                key={z}
                type="button"
                onClick={() => setZoneFilter(z)}
                className={`py-1 rounded text-[10px] font-mono border cursor-pointer ${
                  zoneFilter === z
                    ? 'bg-cyan-500/20 text-cyan-200 border-cyan-500/50'
                    : 'bg-slate-900 text-slate-400 border-slate-800 hover:text-slate-200'
                }`}
              >
                {z === 'ALL' ? 'ALL' : z.slice(0, 3)}
              </button>
            ))}
          </div>
          {pickedTile && (
            <div className="mt-2 px-2 py-1 rounded bg-cyan-950/70 border border-cyan-500/50 text-[10px] text-cyan-200 flex items-center justify-between">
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
              <div
                key={tile.part_id}
                draggable={!state.power_enabled}
                onDragStart={(e) => e.dataTransfer.setData('text/plain', tile.part_id)}
                onClick={() => {
                  if (!state.power_enabled) {
                    setPickedTile((prev) => (prev === tile.part_id ? null : tile.part_id))
                  }
                }}
                className={`p-2 rounded-lg border bg-[#0f172a]/90 transition-colors cursor-grab active:cursor-grabbing ${
                  active
                    ? 'border-cyan-400 ring-1 ring-cyan-400/50'
                    : 'border-slate-800 hover:border-slate-600'
                } ${state.power_enabled ? 'opacity-50 cursor-not-allowed' : ''}`}
              >
                <div className="flex items-center justify-between gap-1">
                  <div className="flex items-center gap-1 min-w-0">
                    <GripVertical className="h-3 w-3 text-slate-500 shrink-0" />
                    <span className="text-[11px] font-mono font-bold text-slate-100 truncate">
                      {tile.part_id}
                    </span>
                  </div>
                  <span className={`px-1 py-0 rounded border text-[9px] font-mono ${zStyle.pill}`}>
                    {tile.preferred_zone.slice(0, 3)}
                  </span>
                </div>
                <div className="text-[10px] text-slate-400 truncate mt-0.5">{tile.part_name}</div>
                <div className="text-[9px] font-mono text-slate-500 mt-1 flex items-center justify-between">
                  <span>{tile.tile_type}</span>
                  <span>
                    {tile.v_supply_max > 0 ? `≤${tile.v_supply_max}V` : 'Passive'} · #{tile.apriltag_id}
                  </span>
                </div>
              </div>
            )
          })}
        </div>
      </aside>

      {/* CENTER: Interactive 8-Bay Rev-1 PCB Board + Live SVG Net/Parasitic Overlay */}
      <main className="flex-1 min-w-0 overflow-y-auto p-3 bg-[#090d16] flex flex-col gap-2.5">
        {/* Draft Wire Builder Bar */}
        <div className="rounded-lg border border-slate-800 bg-[#0d1424] px-3 py-2 flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2 flex-wrap text-xs">
            <Cable className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
            <span className="font-semibold text-slate-200">Net Builder:</span>
            {draftEndpoints.length === 0 ? (
              <span className="text-slate-400 text-[11px]">
                Click any 2+ pins, RC terminals, or instrument taps to wire a net
              </span>
            ) : (
              draftEndpoints.map((ep) => {
                const k = endpointKey(ep)
                return (
                  <span
                    key={k}
                    className="px-1.5 py-0.5 rounded bg-cyan-500/20 border border-cyan-500/50 text-cyan-200 font-mono text-[10px]"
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
                className="w-28 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-[11px] font-mono text-slate-100"
              />
              <select
                value={draftNetClass}
                onChange={(e) => setDraftNetClass(e.target.value)}
                className="bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-slate-200"
              >
                {catalog.net_classes.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <input
                type="number"
                step="0.5"
                value={draftMaxV}
                onChange={(e) => setDraftMaxV(Number(e.target.value))}
                title="Max Voltage (V)"
                className="w-16 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-slate-200"
              />
              <span className="text-[10px] text-slate-400">V</span>
              <input
                type="number"
                step="1"
                value={draftCurrentMa}
                onChange={(e) => setDraftCurrentMa(Number(e.target.value))}
                title="Est Current (mA)"
                className="w-16 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-slate-200"
              />
              <span className="text-[10px] text-slate-400">mA</span>
              <button
                type="button"
                onClick={commitDraftNet}
                className="px-2.5 py-1 rounded bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] font-semibold flex items-center gap-1 cursor-pointer"
              >
                <Plus className="h-3 w-3" />
                Connect
              </button>
              <button
                type="button"
                onClick={() => setDraftEndpoints([])}
                className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] cursor-pointer"
              >
                Cancel
              </button>
            </div>
          )}
        </div>

        {/* Interactive Board Surface with SVG Overlay */}
        <div
          ref={boardRef}
          className="relative rounded-2xl border border-slate-800 bg-[radial-gradient(#1e293b_1px,transparent_1px)] [background-size:18px_18px] bg-[#0a101e] p-3.5 flex flex-col gap-3"
        >
          {/* Floating Parasitic Overlay Banner */}
          <div className="flex items-center justify-between gap-2 flex-wrap text-[11px] font-mono z-10">
            <div className="flex items-center gap-2 text-slate-300">
              <span className="font-bold text-slate-100">REV-1 8-BAY ZONED BASEBOARD</span>
              <span className="text-slate-500">
                12 ABUS · 4 BRIDGE · 2 OD_BUS · 596 Switches (6× CH446Q ±6V) · 2 HV_ABUS (4× ADG1414 ±15V) · iCE40HX4K
              </span>
            </div>
            {activeAlloc ? (
              <div className="px-2.5 py-1 rounded-md bg-slate-900/95 border border-cyan-500/60 text-cyan-200 flex items-center gap-2.5 shadow-lg">
                <strong>{activeAlloc.net_name}</strong>
                <span className="text-slate-400">{activeAlloc.resource}</span>
                <span>R={activeAlloc.r_series_ohm.toFixed(1)}Ω</span>
                <span>C={activeAlloc.c_total_pf.toFixed(1)}pF</span>
                <span>L={activeAlloc.l_series_nh.toFixed(1)}nH</span>
                {activeAlloc.t_pd_ns > 0 && <span>t_pd={activeAlloc.t_pd_ns.toFixed(1)}ns</span>}
              </div>
            ) : (
              <div className="flex items-center gap-2 text-[10px]">
                <span className="text-cyan-400">● FPGA</span>
                <span className="text-emerald-400">● OD_BUS</span>
                <span className="text-amber-400">● ABUS</span>
                <span className="text-orange-400">● HV_ABUS</span>
                <span className="text-purple-400">● BRIDGE</span>
                <span className="text-rose-400">● POWER</span>
              </div>
            )}
          </div>

          {/* Instrument Taps & RC Bank Strip */}
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-2 z-10">
            <div className="rounded-lg border border-slate-800/90 bg-[#0d1424]/90 px-2.5 py-1.5 flex items-center gap-1.5 flex-wrap">
              <span className="text-[10px] font-mono text-slate-400 mr-1">INSTRUMENT TAPS:</span>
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
                    disabled={state.power_enabled}
                    onClick={() => toggleDraftEndpoint(ep)}
                    className={`px-2 py-0.5 rounded border text-[10px] font-mono cursor-pointer ${
                      inDraft
                        ? 'bg-cyan-500/30 border-cyan-400 text-cyan-100'
                        : 'bg-slate-900 border-slate-700 hover:border-cyan-400 text-slate-300'
                    }`}
                  >
                    {inst}
                  </button>
                )
              })}
            </div>

            <div className="rounded-lg border border-slate-800/90 bg-[#0d1424]/90 px-2.5 py-1.5 flex items-center gap-2 flex-wrap">
              <span className="text-[10px] font-mono text-slate-400">ONBOARD RC DECADE BANKS:</span>
              {catalog.board_spec.rc_blocks.map((rc) => (
                <div key={rc} className="inline-flex items-center gap-1">
                  <span className="text-[10px] font-mono text-amber-300">{rc}:</span>
                  {(['T1', 'T2'] as const).map((t) => {
                    const ep: EndpointTuple = [rc, t]
                    const k = endpointKey(ep)
                    const inDraft = draftEndpoints.some((d) => endpointKey(d) === k)
                    return (
                      <button
                        key={k}
                        ref={registerPinRef(k)}
                        type="button"
                        disabled={state.power_enabled}
                        onClick={() => toggleDraftEndpoint(ep)}
                        className={`px-1.5 py-0.5 rounded border text-[10px] font-mono cursor-pointer ${
                          inDraft
                            ? 'bg-amber-500/30 border-amber-400 text-amber-100'
                            : 'bg-slate-900 border-slate-700 hover:border-amber-400 text-slate-300'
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
          <div className="space-y-3 z-10">
            {/* Digital Zone */}
            <div>
              <div className="text-[10px] font-mono uppercase tracking-wider text-cyan-400 mb-1.5 flex items-center justify-between">
                <span>Digital Zone (D0–D2 · −0.3V..+3.6V · FPGA Soft Crossbar + SN74CB3Q OD_BUS + P6–P8 Bridge)</span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {digitalBays.map(renderBayCard)}
              </div>
            </div>

            {/* Analog Zone */}
            <div>
              <div className="text-[10px] font-mono uppercase tracking-wider text-amber-400 mb-1.5">
                <span>Analog Zone (A0–A2 · ±15V Rail Pads · 6× CH446Q ±6V Matrix · 12 ABUS + 4 BRIDGE · 2 ±15V HV_ABUS)</span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {analogBays.map(renderBayCard)}
              </div>
            </div>

            {/* Power Zone */}
            <div>
              <div className="text-[10px] font-mono uppercase tracking-wider text-rose-400 mb-1.5">
                <span>Power Zone (P0–P1 · ±40V / 5A Heavy Contacts & Power Relays · P5–P6 Bridged CTRL_FB)</span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {powerBays.map(renderBayCard)}
              </div>
            </div>
          </div>

          {/* Live SVG Routed Net Paths Overlay */}
          <svg className="pointer-events-none absolute inset-0 w-full h-full z-20 overflow-visible">
            {(state.routing?.allocations ?? []).map((alloc, netIdx) => {
              const netObj = state.nets.find((n) => n.name === alloc.net_name)
              if (!netObj) return null
              const pts = netObj.endpoints
                .map((ep) => pinCoords[endpointKey(ep)])
                .filter((p): p is { x: number; y: number } => Boolean(p))
              if (pts.length < 2) return null

              const color = fabricColor(alloc.resource)
              const isFocus = activeNetName === alloc.net_name
              const dimmed = activeNetName !== null && !isFocus
              const hubX = pts.reduce((a, p) => a + p.x, 0) / pts.length
              const hubY = pts.reduce((a, p) => a + p.y, 0) / pts.length + ((netIdx % 5) - 2) * 8

              return (
                <g key={alloc.net_name} opacity={dimmed ? 0.16 : isFocus ? 1 : 0.72}>
                  {pts.map((pt, i) => {
                    const mx = (pt.x + hubX) / 2
                    const d = `M ${pt.x.toFixed(1)} ${pt.y.toFixed(1)} C ${mx.toFixed(1)} ${pt.y.toFixed(1)}, ${mx.toFixed(1)} ${hubY.toFixed(1)}, ${hubX.toFixed(1)} ${hubY.toFixed(1)}`
                    return (
                      <path
                        key={i}
                        d={d}
                        fill="none"
                        stroke={color}
                        strokeWidth={isFocus ? 3 : 1.8}
                        strokeDasharray={alloc.resource.startsWith('FPGA') ? '5 2' : undefined}
                      />
                    )
                  })}
                  <circle cx={hubX} cy={hubY} r={isFocus ? 4.5 : 3} fill={color} stroke="#090d16" strokeWidth="1" />
                  {isFocus && (
                    <g transform={`translate(${hubX + 6}, ${hubY - 10})`}>
                      <rect
                        x={0}
                        y={-10}
                        width={175}
                        height={20}
                        rx={4}
                        fill="#090d16"
                        fillOpacity="0.92"
                        stroke={color}
                        strokeWidth="1"
                      />
                      <text x={6} y={3} fill="#f8fafc" fontSize="9.5" fontFamily="monospace">
                        {alloc.net_name}: {alloc.r_series_ohm.toFixed(0)}Ω · {alloc.c_total_pf.toFixed(1)}pF
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
          </svg>
        </div>
      </main>

      {/* RIGHT: Inspector (ERC + Bay Rails | Nets & Parasitics | SPICE .subckt) */}
      <aside className="w-80 xl:w-96 shrink-0 border-l border-slate-800 bg-[#0b101d] flex flex-col">
        <div className="p-2 border-b border-slate-800 grid grid-cols-3 gap-1">
          <button
            type="button"
            onClick={() => setInspectorTab('erc')}
            className={`py-1.5 rounded text-[11px] font-medium flex items-center justify-center gap-1 cursor-pointer ${
              inspectorTab === 'erc'
                ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Sliders className="h-3.5 w-3.5" />
            ERC & Rails
            {state.erc.errors.length > 0 && (
              <span className="px-1 rounded-full bg-rose-600 text-white text-[9px] font-mono">
                {state.erc.errors.length}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => setInspectorTab('nets')}
            className={`py-1.5 rounded text-[11px] font-medium flex items-center justify-center gap-1 cursor-pointer ${
              inspectorTab === 'nets'
                ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Cable className="h-3.5 w-3.5" />
            Nets ({state.nets.length})
          </button>
          <button
            type="button"
            onClick={() => setInspectorTab('spice')}
            className={`py-1.5 rounded text-[11px] font-medium flex items-center justify-center gap-1 cursor-pointer ${
              inspectorTab === 'spice'
                ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            SPICE
          </button>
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
                      : 'bg-rose-950/50 border-rose-600/80 text-rose-200'
                  }`}
                >
                  <div className="flex items-center gap-2 text-xs font-semibold">
                    {state.erc.passed ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <ShieldAlert className="h-4 w-4 text-rose-400" />
                    )}
                    <span>
                      {state.erc.passed
                        ? 'ERC PASSED — Safe to Energize'
                        : `ERC FAILED — ${state.erc.errors.length} Blocking Error(s)`}
                    </span>
                  </div>
                </div>

                {state.erc.errors.map((err, i) => (
                  <div
                    key={`err-${i}`}
                    onClick={() => {
                      if (err.bay_id) setSelectedBay(err.bay_id)
                      if (err.net_name) setSelectedNet(err.net_name)
                    }}
                    className="p-2 rounded-lg border border-rose-500/50 bg-rose-950/30 hover:bg-rose-950/50 cursor-pointer space-y-1"
                  >
                    <div className="flex items-center justify-between text-[10px] font-mono">
                      <span className="font-bold text-rose-300">{err.code}</span>
                      <span className="text-rose-400">
                        {err.bay_id ?? err.net_name ?? 'BOARD'}
                      </span>
                    </div>
                    <p className="text-[11px] text-rose-100/90 leading-snug">{err.message}</p>
                  </div>
                ))}

                {state.erc.warnings.map((w, i) => (
                  <div
                    key={`warn-${i}`}
                    onClick={() => {
                      if (w.bay_id) setSelectedBay(w.bay_id)
                    }}
                    className="p-2 rounded-lg border border-amber-500/40 bg-amber-950/25 cursor-pointer space-y-0.5"
                  >
                    <div className="flex items-center gap-1.5 text-[10px] font-mono text-amber-300">
                      <AlertTriangle className="h-3 w-3" />
                      <span className="font-bold">{w.code}</span>
                      {w.bay_id && <span className="ml-auto">{w.bay_id}</span>}
                    </div>
                    <p className="text-[11px] text-amber-100/80 leading-snug">{w.message}</p>
                  </div>
                ))}
              </div>

              {/* Selected Bay Per-Rail & OCP Controls */}
              {selBaySpec && (
                <div className="rounded-xl border border-slate-800 bg-[#0e1526] p-3 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="text-xs font-bold text-slate-100 flex items-center gap-1.5">
                        <Zap className="h-3.5 w-3.5 text-amber-400" />
                        Bay {selectedBay} Rail & OCP Controls
                      </div>
                      <div className="text-[10px] font-mono text-slate-400">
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
                        className="text-[10px] text-slate-400 hover:text-rose-300 cursor-pointer"
                      >
                        Clear All
                      </button>
                    )}
                  </div>

                  {selBaySpec.allowed_rails.map((rname) => {
                    const key = `${selectedBay}:${rname}`
                    const draft = railDrafts[key] ?? { v: 0, ocp: 0.5 }
                    const isConfigured = rname in (state.bay_rails[selectedBay] ?? {})
                    const isGnd = rname === 'GND' || rname === 'PGND'
                    const [zMin, zMax] = selBaySpec.voltage_limits
                    const sliderMin = isGnd ? 0 : rname === 'VNEG' ? zMin : 0
                    const sliderMax = isGnd ? 0 : rname === 'VNEG' ? 0 : Math.max(zMax, 12)
                    const maxOcp = catalog.zone_max_ocp_a[selBaySpec.zone]
                    const liveTelem = state.telemetry[selectedBay]?.rails?.[rname]

                    return (
                      <div
                        key={rname}
                        className={`p-2 rounded-lg border space-y-1.5 ${
                          isConfigured
                            ? 'border-slate-700 bg-slate-900/80'
                            : 'border-slate-800/70 bg-slate-950/40'
                        }`}
                      >
                        <div className="flex items-center justify-between text-[11px] font-mono">
                          <span className="font-bold text-slate-200">{rname}</span>
                          <div className="flex items-center gap-1.5">
                            {isConfigured && (
                              <span className="text-[10px] text-emerald-400">
                                SET {(state.bay_rails[selectedBay][rname]).toFixed(2)}V
                              </span>
                            )}
                            {isConfigured && !state.power_enabled && (
                              <button
                                type="button"
                                onClick={() =>
                                  onAction(`clear ${selectedBay}.${rname}`, async () => {
                                    await benchApi.clearRail(selectedBay, rname)
                                  })
                                }
                                className="text-slate-500 hover:text-rose-400 cursor-pointer"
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
                              onChange={(e) =>
                                setRailDrafts((prev) => ({
                                  ...prev,
                                  [key]: { ...draft, v: Number(e.target.value) },
                                }))
                              }
                              className="flex-1 accent-cyan-400"
                            />
                          )}
                          <input
                            type="number"
                            step="0.1"
                            data-testid={`rail-input-${selectedBay}-${rname}`}
                            disabled={state.power_enabled}
                            value={draft.v}
                            onChange={(e) =>
                              setRailDrafts((prev) => ({
                                ...prev,
                                [key]: { ...draft, v: Number(e.target.value) },
                              }))
                            }
                            className="w-20 bg-slate-950 border border-slate-700 rounded px-1.5 py-0.5 text-[11px] font-mono text-slate-100"
                          />
                          <span className="text-[10px] text-slate-400">V</span>
                        </div>

                        <div className="flex items-center justify-between gap-2">
                          {!isGnd ? (
                            <label className="flex items-center gap-1 text-[10px] font-mono text-slate-400">
                              OCP:
                              <input
                                type="number"
                                min={0.01}
                                max={maxOcp}
                                step={0.05}
                                disabled={state.power_enabled}
                                value={draft.ocp}
                                onChange={(e) =>
                                  setRailDrafts((prev) => ({
                                    ...prev,
                                    [key]: { ...draft, ocp: Number(e.target.value) },
                                  }))
                                }
                                className="w-16 bg-slate-950 border border-slate-700 rounded px-1 py-0.5 text-[10px] text-slate-200"
                              />
                              A
                            </label>
                          ) : (
                            <span className="text-[10px] font-mono text-slate-500">0.00V Reference</span>
                          )}

                          <button
                            type="button"
                            data-testid={`apply-rail-${selectedBay}-${rname}`}
                            disabled={state.power_enabled}
                            onClick={() =>
                              onAction(`set ${selectedBay}.${rname}`, async () => {
                                await benchApi.setRail(
                                  selectedBay,
                                  rname,
                                  draft.v,
                                  isGnd ? undefined : draft.ocp,
                                )
                              })
                            }
                            className="px-2 py-0.5 rounded bg-cyan-600/80 hover:bg-cyan-500 text-white text-[10px] font-semibold disabled:opacity-40 cursor-pointer"
                          >
                            Apply
                          </button>
                        </div>

                        {state.power_enabled && liveTelem && (
                          <div className="pt-1 border-t border-slate-800 text-[10px] font-mono text-emerald-300 flex justify-between">
                            <span>LIVE: {liveTelem.measured_v.toFixed(2)} V</span>
                            <span>{liveTelem.current_ma.toFixed(1)} mA</span>
                            <span>{liveTelem.power_mw.toFixed(1)} mW</span>
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </>
          )}

          {inspectorTab === 'nets' && (
            <div className="space-y-2">
              {state.routing && !state.routing.success && state.routing.failed_nets.length > 0 && (
                <div className="p-2 rounded-lg border border-rose-500/60 bg-rose-950/40 text-[11px] font-mono text-rose-200">
                  <div className="font-bold mb-1">Unrouted Nets:</div>
                  {state.routing.failed_nets.map((fn, idx) => (
                    <div key={idx}>{fn}</div>
                  ))}
                </div>
              )}

              {state.nets.length === 0 ? (
                <div className="text-xs text-slate-500 text-center py-8">
                  No nets wired yet. Click pins on the board or load a preset.
                </div>
              ) : (
                state.nets.map((n) => {
                  const alloc = allocByNet[n.name]
                  const color = alloc ? fabricColor(alloc.resource) : '#64748b'
                  const isSel = selectedNet === n.name
                  return (
                    <div
                      key={n.name}
                      onMouseEnter={() => setHoveredNet(n.name)}
                      onMouseLeave={() => setHoveredNet(null)}
                      onClick={() => setSelectedNet((prev) => (prev === n.name ? null : n.name))}
                      className={`p-2.5 rounded-lg border transition-colors cursor-pointer space-y-1 ${
                        isSel
                          ? 'border-cyan-400 bg-slate-900'
                          : 'border-slate-800 bg-[#0e1526] hover:border-slate-600'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className="h-2.5 w-2.5 rounded-full shrink-0"
                            style={{ backgroundColor: color }}
                          />
                          <span className="text-xs font-mono font-bold text-slate-100 truncate">
                            {n.name}
                          </span>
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
                            className="text-slate-500 hover:text-rose-400 cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>

                      <div className="text-[10px] font-mono text-slate-400">
                        {n.endpoints.map(endpointKey).join(' ↔ ')}
                      </div>

                      {alloc ? (
                        <div className="grid grid-cols-2 gap-1 pt-1 text-[10px] font-mono text-slate-300">
                          <span>Fabric: {alloc.resource}</span>
                          <span>R_ser: {alloc.r_series_ohm.toFixed(1)} Ω</span>
                          <span>C_tot: {alloc.c_total_pf.toFixed(1)} pF</span>
                          <span>L_ser: {alloc.l_series_nh.toFixed(1)} nH</span>
                          <span>C_shunt: {alloc.c_bus_shunt_pf.toFixed(1)} pF</span>
                          <span>t_pd: {alloc.t_pd_ns.toFixed(1)} ns</span>
                        </div>
                      ) : (
                        <div className="text-[10px] font-mono text-amber-400">Unrouted</div>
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
                <span className="text-xs font-semibold text-slate-200">
                  Live P0.5 Back-Annotated SPICE
                </span>
                <button
                  type="button"
                  disabled={!spiceExport}
                  onClick={() => {
                    if (!spiceExport) return
                    navigator.clipboard?.writeText(spiceExport.spice_text)
                    setCopiedSpice(true)
                    setTimeout(() => setCopiedSpice(false), 1500)
                  }}
                  className="px-2 py-1 rounded border border-slate-700 bg-slate-800 text-[10px] font-mono text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  <Copy className="h-3 w-3" />
                  {copiedSpice ? 'Copied!' : 'Copy .subckt'}
                </button>
              </div>
              {spiceLoading ? (
                <div className="text-xs font-mono text-slate-400 py-6 text-center">
                  Generating live back-annotated SPICE netlist...
                </div>
              ) : (
                <pre className="p-2.5 rounded-lg border border-slate-800 bg-[#070b14] text-[10px] font-mono text-cyan-200/90 overflow-x-auto max-h-[520px] whitespace-pre leading-relaxed">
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
