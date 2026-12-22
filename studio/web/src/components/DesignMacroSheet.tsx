import type { CatalogResponse } from '../types/bench'
import { LockShield } from '../lib/lock'
import type { DesignView, EvalVerdict } from '../types/design'
import { profileLabel } from '../lib/board'
import { needsLook, uText, verdictShort, verdictText } from '../lib/verdict'

interface DesignMacroSheetProps {
  catalog: CatalogResponse
  design: DesignView
  /** Sub-CCT now seated on the board, if any. */
  activeIndex: number | null
  onOpenDesign: () => void
  onLoad: (index: number) => void
  locked: boolean
}

const TONE: Record<EvalVerdict, string> = {
  PASS: 'text-safety-live border-safety-live',
  WARN: 'text-safety-warn border-safety-warn',
  FAIL: 'text-safety-estop-hi border-safety-estop-hi',
  INCONCLUSIVE: 'text-signal-300 border-signal-400',
  'N/A': 'text-panel-400 border-panel-600',
}

const BLOCK_W = 250
const BLOCK_GAP = 170

function coupling(kind: string, tap: string | null, simOnly: boolean): { label: string; stroke: string; dash?: string; width: number } {
  if (kind === 'bus') return { label: 'Bus · SIM-ONLY', stroke: '#f5a524', dash: '2 3', width: 1.6 }
  if (kind === 'virtual') return { label: 'Data · SIM-ONLY', stroke: '#8a8f86', dash: '2 3', width: 1.2 }
  if (kind === 'power' || kind === 'rail')
    return { label: tap === 'VOUT_PWR' ? 'Bench supply' : '2-Port load', stroke: '#f0839a', width: 3.5 }
  if (simOnly) return { label: 'SIM-ONLY', stroke: '#f5a524', dash: '5 4', width: 1.6 }
  return {
    label: tap?.startsWith('AWG') ? `AWG replay · ${tap}` : `Scope → PWL · ${tap ?? '—'}`,
    stroke: '#c8cbc2',
    dash: '5 4',
    width: 1.6,
  }
}

/**
 * Live System Macro Sheet for an imported design (ADR-002 §8, #48): each Sub-CCT of the partition is a
 * block sized from the board profile, wired by its boundary nets with the coupling its taps allow,
 * and badged with the stage-5 Δ audit and the stage-6 recombined verdict.
 */
