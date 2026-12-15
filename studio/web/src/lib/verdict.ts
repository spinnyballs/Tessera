import type { EvalVerdict, Uncertainty } from '../types/design'

/**
 * Verdicts with their uncertainty (ADR-005). The daemon decides every verdict: PASS only when
 * |Δ| + U is inside the PASS band, FAIL only when |Δ| − U is past the WARN band, and INCONCLUSIVE
 * (with the two verdicts either side in `verdict_range`) when Δ ± U straddles a band edge.
 */

export const VERDICT_TONE: Record<EvalVerdict, string> = {
  PASS: 'text-safety-live',
  WARN: 'text-safety-warn',
  FAIL: 'text-safety-estop-hi',
  INCONCLUSIVE: 'text-signal-300',
  'N/A': 'text-panel-500',
}

/** Order for counts and filters: the verdicts a person must look at first. */
export const VERDICT_ORDER: EvalVerdict[] = ['FAIL', 'INCONCLUSIVE', 'WARN', 'PASS', 'N/A']

type Ranged = { verdict: EvalVerdict; verdict_range?: [EvalVerdict, EvalVerdict] | null }

/** Short cell text: `PASS`, or `PASS/WARN?` for an inconclusive verdict. */
export function verdictShort(r: Ranged): string {
  if (r.verdict === 'INCONCLUSIVE' && r.verdict_range) return `${r.verdict_range[0]}/${r.verdict_range[1]}?`
  return r.verdict
}

/** Full text: `PASS`, or `INCONCLUSIVE (PASS–WARN)`. */
export function verdictText(r: Ranged): string {
  if (r.verdict === 'INCONCLUSIVE' && r.verdict_range) return `INCONCLUSIVE (${r.verdict_range[0]}–${r.verdict_range[1]})`
  return r.verdict
}

/** Rows a collapsed card or list shows: anything that is not a confident PASS. */
export function needsLook(v: EvalVerdict): boolean {
  return v === 'FAIL' || v === 'WARN' || v === 'INCONCLUSIVE'
}

const SOURCE: Record<string, string> = {
  cut: 'cut and replay',
  switch_r: 'switch R',
  solver: 'solver',
  spike: 'fast spike',
}

/**
 * `±0.51 %`, `±7.2 %`, `±45 %`: two significant digits, as GUM 7.2.6 advises for an uncertainty
 * (more digits would claim a precision the estimate does not have). Empty when the row has none.
 */
export function uText(u: Uncertainty | null | undefined): string {
  if (!u) return ''
  const v = u.U_pct
  return `±${v < 1 ? v.toFixed(2) : v < 10 ? v.toFixed(1) : v.toFixed(0)} %`
}

/** Multi-line breakdown for a tooltip: U, then each source's standard uncertainty and why. */
export function uncertaintyTitle(u: Uncertainty | null | undefined, nominal?: EvalVerdict): string | undefined {
  if (!u) return undefined
  const lines = [`U = ${uText(u)} (k = ${u.k}, about 95 %)`]
  for (const c of u.components) lines.push(`${SOURCE[c.source] ?? c.source}: u = ${c.u_pct.toFixed(3)} %, ${c.basis}`)
  if (u.missing?.length) lines.push(`not estimated: ${u.missing.join(', ')}`)
  if (nominal) lines.push(`bare 2 % / 10 % band alone: ${nominal}`)
  return lines.join('\n')
}
