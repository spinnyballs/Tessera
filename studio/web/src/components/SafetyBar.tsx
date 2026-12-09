import { useEffect } from 'react'
import type React from 'react'
import {
  Activity,
  CircuitBoard,
  OctagonX,
  Power,
  PowerOff,
  RotateCcw,
  Route,
} from 'lucide-react'
import type { BoardStateSnapshot, PresetSummary } from '../types/bench'

interface SafetyBarProps {
  state: BoardStateSnapshot | null
  presets: PresetSummary[]
  wsConnected: boolean
  activeView: 'board' | 'instruments'
  onSelectView: (view: 'board' | 'instruments') => void
  onLoadPreset: (presetId: string) => void
  onRoute: () => void
  onEnergize: () => void
  onDeEnergize: () => void
  onEstop: () => void
  onClearEstop: () => void
  onReset: () => void
  busyAction: string | null
}

export function SafetyBar({
  state,
  presets,
  wsConnected,
  activeView,
  onSelectView,
  onLoadPreset,
  onRoute,
  onEnergize,
  onDeEnergize,
  onEstop,
  onClearEstop,
  onReset,
  busyAction,
}: SafetyBarProps) {
  // Global Shift+Escape hardware E-STOP hotkey
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.shiftKey && e.key === 'Escape') {
        e.preventDefault()
        onEstop()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onEstop])

  const energized = state?.power_enabled ?? false
  const estopLatched = state?.estop_latched ?? false
  const ercErrors = state?.erc.errors.length ?? 0
  const ercWarnings = state?.erc.warnings.length ?? 0

  let statusLabel = 'DE-ENERGIZED'
  let statusDetail = 'Safe to rewire'
  let statusTone = 'text-panel-200'
  let lampTone = 'lamp-off'
  if (estopLatched) {
    statusLabel = 'E-STOP LATCHED'
    statusDetail = 'Rails killed'
    statusTone = 'text-red-400'
    lampTone = 'text-red-500 animate-pulse'
  } else if (energized) {
    statusLabel = 'RAILS LIVE'
    statusDetail = 'Board energized'
    statusTone = 'text-emerald-300'
    lampTone = 'text-emerald-400'
  } else if (ercErrors > 0) {
    statusLabel = `ERC BLOCKED ${String(ercErrors).padStart(2, '0')}`
    statusDetail = ercErrors === 1 ? '1 blocking error' : `${ercErrors} blocking errors`
    statusTone = 'text-amber-300'
    lampTone = 'text-amber-400'
  } else if (ercWarnings > 0) {
    statusDetail = ercWarnings === 1 ? '1 warning' : `${ercWarnings} warnings`
  }

  const viewButton = (view: 'board' | 'instruments', label: string, icon: React.ReactNode) => (
    <button
      type="button"
      onClick={() => onSelectView(view)}
      aria-pressed={activeView === view}
      className={`relative h-7 px-3 rounded-[5px] text-[13px] font-medium whitespace-nowrap flex items-center gap-1.5 cursor-pointer transition-colors ${
        activeView === view
          ? 'softkey text-panel-50'
          : 'text-panel-400 hover:text-panel-100'
      }`}
    >
      {icon}
      {label}
      {activeView === view && (
        <span className="absolute left-2.5 right-2.5 -bottom-[3px] h-[2px] rounded-full bg-signal-400 shadow-[0_0_6px_var(--color-signal-400)]" />
      )}
    </button>
  )

  return (
    <header className="bezel h-14 shrink-0 border-b border-panel-975 px-3 flex items-center justify-between gap-3 select-none z-30">
      {/* Left: brand, link state, view switcher, safety readout */}
      <div className="flex items-center gap-3 min-w-0">
        <div className="flex items-center gap-2.5 shrink-0 pr-1">
          <TesseraMark />
          <div className="leading-none hidden xl:block whitespace-nowrap">
            <div className="text-[17px] font-semibold tracking-[0.01em] text-panel-50">
              Tessera Studio
            </div>
            <div className="mt-1 text-[11px] text-panel-400 flex items-center gap-1.5">
              <span
                className={`lamp ${wsConnected ? 'text-emerald-400' : 'text-rose-500'}`}
                aria-hidden
              />
              <span>
                {(state?.backend_mode ?? 'SIMULATED') === 'SIMULATED' ? 'Simulated bench' : 'Hardware bench'}
                {wsConnected ? '' : ', link lost'}
              </span>
            </div>
          </div>
        </div>

        <nav
          aria-label="Workspace"
          className="readout flex items-center gap-0.5 rounded-md p-[3px] shrink-0"
        >
          {viewButton('board', 'Board', <CircuitBoard className="h-3.5 w-3.5" />)}
          {viewButton(
            'instruments',
            'Instruments',
            <>
              <Activity className="h-3.5 w-3.5" />
              {state?.sim_busy && <span className="lamp text-signal-400 animate-pulse" />}
            </>,
          )}
        </nav>

        <div
          data-testid="system-status-pill"
          role="status"
          title={statusDetail}
          className="readout h-9 rounded-md pl-2.5 pr-3 flex items-center gap-2.5 whitespace-nowrap"
        >
          <span className={`lamp ${lampTone}`} aria-hidden />
          <div className="leading-none">
            <div className={`font-mono text-[12px] font-semibold tracking-[0.06em] ${statusTone}`}>
              {statusLabel}
            </div>
            <div className="mt-[3px] text-[10.5px] text-panel-500 hidden lg:block">{statusDetail}</div>
          </div>
        </div>
      </div>

      {/* Right: scenario, route, power, reset, E-STOP */}
      <div className="flex items-center gap-2">
        <select
          aria-label="Load preset scenario"
          data-testid="preset-select"
          value={state?.active_preset ?? ''}
          disabled={energized || busyAction !== null}
          onChange={(e) => {
            if (e.target.value) onLoadPreset(e.target.value)
          }}
          className="softkey h-8 border border-panel-975 text-panel-100 text-[13px] rounded-md pl-2 pr-1 max-w-[280px] focus:outline-none disabled:opacity-50 cursor-pointer"
        >
          <option value="">Load a scenario…</option>
          {presets.map((p) => (
            <option key={p.id} value={p.id}>
              {p.has_intentional_fault ? '⚠ ' : ''}
              {p.name}
            </option>
          ))}
        </select>

        <button
          type="button"
          onClick={onRoute}
          disabled={energized || busyAction !== null}
          title="Run the AutoRouter across all nets"
          className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-100 text-[13px] font-medium flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
        >
          <Route className="h-3.5 w-3.5 text-signal-400" />
          <span className="hidden lg:inline">Route</span>
        </button>

        <button
          type="button"
          onClick={onReset}
          disabled={busyAction !== null}
          title="Clear the board"
          aria-label="Clear the board"
          className="softkey h-8 w-8 rounded-md border border-panel-975 text-panel-300 hover:text-panel-50 flex items-center justify-center disabled:opacity-40 cursor-pointer"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>

        <div className="w-px h-7 bg-panel-975 shadow-[1px_0_0_rgb(255_255_255/0.05)] mx-1" aria-hidden />

        {estopLatched ? (
          <button
            type="button"
            data-testid="clear-estop-btn"
            onClick={onClearEstop}
            className="h-8 px-3 rounded-md bg-amber-500 hover:bg-amber-400 text-panel-975 text-[13px] font-semibold whitespace-nowrap flex items-center gap-1.5 cursor-pointer shadow-[inset_0_1px_0_rgb(255_255_255/0.3)]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Clear E-STOP
          </button>
        ) : energized ? (
          <button
            type="button"
            data-testid="de-energize-btn"
            onClick={onDeEnergize}
            disabled={busyAction !== null}
            className="softkey h-8 pl-2.5 pr-3 rounded-md border border-emerald-500/60 text-emerald-200 text-[13px] font-semibold whitespace-nowrap flex items-center gap-2 cursor-pointer disabled:opacity-40"
          >
            <span className="lamp text-emerald-400" aria-hidden />
            <PowerOff className="h-3.5 w-3.5" />
            De-energize
          </button>
        ) : (
          <button
            type="button"
            data-testid="energize-btn"
            onClick={onEnergize}
            disabled={busyAction !== null}
            title={ercErrors > 0 ? 'ERC errors will block energizing' : 'Apply rail voltages to seated tiles'}
            className="softkey h-8 pl-2.5 pr-3 rounded-md border border-panel-975 text-panel-50 text-[13px] font-semibold whitespace-nowrap flex items-center gap-2 cursor-pointer disabled:opacity-40"
          >
            <span className="lamp lamp-off" aria-hidden />
            <Power className="h-3.5 w-3.5 text-emerald-400" />
            Energize
          </button>
        )}

        {/* E-STOP: red mushroom head on a yellow collar, as on the bench. */}
        <button
          type="button"
          data-testid="estop-btn"
          onClick={onEstop}
          title="Emergency rail kill (Shift+Esc)"
          className="group ml-1 h-10 pl-1 pr-3 rounded-full bg-yellow-400 flex items-center gap-2 cursor-pointer shadow-[inset_0_-2px_0_rgb(0_0_0/0.25),0_1px_3px_rgb(0_0_0/0.6)] focus-visible:outline-offset-2"
        >
          <span className="h-8 w-8 rounded-full bg-[radial-gradient(circle_at_35%_30%,#ff6b5e,#d4231a_55%,#8f120c)] shadow-[0_2px_3px_rgb(0_0_0/0.45)] flex items-center justify-center group-active:scale-95 transition-transform">
            <OctagonX className="h-4 w-4 text-white/90" />
          </span>
          <span className="text-[13px] font-bold tracking-[0.04em] text-panel-975 whitespace-nowrap">
            E-STOP
          </span>
        </button>
      </div>
    </header>
  )
}

/** Logo: four seated tiles, one per zone colour, on a baseboard. */
function TesseraMark() {
  return (
    <svg viewBox="0 0 32 32" className="h-8 w-8 shrink-0" aria-hidden>
      <rect x="0.5" y="0.5" width="31" height="31" rx="6" fill="#0a0c0a" stroke="#2a2d28" />
      <rect x="6" y="6" width="9" height="9" rx="1.5" fill="#4fb3da" />
      <rect x="17" y="6" width="9" height="9" rx="1.5" fill="#f59e0b" />
      <rect x="6" y="17" width="9" height="9" rx="1.5" fill="#f43f5e" />
      <rect x="17" y="17" width="9" height="9" rx="1.5" fill="#3b3e38" />
    </svg>
  )
}