export function DesignMacroSheet({ catalog, design, activeIndex, onOpenDesign, onLoad, locked }: DesignMacroSheetProps) {
  const part = design.partition!
  const ev = design.evaluation ?? null
  const rc = design.recombination ?? null
  const subOf = (k: number) => ev?.subccts.find((s) => s.index === k) ?? null

  const blocks = part.subccts.map((sc, i) => ({ sc, x: 40 + i * (BLOCK_W + BLOCK_GAP) }))
  const edges = part.cut_nets.flatMap((c) => {
    const gs = [...c.subccts].sort((a, b) => a - b)
    return gs.slice(1).map((to) => {
      const from = gs[0]
      const port = part.subccts.find((s) => s.index === to)?.ports.find((p) => p.net === c.net)
      const portFrom = part.subccts.find((s) => s.index === from)?.ports.find((p) => p.net === c.net)
      const tap =
        port?.direction === 'drive' ? port.tap : portFrom?.direction === 'drive' ? portFrom.tap : (port?.tap ?? portFrom?.tap ?? null)
      return {
        net: c.net,
        from,
        to,
        kind: c.bus ? 'bus' : c.kind,
        tap,
        simOnly: !!(port?.sim_only || portFrom?.sim_only),
        model: (c as { model?: string }).model,
      }
    })
  })
  const width = Math.max(blocks.length * (BLOCK_W + BLOCK_GAP), 600)
  const blockTop = 60 + edges.length * 26
  const portY = (i: number) => blockTop + 120 + i * 20

  return (
    <div className="flex-1 min-h-0 flex" data-testid="design-macro-sheet">
      <main className="flex-1 min-w-0 flex flex-col p-3 gap-2">
        <div
          role="note"
          className="shrink-0 flex flex-wrap items-center gap-2.5 px-3 py-2 rounded-md border border-panel-700 bg-panel-900 text-[13px] text-panel-200"
        >
          <span className="font-mono text-[11px] border border-signal-500 rounded px-1.5 py-0.5 text-signal-200">
            DESIGN · {design.name}
          </span>
          {part.subccts.length} Sub-CCT{part.subccts.length === 1 ? '' : 's'} on the {profileLabel(catalog)}.
          {rc ? (
            <span>
              Recombined on their boards: <b className={TONE[rc.verdict].split(' ')[0]}>{verdictText(rc)}</b> against the whole design.
            </span>
          ) : (
            <span className="text-panel-400">Recombine in the Design tab to close the loops across cuts.</span>
          )}
          <button type="button" className="ml-auto text-signal-300 cursor-pointer" onClick={onOpenDesign}>
            Open Design tab
          </button>
        </div>
        <div className="relative flex-1 min-h-0 rounded-lg border border-panel-800 overflow-auto baseboard">
          <div className="relative" style={{ width, height: blockTop + 340 }}>
            <svg className="absolute inset-0 pointer-events-none" width={width} height={blockTop + 340} aria-hidden>
              {edges.map((e, i) => {
                const a = blocks.find((b) => b.sc.index === e.from)
                const c = blocks.find((b) => b.sc.index === e.to)
                if (!a || !c) return null
                const x1 = a.x + BLOCK_W
                const x2 = c.x
                const y1 = portY(i % 8)
                const lift = 40 + i * 26
                const m = coupling(e.kind, e.tap, e.simOnly)
                return (
                  <path
                    key={`${e.net}-${e.to}`}
                    d={`M ${x1} ${y1} C ${x1 + 60} ${y1}, ${x1 + 40} ${blockTop - lift}, ${(x1 + x2) / 2} ${blockTop - lift} S ${x2 - 60} ${y1}, ${x2} ${y1}`}
                    fill="none"
                    stroke={m.stroke}
                    strokeWidth={m.width}
                    strokeDasharray={m.dash}
                  />
                )
              })}
            </svg>
            {edges.map((e, i) => {
              const a = blocks.find((b) => b.sc.index === e.from)
              const c = blocks.find((b) => b.sc.index === e.to)
              if (!a || !c) return null
              const m = coupling(e.kind, e.tap, e.simOnly)
              return (
                <span
                  key={`badge-${e.net}-${e.to}`}
                  className="absolute -translate-x-1/2 rounded-full border border-panel-600 bg-well px-2 py-0.5 font-mono text-[11px] text-panel-100 whitespace-nowrap"
                  style={{ left: (a.x + BLOCK_W + c.x) / 2, top: blockTop - (40 + i * 26) - 11 }}
                >
                  {e.net} <span className="text-signal-200">{m.label}</span>
                  {e.model ? <span className="text-panel-400"> · {e.model}</span> : null}
                </span>
              )
            })}
            {blocks.map(({ sc, x }) => {
              const sv = subOf(sc.index)
              const v: EvalVerdict | null = sv?.verdict ?? null
              const active = activeIndex === sc.index
              return (
                <div
                  key={sc.index}
                  data-testid={`design-macro-block-${sc.index}`}
                  className={`absolute rounded-md bezel p-3 space-y-1.5 ${active ? 'border-2 border-signal-400' : 'border border-panel-600'}`}
                  style={{ left: x, top: blockTop, width: BLOCK_W }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[15px] font-semibold text-panel-50">{sc.name}</span>
                    {sv && v && (
                      <span className={`font-mono text-[11px] rounded px-1.5 py-0.5 border ${TONE[v]}`} title={verdictText(sv)}>
                        Δ {verdictShort(sv)}
                      </span>
                    )}
                  </div>
                  <div className="font-mono text-[11px] text-panel-300">
                    {(['DIGITAL', 'ANALOG', 'POWER'] as const).map((z) => (
                      <span key={z} className={`mr-2 ${(sc.bays[z] ?? 0) > (part.budget[z] ?? 0) ? 'text-safety-warn' : ''}`}>
                        {sc.bays[z] ?? 0}/{part.budget[z] ?? 0}
                        {z[0]}
                      </span>
                    ))}
                  </div>
                  <div className="text-[11.5px] text-panel-400">
                    {sc.refs.length} parts · {sc.fits ? (sc.erc && !sc.erc.passed ? 'ERC fails' : 'fits') : 'does not fit'}
                  </div>
                  <ul className="font-mono text-[11px] text-panel-300 space-y-0.5">
                    {sc.ports.map((p) => (
                      <li
                        key={`${p.net}-${p.direction}`}
                        className={p.sim_only && p.kind !== 'virtual' && p.kind !== 'coupling' ? 'text-safety-warn' : ''}
                      >
                        {p.direction === 'drive' ? '←' : p.direction === 'observe' ? '→' : '↔'} {p.net} ·{' '}
                        {p.kind === 'coupling' ? 'coupling, sim-only replay' : (p.tap ?? 'SIM-ONLY')}
                      </li>
                    ))}
                  </ul>
                  {sc.fits && (
                    <LockShield inline locked={locked} what={`load ${sc.name} on the board`}>
                      <button
                        type="button"
                        disabled={locked}
                        onClick={() => onLoad(sc.index)}
                        className="softkey h-6 px-2 rounded border border-panel-975 text-[11.5px] text-panel-100 cursor-pointer disabled:opacity-40"
                      >
                        {active ? 'On the board' : 'Load on board'}
                      </button>
                    </LockShield>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      </main>
      <aside aria-label="Boundary nets" className="w-80 shrink-0 border-l border-panel-975 bg-panel-900 overflow-y-auto p-3 space-y-3">
        <h2 className="text-[14px] font-semibold text-panel-50">Boundary nets</h2>
        <table className="w-full font-mono text-[11.5px]">
          <thead>
            <tr className="text-left text-[11px] text-panel-400">
              <th className="font-medium py-1">NET</th>
              <th className="font-medium py-1">BLOCKS</th>
              <th className="font-medium py-1">COUPLING</th>
            </tr>
          </thead>
          <tbody>
            {edges.map((e) => (
              <tr key={`${e.net}-${e.to}`} className="border-t border-panel-850 text-panel-200">
                <td className="py-1.5">{e.net}</td>
                <td className="py-1.5">
                  S{e.from}↔S{e.to}
                </td>
                <td className="py-1.5">{coupling(e.kind, e.tap, e.simOnly).label}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {ev && (
          <div className="space-y-1 text-[12px]">
            <h3 className="font-semibold text-panel-100">Δ audit</h3>
            {ev.subccts.map((s) => (
              <div key={s.index} className="flex justify-between font-mono">
                <span>{s.name}</span>
                <span className={TONE[s.verdict].split(' ')[0]}>{verdictText(s)}</span>
              </div>
            ))}
          </div>
        )}
        {rc && (
          <div className="space-y-1 text-[12px]">
            <h3 className="font-semibold text-panel-100">Recombined</h3>
            {rc.rows
              .filter((r) => needsLook(r.verdict))
              .slice(0, 12)
              .map((r) => (
                <div key={r.id} className="flex justify-between font-mono">
                  <span>{r.label}</span>
                  <span className={TONE[r.verdict].split(' ')[0]} title={verdictText(r)}>
                    {r.delta_pct === null ? '—' : `${r.delta_pct.toFixed(1)} %`}
                    {r.uncertainty ? ` ${uText(r.uncertainty)}` : ''}
                  </span>
                </div>
              ))}
            <div className={`font-mono ${TONE[rc.verdict].split(' ')[0]}`}>Overall {verdictText(rc)}</div>
          </div>
        )}
      </aside>
    </div>
  )
}
