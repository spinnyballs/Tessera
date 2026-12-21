import { useState } from 'react'
import { Download, Gauge } from 'lucide-react'
import type { BandSettings, EvalPort, EvalRow, EvaluationInfo, PartitionInfo, SubCctEvaluation } from '../types/design'
import { BandFilter, FULL_BAND, SpikeMark, bandError, bandLabel, isActive } from './BandFilter'
import { downloadText } from '../lib/project'
import { VERDICT_ORDER, VERDICT_TONE as TONE, needsLook, uncertaintyTitle, verdictText } from '../lib/verdict'
import { DeltaU, VerdictFull, VerdictShort } from './VerdictCells'

interface EvaluationPanelProps {
  name: string
  partition: PartitionInfo | null
  evaluation: EvaluationInfo | null
  busy: boolean
  simBusy: boolean
  /** The ripple band kept with the design, and the PP/RMS rows it can apply to. */
  band?: BandSettings
  bandRows?: string[]
  /**
   * Run the evaluation; ``analyses`` replaces the design's .tran for a quicker run; ``band`` filters PP/RMS rows;
   * ``corners`` also runs every board deck at the switches' typical and hot on-resistance.
   */
  onEvaluate: (analyses?: string[], band?: BandSettings, opts?: { corners: boolean }) => void
}

function num(v: number | null | undefined, unit = ''): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  const [k, s] =
    a === 0
      ? [1, '']
      : a >= 1e6
        ? [1e-6, 'M']
        : a >= 1e3
          ? [1e-3, 'k']
          : a >= 1
            ? [1, '']
            : a >= 1e-3
              ? [1e3, 'm']
              : a >= 1e-6
                ? [1e6, 'µ']
                : a >= 1e-9
                  ? [1e9, 'n']
                  : [1e12, 'p']
  return `${Number((v * k).toPrecision(4))}${s || unit ? ' ' : ''}${s}${unit}`
}

function pct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(Math.abs(v) < 10 ? 2 : 1)} %`
}

function portText(p: EvalPort): string {
  if (p.direction === 'drive') {
    if (p.replay === 'missing' || !p.replay) return 'default source'
    if (p.kind === 'coupling') return `coupling, sim-only replay, ${p.replay.points} pts${p.replay.model ? ` (${p.replay.model})` : ''}`
    return `PWL replay, ${p.replay.points} pts${p.replay.model ? ` (${p.replay.model})` : ''}`
  }
  if (p.direction === 'bidir') return 'bus, not replayed'
  const l = p.load
  if (!l) return 'no load'
  if (l.model === 'none') return 'no load (no current crosses)'
  if (l.model === 'current') return `current replay, ${l.points ?? 0} pts`
  const parts = [
    l.R ? `R ${num(l.R, 'Ω')}` : null,
    l.Cs ? `${num(l.Rs ?? 0, 'Ω')} + ${num(l.Cs, 'F')}` : null,
    l.C ? `C ${num(l.C, 'F')}` : null,
  ]
  return `load ${parts.filter(Boolean).join(' ‖ ') || 'bias only'}${l.fit_nrmse !== undefined ? ` (fit ${(l.fit_nrmse * 100).toFixed(1)} %)` : ''}`
}

export function rowTitle(r: EvalRow): string | undefined {
  if (!r.raw) return r.note
  const raw = `ngspice's .meas: whole ${num(r.raw.whole, r.unit)}, isolated ${num(r.raw.isolated, r.unit)}, board ${num(r.raw.matrix, r.unit)}`
  return [`scored in ${bandLabel(r.band)}`, raw, r.note].filter(Boolean).join(' · ')
}

function Row({ r }: { r: EvalRow }) {
  return (
    <tr className="border-t border-panel-850" title={rowTitle(r)}>
      <td className="py-0.5 pr-2 text-panel-200 truncate max-w-[110px]">
        {r.label}
        {isActive(r.band) && (
          <span className="ml-1 text-signal-300" aria-label={`scored in ${bandLabel(r.band)}`}>
            ∿
          </span>
        )}
        {r.spike && <SpikeMark spike={r.spike} />}
      </td>
      <td className="py-0.5 pr-2 text-right text-panel-300 whitespace-nowrap">{num(r.whole, r.unit)}</td>
      <td className="py-0.5 pr-2 text-right text-panel-400 whitespace-nowrap" title={`isolated Δ ${pct(r.iso_delta_pct)}`}>
        {num(r.isolated, r.unit)}
      </td>
      <td className="py-0.5 pr-2 text-right text-panel-300 whitespace-nowrap">{num(r.matrix, r.unit)}</td>
      <td className="py-0.5 pr-2 text-right text-panel-200" title={uncertaintyTitle(r.uncertainty, r.nominal_verdict)}>
        <DeltaU delta={pct(r.delta_pct ?? r.iso_delta_pct)} u={r.uncertainty} />
      </td>
      <td
        className={`py-0.5 text-right font-semibold ${TONE[r.verdict]}`}
        aria-label={verdictText(r)}
        title={r.verdict === 'INCONCLUSIVE' ? `${verdictText(r)}: Δ ± U crosses a band edge` : undefined}
      >
        <VerdictShort r={r} />
      </td>
    </tr>
  )
}

