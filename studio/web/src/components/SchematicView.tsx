import { useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode, WheelEvent as ReactWheelEvent } from 'react'
import { Hand, Lasso, Lock, Maximize2, MousePointer2, Plus } from 'lucide-react'
import type { BoardStateSnapshot, CatalogResponse, ZoneType } from '../types/bench'
import { zoneBudget } from '../lib/board'
import { layoutSchematic, type SchPart } from '../lib/schematicLayout'
import { usePartitions } from '../hooks/usePartitions'
import { useLinkUp } from '../lib/link'
import { READING_SOURCE } from '../lib/readings'
import { isCircuitLocked } from '../lib/safety'
import { FABRIC_STYLES, fabricClass } from '../lib/fabric'

interface SchematicViewProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
}

type Tool = 'select' | 'pan' | 'lasso'

const ZONE_COLOR: Record<ZoneType, string> = { DIGITAL: '#4fb3da', ANALOG: '#b49cff', POWER: '#f0839a' }
const FRAME_PAD = 18

export function SchematicView({ catalog, state }: SchematicViewProps) {
  const ZONE_BUDGET = useMemo(() => zoneBudget(catalog), [catalog])
  const layout = useMemo(() => layoutSchematic(state), [state])
  const locked = isCircuitLocked(state)
  const linkUp = useLinkUp()
  const { part, subcctOf, assign, addSubcct, setHardware } = usePartitions(state.active_preset ?? 'custom')

  const [tool, setTool] = useState<Tool>('select')
  const [view, setView] = useState({ x: 0, y: 0, k: 1 })
  const [selected, setSelected] = useState<string[]>([])
  const [focusNet, setFocusNet] = useState<string | null>(null)
  const [lasso, setLasso] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null)
  const [target, setTarget] = useState(1)
  const drag = useRef<{ mode: 'pan' | 'lasso'; sx: number; sy: number; vx: number; vy: number } | null>(null)
  const svgRef = useRef<SVGSVGElement | null>(null)

  const effectiveTool: Tool = locked && tool === 'lasso' ? 'select' : tool

  const toWorld = (clientX: number, clientY: number) => {
    const r = svgRef.current?.getBoundingClientRect()
    if (!r) return { x: 0, y: 0 }
    return { x: (clientX - r.left - view.x) / view.k, y: (clientY - r.top - view.y) / view.k }
  }

  const onPointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return
    const onBackground = (e.target as Element).getAttribute('data-bg') === '1'
    if (effectiveTool === 'lasso') {
      const p = toWorld(e.clientX, e.clientY)
      drag.current = { mode: 'lasso', sx: p.x, sy: p.y, vx: 0, vy: 0 }
      setLasso({ x0: p.x, y0: p.y, x1: p.x, y1: p.y })
    } else if (effectiveTool === 'pan' || onBackground) {
      drag.current = { mode: 'pan', sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y }
      if (onBackground && effectiveTool === 'select') setSelected([])
    } else return
    e.currentTarget.setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const d = drag.current
    if (!d) return
    if (d.mode === 'pan') setView((v) => ({ ...v, x: d.vx + e.clientX - d.sx, y: d.vy + e.clientY - d.sy }))
    else {
      const p = toWorld(e.clientX, e.clientY)
      setLasso({ x0: d.sx, y0: d.sy, x1: p.x, y1: p.y })
    }
  }

  const onPointerUp = () => {
    const d = drag.current
    drag.current = null
    if (d?.mode === 'lasso' && lasso) {
      const x0 = Math.min(lasso.x0, lasso.x1)
      const x1 = Math.max(lasso.x0, lasso.x1)
      const y0 = Math.min(lasso.y0, lasso.y1)
      const y1 = Math.max(lasso.y0, lasso.y1)
      const hit = layout.parts.filter((p) => p.kind === 'tile' && p.x < x1 && p.x + p.w > x0 && p.y < y1 && p.y + p.h > y0).map((p) => p.id)
      setSelected(hit)
      setLasso(null)
    }
  }

  const onWheel = (e: ReactWheelEvent<SVGSVGElement>) => {
    const r = svgRef.current?.getBoundingClientRect()
    if (!r) return
    const k = Math.min(2.5, Math.max(0.35, view.k * (e.deltaY < 0 ? 1.1 : 1 / 1.1)))
    const mx = e.clientX - r.left
    const my = e.clientY - r.top
    setView((v) => ({ k, x: mx - ((mx - v.x) * k) / v.k, y: my - ((my - v.y) * k) / v.k }))
  }

  const fit = () => {
    const r = svgRef.current?.getBoundingClientRect()
    if (!r) return
    const k = Math.min(r.width / layout.width, r.height / layout.height, 1.4)
    setView({ k, x: (r.width - layout.width * k) / 2, y: (r.height - layout.height * k) / 2 })
  }

  const tiles = layout.parts.filter((p) => p.kind === 'tile')
  const subccts = Array.from({ length: part.count }, (_, i) => i + 1)
  const members = (k: number) => tiles.filter((p) => subcctOf(p.id) === k)

  const boundaryNets = useMemo(() => {
    const out: Array<{ name: string; groups: number[] }> = []
    for (const net of state.nets) {
      const groups = [...new Set(net.endpoints.filter((ep) => state.seated_tiles[ep[0]]).map((ep) => subcctOf(ep[0])))].sort()
      if (groups.length > 1) out.push({ name: net.name, groups })
    }
    return out
  }, [state.nets, state.seated_tiles, subcctOf])
  const boundarySet = new Set(boundaryNets.map((b) => b.name))
  const allocByNet = Object.fromEntries((state.routing?.allocations ?? []).map((a) => [a.net_name, a]))

  const frame = (k: number) => {
    const m = members(k)
    if (!m.length) return null
    const x0 = Math.min(...m.map((p) => p.x)) - FRAME_PAD
    const y0 = Math.min(...m.map((p) => p.y)) - FRAME_PAD - 14
    const x1 = Math.max(...m.map((p) => p.x + p.w)) + FRAME_PAD
    // Leave room under the last part for live rail badges while energized.
    const y1 = Math.max(...m.map((p) => p.y + p.h)) + FRAME_PAD + (state.power_enabled ? 38 : 0)
    return { x0, y0, x1, y1 }
  }

  const budget = (k: number) => {
    const c: Record<ZoneType, number> = { DIGITAL: 0, ANALOG: 0, POWER: 0 }
    for (const p of members(k)) if (p.zone) c[p.zone]++
    return c
  }

  const toolButton = (t: Tool, label: string, icon: ReactNode, disabled = false) => (
    <button
      type="button"
      aria-label={label}
      title={disabled ? `${label} (locked while energized)` : label}
      aria-pressed={effectiveTool === t}
      disabled={disabled}
      onClick={() => setTool(t)}
      className={`h-10 w-10 rounded-[5px] flex items-center justify-center cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed ${
        effectiveTool === t ? 'bg-signal-800 text-signal-100' : 'text-panel-300 hover:bg-panel-850 hover:text-panel-50'
      }`}
    >
      {icon}
    </button>
  )

  return (
    <div className="flex-1 min-h-0 flex" data-testid="schematic-view">
      <nav
        aria-label="Schematic tools"
        className="w-[52px] shrink-0 bg-panel-925 border-r border-panel-975 flex flex-col items-center gap-1 py-2"
      >
        {toolButton('select', 'Select / inspect', <MousePointer2 className="h-4 w-4" />)}
        {toolButton('pan', 'Pan', <Hand className="h-4 w-4" />)}
        {toolButton('lasso', 'Sub-CCT lasso', <Lasso className="h-4 w-4" />, locked)}
        <div className="h-px w-7 bg-panel-800 my-1" />
        <button
          type="button"
          aria-label="Fit to view"
          title="Fit to view"
          onClick={fit}
          className="h-10 w-10 rounded-[5px] flex items-center justify-center text-panel-300 hover:bg-panel-850 hover:text-panel-50 cursor-pointer"
        >
          <Maximize2 className="h-4 w-4" />
        </button>
      </nav>

      <main className="flex-1 min-w-0 flex flex-col p-3 gap-2">
        {locked && (
          <div
            role="note"
            data-testid="schematic-lock-banner"
            className="shrink-0 flex items-center gap-2.5 px-3 py-2 rounded-md border border-safety-live/60 bg-safety-live-bg text-[13px] text-panel-200"
          >
            <span className={`font-mono text-[12px] ${linkUp ? 'text-safety-live' : 'text-safety-warn'}`}>
              {linkUp ? 'RAILS LIVE' : 'STATE UNKNOWN'}
            </span>
            Editing and partitioning are locked so nothing re-routes under power. Inspecting still works.
          </div>
        )}
        <div className="relative flex-1 min-h-0 rounded-lg border border-panel-800 overflow-hidden baseboard">
          <svg
            ref={svgRef}
            className={`absolute inset-0 w-full h-full touch-none ${effectiveTool === 'lasso' ? 'cursor-crosshair' : effectiveTool === 'pan' ? 'cursor-grab' : ''}`}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onWheel={onWheel}
            role="img"
            aria-label="Sub-CCT schematic"
          >
            <rect data-bg="1" x="0" y="0" width="100%" height="100%" fill="transparent" />
            <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
              {subccts.map((k) => {
                const f = frame(k)
                if (!f) return null
                const hw = part.exec[k] === 'HW'
                const b = budget(k)
                return (
                  <g key={`frame-${k}`} data-testid={`subcct-frame-${k}`}>
                    <rect
                      x={f.x0}
                      y={f.y0}
                      width={f.x1 - f.x0}
                      height={f.y1 - f.y0}
                      rx={8}
                      fill={hw ? 'rgb(79 179 218 / 0.04)' : 'none'}
                      stroke={hw ? '#4fb3da' : '#878b80'}
                      strokeWidth={1.2}
                      strokeDasharray="7 4"
                    />
                    <text
                      x={f.x0 + 10}
                      y={f.y0 + 16}
                      fill={hw ? '#7fcbe7' : '#a7aba0'}
                      fontSize="12"
                      fontFamily="JetBrains Mono Variable, monospace"
                    >
                      Sub-CCT #{k} · {hw ? 'HW BOARD #1' : 'SIMULATED'} · {b.DIGITAL}D/{b.ANALOG}A/{b.POWER}P
                    </text>
                  </g>
                )
              })}

              {layout.nets.map((net) => {
                const alloc = allocByNet[net.name]
                const st = alloc ? FABRIC_STYLES[fabricClass(alloc.resource)] : null
                const isFocus = focusNet === net.name
                const boundary = boundarySet.has(net.name)
                const color = isFocus ? '#f2f3ef' : '#c8cbc2'
                return (
                  <g
                    key={net.name}
                    onPointerEnter={() => setFocusNet(net.name)}
                    onPointerLeave={() => setFocusNet(null)}
                    opacity={focusNet && !isFocus ? 0.35 : 1}
                  >
                    {net.points.map((p, i) => (
                      <path key={i} d={wirePath(p, net.hub)} fill="none" stroke={color} strokeWidth={isFocus ? 2.2 : 1.5} />
                    ))}
                    {boundary ? (
                      <rect x={net.hub.x - 5} y={net.hub.y - 5} width={10} height={10} fill="#151714" stroke="#4fb3da" strokeWidth={1.5} />
                    ) : (
                      <circle cx={net.hub.x} cy={net.hub.y} r={3.5} fill={color} />
                    )}
                    <text x={net.hub.x + 8} y={net.hub.y - 6} fill="#e3e5df" fontSize="11" fontFamily="JetBrains Mono Variable, monospace">
                      {net.name}
                      {st && <tspan fill={st.color}> · {st.label}</tspan>}
                      {boundary && <tspan fill="#7fcbe7"> · port</tspan>}
                    </text>
                  </g>
                )
              })}

              {layout.parts.map((p) => (
                <PartBox
                  key={p.id}
                  p={p}
                  selected={selected.includes(p.id)}
                  state={state}
                  onClick={() => {
                    if (effectiveTool !== 'select' || p.kind !== 'tile') return
                    setSelected((s) => (s.includes(p.id) ? s.filter((x) => x !== p.id) : [...s, p.id]))
                  }}
                />
              ))}

              {lasso && (
                <rect
                  x={Math.min(lasso.x0, lasso.x1)}
                  y={Math.min(lasso.y0, lasso.y1)}
                  width={Math.abs(lasso.x1 - lasso.x0)}
                  height={Math.abs(lasso.y1 - lasso.y0)}
                  fill="rgb(79 179 218 / 0.08)"
                  stroke="#4fb3da"
                  strokeDasharray="4 3"
                />
              )}
            </g>
          </svg>
          {layout.parts.length === 0 && (
            <div className="absolute inset-0 flex items-center justify-center text-[14px] text-panel-400">
              No tiles placed yet. Place tiles on the Floorplan or load a lab preset.
            </div>
          )}
          <div className="absolute right-2 bottom-2 font-mono text-[11px] text-panel-400 bg-panel-950/80 rounded px-2 py-1">
            {Math.round(view.k * 100)}% · wheel to zoom · drag background to pan
          </div>
        </div>
      </main>

      <aside aria-label="Sub-CCT partitions" className="w-80 shrink-0 border-l border-panel-975 bg-panel-900 overflow-y-auto p-3 space-y-3">
        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-[14px] font-semibold text-panel-50">Sub-CCT hierarchy</h2>
            <button
              type="button"
              disabled={locked}
              onClick={() => setTarget(addSubcct())}
              className="softkey h-7 px-2 rounded border border-panel-975 text-[12px] text-panel-100 flex items-center gap-1 cursor-pointer disabled:opacity-40"
            >
              <Plus className="h-3 w-3" aria-hidden /> New
            </button>
          </div>
          {subccts.map((k) => {
            const b = budget(k)
            const hw = part.exec[k] === 'HW'
            return (
              <div
                key={k}
                className={`rounded-md border p-2.5 space-y-1.5 ${hw ? 'border-signal-700 bg-panel-875' : 'border-dashed border-panel-700'}`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-panel-50">Sub-CCT #{k}</span>
                  <button
                    type="button"
                    disabled={locked || hw}
                    onClick={() => setHardware(k)}
                    title={hw ? 'Runs on the physical board' : 'Move the hardware board here (one physical board)'}
                    className={`font-mono text-[11px] rounded px-1.5 py-0.5 border cursor-pointer disabled:cursor-default ${
                      hw ? 'border-signal-600 text-signal-200' : 'border-panel-600 text-panel-300 hover:text-panel-50'
                    }`}
                  >
                    {hw ? 'HW BOARD #1' : 'SIMULATED'}
                  </button>
                </div>
                <div className="font-mono text-[11px] text-panel-300">
                  {(['DIGITAL', 'ANALOG', 'POWER'] as ZoneType[]).map((z) => (
                    <span key={z} className={`mr-2 ${b[z] > ZONE_BUDGET[z] ? 'text-safety-warn' : ''}`}>
                      {b[z]}/{ZONE_BUDGET[z]}
                      {z[0]}
                    </span>
                  ))}
                </div>
                <div className="font-mono text-[11px] text-panel-400">
                  {members(k)
                    .map((p) => `${p.id} ${p.title}`)
                    .join(' · ') || 'empty'}
                </div>
              </div>
            )
          })}
        </section>

        <section className="space-y-2 border-t border-panel-800 pt-3">
          <h2 className="text-[14px] font-semibold text-panel-50">Partition</h2>
          {locked ? (
            <p className="text-[13px] text-panel-300 flex gap-2">
              <Lock className="h-4 w-4 shrink-0" aria-hidden /> Locked while energized. De-energize, lasso parts, then assign.
            </p>
          ) : (
            <>
              <p className="text-[13px] text-panel-300">
                {selected.length ? `Selected: ${selected.join(', ')}` : 'Use the lasso, or click parts, to select tiles.'}
              </p>
              <div className="flex items-center gap-2">
                <label className="text-[12px] text-panel-300" htmlFor="subcct-target">
                  Assign to
                </label>
                <select
                  id="subcct-target"
                  value={target}
                  onChange={(e) => setTarget(Number(e.target.value))}
                  className="softkey h-8 border border-panel-975 rounded-md text-[13px] text-panel-100 px-2"
                >
                  {subccts.map((k) => (
                    <option key={k} value={k}>
                      Sub-CCT #{k}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  data-testid="assign-subcct"
                  disabled={!selected.length}
                  onClick={() => {
                    assign(selected, target)
                    setSelected([])
                  }}
                  className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40"
                >
                  Assign
                </button>
              </div>
            </>
          )}
        </section>

        <section className="space-y-2 border-t border-panel-800 pt-3">
          <h2 className="text-[14px] font-semibold text-panel-50">Boundary ports</h2>
          {boundaryNets.length === 0 ? (
            <p className="text-[13px] text-panel-400">No nets cross a Sub-CCT boundary.</p>
          ) : (
            <ul className="space-y-1 font-mono text-[12px]" data-testid="boundary-ports">
              {boundaryNets.map((b) => (
                <li key={b.name} className="flex justify-between gap-2 text-panel-200">
                  <span>{b.name}</span>
                  <span className="text-panel-400">#{b.groups.join(' ↔ #')}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[12px] text-panel-400">Coupling modes (AWG Replay, Scope → PWL, 2-Port Load) are set on the macro sheet.</p>
        </section>
      </aside>
    </div>
  )
}

/** Orthogonal wire: a short stub out of the pin's side, then to the hub. */
function wirePath(p: { x: number; y: number; side: 'L' | 'R' }, hub: { x: number; y: number }) {
  const sx = p.side === 'L' ? p.x - 14 : p.x + 14
  return `M ${p.x} ${p.y} H ${sx} V ${hub.y} H ${hub.x}`
}

function PartBox({ p, selected, state, onClick }: { p: SchPart; selected: boolean; state: BoardStateSnapshot; onClick: () => void }) {
  const accent = p.zone ? ZONE_COLOR[p.zone] : '#878b80'
  const telem = p.kind === 'tile' ? state.telemetry[p.id] : undefined
  const linkUp = useLinkUp()
  const railReadings =
    state.power_enabled && linkUp && telem
      ? Object.entries(telem.rails).filter(([name, r]) => !name.includes('GND') && Math.abs(r.measured_v) > 0.001)
      : []
  return (
    <g onClick={onClick} className={p.kind === 'tile' ? 'cursor-pointer' : ''} data-testid={`sch-part-${p.id}`}>
      <rect
        x={p.x}
        y={p.y}
        width={p.w}
        height={p.h}
        rx={5}
        fill="#191b18"
        stroke={selected ? '#4fb3da' : '#3b3e38'}
        strokeWidth={selected ? 2 : 1}
      />
      <rect x={p.x} y={p.y} width={p.w} height={3} rx={1.5} fill={accent} />
      <text x={p.x + 10} y={p.y + 20} fill="#f2f3ef" fontSize="12.5" fontFamily="JetBrains Mono Variable, monospace" fontWeight="600">
        {p.title}
      </text>
      {p.kind === 'tile' && (
        <text x={p.x + p.w - 10} y={p.y + 20} fill={accent} fontSize="11" textAnchor="end" fontFamily="JetBrains Mono Variable, monospace">
          {p.subtitle}
        </text>
      )}
      {p.pins.map((pin) => (
        <g key={pin.key}>
          <line
            x1={pin.side === 'L' ? pin.x - 10 : pin.x}
            y1={pin.y}
            x2={pin.side === 'L' ? pin.x : pin.x + 10}
            y2={pin.y}
            stroke="#878b80"
          />
          <text
            x={pin.side === 'L' ? pin.x + 6 : pin.x - 6}
            y={pin.y + 4}
            fill="#c8cbc2"
            fontSize="10.5"
            textAnchor={pin.side === 'L' ? 'start' : 'end'}
            fontFamily="JetBrains Mono Variable, monospace"
          >
            {pin.label}
          </text>
        </g>
      ))}
      {railReadings.map(([name, r], i) => (
        <g key={name} transform={`translate(${p.x + 10}, ${p.y + p.h + 18 + i * 18})`}>
          <rect x={0} y={-12} width={186} height={16} rx={3} fill="#0a0c0a" stroke="#34d399" />
          <text x={6} y={0} fill="#34d399" fontSize="10.5" fontFamily="JetBrains Mono Variable, monospace">
            {name} {telem && READING_SOURCE[telem.source].tag} {r.measured_v.toFixed(2)} V · {r.current_ma.toFixed(1)} mA
          </text>
        </g>
      ))}
    </g>
  )
}
