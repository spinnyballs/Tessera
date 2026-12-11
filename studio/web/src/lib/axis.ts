/** Axis helpers for the SVG plots: "nice" tick values and SI-prefixed tick labels. */

const PREFIXES: Record<number, string> = { [-15]: 'f', [-12]: 'p', [-9]: 'n', [-6]: 'µ', [-3]: 'm', 0: '', 3: 'k', 6: 'M', 9: 'G', 12: 'T' }

/** Round a raw step up to 1, 2, 2.5 or 5 times a power of ten. */
export function niceStep(raw: number): number {
  if (!(raw > 0) || !Number.isFinite(raw)) return 1
  const p = 10 ** Math.floor(Math.log10(raw))
  const f = (raw / p) * (1 - 1e-9) // float slop: 5.0000001 must still round to 5
  const m = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10
  return m * p
}

export interface Ticks {
  values: number[]
  step: number
  /** The tick range, which covers [min, max]: use it as the axis domain to line the grid up with the frame. */
  lo: number
  hi: number
}

/** About `count` evenly spaced round values covering [min, max]. */
export function niceTicks(min: number, max: number, count = 5): Ticks {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return { values: [0, 1], step: 1, lo: 0, hi: 1 }
  if (max < min) [min, max] = [max, min]
  if (max - min < 1e-15 * Math.max(1, Math.abs(max))) {
    const d = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1
    min -= d
    max += d
  }
  const step = niceStep((max - min) / Math.max(1, count - 1))
  const lo = Math.floor(min / step + 1e-9) * step
  const hi = Math.ceil(max / step - 1e-9) * step
  const values: number[] = []
  for (let i = 0; lo + i * step <= hi + step * 1e-6 && i < 50; i++) {
    const v = lo + i * step
    values.push(Math.abs(v) < step * 1e-9 ? 0 : v)
  }
  return { values, step, lo, hi }
}

/** Engineering exponent (multiple of 3, clamped to f..T) for a set of tick values. */
export function siExponent(values: number[]): number {
  const m = Math.max(0, ...values.map((v) => Math.abs(v)).filter(Number.isFinite))
  if (m === 0) return 0
  return Math.min(12, Math.max(-15, Math.floor(Math.log10(m) / 3) * 3))
}

/**
 * Label ticks with an SI prefix shared by the whole axis, e.g. [0, 0.0005, 0.001] -> ["0", "500µ", "1m"]
 * would mix prefixes, so the axis picks one: ["0", "0.5m", "1.0m"]. Decimals follow the tick step,
 * so neighbouring labels never read the same.
 */
export function formatTicks(values: number[], step: number): string[] {
  const e = siExponent(values)
  const k = 10 ** e
  // Enough decimals to show the step exactly (0.25 -> 2, 0.5 -> 1, 5 -> 0).
  const sk = step / k
  let decimals = 0
  while (decimals < 4 && Math.abs(Math.round(sk * 10 ** decimals) - sk * 10 ** decimals) > 1e-6) decimals++
  const prefix = PREFIXES[e] ?? `e${e}`
  return values.map((v) => (v === 0 ? '0' : `${(v / k).toFixed(decimals)}${prefix}`))
}

/** One value with an SI prefix, for hover readouts: 0.0001234 -> "123.4µ". */
export function fmtSI(v: number, digits = 4): string {
  if (!Number.isFinite(v)) return String(v)
  if (v === 0) return '0'
  const e = siExponent([v])
  const s = (v / 10 ** e).toPrecision(digits)
  return `${s.includes('.') && !s.includes('e') ? s.replace(/\.?0+$/, '') : s}${PREFIXES[e] ?? `e${e}`}`
}
