import { useState } from 'react'
import { useLinkUp } from '../lib/link'
import { LockShield } from '../lib/lock'
import { NumberInput } from './NumberInput'
import { AlertTriangle, Loader2, Plus, Power, Save, Trash2, XCircle } from 'lucide-react'
import { benchApi } from '../api/client'
import type { BoardStateSnapshot, ExpectedTransient, SupplySettings } from '../types/bench'
import { LinePlot } from './SvgPlots'

interface BenchSupplyProps {
  state: BoardStateSnapshot
  onError: (msg: string) => void
}

const DEFAULTS: SupplySettings = {
  current_limit_a: 5,
  soft_start: false,
  ramp_ms: 5,
  hard_ramp_ms: 0.5,
  bulk_cap_uf: 0,
  steady_load_a: 0.2,
  expected_transients: [],
}

const NEW_RULE: ExpectedTransient = {
  name: 'Inrush',
  target: 'SUPPLY',
  max_cc_ms: 1,
  window_start_ms: 0,
  window_end_ms: 5,
  reason: '',
}

const inputCls = 'readout h-8 px-2 rounded-[4px] text-[13px] font-mono text-panel-50 w-full disabled:opacity-50'

function NumField({
  label,
  value,
  onChange,
  step,
  min,
  max,
  unit,
  disabled,
  testId,
}: {
  label: string
  value: number
  onChange: (v: number) => void
  step: number
  min: number
  max: number
  unit: string
  disabled?: boolean
  testId?: string
}) {
  return (
    <label className="flex flex-col gap-1 text-[12px] text-panel-400">
      <span>
        {label} <span className="text-panel-500">({unit})</span>
      </span>
      <NumberInput
        data-testid={testId}
        className={inputCls}
        value={value}
        step={step}
        min={min}
        max={max}
        disabled={disabled}
        onChange={onChange}
      />
    </label>
  )
}

/**
 * Bench supply on VIN_PWR: CV/CC current limit, soft-start toggle, and the
 * expected-transient rules that turn a short current-limit stretch into a
 * warning instead of a trip. Bench settings, saved with the project.
 */
