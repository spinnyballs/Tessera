import { Fragment } from 'react'
import type { EvalVerdict, Uncertainty } from '../types/design'
import { uText, verdictShort } from '../lib/verdict'

/**
 * Table cell contents for ADR-005 verdicts. Both may break onto a second line, so the Δ audit
 * table still fits the 420 px side panel: `−13.5 %` above `±7.2 %`, and `WARN/` above `FAIL?`.
 * Nothing else in a row wraps (numbers stay on one line).
 */

/** `−2.40 %` then, when the row has one, its `±U %` (muted). */
export function DeltaU({ delta, u }: { delta: string; u?: Uncertainty | null }) {
  return (
    <>
      <span className="whitespace-nowrap">{delta}</span>
      {u && (
        <>
          {' '}
          <span className="whitespace-nowrap text-panel-500">{uText(u)}</span>
        </>
      )}
    </>
  )
}

/** `PASS`, or `PASS/WARN?` with a break allowed after the slash. */
export function VerdictShort({ r }: { r: { verdict: EvalVerdict; verdict_range?: [EvalVerdict, EvalVerdict] | null } }) {
  const parts = verdictShort(r).split('/')
  return (
    <>
      {parts.map((p, i) => (
        <Fragment key={i}>
          {i > 0 && <wbr />}
          {i < parts.length - 1 ? `${p}/` : p}
        </Fragment>
      ))}
    </>
  )
}

/** `PASS`, or `INCONCLUSIVE (PASS–WARN)` with the range kept on one line when it wraps. */
export function VerdictFull({ r }: { r: { verdict: EvalVerdict; verdict_range?: [EvalVerdict, EvalVerdict] | null } }) {
  if (r.verdict !== 'INCONCLUSIVE' || !r.verdict_range) return <>{r.verdict}</>
  return (
    <>
      INCONCLUSIVE{' '}
      <span className="whitespace-nowrap">
        ({r.verdict_range[0]}–{r.verdict_range[1]})
      </span>
    </>
  )
}
