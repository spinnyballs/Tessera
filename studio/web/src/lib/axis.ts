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
export function formatTicks(values: number[], step: number, exponent?: number): string[] {
  const e = exponent ?? siExponent(values)
  const k = 10 ** e
  // Enough decimals to show the step exactly (0.25 -> 2, 0.5 -> 1, 5 -> 0); more allowed for a forced bigger prefix.
  const sk = step / k
  let decimals = 0
  const maxDecimals = exponent === undefined ? 4 : 8
  while (decimals < maxDecimals && Math.abs(Math.round(sk * 10 ** decimals) - sk * 10 ** decimals) > 1e-6) decimals++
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

const PREFIX_VALUE: Record<string, number> = { f: 1e-15, p: 1e-12, n: 1e-9, µ: 1e-6, u: 1e-6, m: 1e-3, '': 1, k: 1e3, M: 1e6, G: 1e9 }
/** Units that take SI prefixes on an axis. Others (dB, deg, "V / A") are shown as given. */
const SI_BASES = ['Hz', 's', 'V', 'A', 'F', 'Ω', 'W']

/** An axis title split into quantity and unit, with the unit's scale to its SI base. */
export interface AxisUnit {
  /** Quantity, e.g. "Time". */
  name: string
  /** SI base unit for tick labels, e.g. "s"; empty when the unit is not an SI unit. */
  base: string
  /** Multiply plotted values by this to get base units (ns -> 1e-9). */
  factor: number
  /** The title to draw: the quantity alone when ticks carry the unit, else the label as given. */
  title: string
}

/** Parse "Time (ns)" -> { name: "Time", base: "s", factor: 1e-9 }. */
export function parseAxisLabel(label: string): AxisUnit {
  const m = /^(.*\S)\s*\(([^()]+)\)\s*$/.exec(label)
  if (m) {
    const [, name, unit] = m
    for (const base of SI_BASES) {
      if (!unit.endsWith(base)) continue
      const prefix = unit.slice(0, unit.length - base.length)
      if (prefix in PREFIX_VALUE) return { name, base, factor: PREFIX_VALUE[prefix], title: name }
    }
  }
  return { name: label, base: '', factor: 1, title: label }
}

/** Tick labels with the unit on every tick and one SI prefix for the axis: [0, 4e-7, 1.2e-6] s -> "0 s", "0.4 µs", "1.2 µs". */
export function formatTicksWithUnit(values: number[], step: number, unit: string, exponent?: number): string[] {
  if (!unit) return formatTicks(values, step)
  const e = exponent ?? siExponent(values)
  const prefix = PREFIXES[e] ?? ''
  return formatTicks(values, step, e).map((l) => (l === '0' ? `0 ${unit}` : `${l.slice(0, l.length - prefix.length)} ${prefix}${unit}`))
}

/** One value with an SI prefix and unit: (1500, "Hz") -> "1.5 kHz". Without a unit, the same as fmtSI. */
export function fmtSIUnit(v: number, unit: string, digits = 4, exponent?: number): string {
  if (unit && exponent !== undefined && Number.isFinite(v)) {
    if (v === 0) return `0 ${unit}`
    const x = v / 10 ** exponent
    const t = Math.abs(x) >= 1e-6 ? String(Number(x.toPrecision(digits))) : x.toExponential(1)
    return `${t} ${PREFIXES[exponent] ?? ''}${unit}`
  }
  const s = fmtSI(v, digits)
  if (!unit || !Number.isFinite(v)) return s
  const m = /^(-?[\d.]+(?:e[+-]?\d+)?)(\D*)$/.exec(s)
  return m ? `${m[1]} ${m[2]}${unit}` : `${s} ${unit}`
}

/** Unit choices for an axis: automatic, or up to two bigger prefixes (kHz -> MHz, GHz). Never a smaller one. */
export function biggerPrefixes(autoExponent: number, unit: string): Array<{ exponent: number; label: string }> {
  const out: Array<{ exponent: number; label: string }> = []
  for (let e = autoExponent + 3; e <= Math.min(autoExponent + 6, 12); e += 3) out.push({ exponent: e, label: `${PREFIXES[e]}${unit}` })
  return out
}

export function prefixedUnit(exponent: number, unit: string): string {
  return `${PREFIXES[exponent] ?? ''}${unit}`
}
