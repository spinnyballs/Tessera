import { useMemo, useState } from 'react'
import type { LogicAnalyzerSample } from '../types/bench'
import { biggerPrefixes, fmtSIUnit, formatTicksWithUnit, niceTicks, parseAxisLabel, siExponent } from '../lib/axis'

export interface PlotSeries {
  id: string
  label: string
  color: string
  xs: number[]
  ys: number[]
  dashed?: boolean
  dotsOnly?: boolean
  dotRadius?: number
}

export interface ReferenceLine {
  y: number
  label: string
  color: string
}

interface LinePlotProps {
  title: string
  xLabel: string
  yLabel: string
  series: PlotSeries[]
  logX?: boolean
  refLines?: ReferenceLine[]
  height?: number
  yDomain?: [number, number]
}

const TICK_FILL = '#a7aba0'
const AXIS_FILL = '#c4c7bd'

export function LinePlot({ title, xLabel, yLabel, series, logX = false, refLines = [], height = 240, yDomain }: LinePlotProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const W = 560
  const H = height
  const pad = { l: 66, r: 16, t: 14, b: 36 }
  // Ticks carry the unit ("400 ns", "1.2 µs", "10 kHz"); the axis title keeps the quantity.
  const xAxis = parseAxisLabel(xLabel)
  const yAxis = parseAxisLabel(yLabel)
  // Optional user-chosen prefix per axis (only bigger than automatic); null = automatic.
  const [xExp, setXExp] = useState<number | null>(null)
  const [yExp, setYExp] = useState<number | null>(null)
  const pw = W - pad.l - pad.r
  const ph = H - pad.t - pad.b

  const bounds = useMemo(() => {
    const allX: number[] = []
    const allY: number[] = []
    for (const s of series) {
      for (const x of s.xs) if (Number.isFinite(x) && (!logX || x > 0)) allX.push(x)
      for (const y of s.ys) if (Number.isFinite(y)) allY.push(y)
    }
    for (const rl of refLines) allY.push(rl.y)
    if (allX.length === 0 || allY.length === 0) {
      return { xMin: 0, xMax: 1, yMin: 0, yMax: 1 }
    }
    const xMin = Math.min(...allX)
    const xMax = Math.max(...allX)
    let yMin = yDomain ? yDomain[0] : Math.min(...allY)
    let yMax = yDomain ? yDomain[1] : Math.max(...allY)
    if (!yDomain) {
      // Snap the y range out to round tick values so the top and bottom grid lines carry a label.
      const t = niceTicks(yMin, yMax, 5)
      yMin = t.lo
      yMax = t.hi
    } else if (yMax - yMin <= 0) {
      yMin -= 1
      yMax += 1
    }
    return { xMin, xMax: xMax === xMin ? xMin + 1 : xMax, yMin, yMax }
  }, [series, refLines, logX, yDomain])

  const mapX = (x: number): number => {
    if (logX) {
      const lxMin = Math.log10(Math.max(1e-9, bounds.xMin))
      const lxMax = Math.log10(Math.max(1e-9, bounds.xMax))
      const lx = Math.log10(Math.max(1e-9, x))
      return pad.l + ((lx - lxMin) / Math.max(1e-9, lxMax - lxMin)) * pw
    }
    return pad.l + ((x - bounds.xMin) / Math.max(1e-9, bounds.xMax - bounds.xMin)) * pw
  }

  const mapY = (y: number): number => pad.t + (1 - (y - bounds.yMin) / Math.max(1e-9, bounds.yMax - bounds.yMin)) * ph

  const yTicks = useMemo(() => {
    const t = niceTicks(bounds.yMin, bounds.yMax, 5)
    const eps = (bounds.yMax - bounds.yMin) * 1e-6
    const values = t.values.filter((v) => v >= bounds.yMin - eps && v <= bounds.yMax + eps)
    const base = values.map((v) => v * yAxis.factor)
    const auto = siExponent(base)
    const exp = yExp !== null && yExp > auto ? yExp : auto
    const labels = formatTicksWithUnit(base, t.step * yAxis.factor, yAxis.base, exp)
    return { ticks: values.map((v, i) => ({ v, label: labels[i] })), auto, exp }
  }, [bounds, yAxis.factor, yAxis.base, yExp])
  const xTicks = useMemo(() => {
    if (logX) {
      const eMin = Math.ceil(Math.log10(Math.max(1e-9, bounds.xMin)))
      const eMax = Math.floor(Math.log10(Math.max(1e-9, bounds.xMax)))
      const arr: number[] = []
      for (let e = eMin; e <= eMax; e++) arr.push(10 ** e)
      const vals = arr.length > 0 ? arr : [bounds.xMin, bounds.xMax]
      const auto = siExponent(vals.map((v) => v * xAxis.factor))
      const exp = xExp !== null && xExp > auto ? xExp : null
      return {
        ticks: vals.map((v) => ({ v, label: fmtSIUnit(v * xAxis.factor, xAxis.base, 3, exp ?? undefined) })),
        auto,
        exp: exp ?? auto,
      }
    }
    const t = niceTicks(bounds.xMin, bounds.xMax, 6)
    const eps = (bounds.xMax - bounds.xMin) * 1e-6
    const values = t.values.filter((v) => v >= bounds.xMin - eps && v <= bounds.xMax + eps)
    const base = values.map((v) => v * xAxis.factor)
    const auto = siExponent(base)
    const exp = xExp !== null && xExp > auto ? xExp : auto
    const labels = formatTicksWithUnit(base, t.step * xAxis.factor, xAxis.base, exp)
    return { ticks: values.map((v, i) => ({ v, label: labels[i] })), auto, exp }
  }, [bounds, logX, xAxis.factor, xAxis.base, xExp])
  const xForced = xExp !== null && xExp > xTicks.auto ? xExp : undefined
  const yForced = yExp !== null && yExp > yTicks.auto ? yExp : undefined

  const primary = series[0]
  const hoverXVal = hoverIdx !== null && primary && hoverIdx < primary.xs.length ? primary.xs[hoverIdx] : null

  return (
    <div className="bezel rounded-md border border-panel-800 p-2.5 flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <span className="text-[13px] font-semibold text-panel-200">{title}</span>
        <div className="flex items-center gap-3 flex-wrap">
          {xAxis.base && (
            <UnitPicker axis="X" title={title} unit={xAxis.base} auto={xTicks.auto} value={xForced ?? null} onChange={setXExp} />
          )}
          {yAxis.base && (
            <UnitPicker axis="Y" title={title} unit={yAxis.base} auto={yTicks.auto} value={yForced ?? null} onChange={setYExp} />
          )}
          {series.map((s) => (
            <span key={s.id} className="inline-flex items-center gap-1.5 text-[11px] font-mono text-panel-300">
              <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: s.color }} />
              {s.label}
            </span>
          ))}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="readout rounded w-full h-auto select-none"
        onMouseLeave={() => setHoverIdx(null)}
        onMouseMove={(e) => {
          if (!primary || primary.xs.length === 0) return
          const rect = e.currentTarget.getBoundingClientRect()
          const relX = ((e.clientX - rect.left) / rect.width) * W
          let best = 0
          let bestDist = Infinity
          for (let i = 0; i < primary.xs.length; i++) {
            const d = Math.abs(mapX(primary.xs[i]) - relX)
            if (d < bestDist) {
              bestDist = d
              best = i
            }
          }
          setHoverIdx(best)
        }}
      >
        {/* Grid */}
        {yTicks.ticks.map((yt, idx) => {
          const py = mapY(yt.v)
          return (
            <g key={`yt-${idx}`}>
              <line x1={pad.l} x2={W - pad.r} y1={py} y2={py} stroke="#2a2d28" strokeWidth="1" />
              <text x={pad.l - 6} y={py + 3} textAnchor="end" fill={TICK_FILL} fontSize="10" fontFamily="monospace" data-testid="y-tick">
                {yt.label}
              </text>
            </g>
          )
        })}
        {xTicks.ticks.map((xt, idx) => {
          const px = mapX(xt.v)
          return (
            <g key={`xt-${idx}`}>
              <line x1={px} x2={px} y1={pad.t} y2={H - pad.b} stroke="#2a2d28" strokeWidth="1" />
              <text
                x={px}
                y={H - pad.b + 13}
                textAnchor="middle"
                fill={TICK_FILL}
                fontSize="10"
                fontFamily="monospace"
                data-testid="x-tick"
              >
                {xt.label}
              </text>
            </g>
          )
        })}

        {/* Axis border & labels */}
        <rect x={pad.l} y={pad.t} width={pw} height={ph} fill="none" stroke="#3b3e38" strokeWidth="1" />
        <text x={pad.l + pw / 2} y={H - 4} textAnchor="middle" fill={AXIS_FILL} fontSize="10" fontFamily="monospace">
          {xAxis.title}
        </text>
        <text
          x={12}
          y={pad.t + ph / 2}
          textAnchor="middle"
          fill={AXIS_FILL}
          fontSize="10"
          fontFamily="monospace"
          transform={`rotate(-90 12 ${pad.t + ph / 2})`}
        >
          {yAxis.title}
        </text>

        {/* Reference Lines */}
        {refLines.map((rl, i) => {
          const py = mapY(rl.y)
          return (
            <g key={`rl-${i}`}>
              <line x1={pad.l} x2={W - pad.r} y1={py} y2={py} stroke={rl.color} strokeWidth="1" strokeDasharray="4 3" />
              <text x={W - pad.r - 4} y={py - 3} textAnchor="end" fill={rl.color} fontSize="9" fontFamily="monospace">
                {rl.label}
              </text>
            </g>
          )
        })}

        {/* Series paths & scatter points */}
        {series.map((s) => {
          if (s.xs.length === 0) return null
          if (s.dotsOnly) {
            return (
              <g key={s.id}>
                {s.xs.map((x, idx) => (
                  <circle
                    key={idx}
                    cx={mapX(x)}
                    cy={mapY(s.ys[idx])}
                    r={s.dotRadius ?? 3.2}
                    fill={s.color}
                    stroke="#111210"
                    strokeWidth="0.8"
                  />
                ))}
              </g>
            )
          }
          const d = s.xs.map((x, idx) => `${idx === 0 ? 'M' : 'L'} ${mapX(x).toFixed(1)} ${mapY(s.ys[idx]).toFixed(1)}`).join(' ')
          return <path key={s.id} d={d} fill="none" stroke={s.color} strokeWidth="1.8" strokeDasharray={s.dashed ? '5 3' : undefined} />
        })}

        {/* Hover Crosshair */}
        {hoverXVal !== null && (
          <line
            x1={mapX(hoverXVal)}
            x2={mapX(hoverXVal)}
            y1={pad.t}
            y2={H - pad.b}
            stroke="#878b80"
            strokeWidth="1"
            strokeDasharray="2 2"
          />
        )}
      </svg>

      {/* Cursor Readout */}
      <div className="h-4 flex items-center justify-between text-[11px] font-mono text-panel-400">
        {hoverIdx !== null && hoverXVal !== null ? (
          <>
            <span>
              X = <strong className="text-panel-200">{fmtSIUnit(hoverXVal * xAxis.factor, xAxis.base, 4, xForced)}</strong>
            </span>
            <div className="flex items-center gap-3 overflow-hidden">
              {series
                .filter((s) => hoverIdx < s.ys.length)
                .map((s) => (
                  <span key={s.id} style={{ color: s.color }}>
                    {s.label}: {fmtSIUnit(s.ys[hoverIdx] * yAxis.factor, yAxis.base, 4, yForced)}
                  </span>
                ))}
            </div>
          </>
        ) : (
          <span>Hover chart to inspect exact cursor values</span>
        )}
      </div>
    </div>
  )
}

