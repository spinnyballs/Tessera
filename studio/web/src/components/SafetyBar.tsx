import { useEffect } from 'react'
import {
  Activity,
  AlertOctagon,
  Cpu,
  OctagonX,
  Power,
  PowerOff,
  RotateCcw,
  Route,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  WifiOff,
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

  let statusLabel = 'DE-ENERGIZED (SAFE)'
  let statusClass = 'bg-slate-800/90 text-slate-200 border-slate-700'
  if (estopLatched) {
    statusLabel = 'E-STOP LATCHED'
    statusClass = 'bg-red-950/90 text-red-200 border-red-500 animate-pulse'
  } else if (energized) {
    statusLabel = 'ENERGIZED — RAILS LIVE'
    statusClass = 'bg-emerald-950/90 text-emerald-300 border-emerald-500 shadow-[0_0_12px_rgba(16,185,129,0.35)]'
  } else if (ercErrors > 0) {
    statusLabel = `ERC BLOCKED (${ercErrors} ERR)`
    statusClass = 'bg-amber-950/90 text-amber-300 border-amber-500/80'
  }

  return (
    <header className="min-h-14 py-1.5 shrink-0 border-b border-slate-800 bg-[#0d1322] px-3 flex items-center justify-between gap-2 select-none z-30">
      {/* Left: Brand, Mode & View Switcher */}
      <div className="flex items-center gap-2.5 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <div className="h-8 w-8 rounded-lg bg-gradient-to-br from-cyan-500 to-blue-600 flex items-center justify-center shadow-md shadow-cyan-900/40 shrink-0">
            <Cpu className="h-4 w-4 text-white" />
          </div>
          <div className="leading-tight hidden xl:block whitespace-nowrap">
            <div className="text-sm font-bold tracking-tight text-slate-100">
              TESSERA <span className="text-cyan-400 font-semibold">STUDIO v0</span>
            </div>
            <div className="text-[10px] font-mono text-slate-400 flex items-center gap-1.5">
              <span>{state?.backend_mode ?? 'SIMULATED'} BACKEND</span>
              <span className="inline-flex items-center gap-1">
                {wsConnected ? (
                  <Wifi className="h-3 w-3 text-emerald-400" />
                ) : (
                  <WifiOff className="h-3 w-3 text-rose-400" />
                )}
              </span>
            </div>
          </div>
        </div>

        {/* Workspace Navigation Tabs */}
        <nav className="flex items-center bg-slate-900/90 border border-slate-800 rounded-lg p-0.5 shrink-0">
          <button
            type="button"
            onClick={() => onSelectView('board')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
              activeView === 'board'
                ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            8-Bay Board Canvas
          </button>
          <button
            type="button"
            onClick={() => onSelectView('instruments')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap transition-colors flex items-center gap-1.5 cursor-pointer ${
              activeView === 'instruments'
                ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            Virtual Instrument Rack
            {state?.sim_busy && (
              <span className="h-2 w-2 rounded-full bg-cyan-400 animate-ping" />
            )}
          </button>
        </nav>

        {/* System Status Pill */}
        <div
          data-testid="system-status-pill"
          className={`px-2.5 py-1 rounded-md border text-[11px] font-mono font-semibold flex items-center gap-1.5 whitespace-nowrap ${statusClass}`}
        >
          {estopLatched ? (
            <AlertOctagon className="h-3.5 w-3.5" />
          ) : energized ? (
            <ShieldCheck className="h-3.5 w-3.5" />
          ) : ercErrors > 0 ? (
            <ShieldAlert className="h-3.5 w-3.5" />
          ) : (
            <ShieldCheck className="h-3.5 w-3.5 text-slate-400" />
          )}
          <span>{statusLabel}</span>
          {!energized && ercErrors === 0 && ercWarnings > 0 && (
            <span className="text-amber-300">({ercWarnings}W)</span>
          )}
        </div>
      </div>

      {/* Right: Presets, Route, Energize/De-Energize, Reset & E-STOP */}
      <div className="flex items-center gap-2">
        <select
          aria-label="Load Preset"
          data-testid="preset-select"
          value={state?.active_preset ?? ''}
          disabled={energized || busyAction !== null}
          onChange={(e) => {
            if (e.target.value) onLoadPreset(e.target.value)
          }}
          className="bg-slate-900 border border-slate-700 text-slate-200 text-xs rounded-md px-2 py-1.5 max-w-[210px] focus:outline-none focus:border-cyan-500 disabled:opacity-50"
        >
          <option value="">Load Preset Scenario...</option>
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
          title="Run AutoRouter across all nets"
          className="px-2.5 py-1.5 rounded-md border border-slate-700 bg-slate-800/80 hover:bg-slate-700/80 text-slate-200 text-xs font-medium flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
        >
          <Route className="h-3.5 w-3.5 text-cyan-400" />
          <span className="hidden lg:inline">Route</span>
        </button>

        {estopLatched ? (
          <button
            type="button"
            data-testid="clear-estop-btn"
            onClick={onClearEstop}
            className="px-3 py-1.5 rounded-md bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold whitespace-nowrap flex items-center gap-1.5 cursor-pointer"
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
            className="px-3 py-1.5 rounded-md bg-amber-600 hover:bg-amber-500 text-white text-xs font-bold whitespace-nowrap flex items-center gap-1.5 cursor-pointer"
          >
            <PowerOff className="h-3.5 w-3.5" />
            DE-ENERGIZE
          </button>
        ) : (
          <button
            type="button"
            data-testid="energize-btn"
            onClick={onEnergize}
            disabled={busyAction !== null}
            className="px-3 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold whitespace-nowrap flex items-center gap-1.5 shadow-sm shadow-emerald-900/50 cursor-pointer"
          >
            <Power className="h-3.5 w-3.5" />
            ENERGIZE
          </button>
        )}

        <button
          type="button"
          onClick={onReset}
          disabled={busyAction !== null}
          title="Clear board"
          className="p-1.5 rounded-md border border-slate-700 bg-slate-800/70 hover:bg-slate-700 text-slate-300 cursor-pointer"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          data-testid="estop-btn"
          onClick={onEstop}
          title="Emergency Rail Kill (Shift+Esc)"
          className="px-3 py-1.5 rounded-md bg-red-600 hover:bg-red-500 active:scale-95 text-white text-xs font-black tracking-wider whitespace-nowrap flex items-center gap-1.5 border border-red-400 shadow-lg shadow-red-950/70 cursor-pointer"
        >
          <OctagonX className="h-4 w-4" />
          E-STOP
        </button>
      </div>
    </header>
  )
}
