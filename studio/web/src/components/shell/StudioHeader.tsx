import type { ReactNode } from 'react'
import { Activity, FileDown, FileUp, FolderOpen, OctagonX, RotateCcw } from 'lucide-react'
import type { BackendMode, BoardStateSnapshot, PresetSummary } from '../../types/bench'
import { LockShield } from '../../lib/lock'
import { isCircuitLocked, systemStatus, type SystemStatus } from '../../lib/safety'
import { boardTitle } from '../../lib/benchTitle'

export type StudioView = 'design' | 'macro' | 'schematic' | 'floorplan' | 'instruments'

interface StudioHeaderProps {
  state: BoardStateSnapshot | null
  presets: PresetSummary[]
  linkUp: boolean
  view: StudioView
  onSelectView: (view: StudioView) => void
  onLoadPreset: (presetId: string) => void
  onReset: () => void
  onEstop: () => void
  onClearEstop: () => void
  busyAction: string | null
  onOpenProject: (file: File) => void
  onSaveProject: () => void | Promise<void>
  onImport: () => void
  /** Undo / Redo softkeys, shown just before Open. */
  historyControls?: ReactNode
  /** Name of the imported design, if any (drives the Design tab badge). */
  designName?: string | null
}

const PILL: Record<SystemStatus, { label: string; className: string }> = {
  UNKNOWN: {
    label: 'STATE UNKNOWN',
    className: 'text-safety-warn bg-panel-850 border-safety-warn border-dashed',
  },
  DE_ENERGIZED: {
    label: 'DE-ENERGIZED',
    className: 'text-panel-200 bg-panel-850 border-panel-600',
  },
  ERC_BLOCKED: {
    label: 'ERC BLOCKED',
    className: 'text-safety-warn bg-safety-warn-bg border-safety-warn',
  },
  ENERGIZED: {
    label: 'ENERGIZED — RAILS LIVE',
    className: 'text-safety-live bg-safety-live-bg border-safety-live',
  },
  ESTOP_LATCHED: {
    label: 'E-STOP LATCHED',
    className: 'text-white bg-safety-estop border-safety-estop-hi',
  },
}

const MODES: BackendMode[] = ['SIMULATED', 'HYBRID', 'HARDWARE']

const DOC_TABS: Array<{ id: StudioView; num: string; label: string; meta?: string }> = [
  { id: 'design', num: '0', label: 'Design' },
  { id: 'macro', num: '1', label: 'System Macro Sheet' },
  { id: 'schematic', num: '2', label: 'Sub-CCT Schematic' },
  { id: 'floorplan', num: '3', label: 'Floorplan' },
]

