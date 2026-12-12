import { useEffect, useMemo, useState } from 'react'
import { AlertOctagon, FileCode2, Loader2, Play } from 'lucide-react'
import type { DeckAnalysisResult, SpiceRunResponse } from '../types/bench'
import type { Waveform } from '../lib/importers'
import { LinePlot } from './SvgPlots'

/** An imported deck run, owned by App so it survives the import wizard closing. */
export interface DeckRunState {
  deck: string
  files: Record<string, string>
  startedAt: number
  status: 'running' | 'done' | 'error'
  result?: SpiceRunResponse
  error?: string
}

interface DeckRunPanelProps {
  run: DeckRunState
  busy: boolean
  onRerun: (signals: string[]) => void
  onReference: (w: Waveform) => void
}

const COLORS = ['#34d399', '#f59e0b', '#60a5fa', '#e879f9', '#f87171', '#a3e635']
const MAX_PLOTS = 6

function fmtSi(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a === 0) return '0'
  if (a >= 1e4 || a < 1e-15) return v.toExponential(3)
  const units: Array<[number, string]> = [
    [1, ''],
    [1e-3, 'm'],
    [1e-6, 'µ'],
    [1e-9, 'n'],
    [1e-12, 'p'],
    [1e-15, 'f'],
  ]
  for (const [k, p] of units) if (a >= k) return `${(v / k).toPrecision(4).replace(/\.?0+$/, '')}${p}`
  return v.toExponential(3)
}

/** Scale a time/frequency axis to a readable unit. */
function axisScale(unit: string, xs: number[]): { k: number; label: string } {
  const max = Math.max(...xs.map((x) => Math.abs(x)).filter(Number.isFinite), 0)
  if (unit === 's') {
    if (max < 1e-6) return { k: 1e9, label: 'ns' }
    if (max < 1e-3) return { k: 1e6, label: 'µs' }
    if (max < 1) return { k: 1e3, label: 'ms' }
  }
  return { k: 1, label: unit }
}

const clean = (xs: Array<number | null>, ys: Array<number | null>) => {
  const ox: number[] = []
  const oy: number[] = []
  xs.forEach((x, i) => {
    const y = ys[i]
    if (x !== null && y !== null && Number.isFinite(x) && Number.isFinite(y)) {
      ox.push(x)
      oy.push(y)
    }
  })
  return { xs: ox, ys: oy }
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const s = Math.max(0, Math.round((now - since) / 1000))
  return <span className="font-mono">{`${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`}</span>
}

