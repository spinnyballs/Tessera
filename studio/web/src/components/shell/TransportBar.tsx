import { Activity, Check, Lock, Power, PowerOff, Route, X } from 'lucide-react'
import type { BoardStateSnapshot } from '../../types/bench'
import { SimJobProgress } from './SimJobProgress'
import { LockShield } from '../../lib/lock'
import { bringUpSteps, energizeBlockReason, isCircuitLocked, type StepState } from '../../lib/safety'

interface TransportBarProps {
  state: BoardStateSnapshot | null
  linkUp: boolean
  busyAction: string | null
  onRoute: () => void
  onEnergize: () => void
  /** Energize was pressed while something blocks it: explain what and how to fix it. */
  onEnergizeBlocked?: (reason: string) => void
  onDeEnergize: () => void
  onRunAudit: () => void
  auditRunning: boolean
  /** Stop the running ngspice job (simulate as-is, Δ audit by Sub-CCT, recombine). */
  onCancelSim?: (jobId: string) => void
}

const STEP_STYLE: Record<StepState, string> = {
  done: 'border-safety-live/50 text-safety-live',
  active: 'border-panel-500 text-panel-100',
  blocked: 'border-safety-warn text-safety-warn bg-safety-warn-bg',
  locked: 'border-panel-800 text-panel-500',
}

function StepIcon({ state }: { state: StepState }) {
  if (state === 'done') return <Check className="h-3.5 w-3.5" aria-hidden />
  if (state === 'blocked') return <X className="h-3.5 w-3.5" aria-hidden />
  if (state === 'locked') return <Lock className="h-3 w-3" aria-hidden />
  return <span className="h-2 w-2 rounded-full border border-current" aria-hidden />
}

/** Bottom transport: the bring-up sequence plus the controls that advance it. */
export function TransportBar({
  state,
  linkUp,
  busyAction,
  onRoute,
  onEnergize,
  onEnergizeBlocked,
  onDeEnergize,
  onRunAudit,
  auditRunning,
  onCancelSim,
}: TransportBarProps) {
  const steps = bringUpSteps(state, linkUp)
  const live = state?.power_enabled ?? false
  const blockReason = energizeBlockReason(state, linkUp)
  const busy = busyAction !== null
  const locked = isCircuitLocked(state)

  return (
    <div
      id="transport-bar"
      tabIndex={-1}
      role="region"
      aria-label="Route, energize and run"
      data-testid="transport-bar"
      className="bezel shrink-0 border-t border-panel-975 px-3 py-2 flex flex-wrap items-center gap-2.5"
    >
      <ol aria-label="Bring-up steps" className="flex flex-wrap items-center gap-1 font-mono text-[12px]">
        {steps.map((s) => (
          <li
            key={s.id}
            data-testid={`step-${s.id}`}
            data-state={s.state}
            className={`h-8 px-2.5 rounded-[4px] border flex items-center gap-1.5 whitespace-nowrap ${STEP_STYLE[s.state]}`}
          >
            <StepIcon state={s.state} />
            {s.label}
            {s.detail && <span className="opacity-80">· {s.detail}</span>}
            <span className="sr-only">({s.state})</span>
          </li>
        ))}
      </ol>

      <div className="flex-1 min-w-2" />

      <LockShield inline what="route the board">
        <button
          type="button"
          onClick={onRoute}
          disabled={locked || busy}
          title={locked ? 'Locked while energized or E-STOP latched' : 'Run the AutoRouter across all nets'}
          className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-100 text-[13px] font-medium flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
        >
          <Route className="h-3.5 w-3.5 text-signal-400" aria-hidden />
          Route all
        </button>
      </LockShield>

      <button
        type="button"
        onClick={onRunAudit}
        disabled={auditRunning}
        data-testid="transport-run-audit"
        className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-100 text-[13px] font-medium flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
      >
        <Activity className="h-3.5 w-3.5 text-signal-400" aria-hidden />
        {auditRunning ? 'Running Δ audit…' : 'Run bench Δ audit'}
      </button>

      {live ? (
        <button
          type="button"
          data-testid="de-energize-btn"
          onClick={onDeEnergize}
          disabled={busy}
          className="softkey h-8 px-3 rounded-md border border-panel-300 text-panel-50 text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
        >
          <PowerOff className="h-3.5 w-3.5" aria-hidden />
          De-energize
        </button>
      ) : (
        <button
          type="button"
          data-testid="energize-btn"
          onClick={() => {
            if (blockReason === null) onEnergize()
            else onEnergizeBlocked?.(blockReason)
          }}
          // A blocked Energize stays clickable when it can explain itself, so the click says why.
          disabled={busy || (blockReason !== null && !onEnergizeBlocked)}
          aria-disabled={blockReason !== null || undefined}
          title={blockReason ? `${blockReason}. Click for details.` : 'Apply rail voltages to seated tiles'}
          className={`softkey h-8 px-3 rounded-md border text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:border-panel-975 disabled:text-panel-300 disabled:cursor-not-allowed ${
            blockReason !== null ? 'border-panel-975 text-panel-300 opacity-70' : 'border-safety-live/70 text-safety-live'
          }`}
        >
          <Power className="h-3.5 w-3.5" aria-hidden />
          Energize
          {blockReason && state && !state.power_enabled && (
            <span className="font-mono text-[11px] font-normal text-safety-warn">{blockReason}</span>
          )}
        </button>
      )}

      {state?.sim_job && onCancelSim ? (
        <SimJobProgress job={state.sim_job} onCancel={onCancelSim} />
      ) : (
        state?.sim_busy && (
          <span className="font-mono text-[11px] text-panel-300 border-l border-panel-800 pl-2.5 whitespace-nowrap">
            {state.sim_active_job ?? 'simulation'} running
          </span>
        )
      )}
    </div>
  )
}