export function StudioHeader({
  state,
  presets,
  linkUp,
  view,
  onSelectView,
  onLoadPreset,
  onReset,
  onEstop,
  onClearEstop,
  busyAction,
  onOpenProject,
  onSaveProject,
  onImport,
  historyControls,
  designName = null,
}: StudioHeaderProps) {
  const status = systemStatus(state, linkUp)
  const locked = isCircuitLocked(state)
  const errors = state?.erc.errors.length ?? 0
  const pill = PILL[status]
  const mode = state?.backend_mode ?? 'SIMULATED'
  const title = boardTitle(state, presets)

  return (
    <header className="shrink-0 select-none z-30 border-b border-panel-975" data-testid="studio-header">
      <div className="bezel min-h-12 px-3 py-2 flex flex-wrap items-center gap-2.5">
        {/* E-STOP is always first and always enabled, whatever else is going on. */}
        <button
          type="button"
          id="estop-button"
          data-testid="estop-btn"
          onClick={onEstop}
          aria-label="Emergency stop (Shift+Escape)"
          title="Emergency rail kill (Shift+Esc works from anywhere)"
          className="h-9 pl-3 pr-2 rounded-[5px] border-2 border-safety-estop-hi bg-safety-estop text-white font-bold tracking-[0.08em] text-[15px] flex items-center gap-2 cursor-pointer shadow-[0_0_0_3px_rgb(196_36_43/0.25)] active:translate-y-px"
        >
          <OctagonX className="h-4 w-4" aria-hidden />
          E-STOP
          <kbd className="font-mono text-[11px] font-medium tracking-normal bg-black/25 rounded-[3px] px-1.5 py-0.5">⇧Esc</kbd>
        </button>

        <div
          data-testid="system-status-pill"
          role="status"
          aria-live="polite"
          className={`h-8 px-3 rounded-full border flex items-center gap-2 font-mono text-[12.5px] font-semibold tracking-[0.04em] whitespace-nowrap ${pill.className}`}
        >
          <span className="h-2 w-2 rounded-full bg-current" aria-hidden />
          {pill.label}
          {status === 'ERC_BLOCKED' && (
            <span className="font-medium">
              · {errors} ERROR{errors === 1 ? '' : 'S'}
            </span>
          )}
        </div>

        {status === 'ESTOP_LATCHED' && (
          <button
            type="button"
            data-testid="clear-estop-btn"
            onClick={onClearEstop}
            disabled={busyAction !== null}
            title={state?.estop_reason ?? undefined}
            className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-50 text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden />
            Reset to de-energized
          </button>
        )}

        <div
          aria-label={`Backend mode: ${mode}`}
          className="readout flex rounded-[4px] overflow-hidden font-mono text-[11px] font-semibold"
        >
          {MODES.map((m) => (
            <span key={m} className={`px-2 py-1.5 ${m === mode ? 'bg-signal-800 text-signal-100' : 'text-panel-500'}`}>
              {m}
            </span>
          ))}
        </div>

        <div data-testid="ws-link" className="flex items-center gap-1.5 font-mono text-[12px] text-panel-300 whitespace-nowrap">
          <span className={`lamp ${linkUp ? 'text-signal-400' : 'lamp-off'}`} aria-hidden />
          {linkUp ? '/ws/events' : 'link lost, retrying'}
        </div>

        {state?.sim_busy && (
          <div className="flex items-center gap-1.5 font-mono text-[12px] text-signal-300 whitespace-nowrap">
            <Activity className="h-3.5 w-3.5 animate-pulse" aria-hidden />
            {state.sim_active_job ?? 'simulating'}
          </div>
        )}

        <div className="flex-1 min-w-4" />

        <div
          data-testid="bench-title"
          title={title ?? 'Untitled bench'}
          className="hidden min-[1200px]:block font-mono text-[13px] text-panel-200 truncate max-w-[320px]"
        >
          {title ?? 'Untitled bench'}
        </div>

        {historyControls}

        <LockShield inline what="open a project">
          <label
            title={locked ? 'Locked while energized' : 'Open a *.tessera.json project'}
            className={`softkey h-8 px-2.5 rounded-md border border-panel-975 text-panel-100 text-[13px] flex items-center gap-1.5 ${
              locked || busyAction !== null ? 'opacity-40 cursor-not-allowed' : 'cursor-pointer'
            }`}
          >
            <FolderOpen className="h-3.5 w-3.5" aria-hidden />
            Open
            <input
              type="file"
              accept=".json,.tessera.json"
              className="sr-only"
              data-testid="open-project"
              disabled={locked || busyAction !== null}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) onOpenProject(f)
                e.target.value = ''
              }}
            />
          </label>
        </LockShield>
        <button
          type="button"
          onClick={onSaveProject}
          disabled={!state}
          data-testid="save-project"
          className="softkey h-8 px-2.5 rounded-md border border-panel-975 text-panel-100 text-[13px] flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
        >
          <FileDown className="h-3.5 w-3.5" aria-hidden />
          Save
        </button>
        <button
          type="button"
          onClick={onImport}
          data-testid="import-btn"
          className="softkey h-8 px-2.5 rounded-md border border-panel-975 text-panel-100 text-[13px] flex items-center gap-1.5 cursor-pointer"
        >
          <FileUp className="h-3.5 w-3.5" aria-hidden />
          Import…
        </button>

        <LockShield inline what="load a lab preset">
          <select
            aria-label="Load a lab preset"
            data-testid="preset-select"
            value=""
            disabled={locked || busyAction !== null}
            onChange={(e) => {
              if (e.target.value) onLoadPreset(e.target.value)
            }}
            title={locked ? 'Locked while energized' : undefined}
            className="softkey h-8 border border-panel-975 text-panel-100 text-[13px] rounded-md pl-2 pr-1 max-w-[240px] focus:outline-none disabled:opacity-50 cursor-pointer"
          >
            <option value="">Lab presets…</option>
            {presets.map((p) => (
              <option key={p.id} value={p.id}>
                {p.has_intentional_fault ? '⚠ ' : ''}
                {p.name}
              </option>
            ))}
          </select>
        </LockShield>

        <LockShield inline what="clear the board">
          <button
            type="button"
            onClick={onReset}
            disabled={locked || busyAction !== null}
            title={locked ? 'Locked while energized' : 'Clear the board'}
            aria-label="Clear the board"
            className="softkey h-8 w-8 rounded-md border border-panel-975 text-panel-300 hover:text-panel-50 flex items-center justify-center disabled:opacity-40 cursor-pointer"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden />
          </button>
        </LockShield>
      </div>

      <div aria-label="Documents" className="bg-panel-950 px-3 pt-1 flex flex-wrap items-end gap-0.5" role="tablist">
        {DOC_TABS.map((t) => (
          <DocTab
            key={t.id}
            active={view === t.id}
            onClick={() => onSelectView(t.id)}
            num={t.num}
            meta={t.id === 'design' ? (designName ? 'imported' : 'none') : t.meta}
          >
            {t.label}
          </DocTab>
        ))}
        <div className="flex-1" />
        <DocTab active={view === 'instruments'} onClick={() => onSelectView('instruments')}>
          <Activity className="h-3.5 w-3.5" aria-hidden />
          Instruments
        </DocTab>
      </div>
    </header>
  )
}

function DocTab({
  active,
  onClick,
  num,
  meta,
  children,
}: {
  active: boolean
  onClick: () => void
  num?: string
  meta?: string
  children: ReactNode
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={`h-9 px-4 rounded-t-[5px] border border-b-0 text-[14px] font-semibold flex items-center gap-2 cursor-pointer whitespace-nowrap ${
        active ? 'bg-panel-900 border-panel-700 text-panel-50' : 'border-transparent text-panel-400 hover:text-panel-100'
      }`}
    >
      {num && <span className={`font-mono text-[11px] ${active ? 'text-signal-400' : 'text-panel-500'}`}>{num}</span>}
      {children}
      {meta && <span className="font-mono text-[11px] font-normal text-panel-500">{meta}</span>}
    </button>
  )
}
