import { Scissors, RotateCcw } from 'lucide-react'
import type { BoundaryPortInfo, PartitionInfo, SubCctInfo } from '../types/design'

interface PartitionPanelProps {
  partition: PartitionInfo | null
  profileLabel: string
  busy: boolean
  locked: boolean
  onAuto: () => void
}

const ZONE_SHORT: Record<string, string> = { DIGITAL: 'D', ANALOG: 'A', POWER: 'P' }

function portLabel(p: BoundaryPortInfo): string {
  if (p.direction === 'bidir') return 'bus'
  if (p.kind === 'virtual') return p.direction === 'drive' ? 'data in' : 'data out'
  if (p.kind === 'power') return p.direction === 'drive' ? 'supply in' : 'load out'
  return p.direction === 'drive' ? 'in' : 'out'
}

function SubCctCard({ sc, budget }: { sc: SubCctInfo; budget: Record<string, number> }) {
  const status = !sc.fits
    ? { text: 'does not fit', cls: 'text-safety-estop-hi' }
    : sc.routing && !sc.routing.success
      ? { text: 'unrouted nets', cls: 'text-safety-estop-hi' }
      : sc.erc && !sc.erc.passed
        ? { text: 'ERC fails', cls: 'text-safety-estop-hi' }
        : sc.erc
          ? { text: 'routes · ERC ok', cls: 'text-safety-live' }
          : { text: 'fits', cls: 'text-safety-live' }
  const placed = sc.refs.length
  return (
    <li className="rounded border border-panel-850 p-2 space-y-1" data-testid={`subcct-${sc.index}`}>
      <div className="flex items-baseline gap-2">
        <span className="font-semibold text-panel-50 text-[13px]">{sc.name}</span>
        <span className="font-mono text-[11.5px] text-panel-300">
          {(['DIGITAL', 'ANALOG', 'POWER'] as const).map((z) => (
            <span key={z} className={`mr-1.5 ${(sc.bays[z] ?? 0) > (budget[z] ?? 0) ? 'text-safety-warn' : ''}`}>
              {sc.bays[z] ?? 0}/{budget[z] ?? 0}
              {ZONE_SHORT[z]}
            </span>
          ))}
        </span>
        <span className={`ml-auto text-[11.5px] ${status.cls}`}>{status.text}</span>
      </div>
      <p className="text-[11.5px] text-panel-400">
        {placed} parts{sc.attached.length ? ` · ${sc.attached.length} instrument / sim-only models` : ''}
        {sc.upstream.length ? ` · fed by ${sc.upstream.map((u) => `S${u}`).join(', ')}` : ''}
      </p>
      {sc.ports.length > 0 && (
        <ul className="font-mono text-[11.5px] space-y-0.5">
          {sc.ports.map((p) => (
            <li key={p.net} className={p.sim_only && p.kind !== 'virtual' ? 'text-safety-warn' : 'text-panel-300'}>
              <span className="inline-block w-16 text-panel-400">{portLabel(p)}</span>
              {p.net}
              <span className="text-panel-500">
                {' '}
                · {p.tap ?? 'SIM-ONLY'}
                {p.direction === 'drive' && p.from.length ? ` ← S${p.from.join(', S')}` : ''}
                {p.direction === 'observe' && p.to.length ? ` → S${p.to.join(', S')}` : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
      {sc.unplaced.length > 0 && (
        <ul className="text-[11.5px] text-safety-estop-hi font-mono">
          {sc.unplaced.map((u) => (
            <li key={u.ref}>
              {u.ref} · {u.reason}
            </li>
          ))}
        </ul>
      )}
    </li>
  )
}

/**
 * Sub-CCT partition (ADR-002 §5, issue #45): the automatic split of an imported design into
 * board-sized pieces, with boundary ports, taps and feedback loops. Moving a part to another
 * Sub-CCT in the parts table re-checks the same constraints.
 */
export function PartitionPanel({ partition, profileLabel, busy, locked, onAuto }: PartitionPanelProps) {
  const p = partition
  return (
    <section className="rounded-md border border-panel-800 p-3 space-y-2" data-testid="design-partition">
      <div className="flex items-center gap-2">
        <h3 className="text-[13px] font-semibold text-panel-100">Sub-CCTs</h3>
        {p && (
          <span className="text-[11.5px] font-mono text-panel-400">
            {p.method} · {p.profile}
          </span>
        )}
        <button
          type="button"
          data-testid="design-partition-auto"
          disabled={busy || locked}
          onClick={onAuto}
          title={`Split the design into Sub-CCTs that each fit the ${profileLabel}`}
          className="ml-auto softkey h-7 px-2.5 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
        >
          {p?.method === 'manual' ? <RotateCcw className="h-3.5 w-3.5" /> : <Scissors className="h-3.5 w-3.5" />}
          {p ? (p.method === 'manual' ? 'Back to automatic' : 'Re-split') : 'Split into Sub-CCTs'}
        </button>
      </div>
      {!p ? (
        <p className="text-[12px] text-panel-400">
          Split the design into pieces that each fit one board. Cuts land on driven outputs where possible; feedback loops stay
          whole; boundary nets are replayed by the AWG and measured on the scope.
        </p>
      ) : (
        <>
          <p className={`text-[12px] ${p.feasible ? 'text-panel-300' : 'text-safety-estop-hi'}`}>
            {p.summary.subccts} Sub-CCT{p.summary.subccts === 1 ? '' : 's'}, {p.summary.boundary_nets} boundary net
            {p.summary.boundary_nets === 1 ? '' : 's'}, {p.summary.loops} feedback loop{p.summary.loops === 1 ? '' : 's'} kept whole
            {p.summary.sim_only_ports ? `, ${p.summary.sim_only_ports} SIM-ONLY port${p.summary.sim_only_ports === 1 ? '' : 's'}` : ''}.
            {!p.feasible && ' Does not fit yet: see the report below.'}
          </p>
          <ul className="space-y-1.5">
            {p.subccts.map((sc) => (
              <SubCctCard key={sc.index} sc={sc} budget={p.budget} />
            ))}
          </ul>
          {p.loops.length > 0 && (
            <details className="text-[12px] text-panel-300">
              <summary className="cursor-pointer">Feedback loops ({p.loops.length})</summary>
              <ul className="font-mono mt-1 space-y-0.5">
                {p.loops.map((lp, i) => (
                  <li key={i} className={lp.kept ? '' : 'text-safety-estop-hi'}>
                    {lp.subccts.map((s) => `S${s}`).join('+')} · {lp.refs.join(', ')}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {p.issues.filter((i) => i.severity !== 'info').length > 0 && (
            <ul className="text-[12px] space-y-0.5" data-testid="design-partition-issues">
              {p.issues
                .filter((i) => i.severity !== 'info')
                .map((i, k) => (
                  <li key={k} className={i.severity === 'error' ? 'text-safety-estop-hi' : 'text-safety-warn'}>
                    {i.message}
                  </li>
                ))}
            </ul>
          )}
        </>
      )}
    </section>
  )
}
