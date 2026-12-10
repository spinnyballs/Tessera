import { useMemo, useState } from 'react'
import { ExternalLink, PanelBottomClose, Play } from 'lucide-react'
import type { BoardStateSnapshot } from '../types/bench'
import { scoreAudit, type AuditResult, type Verdict } from '../hooks/useDeltaAudit'
import { waveformSeconds, type Waveform } from '../lib/importers'

interface DeltaAuditProps {
  state: BoardStateSnapshot
  result: AuditResult | null
  running: boolean
  onRun: () => void
  reference: Waveform | null
  floating: boolean
  onToggleFloat: () => void
}

type CurveId = 'ideal' | 'pred' | 'live'

const VERDICT_TONE: Record<Verdict, string> = {
  PASS: 'text-signal-300',
  WARN: 'text-safety-warn',
  FAIL: 'text-red-300',
  'N/A': 'text-panel-500',
}

const W = 480
const H = 190

/** Three-curve comparison (ideal or imported reference, matrix prediction, live silicon) with a Δ scorecard. */
export function DeltaAudit({ state, result, running, onRun, reference, floating, onToggleFloat }: DeltaAuditProps) {
  const [caseIdx, setCaseIdx] = useState(1)
  const [hidden, setHidden] = useState<Partial<Record<CurveId, boolean>>>({})
  const liveAvailable = state.backend_mode !== 'SIMULATED'
  const powerUp = state.supply?.power_up ?? null

  const c = result ? result.opamp.cases[Math.min(caseIdx, result.opamp.cases.length - 1)] : null
  const metrics = useMemo(() => (result ? scoreAudit(result, caseIdx) : []), [result, caseIdx])

  const paths = useMemo(() => {
    if (!c) return null
    const tMax = Math.max(...c.matrix.time_ns, 1)
    const all = [...c.ideal.v_step, ...c.matrix.v_step]
    const vMin = Math.min(0, ...all)
    const vMax = Math.max(...all, 1e-9) * 1.08
    const X = (t: number) => (t / tMax) * W
    const Y = (v: number) => H - ((v - vMin) / (vMax - vMin)) * H
    const line = (t: number[], v: number[]) => t.map((ti, i) => `${i ? 'L' : 'M'}${X(ti).toFixed(1)} ${Y(v[i]).toFixed(1)}`).join(' ')
    let ref: string | null = null
    if (reference) {
      const ts = waveformSeconds(reference).map((s) => s * 1e9)
      ref = line(ts, reference.v)
    }
    return { ideal: line(c.ideal.time_ns, c.ideal.v_step), pred: line(c.matrix.time_ns, c.matrix.v_step), ref, tMax, vMax }
  }, [c, reference])

  const curveButton = (id: CurveId, label: string, color: string, dash?: string, disabled = false) => (
    <button
      type="button"
      aria-pressed={!hidden[id] && !disabled}
      disabled={disabled}
      title={disabled ? 'Live silicon needs the HYBRID or HARDWARE backend' : undefined}
      onClick={() => setHidden((h) => ({ ...h, [id]: !h[id] }))}
      className={`h-6 px-2 rounded-full border font-mono text-[11px] flex items-center gap-1.5 cursor-pointer disabled:cursor-not-allowed ${
        hidden[id] || disabled ? 'border-panel-800 text-panel-500' : 'border-panel-600 text-panel-100'
      }`}
    >
      <svg width="16" height="6" aria-hidden>
        <line x1="0" y1="3" x2="16" y2="3" stroke={color} strokeWidth="2" strokeDasharray={dash} />
      </svg>
      {label}
    </button>
  )

  return (
    <section aria-label="Bench Δ audit" data-testid="delta-audit" className="bezel rounded-md border border-panel-800 flex flex-col min-w-0">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-panel-850">
        <span className="text-[14px] font-semibold text-panel-50">Δ Audit</span>
        {result && <span className="font-mono text-[11px] text-panel-400">{new Date(result.ranAt).toLocaleTimeString()}</span>}
        <div className="flex-1" />
        <button
          type="button"
          onClick={onRun}
          disabled={running}
          data-testid="run-delta-audit"
          className="softkey h-7 px-2.5 rounded border border-panel-975 text-[12px] font-semibold text-panel-50 flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
        >
          <Play className="h-3 w-3" aria-hidden /> {running ? 'Running…' : 'Run'}
        </button>
        <button
          type="button"
          onClick={onToggleFloat}
          aria-label={floating ? 'Dock window' : 'Pop out as floating window'}
          title={floating ? 'Dock' : 'Pop out'}
          className="h-7 w-7 rounded border border-panel-800 text-panel-300 hover:text-panel-50 flex items-center justify-center cursor-pointer"
        >
          {floating ? <PanelBottomClose className="h-3.5 w-3.5" /> : <ExternalLink className="h-3.5 w-3.5" />}
        </button>
      </div>

      {!result || !c || !paths ? (
        <div className="p-6 text-[13px] text-panel-300">
          Runs the op-amp step/Bode, I²C and PSRR labs on the routed matrix model and scores them against the ideal circuit
          {reference ? ` and the imported reference "${reference.name}"` : ''}.
        </div>
      ) : (
        <div className="p-3 space-y-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <label className="font-mono text-[11px] text-panel-400 mr-1">
              Rf{' '}
              <select
                value={caseIdx}
                onChange={(e) => setCaseIdx(Number(e.target.value))}
                className="bg-panel-900 border border-panel-700 rounded px-1 text-panel-100"
              >
                {result.opamp.cases.map((cs, i) => (
                  <option key={cs.rf_ohm} value={i}>
                    {cs.rf_ohm >= 1000 ? `${cs.rf_ohm / 1000} kΩ` : `${cs.rf_ohm} Ω`}
                  </option>
                ))}
              </select>
            </label>
            {curveButton('ideal', paths.ref ? 'Reference CSV' : 'Ideal 0 Ω/0 pF', '#a7aba0', '4 3')}
            {curveButton('pred', 'Matrix prediction', '#4fb3da')}
            {curveButton('live', 'Live silicon', '#f2f3ef', undefined, !liveAvailable)}
          </div>
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto readout rounded" role="img" aria-label="Step response comparison">
            {[0.25, 0.5, 0.75].map((f) => (
              <line key={f} x1={0} x2={W} y1={H * f} y2={H * f} stroke="#222420" />
            ))}
            {!hidden.ideal && <path d={paths.ref ?? paths.ideal} fill="none" stroke="#a7aba0" strokeWidth="1.5" strokeDasharray="4 3" />}
            {!hidden.pred && <path d={paths.pred} fill="none" stroke="#4fb3da" strokeWidth="2" />}
            <text x={4} y={12} fill="#878b80" fontSize="9" fontFamily="JetBrains Mono Variable, monospace">{paths.vMax.toFixed(2)} V</text>
            <text x={W - 4} y={H - 4} fill="#878b80" fontSize="9" textAnchor="end" fontFamily="JetBrains Mono Variable, monospace">{paths.tMax.toFixed(0)} ns</text>
          </svg>
          <table className="w-full font-mono text-[11.5px]" data-testid="delta-scorecard">
            <thead>
              <tr className="text-[10px] text-panel-400 text-right">
                <th className="text-left font-medium py-1">METRIC</th>
                <th className="font-medium py-1">IDEAL</th>
                <th className="font-medium py-1">PREDICT</th>
                <th className="font-medium py-1">LIVE</th>
                <th className="font-medium py-1">Δ</th>
                <th className="font-medium py-1" />
              </tr>
            </thead>
            <tbody>
              {metrics.map((m) => (
                <tr key={m.id} className="border-t border-panel-850 text-right text-panel-100" title={m.note}>
                  <td className="text-left py-1 text-panel-200">{m.label}</td>
                  <td className="py-1 text-panel-400">{m.ideal}</td>
                  <td className="py-1">{m.predicted}</td>
                  <td className="py-1 text-panel-500">{m.live}</td>
                  <td className="py-1">{m.delta}</td>
                  <td className={`py-1 pl-2 font-semibold ${VERDICT_TONE[m.verdict]}`}>{m.verdict}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!liveAvailable && <p className="text-[12px] text-panel-400">Live column fills in once a HYBRID or HARDWARE backend is connected.</p>}
        </div>
      )}
      {powerUp && (powerUp.transient_warnings.length > 0 || powerUp.trips.length > 0) && (
        <div className="px-3 pb-3 space-y-1" data-testid="delta-supply-events">
          <div className="text-[11px] font-mono text-panel-400">
            POWER-UP · peak {powerUp.peak_a.toFixed(2)} A · in limit {powerUp.cc_ms.toFixed(2)} ms
          </div>
          {powerUp.transient_warnings.map((w, i) => (
            <p key={`w${i}`} className="text-[12px] text-safety-warn">
              WARN {w.message}
            </p>
          ))}
          {powerUp.trips.map((e, i) => (
            <p key={`e${i}`} className="text-[12px] text-red-300">
              TRIP {e.message}
            </p>
          ))}
        </div>
      )}
    </section>
  )
}