/** Per-axis unit choice: automatic, or a bigger prefix (100 kHz -> 0.1 MHz). Smaller prefixes aren't offered. */
function UnitPicker({
  axis,
  title,
  unit,
  auto,
  value,
  onChange,
}: {
  axis: 'X' | 'Y'
  title: string
  unit: string
  auto: number
  value: number | null
  onChange: (exponent: number | null) => void
}) {
  const options = biggerPrefixes(auto, unit)
  if (options.length === 0) return null
  return (
    <label className="inline-flex items-center gap-1 text-[11px] font-mono text-panel-400">
      {axis}
      <select
        aria-label={`${title}: ${axis} axis unit`}
        data-testid={`unit-${axis.toLowerCase()}`}
        className="bg-panel-900 border border-panel-800 rounded px-1 py-0 text-panel-200"
        value={value === null ? 'auto' : String(value)}
        onChange={(e) => onChange(e.target.value === 'auto' ? null : Number(e.target.value))}
      >
        <option value="auto">Auto</option>
        {options.map((o) => (
          <option key={o.exponent} value={o.exponent}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  )
}

interface DigitalTimingPlotProps {
  samples: LogicAnalyzerSample[]
}

const LA_CHANNELS: Array<{ key: keyof LogicAnalyzerSample; label: string; color: string }> = [
  { key: 'sck_in', label: 'D0.P1 SCK_IN', color: '#4fb3da' },
  { key: 'mosi_in', label: 'D0.P2 MOSI_IN', color: '#38bdf8' },
  { key: 'cs_in', label: 'D0.P3 CS_N_IN', color: '#818cf8' },
  { key: 'sck_out', label: 'D0.P5 SCK_OUT', color: '#34d399' },
  { key: 'mosi_out', label: 'D0.P6 MOSI_OUT', color: '#4ade80' },
  { key: 'fanout_clk2', label: 'D1.P1 FANOUT_2', color: '#2dd4bf' },
  { key: 'fanout_clk3', label: 'D1.P5 FANOUT_3', color: '#14b8a6' },
  { key: 'glitch_p5', label: 'GLITCH_INJ_P5', color: '#fbbf24' },
  { key: 'ext_fight_p5', label: 'EXT_FIGHT_P5', color: '#fb923c' },
  { key: 'fault_p5', label: 'FAULT_CUTOFF_P5', color: '#f43f5e' },
  { key: 'la_capturing', label: 'BRAM_LA_CAP', color: '#c084fc' },
  { key: 'la_done', label: 'BRAM_LA_DONE', color: '#e879f9' },
]

export function DigitalTimingPlot({ samples }: DigitalTimingPlotProps) {
  const [cursorIdx, setCursorIdx] = useState<number>(0)
  const [startPct, setStartPct] = useState<number>(0)
  const [windowPct, setWindowPct] = useState<number>(100)

  const visible = useMemo(() => {
    if (samples.length === 0) return []
    const sIdx = Math.floor((startPct / 100) * samples.length)
    const count = Math.max(16, Math.ceil((windowPct / 100) * samples.length))
    return samples.slice(sIdx, Math.min(samples.length, sIdx + count))
  }, [samples, startPct, windowPct])

  const W = 780
  const rowH = 26
  const padL = 132
  const padR = 14
  const padT = 18
  const H = padT + LA_CHANNELS.length * rowH + 22
  const pw = W - padL - padR

  const clampedCursor = Math.min(Math.max(0, cursorIdx), Math.max(0, visible.length - 1))
  const activeSample = visible[clampedCursor]

  return (
    <div className="bezel rounded-md border border-panel-800 p-3 flex flex-col gap-2">
      <div className="flex items-center justify-between gap-3 flex-wrap text-[13px]">
        <div className="font-semibold text-panel-200">
          FPGA Soft Crossbar + 1024×24 BRAM Logic Analyzer Timing ({samples.length} cycles @ 100 MHz)
        </div>
        <div className="flex items-center gap-3 font-mono text-[11px] text-panel-300">
          <label className="flex items-center gap-1.5">
            Zoom:
            <select
              value={windowPct}
              onChange={(e) => {
                const v = Number(e.target.value)
                setWindowPct(v)
                setStartPct((s) => Math.min(s, 100 - v))
              }}
              className="bg-panel-900 border border-panel-700 rounded px-1.5 py-0.5 text-[12px]"
            >
              <option value={100}>1× (All)</option>
              <option value={50}>2×</option>
              <option value={25}>4×</option>
            </select>
          </label>
          {windowPct < 100 && (
            <label className="flex items-center gap-1.5">
              Pan:
              <input
                type="range"
                min={0}
                max={100 - windowPct}
                value={startPct}
                onChange={(e) => setStartPct(Number(e.target.value))}
                className="w-24 accent-signal-400"
              />
            </label>
          )}
          {activeSample && (
            <span className="text-signal-300">
              Cycle #{activeSample.cycle} ({activeSample.cycle * 10} ns)
            </span>
          )}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="readout rounded w-full h-auto select-none"
        onMouseMove={(e) => {
          if (visible.length <= 1) return
          const rect = e.currentTarget.getBoundingClientRect()
          const relX = ((e.clientX - rect.left) / rect.width) * W - padL
          const frac = Math.max(0, Math.min(1, relX / pw))
          setCursorIdx(Math.round(frac * (visible.length - 1)))
        }}
      >
        {LA_CHANNELS.map((ch, row) => {
          const yTop = padT + row * rowH
          const yHi = yTop + 5
          const yLo = yTop + rowH - 5
          const stepX = pw / Math.max(1, visible.length)

          let d = ''
          visible.forEach((s, i) => {
            const x0 = padL + i * stepX
            const x1 = padL + (i + 1) * stepX
            const y = Number(s[ch.key]) ? yHi : yLo
            if (i === 0) {
              d += `M ${x0.toFixed(1)} ${y.toFixed(1)} L ${x1.toFixed(1)} ${y.toFixed(1)}`
            } else {
              const prevY = Number(visible[i - 1][ch.key]) ? yHi : yLo
              if (prevY !== y) d += ` L ${x0.toFixed(1)} ${y.toFixed(1)}`
              d += ` L ${x1.toFixed(1)} ${y.toFixed(1)}`
            }
          })

          const curVal = activeSample ? Number(activeSample[ch.key]) : 0

          return (
            <g key={ch.key}>
              <rect x={0} y={yTop} width={W} height={rowH} fill={row % 2 === 0 ? '#191b18' : '#131412'} />
              <text
                x={8}
                y={yTop + rowH / 2 + 3}
                fill={curVal ? ch.color : '#878b80'}
                fontSize="10"
                fontFamily="monospace"
                fontWeight={curVal ? 'bold' : 'normal'}
              >
                {ch.label}
              </text>
              <text
                x={padL - 8}
                y={yTop + rowH / 2 + 3}
                textAnchor="end"
                fill={curVal ? ch.color : '#50544b'}
                fontSize="10"
                fontFamily="monospace"
              >
                {curVal}
              </text>
              <path d={d} fill="none" stroke={ch.color} strokeWidth="1.6" />
            </g>
          )
        })}

        {/* Vertical Cursor */}
        {visible.length > 0 && (
          <line
            x1={padL + (clampedCursor + 0.5) * (pw / visible.length)}
            x2={padL + (clampedCursor + 0.5) * (pw / visible.length)}
            y1={padT}
            y2={H - 18}
            stroke="#f2f3ef"
            strokeWidth="1"
            strokeDasharray="3 2"
          />
        )}
      </svg>
    </div>
  )
}
