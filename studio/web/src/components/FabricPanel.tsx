/**
 * Fabric settings above the net list: parallel-path stacking, the board's switch-resistance
 * calibration, and a from-scratch re-route. Lessons from Jumperless and PSoC/FPAA routing
 * (docs/research/): stack spare lanes for DC feeds, keep routes sticky, route with the board's
 * own measured numbers.
 */
import { useRef } from 'react'
import { Layers, Gauge, RotateCcw, Upload } from 'lucide-react'
import { benchApi } from '../api/client'
import type { BoardStateSnapshot, CalibrationTable, StackPreset } from '../types/bench'

export const STACK_PRESETS: Array<{ id: Exclude<StackPreset, 'custom'>; label: string; hint: string }> = [
  { id: 'off', label: 'Off', hint: 'One path per net.' },
  {
    id: 'dc',
    label: 'Rails + DC feeds',
    hint: 'Rails and ground returns get 3 paths, DC feeds 2, signals 1. A stacked lane halves R but adds its whole capacitance, so signals stay single.',
  },
  {
    id: 'all',
    label: 'All analog (Jumperless)',
    hint: 'Every analog signal gets 2 paths when lanes are free. Watch fast or high-impedance nodes: each extra lane adds ~45-200 pF.',
  },
]

interface FabricPanelProps {
  state: BoardStateSnapshot
  onAction: (label: string, fn: () => Promise<void>) => void
}

export function FabricPanel({ state, onAction }: FabricPanelProps) {
  const fileRef = useRef<HTMLInputElement>(null)
  const policy = state.stack_policy
  const cal = state.calibration
  const locked = state.power_enabled
  const routing = state.routing
  const stacked = (routing?.allocations ?? []).filter((a) => (a.paths ?? 1) > 1)
  const spare = routing?.spare_lanes ?? {}
  const moved = routing?.moved_nets ?? []
  const measured = cal && cal.source !== 'datasheet'
  const presetHint = STACK_PRESETS.find((p) => p.id === policy?.preset)?.hint

  const loadFile = (f: File) =>
    onAction('load calibration', async () => {
      const text = await f.text()
      let table: CalibrationTable
      try {
        table = JSON.parse(text) as CalibrationTable
      } catch {
        throw new Error(`Calibration table refused: ${f.name} is not JSON.`)
      }
      await benchApi.setCalibration(table)
    })

  return (
    <div data-testid="fabric-panel" className="bezel rounded-md border border-panel-800 p-2.5 space-y-2 text-[11px]">
      <div className="flex items-center gap-1.5 text-[12px] font-semibold text-panel-100">
        <Layers className="h-3.5 w-3.5 text-signal-400" aria-hidden />
        Path stacking
        <select
          aria-label="Path stacking"
          disabled={locked || !policy}
          value={policy?.preset ?? 'dc'}
          onChange={(e) => {
            const preset = e.target.value as StackPreset
            onAction(`path stacking ${preset}`, async () => {
              await benchApi.setStackPolicy({ preset })
            })
          }}
          className="ml-auto h-6 rounded border border-panel-700 bg-panel-850 px-1 text-[11px] text-panel-100"
        >
          {STACK_PRESETS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
          {policy?.preset === 'custom' && <option value="custom">Custom</option>}
        </select>
      </div>
      {presetHint && <p className="text-panel-400 leading-snug">{presetHint}</p>}
      <div className="font-mono text-panel-300" data-testid="fabric-stack-summary">
        {stacked.length > 0
          ? `${stacked.length} net(s) on parallel paths: ${stacked.map((a) => `${a.net_name}×${a.paths}`).join(', ')}`
          : 'No net is stacked.'}
        {Object.keys(spare).length > 0 && (
          <span className="block text-panel-500">
            Spare lanes:{' '}
            {Object.entries(spare)
              .map(([k, v]) => `${k} ${v}`)
              .join(' · ')}
          </span>
        )}
        {moved.length > 0 && <span className="block text-amber-300">Moved to another lane on the last route: {moved.join(', ')}</span>}
      </div>

      <div className="flex items-center gap-1.5 pt-1 border-t border-panel-800 text-[12px] font-semibold text-panel-100">
        <Gauge className="h-3.5 w-3.5 text-signal-400" aria-hidden />
        Switch resistance
        <span
          data-testid="calibration-badge"
          className={`ml-auto rounded px-1.5 py-0.5 font-mono text-[11px] ${
            measured ? 'bg-emerald-900/60 text-emerald-200' : 'bg-panel-800 text-panel-300'
          }`}
          title={
            measured
              ? `Measured ${cal?.measured_at ?? ''}`
              : 'Datasheet values until this board is measured (#14 fabric self-test, #15 calibration)'
          }
        >
          {measured ? `Measured · ${cal?.board_serial}` : 'Datasheet'}
        </span>
      </div>
      {measured && cal && (
        <p className="font-mono text-panel-400">
          {cal.switches} switch model(s), {cal.lanes} lane(s), {cal.hops} crosspoint(s) measured
        </p>
      )}
      {cal?.load_error && <p className="text-amber-300">Stored table ignored: {cal.load_error}</p>}
      <div className="flex flex-wrap gap-1.5">
        <input
          ref={fileRef}
          type="file"
          accept="application/json,.json"
          className="hidden"
          data-testid="calibration-file"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) loadFile(f)
            e.target.value = ''
          }}
        />
        <button
          type="button"
          disabled={locked}
          onClick={() => fileRef.current?.click()}
          className="h-6 px-2 rounded border border-panel-700 bg-panel-800 text-panel-200 flex items-center gap-1 cursor-pointer disabled:opacity-50"
        >
          <Upload className="h-3 w-3" aria-hidden /> Load calibration…
        </button>
        {measured && (
          <button
            type="button"
            disabled={locked}
            onClick={() => onAction('use datasheet switch resistance', async () => void (await benchApi.resetCalibration()))}
            className="h-6 px-2 rounded border border-panel-700 bg-panel-800 text-panel-200 cursor-pointer disabled:opacity-50"
          >
            Use datasheet
          </button>
        )}
        <button
          type="button"
          disabled={locked || !state.nets.length}
          title="Routes are sticky: nets keep their lanes. This routes every net from scratch."
          onClick={() => onAction('route from scratch', async () => void (await benchApi.routeAll(true)))}
          className="h-6 px-2 rounded border border-panel-700 bg-panel-800 text-panel-200 flex items-center gap-1 cursor-pointer disabled:opacity-50"
        >
          <RotateCcw className="h-3 w-3" aria-hidden /> Re-route from scratch
        </button>
      </div>
    </div>
  )
}

/** Per-net parallel paths: Auto (policy) or a fixed 1-3. */
export function NetPathsSelect({
  state,
  net,
  onAction,
}: {
  state: BoardStateSnapshot
  net: { name: string; stack?: number | null }
  onAction: (label: string, fn: () => Promise<void>) => void
}) {
  return (
    <select
      aria-label={`Parallel paths for ${net.name}`}
      disabled={state.power_enabled}
      value={net.stack == null ? 'auto' : String(net.stack)}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => {
        const v = e.target.value
        const paths = v === 'auto' ? null : Number(v)
        onAction(`paths ${net.name}`, async () => {
          await benchApi.setNetStack(net.name, paths)
        })
      }}
      className="h-5 rounded border border-panel-700 bg-panel-850 px-0.5 text-[11px] font-mono text-panel-200"
    >
      <option value="auto">Auto</option>
      <option value="1">1 path</option>
      <option value="2">2 paths</option>
      <option value="3">3 paths</option>
    </select>
  )
}
