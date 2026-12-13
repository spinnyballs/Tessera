import { useState } from 'react'
import { Plus, X, Zap } from 'lucide-react'
import type { BandSettings, BandSpec, SpikeFlag } from '../types/design'
import { NumberInput } from './NumberInput'

/** Full band: ngspice's own .meas values. */
export const FULL_BAND: BandSettings = { default: { f_lo: null, f_hi: null }, rows: {} }

/** Named bands; "custom" is whatever corners the user types. */
export const BAND_PRESETS: Array<{ id: string; label: string; band: BandSpec | null }> = [
  { id: 'off', label: 'Full band (off)', band: { f_lo: null, f_hi: null } },
  { id: 'scope_20mhz', label: 'Scope 20 MHz', band: { f_lo: null, f_hi: 20e6 } },
  { id: 'ripple', label: 'Ripple only, 2 kHz to 20 MHz', band: { f_lo: 2e3, f_hi: 20e6 } },
  { id: 'custom', label: 'Custom band', band: null },
]

export function isActive(b: BandSpec | undefined | null): boolean {
  return !!b && (b.f_lo !== null || b.f_hi !== null)
}

export function presetOf(b: BandSpec): string {
  const hit = BAND_PRESETS.find((p) => p.band && p.band.f_lo === b.f_lo && p.band.f_hi === b.f_hi)
  return hit ? hit.id : 'custom'
}

export function hz(f: number | null): string {
  if (f === null) return ''
  for (const [div, unit] of [
    [1e9, 'GHz'],
    [1e6, 'MHz'],
    [1e3, 'kHz'],
  ] as const) {
    if (f >= div) return `${Number((f / div).toPrecision(4))} ${unit}`
  }
  return `${Number(f.toPrecision(4))} Hz`
}

/** "2 kHz to 20 MHz", "DC to 20 MHz", "full band". */
export function bandLabel(b: BandSpec | undefined | null): string {
  if (!isActive(b)) return 'full band'
  return `${b!.f_lo !== null ? hz(b!.f_lo) : 'DC'} to ${b!.f_hi !== null ? hz(b!.f_hi) : 'no limit'}`
}

/** Low corner below the high one; corners positive. */
export function bandError(b: BandSpec): string | null {
  if ((b.f_lo !== null && !(b.f_lo > 0)) || (b.f_hi !== null && !(b.f_hi > 0))) return 'Corners must be above 0 Hz.'
  if (b.f_lo !== null && b.f_hi !== null && b.f_lo >= b.f_hi) return 'The high-pass corner must be below the low-pass corner.'
  return null
}

function Corners({ band, onChange, label }: { band: BandSpec; onChange: (b: BandSpec) => void; label: string }) {
  const field = (key: 'f_lo' | 'f_hi', name: string, fallback: number) => (
    <label className="inline-flex items-center gap-1">
      <input
        type="checkbox"
        checked={band[key] !== null}
        aria-label={`${label}: ${name} on`}
        onChange={(e) => onChange({ ...band, [key]: e.target.checked ? fallback : null })}
      />
      {name}
      {band[key] !== null && (
        <NumberInput
          value={band[key]}
          min={0}
          aria-label={`${label}: ${name} corner in Hz`}
          onChange={(v) => onChange({ ...band, [key]: v })}
          className="w-24 h-6 px-1 rounded border border-panel-850 bg-panel-950 font-mono text-[11.5px] text-panel-100"
        />
      )}
      {band[key] !== null && <span className="text-panel-500">Hz</span>}
    </label>
  )
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
      {field('f_lo', 'high-pass', 2e3)}
      {field('f_hi', 'low-pass', 20e6)}
    </span>
  )
}

/**
 * The Δ audit's ripple band: PP and RMS rows are recomputed from the full-resolution waveform through
 * a band (a scope's bandwidth limit and AC coupling) in every run, so a nanosecond spike or start-up
 * drift does not decide a ripple verdict. One band for all rows, plus per-row overrides.
 */