/** Results of "Simulate as-is" (ADR-002 stage 1): .meas table, waveforms, Δ audit reference. */
export function DeckRunPanel({ run, busy, onRerun, onReference }: DeckRunPanelProps) {
  const res = run.result
  const analyses = useMemo(() => res?.results ?? [], [res])
  const [analysisIdx, setAnalysisIdx] = useState(0)
  const [shown, setShown] = useState<string[]>([])
  const [pick, setPick] = useState<string[]>([])
  const [refVec, setRefVec] = useState('')

  const current: DeckAnalysisResult | undefined = analyses[Math.min(analysisIdx, Math.max(0, analyses.length - 1))]

  // New result: pick the first waveform analysis and show its first signals (adjusted during
  // render, so the first paint of a new result already shows them).
  const [seenRes, setSeenRes] = useState<typeof res | null>(null)
  if (res !== seenRes) {
    setSeenRes(res)
    const idx = Math.max(0, analyses.findIndex((a) => a.vectors.length > 0))
    setAnalysisIdx(idx)
    const vecs = analyses[idx]?.vectors ?? []
    setShown(vecs.slice(0, 4).map((v) => v.name))
    setRefVec(vecs[0]?.name ?? '')
    setPick(res?.signals ?? [])
  }

  const meas = Object.entries(res?.measurements ?? {})
  const failed = meas.filter(([, v]) => v === null).length

  return (
    <div className="space-y-4" data-testid="deck-run-panel">
      <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
        <div className="min-w-0">
          <h2 className="text-[16px] font-semibold text-panel-50 flex items-center gap-2">
            <FileCode2 className="h-4 w-4 text-signal-400" aria-hidden />
            Imported deck · {run.deck}
          </h2>
          <p className="text-[12px] text-panel-400">
            The deck's own analyses and .meas lines, run as they are in batch ngspice. This is the whole-design reference
            that later Sub-CCT runs are compared against.
          </p>
        </div>
        <div className="text-[12px] text-panel-300 font-mono text-right">
          {run.status === 'running' && (
            <span className="inline-flex items-center gap-1.5 text-signal-300" data-testid="deck-running">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> ngspice running <Elapsed since={run.startedAt} />
            </span>
          )}
          {res && (
            <span>
              ngspice {res.ngspice_version || '?'} · {res.analyses_in_deck.map((a) => `.${a}`).join(' ')} · {res.elapsed_s.toFixed(1)} s
            </span>
          )}
        </div>
      </div>

      {run.status === 'running' && (
        <p className="text-[13px] text-panel-300">
          A whole design can take a few minutes (the dual-fan reference deck takes about 2–3). Other ngspice instruments wait
          until it finishes.
        </p>
      )}

      {run.status === 'error' && (
        <div className="rounded-md border border-rose-700/70 bg-rose-950/40 p-3 space-y-1" data-testid="deck-error">
          <p className="text-[13px] font-semibold text-rose-200 flex items-center gap-1.5">
            <AlertOctagon className="h-4 w-4" /> The deck did not run
          </p>
          <pre className="text-[12px] text-rose-100 whitespace-pre-wrap font-mono max-h-72 overflow-y-auto">{run.error}</pre>
        </div>
      )}

      {res && res.warnings.length > 0 && (
        <ul className="text-[12px] text-panel-300 list-disc pl-5 space-y-0.5">
          {res.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      {res && meas.length > 0 && (
        <div className="bezel rounded-md border border-panel-800 p-3">
          <h3 className="text-[13px] font-semibold text-panel-100 mb-2">
            .meas results · {meas.length - failed}/{meas.length}
          </h3>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-x-6 gap-y-0.5 font-mono text-[12px]" data-testid="deck-meas">
            {meas.map(([k, v]) => (
              <div key={k} className="flex justify-between gap-2 border-b border-panel-850 py-0.5">
                <span className="text-panel-400 truncate">{k}</span>
                <span className={v === null ? 'text-safety-warn' : 'text-panel-100'}>{v === null ? 'failed' : fmtSi(v)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {res && analyses.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center gap-2 flex-wrap">
            {analyses.map((a, i) => (
              <button
                key={`${a.analysis}-${i}`}
                type="button"
                onClick={() => {
                  setAnalysisIdx(i)
                  setShown(a.vectors.slice(0, 4).map((v) => v.name))
                  setRefVec(a.vectors[0]?.name ?? '')
                }}
                className={`h-7 px-2.5 rounded-md border border-panel-975 text-[12px] cursor-pointer ${
                  i === analysisIdx ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
                }`}
              >
                .{a.analysis} · {a.points_total.toLocaleString()} pts
              </button>
            ))}
          </div>

          {current?.values && (
            <div className="grid grid-cols-2 xl:grid-cols-4 gap-x-6 gap-y-0.5 font-mono text-[12px]">
              {Object.entries(current.values).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-2 border-b border-panel-850 py-0.5">
                  <span className="text-panel-400 truncate">{k}</span>
                  <span className="text-panel-100">
                    {fmtSi(v.value)}
                    {v.unit}
                  </span>
                </div>
              ))}
            </div>
          )}

          {current && current.vectors.length > 0 && (
            <>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Signals to plot">
                {current.vectors.map((v) => {
                  const on = shown.includes(v.name)
                  return (
                    <button
                      key={v.name}
                      type="button"
                      aria-pressed={on}
                      onClick={() =>
                        setShown((s) => (on ? s.filter((x) => x !== v.name) : [...s, v.name].slice(-MAX_PLOTS)))
                      }
                      className={`h-6 px-2 rounded font-mono text-[11px] border cursor-pointer ${
                        on ? 'border-signal-500 text-signal-200' : 'border-panel-700 text-panel-400 hover:text-panel-100'
                      }`}
                    >
                      {v.name}
                    </button>
                  )
                })}
              </div>
              <div className="grid grid-cols-1 2xl:grid-cols-2 gap-3" data-testid="deck-plots">
                {current.vectors
                  .filter((v) => shown.includes(v.name))
                  .map((v, i) => {
                    const ac = current.analysis === 'ac'
                    const ys = ac ? v.y.map((y) => (y !== null && y > 0 ? 20 * Math.log10(y) : null)) : v.y
                    const pts = clean(v.x, ys)
                    const sc = axisScale(current.scale?.unit ?? '', pts.xs)
                    return (
                      <LinePlot
                        key={v.name}
                        title={v.name}
                        height={170}
                        logX={ac}
                        xLabel={`${current.scale?.name ?? 'x'} (${sc.label})`}
                        yLabel={ac ? `${v.name} (dB${v.unit})` : `${v.name} (${v.unit})`}
                        series={[
                          { id: v.name, label: v.name, color: COLORS[i % COLORS.length], xs: pts.xs.map((x) => x * sc.k), ys: pts.ys },
                        ]}
                      />
                    )
                  })}
              </div>
            </>
          )}

          {current?.analysis === 'tran' && current.vectors.length > 0 && (
            <div className="flex items-center gap-2 flex-wrap">
              <label className="text-[12px] text-panel-300" htmlFor="deck-ref-vec">
                Δ audit ideal curve
              </label>
              <select
                id="deck-ref-vec"
                value={refVec}
                onChange={(e) => setRefVec(e.target.value)}
                className="readout h-7 rounded border border-panel-700 px-2 font-mono text-[12px] text-panel-100"
              >
                {current.vectors.map((v) => (
                  <option key={v.name} value={v.name}>
                    {v.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                data-testid="deck-set-reference"
                disabled={!refVec}
                onClick={() => {
                  const v = current.vectors.find((x) => x.name === refVec)
                  if (!v) return
                  const pts = clean(v.x, v.y)
                  onReference({ name: `${run.deck} ${v.name}`, t: pts.xs, v: pts.ys, tUnit: 's' })
                }}
                className="softkey h-7 px-3 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40"
              >
                Set as Δ audit ideal
              </button>
            </div>
          )}
        </div>
      )}

      {res && res.available_nodes.length > 0 && (
        <details className="bezel rounded-md border border-panel-800 p-3">
          <summary className="text-[13px] font-semibold text-panel-100 cursor-pointer">
            Choose signals and run again · {pick.length} selected
          </summary>
          <p className="text-[12px] text-panel-400 mt-1">
            Top-level nodes of the deck. Only the signals you pick (plus what the .meas lines read) are kept, so large
            designs stay within the output limit.
          </p>
          <div className="flex flex-wrap gap-1.5 mt-2">
            {res.available_nodes.map((n) => {
              const name = `v(${n})`
              const on = pick.includes(name)
              return (
                <button
                  key={n}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setPick((p) => (on ? p.filter((x) => x !== name) : [...p, name]))}
                  className={`h-6 px-2 rounded font-mono text-[11px] border cursor-pointer ${
                    on ? 'border-signal-500 text-signal-200' : 'border-panel-700 text-panel-400 hover:text-panel-100'
                  }`}
                >
                  {n}
                </button>
              )
            })}
          </div>
          <button
            type="button"
            disabled={busy || pick.length === 0 || pick.length > 64}
            onClick={() => onRerun(pick)}
            className="softkey mt-2 h-7 px-3 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
          >
            <Play className="h-3.5 w-3.5" /> Run again with {pick.length} signal{pick.length === 1 ? '' : 's'}
          </button>
        </details>
      )}

      {res?.log_tail && (
        <details className="text-[12px]">
          <summary className="text-panel-400 cursor-pointer">ngspice log (last lines)</summary>
          <pre className="readout rounded p-2 mt-1 font-mono text-[11px] text-panel-300 whitespace-pre-wrap max-h-64 overflow-y-auto">
            {res.log_tail}
          </pre>
        </details>
      )}
    </div>
  )
}