export function BenchSupply({ state, onError }: BenchSupplyProps) {
  const live = state.supply?.settings ?? DEFAULTS
  const [draft, setDraft] = useState<SupplySettings>(live)
  const [saving, setSaving] = useState(false)
  const liveKey = JSON.stringify(live)
  // the daemon's settings changed (Apply, a loaded project, another tab): follow them
  const [seenKey, setSeenKey] = useState(liveKey)
  if (seenKey !== liveKey) {
    setSeenKey(liveKey)
    setDraft(JSON.parse(liveKey) as SupplySettings)
  }

  const locked = state.power_enabled || state.estop_latched
  const dirty = JSON.stringify(draft) !== liveKey
  const pu = state.supply?.power_up ?? null

  const set = <K extends keyof SupplySettings>(k: K, v: SupplySettings[K]) => setDraft((d) => ({ ...d, [k]: v }))
  const setRule = (i: number, patch: Partial<ExpectedTransient>) =>
    setDraft((d) => ({
      ...d,
      expected_transients: d.expected_transients.map((r, j) => (j === i ? { ...r, ...patch } : r)),
    }))

  const apply = async () => {
    setSaving(true)
    try {
      await benchApi.setSupply(draft)
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const linkUp = useLinkUp()
  const modeLabel = !linkUp ? 'UNKNOWN' : !state.power_enabled ? 'OFF' : pu && pu.cc_ms > 0 ? 'CV (was CC at power-up)' : 'CV'

  return (
    <div className="space-y-4" data-testid="bench-supply">
      <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-[16px] font-semibold text-panel-50 flex items-center gap-2">
            <Power className="h-4 w-4 text-signal-400" />
            Bench Supply (VIN_PWR): CV/CC, Soft Start, Expected Transients
          </h2>
          <p className="text-[13px] text-panel-400 mt-0.5 max-w-3xl">
            The supply charges every Power tile&apos;s input capacitance at ENERGIZE. Past the current limit it holds constant current. A
            current-limit stretch inside an expected-transient rule is a warning; anything else trips the supply or a bay eFuse and the
            bench stays off. Saved with the project; the circuit is not changed.
          </p>
        </div>
        <div className="readout rounded-md px-3 py-1.5 text-[12px] font-mono flex items-center gap-2" data-testid="supply-mode">
          <span className={`lamp ${linkUp && state.power_enabled ? 'text-emerald-400' : 'text-panel-500'}`} aria-hidden />
          {modeLabel}
        </div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        {/* Settings: locked while energized or E-STOP latched; a click explains why */}
        <LockShield what="change the bench supply settings">
          <div className="bezel rounded-md border border-panel-800 p-3.5 space-y-3 h-full">
            <div className="grid grid-cols-2 gap-3">
              <NumField
                label="Current limit"
                unit="A"
                value={draft.current_limit_a}
                step={0.1}
                min={0.01}
                max={10}
                disabled={locked}
                testId="supply-ilim"
                onChange={(v) => set('current_limit_a', v)}
              />
              <div className="flex flex-col gap-1 text-[12px] text-panel-400">
                <span>Soft start</span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={draft.soft_start}
                  data-testid="supply-soft-start"
                  disabled={locked}
                  onClick={() => set('soft_start', !draft.soft_start)}
                  className={`h-8 rounded-[4px] text-[13px] font-semibold cursor-pointer disabled:opacity-50 ${
                    draft.soft_start ? 'softkey text-emerald-300' : 'readout text-panel-400'
                  }`}
                >
                  {draft.soft_start ? `ON · ${draft.ramp_ms} ms ramp` : 'OFF'}
                </button>
              </div>
            </div>
            <label className="flex flex-col gap-1 text-[12px] text-panel-400">
              <span>
                Soft-start ramp <span className="text-panel-500">(1-20 ms)</span>: {draft.ramp_ms} ms
              </span>
              <input
                type="range"
                min={1}
                max={20}
                step={0.5}
                value={draft.ramp_ms}
                disabled={locked}
                data-testid="supply-ramp"
                onChange={(e) => set('ramp_ms', Number(e.target.value))}
              />
            </label>
            <div className="grid grid-cols-3 gap-3">
              <NumField
                label="Switch-on slew"
                unit="ms"
                value={draft.hard_ramp_ms}
                step={0.1}
                min={0.01}
                max={20}
                disabled={locked}
                onChange={(v) => set('hard_ramp_ms', v)}
              />
              <NumField
                label="Extra bulk"
                unit="µF"
                value={draft.bulk_cap_uf}
                step={10}
                min={0}
                max={100000}
                disabled={locked}
                onChange={(v) => set('bulk_cap_uf', v)}
              />
              <NumField
                label="Steady load"
                unit="A"
                value={draft.steady_load_a}
                step={0.05}
                min={0}
                max={10}
                disabled={locked}
                onChange={(v) => set('steady_load_a', v)}
              />
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold text-panel-100">Expected transients</span>
                <button
                  type="button"
                  disabled={locked}
                  onClick={() =>
                    set('expected_transients', [
                      ...draft.expected_transients,
                      { ...NEW_RULE, name: `Transient ${draft.expected_transients.length + 1}` },
                    ])
                  }
                  className="softkey h-7 px-2 rounded-[4px] text-[12px] text-panel-100 flex items-center gap-1 cursor-pointer disabled:opacity-50"
                >
                  <Plus className="h-3.5 w-3.5" /> Add rule
                </button>
              </div>
              {draft.expected_transients.length === 0 && (
                <p className="text-[12px] text-panel-500">
                  No rules: any current-limit stretch trips. Target is SUPPLY, a bay (P0) or a net name.
                </p>
              )}
              {draft.expected_transients.map((r, i) => (
                <div key={i} className="readout rounded-md p-2 space-y-2" data-testid="supply-rule">
                  <div className="grid grid-cols-12 gap-2">
                    <input
                      className={`${inputCls} col-span-6`}
                      aria-label="Rule name"
                      value={r.name}
                      disabled={locked}
                      onChange={(e) => setRule(i, { name: e.target.value })}
                    />
                    <input
                      className={`${inputCls} col-span-5`}
                      aria-label="Target"
                      title="SUPPLY, a bay ID (P0) or a net name"
                      value={r.target}
                      disabled={locked}
                      onChange={(e) => setRule(i, { target: e.target.value })}
                    />
                    <button
                      type="button"
                      aria-label={`Remove ${r.name}`}
                      disabled={locked}
                      onClick={() =>
                        set(
                          'expected_transients',
                          draft.expected_transients.filter((_, j) => j !== i),
                        )
                      }
                      className="h-8 col-span-1 flex items-center justify-center text-panel-400 hover:text-rose-300 cursor-pointer disabled:opacity-50"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <NumField
                      label="Max in limit"
                      unit="ms"
                      value={r.max_cc_ms}
                      step={0.1}
                      min={0}
                      max={1000}
                      disabled={locked}
                      onChange={(v) => setRule(i, { max_cc_ms: v })}
                    />
                    <NumField
                      label="Window from"
                      unit="ms"
                      value={r.window_start_ms}
                      step={0.5}
                      min={0}
                      max={10000}
                      disabled={locked}
                      onChange={(v) => setRule(i, { window_start_ms: v })}
                    />
                    <NumField
                      label="Window to"
                      unit="ms"
                      value={r.window_end_ms}
                      step={0.5}
                      min={0}
                      max={10000}
                      disabled={locked}
                      onChange={(v) => setRule(i, { window_end_ms: v })}
                    />
                  </div>
                </div>
              ))}
              {draft.expected_transients.length > 0 && (
                <p className="text-[11px] text-panel-500">Window times are measured from ENERGIZE.</p>
              )}
            </div>

            <div className="flex items-center justify-between gap-2 pt-1">
              <span className="text-[12px] text-panel-500">
                {locked ? 'De-energize to change the supply.' : dirty ? 'Unapplied changes.' : 'Applied.'}
              </span>
              <button
                type="button"
                data-testid="supply-apply"
                disabled={locked || !dirty || saving}
                onClick={apply}
                className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold flex items-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                Apply
              </button>
            </div>
          </div>
        </LockShield>

        {/* Last power-up */}
        <div className="bezel rounded-md border border-panel-800 p-3.5 space-y-3">
          <h3 className="text-[14px] font-semibold text-panel-100">Last power-up</h3>
          {pu ? (
            <>
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 text-[12px] font-mono" data-testid="supply-powerup">
                {[
                  ['Peak', `${pu.peak_a.toFixed(2)} A`],
                  ['Demand', `${pu.peak_demand_a.toFixed(2)} A`],
                  ['In limit', `${pu.cc_ms.toFixed(2)} ms`],
                  ['95 % at', pu.t_95pct_ms != null ? `${pu.t_95pct_ms.toFixed(2)} ms` : '-'],
                ].map(([k, v]) => (
                  <div key={k} className="readout rounded-md p-2">
                    <div className="text-panel-500">{k}</div>
                    <div className="text-panel-50 text-[14px]">{v}</div>
                  </div>
                ))}
              </div>
              <div className="text-[12px] text-panel-400 font-mono">
                {pu.supply_v} V · limit {pu.current_limit_a} A · {pu.soft_start ? `soft start ${pu.ramp_ms} ms` : `slew ${pu.ramp_ms} ms`} ·{' '}
                {pu.load_cap_uf} µF · bays{' '}
                {Object.entries(pu.bay_peak_a)
                  .map(([b, a]) => `${b} ${a.toFixed(2)} A`)
                  .join(', ')}
              </div>
              {pu.transient_warnings.map((w, i) => (
                <div key={`w${i}`} className="flex gap-2 text-[12px] text-amber-300" data-testid="supply-warning">
                  <AlertTriangle className="h-4 w-4 shrink-0" />
                  <span>{w.message}</span>
                </div>
              ))}
              {pu.trips.map((e, i) => (
                <div key={`e${i}`} className="flex gap-2 text-[12px] text-rose-300" data-testid="supply-trip">
                  <XCircle className="h-4 w-4 shrink-0" />
                  <span>{e.message}</span>
                </div>
              ))}
              <LinePlot
                title="Supply output at ENERGIZE"
                xLabel="Time after energize (ms)"
                yLabel="V / A"
                height={220}
                refLines={[{ y: pu.current_limit_a, label: 'Current limit', color: '#f5a524' }]}
                series={[
                  { id: 'v', label: 'Voltage (V)', color: '#38bdf8', xs: pu.waveform.t_ms, ys: pu.waveform.v },
                  { id: 'i', label: 'Current (A)', color: '#f59e0b', xs: pu.waveform.t_ms, ys: pu.waveform.i_a },
                ]}
              />
            </>
          ) : (
            <p className="text-[13px] text-panel-500">
              ENERGIZE a board with Power tiles on VIN_PWR to see the power-up current, time in limit and any warnings.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