export function BandFilter({
  value,
  rows,
  onChange,
  disabled,
}: {
  value: BandSettings
  /** PP/RMS .meas names the band can apply to */
  rows: string[]
  onChange: (b: BandSettings) => void
  disabled?: boolean
}) {
  const [adding, setAdding] = useState('')
  // "Custom" stays picked even while its corners still equal a preset's, so the corner fields show.
  const [custom, setCustom] = useState(false)
  const preset = custom ? 'custom' : presetOf(value.default)
  const free = rows.filter((r) => !(r in value.rows))
  const err = bandError(value.default) ?? Object.values(value.rows).map(bandError).find(Boolean) ?? null
  return (
    <fieldset className="space-y-1 text-[11.5px] text-panel-400" disabled={disabled} data-testid="band-filter">
      <div className="flex flex-wrap items-center gap-2">
        <span>Ripple band</span>
        <select
          value={preset}
          aria-label="Ripple band for PP and RMS rows"
          data-testid="band-preset"
          onChange={(e) => {
            const p = BAND_PRESETS.find((x) => x.id === e.target.value)
            setCustom(e.target.value === 'custom')
            const band = p?.band ?? { f_lo: value.default.f_lo ?? 2e3, f_hi: value.default.f_hi ?? 20e6 }
            onChange({ ...value, default: band })
          }}
          className="h-6 px-1 rounded border border-panel-850 bg-panel-950 text-panel-100"
        >
          {BAND_PRESETS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        {preset === 'custom' && <Corners band={value.default} label="Ripple band" onChange={(b) => onChange({ ...value, default: b })} />}
      </div>
      {Object.entries(value.rows).map(([name, b]) => (
        <div key={name} className="flex flex-wrap items-center gap-2 pl-3" data-testid={`band-row-${name}`}>
          <span className="font-mono text-panel-200">{name}</span>
          <select
            value={isActive(b) ? 'custom' : 'off'}
            aria-label={`Band for ${name}`}
            onChange={(e) =>
              onChange({
                ...value,
                rows: { ...value.rows, [name]: e.target.value === 'off' ? { f_lo: null, f_hi: null } : { f_lo: 2e3, f_hi: 20e6 } },
              })
            }
            className="h-6 px-1 rounded border border-panel-850 bg-panel-950 text-panel-100"
          >
            <option value="off">full band</option>
            <option value="custom">own band</option>
          </select>
          {isActive(b) && <Corners band={b} label={name} onChange={(nb) => onChange({ ...value, rows: { ...value.rows, [name]: nb } })} />}
          <button
            type="button"
            aria-label={`Remove the band override for ${name}`}
            className="text-panel-400 hover:text-panel-100 cursor-pointer"
            onClick={() => {
              const next = { ...value.rows }
              delete next[name]
              onChange({ ...value, rows: next })
            }}
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      ))}
      {free.length > 0 && (
        <div className="flex items-center gap-2 pl-3">
          <select
            value={adding}
            aria-label="Row to give its own band"
            onChange={(e) => setAdding(e.target.value)}
            className="h-6 px-1 rounded border border-panel-850 bg-panel-950 font-mono text-panel-100"
          >
            <option value="">per-row band…</option>
            {free.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!adding}
            className="inline-flex items-center gap-1 text-signal-300 cursor-pointer disabled:opacity-40"
            onClick={() => {
              onChange({ ...value, rows: { ...value.rows, [adding]: { ...value.default } } })
              setAdding('')
            }}
          >
            <Plus className="h-3 w-3" /> Add
          </button>
        </div>
      )}
      {err && <p className="text-safety-warn">{err}</p>}
    </fieldset>
  )
}

function eng(v: number, unit: string): string {
  if (v === 0 || !Number.isFinite(v)) return `${v} ${unit}`
  for (const [exp, pre] of [
    [9, 'G'],
    [6, 'M'],
    [3, 'k'],
    [0, ''],
    [-3, 'm'],
    [-6, 'µ'],
    [-9, 'n'],
    [-12, 'p'],
  ] as const) {
    if (Math.abs(v) >= 10 ** exp) return `${Number((v / 10 ** exp).toPrecision(3))} ${pre}${unit}`
  }
  return `${Number(v.toPrecision(3))} ${unit}`
}

/** "1.5 ns spike at 1.2 ms in the board run: 64 mV full band, 47 mV below 20 MHz". */
export function spikeText(s: SpikeFlag): string {
  const u = s.unit ?? ''
  return `${eng(s.width_s, 's')} spike at ${eng(s.t, 's')} in the ${s.run} run: ${eng(s.full_band, u)} full band, ${eng(s.at_limit, u)} below ${hz(s.limit_hz)}`
}

/** The row flag: a nanosecond event beyond the board model; the simulation shows it, the bench decides. */
export function SpikeMark({ spike }: { spike: SpikeFlag }) {
  const text = `Fast spike, check on the real board: ${spikeText(spike)}`
  return (
    <span className="ml-1 inline-flex align-[-1px] text-safety-warn" role="img" aria-label={text} title={text}>
      <Zap className="h-3 w-3" />
    </span>
  )
}
