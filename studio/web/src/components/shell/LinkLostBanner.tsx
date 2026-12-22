import { Unplug } from 'lucide-react'
import type { BoardStateSnapshot } from '../../types/bench'
import { systemStatus, type SystemStatus } from '../../lib/safety'

const LAST_SEEN: Record<SystemStatus, string> = {
  UNKNOWN: 'unknown',
  ESTOP_LATCHED: 'E-STOP latched',
  ENERGIZED: 'energized',
  ERC_BLOCKED: 'de-energized',
  DE_ENERGIZED: 'de-energized',
}

/** Shown from the moment the daemon stops answering until it sends its state again. */
export function LinkLostBanner({ state, since }: { state: BoardStateSnapshot; since: Date }) {
  const simulated = state.backend_mode === 'SIMULATED'
  return (
    <div
      role="alert"
      data-testid="link-lost-banner"
      className="shrink-0 bg-safety-warn-bg border-b border-safety-warn px-4 py-2 text-[13px] text-panel-100 flex items-start gap-2"
    >
      <Unplug className="h-4 w-4 text-safety-warn shrink-0 mt-0.5" aria-hidden />
      <p>
        <strong className="font-semibold text-safety-warn">Studio lost its link to the bench at {since.toLocaleTimeString()}.</strong> Last
        seen: {LAST_SEEN[systemStatus(state, true)]}. What is on screen may be out of date. Reconnecting…{' '}
        {simulated
          ? 'This is a simulated bench, so nothing real is powered.'
          : 'The bench may still be powered: press E-STOP, and if it is not confirmed, switch the bench supply off by hand.'}
      </p>
    </div>
  )
}