/**
 * One line for a collapsed card with no FAIL or WARN row to show. It follows the Sub-CCT verdict, so
 * a run that failed, or one with nothing to compare, never reads as a pass.
 */
export function summary(sc: Pick<SubCctEvaluation, 'verdict' | 'rows'>, passPct: number): string {
  if (sc.verdict === 'PASS') return `Every metric within ${passPct} %, uncertainty included.`
  if (sc.verdict === 'FAIL') return 'No result: see the notes below.'
  return sc.rows.length ? 'Nothing here could be compared with the whole design.' : 'Nothing to compare.'
}

/**
 * Δ audit per Sub-CCT (ADR-002 §7, issue #47): each Sub-CCT runs alone with its boundary replayed
 * from the whole design, once as drawn ("isolated") and once through the routed board, and every
 * .meas it keeps and every waveform it hands on is compared with the whole design.
 */
export function EvaluationPanel({
  name,
  partition,
  evaluation,
  busy,
  simBusy,
  band: kept,
  bandRows = [],
  onEvaluate,
}: EvaluationPanelProps) {
  const [tran, setTran] = useState('')
  const [corners, setCorners] = useState(false)
  const [band, setBand] = useState<BandSettings>(kept ?? FULL_BAND)
  const badBand = bandError(band.default) ?? Object.values(band.rows).map(bandError).find(Boolean) ?? null
  const [open, setOpen] = useState<number | null>(null)
  const ev = evaluation
  const canRun = !!partition && partition.subccts.some((s) => s.fits)
  return (
    <section className="rounded-md border border-panel-800 p-3 space-y-2" data-testid="design-evaluation">
      <div className="flex items-center gap-2">
        <h3 className="text-[13px] font-semibold text-panel-100 whitespace-nowrap">Δ audit by Sub-CCT</h3>
        {ev && (
          <span className={`min-w-0 text-[12px] font-mono font-semibold ${TONE[ev.verdict]}`} data-testid="design-evaluation-verdict">
            <VerdictFull r={ev} />
          </span>
        )}
        <button
          type="button"
          data-testid="design-evaluate"
          disabled={busy || simBusy || !canRun || !!badBand}
          onClick={() => onEvaluate(tran.trim() ? [tran.trim()] : undefined, band, { corners })}
          title={
            !partition
              ? 'Split the design into Sub-CCTs first'
              : simBusy
                ? 'A simulation is running'
                : 'Run the whole design, then every Sub-CCT isolated and on the board, and compare'
          }
          className="ml-auto shrink-0 whitespace-nowrap softkey h-7 px-2.5 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
        >
          <Gauge className="h-3.5 w-3.5" /> {ev ? 'Evaluate again' : 'Evaluate'}
        </button>
      </div>
      {!ev ? (
        <p className="text-[12px] text-panel-400">
          Runs the whole design once with ammeters at the cuts, then each Sub-CCT alone with its inputs replayed (PWL) and its outputs
          loaded like the design loads them, once as drawn and once through the routed board. PASS within {2} %, WARN within 10 %, counting
          each result&apos;s uncertainty: a result that could be on either side of a band edge is INCONCLUSIVE. A whole run of a large
          design can take minutes.
        </p>
      ) : (
        <p className="text-[11.5px] text-panel-400">
          {ev.analyses.join(' · ') || 'design analyses'} · whole design {ev.whole.elapsed_s.toFixed(0)} s · total {ev.elapsed_s.toFixed(0)}{' '}
          s. Isolated = the cut as drawn; Board = through the routed matrix. Δ is Board vs whole design (bands {ev.bands.pass_pct} /{' '}
          {ev.bands.warn_pct} %
          {ev.decision_rule ? `; PASS needs |Δ| + U inside ${ev.bands.pass_pct} %, FAIL needs |Δ| − U past ${ev.bands.warn_pct} %` : ''}
          {ev.corners ? '; switch corners run' : ''}).
          {ev.band && (isActive(ev.band.default) || Object.keys(ev.band.rows).length > 0) && (
            <span data-testid="evaluation-band">
              {' '}
              PP and RMS rows (∿) are scored in {bandLabel(ev.band.default)}
              {Object.keys(ev.band.rows).length ? `, ${Object.keys(ev.band.rows).length} with their own band` : ''}; hover a row for the
              full-band values.
            </span>
          )}
          {!!ev.not_evaluated?.length && (
            <span data-testid="evaluation-partial" className="text-safety-warn">
              {' '}
              {ev.not_evaluated.join(', ')} not evaluated in this run, so it cannot pass the whole design.
            </span>
          )}
          {ev.subccts.some((sc) => sc.rows.some((r) => r.verdict === 'INCONCLUSIVE')) && (
            <span data-testid="evaluation-inconclusive">
              {' '}
              <span className={TONE.INCONCLUSIVE}>A/B?</span> is INCONCLUSIVE: Δ ± U crosses a band edge, so the board could land on either
              side. Hover Δ for where U comes from{ev.corners ? '' : ', or run again with switch corners'}.
            </span>
          )}
          {ev.subccts.some((sc) => sc.rows.some((r) => r.spike)) && (
            <span data-testid="evaluation-spike" className="text-safety-warn">
              {' '}
              ⚡ marks a fast spike (nanoseconds) the board model has no trace inductance for: the simulation shows it, check it on the real
              board before trusting that row.
            </span>
          )}
        </p>
      )}
      {bandRows.length > 0 && <BandFilter value={band} rows={bandRows} onChange={setBand} disabled={busy || simBusy} />}
      <label
        className="flex items-center gap-2 text-[11.5px] text-panel-400"
        title="Runs every board deck twice more, with the fabric switches at their 25 °C typical and 85 °C maximum on-resistance, and uses that range in the uncertainty instead of the estimate."
      >
        <input
          type="checkbox"
          data-testid="design-eval-corners"
          checked={corners}
          disabled={busy || simBusy}
          onChange={(e) => setCorners(e.target.checked)}
        />
        <span>
          Switch corners (typical and hot R<sub>on</sub>, 2 more board runs per Sub-CCT)
        </span>
      </label>
      <label className="flex items-center gap-2 text-[11.5px] text-panel-400">
        Run with
        <input
          value={tran}
          onChange={(e) => setTran(e.target.value)}
          placeholder="design .tran (or e.g. .tran 1u 5m)"
          aria-label="Analysis line for the evaluation"
          className="flex-1 h-6 px-1.5 rounded border border-panel-850 bg-panel-950 font-mono text-[11.5px] text-panel-100"
        />
      </label>
      {ev && (
        <ul className="space-y-1.5">
          {ev.subccts.map((sc) => {
            const counts = sc.rows.reduce<Record<string, number>>((m, r) => ({ ...m, [r.verdict]: (m[r.verdict] ?? 0) + 1 }), {})
            const shown = open === sc.index
            const rows = shown ? sc.rows : sc.rows.filter((r) => needsLook(r.verdict)).slice(0, 4)
            return (
              <li key={sc.index} className="rounded border border-panel-850 p-2 space-y-1" data-testid={`evaluation-${sc.index}`}>
                <div className="flex items-baseline gap-2">
                  <span className="font-semibold text-panel-50 text-[13px]">{sc.name}</span>
                  <span className={`font-mono text-[12px] font-semibold ${TONE[sc.verdict]}`}>{verdictText(sc)}</span>
                  <span className="font-mono text-[11px] text-panel-400">
                    {VERDICT_ORDER.filter((v) => counts[v])
                      .map((v) => `${counts[v]} ${v === 'INCONCLUSIVE' ? 'inconclusive' : v}`)
                      .join(' · ')}
                  </span>
                  <button
                    type="button"
                    className="ml-auto text-[11.5px] text-signal-300 cursor-pointer"
                    onClick={() => setOpen(shown ? null : sc.index)}
                  >
                    {shown ? 'Less' : `All ${sc.rows.length} rows`}
                  </button>
                </div>
                {rows.length > 0 && (
                  <table className="w-full font-mono text-[11.5px]">
                    <thead>
                      <tr className="text-panel-500">
                        <th className="text-left font-normal">metric</th>
                        <th className="text-right font-normal pr-2">whole</th>
                        <th className="text-right font-normal pr-2">isolated</th>
                        <th className="text-right font-normal pr-2">board</th>
                        <th className="text-right font-normal pr-2" title="Δ vs the whole design, ± its expanded uncertainty U (k = 2)">
                          Δ ± U
                        </th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => (
                        <Row key={r.id} r={r} />
                      ))}
                    </tbody>
                  </table>
                )}
                {!shown && rows.length === 0 && <p className="text-[11.5px] text-panel-400">{summary(sc, ev.bands.pass_pct)}</p>}
                {shown && (
                  <ul className="font-mono text-[11px] text-panel-400 space-y-0.5">
                    {sc.ports.map((p) => (
                      <li
                        key={`${p.net}-${p.direction}`}
                        className={p.sim_only && p.kind !== 'virtual' && p.kind !== 'coupling' ? 'text-safety-warn' : ''}
                      >
                        {p.direction === 'drive' ? '←' : p.direction === 'observe' ? '→' : '↔'} {p.net} · {portText(p)}
                      </li>
                    ))}
                  </ul>
                )}
                {sc.notes.length > 0 && (shown || sc.verdict === 'FAIL') && (
                  <ul className="text-[11.5px] text-safety-warn space-y-0.5">
                    {sc.notes.map((n, k) => (
                      <li key={k}>{n}</li>
                    ))}
                  </ul>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {ev && (
        <button
          type="button"
          className="softkey h-6 px-2 rounded border border-panel-975 text-[11.5px] text-panel-100 cursor-pointer inline-flex items-center gap-1"
          onClick={() => downloadText(`${name}_evaluation.json`, JSON.stringify(ev, null, 1))}
        >
          <Download className="h-3 w-3" /> Scorecard JSON
        </button>
      )}
    </section>
  )
}
