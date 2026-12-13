import { useState } from 'react'
import { FileText, Merge } from 'lucide-react'
import type { EvalVerdict, PartitionInfo, RecombinationInfo } from '../types/design'
import { SpikeMark, bandLabel, isActive } from './BandFilter'

interface RecombinePanelProps {
  partition: PartitionInfo | null
  recombination: RecombinationInfo | null
  busy: boolean
  simBusy: boolean
  onRecombine: () => void
  onReport: () => void
}

const TONE: Record<EvalVerdict, string> = {
  PASS: 'text-safety-live',
  WARN: 'text-safety-warn',
  FAIL: 'text-safety-estop-hi',
  'N/A': 'text-panel-500',
}

function num(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  return a !== 0 && (a < 1e-3 || a >= 1e4) ? v.toExponential(3) : String(Number(v.toPrecision(4)))
}

/**
 * Recombination (ADR-002 §8, issue #48): every Sub-CCT on its own routed board, wired together at
 * the boundary ports, run as one design and scored against the whole design with its own .meas.
 */
export function RecombinePanel({ partition, recombination, busy, simBusy, onRecombine, onReport }: RecombinePanelProps) {
  const [all, setAll] = useState(false)
  const rc = recombination
  const canRun = !!partition && partition.feasible
  const rows = rc ? (all ? rc.rows : rc.rows.filter((r) => r.verdict === 'FAIL' || r.verdict === 'WARN')) : []
  return (
    <section className="rounded-md border border-panel-800 p-3 space-y-2" data-testid="design-recombine">
      <div className="flex items-center gap-2">
        <h3 className="text-[13px] font-semibold text-panel-100">Recombined</h3>
        {rc && <span className={`text-[12px] font-mono font-semibold ${TONE[rc.verdict]}`}>{rc.verdict}</span>}
        <button
          type="button"
          data-testid="design-recombine-run"
          disabled={busy || simBusy || !canRun}
          onClick={onRecombine}
          title={canRun ? 'Run the whole design with every Sub-CCT on its own routed board' : 'Needs a partition that fits the board'}
          className="ml-auto softkey h-7 px-2.5 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
        >
          <Merge className="h-3.5 w-3.5" /> {rc ? 'Run again' : 'Recombine'}
        </button>
      </div>
      {!rc ? (
        <p className="text-[12px] text-panel-400">
          Rebuilds the design from its Sub-CCTs, each on its own back-annotated board, cabled together at the boundary ports, so loops
          across cuts are closed again. Scored against the whole design with its own .meas lines.
        </p>
      ) : (
        <>
          <p className="text-[11.5px] text-panel-400">
            {rc.subccts.length} boards, {rc.boundary_nets.length} cable{rc.boundary_nets.length === 1 ? '' : 's'}
            {rc.coupling_nets?.length
              ? ` + ${rc.coupling_nets.length} coupling link${rc.coupling_nets.length === 1 ? '' : 's'} (sim-only)`
              : ''}{' '}
            · {rc.rows.length} .meas · run {rc.recombined_s.toFixed(0)} s{rc.dropped.length ? ` · ${rc.dropped.length} not measurable` : ''}
          </p>
          {rows.length > 0 ? (
            <table className="w-full font-mono text-[11.5px]">
              <thead>
                <tr className="text-panel-500">
                  <th className="text-left font-normal">metric</th>
                  <th className="text-right font-normal pr-2">whole</th>
                  <th className="text-right font-normal pr-2">recombined</th>
                  <th className="text-right font-normal pr-2">Δ</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr
                    key={r.id}
                    className="border-t border-panel-850"
                    title={
                      r.raw
                        ? [
                            `scored in ${bandLabel(r.band)}`,
                            `ngspice's .meas: whole ${num(r.raw.whole)}, recombined ${num(r.raw.recombined)}`,
                            r.note,
                          ]
                            .filter(Boolean)
                            .join(' · ')
                        : r.note
                    }
                  >
                    <td className="py-0.5 pr-2 text-panel-200">
                      {r.label}
                      {isActive(r.band) && <span className="ml-1 text-signal-300">∿</span>}
                      {r.spike && <SpikeMark spike={r.spike} />}
                    </td>
                    <td className="py-0.5 pr-2 text-right text-panel-300">{num(r.whole)}</td>
                    <td className="py-0.5 pr-2 text-right text-panel-300">{num(r.recombined)}</td>
                    <td className="py-0.5 pr-2 text-right text-panel-200">
                      {r.delta_pct === null ? '—' : `${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct.toFixed(2)} %`}
                    </td>
                    <td className={`py-0.5 text-right font-semibold ${TONE[r.verdict]}`}>{r.verdict}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-[11.5px] text-panel-300">Every .meas within 2 % of the whole design.</p>
          )}
          <button type="button" className="text-[11.5px] text-signal-300 cursor-pointer" onClick={() => setAll((a) => !a)}>
            {all ? 'Only WARN / FAIL' : `All ${rc.rows.length} rows`}
          </button>
        </>
      )}
      <button
        type="button"
        data-testid="design-report"
        onClick={onReport}
        disabled={busy}
        title="Markdown report: import, partition, Δ audit, recombination"
        className="softkey h-6 px-2 rounded border border-panel-975 text-[11.5px] text-panel-100 cursor-pointer inline-flex items-center gap-1 disabled:opacity-40"
      >
        <FileText className="h-3 w-3" /> Design report (.md)
      </button>
    </section>
  )
}
