/**
 * The circuit lock (rails live or E-STOP latched) as context, so any control can say *why* it is
 * locked instead of silently ignoring clicks. A locked control stays disabled; `LockShield` lays
 * a transparent button over it that opens the "blocked" dialog with a De-energize fix.
 */
import { createContext, useContext, type ReactNode } from 'react'
import { Lock } from 'lucide-react'
import type { IssueRefs } from './issues'

export interface LockApi {
  locked: boolean
  /** Short reason for tooltips, e.g. "Locked while energized". */
  reason: string
  /** Explain why `attempted` is refused right now (opens the blocked-action dialog). */
  block: (attempted: string, refs?: Partial<IssueRefs>) => void
}

const LockContext = createContext<LockApi>({ locked: false, reason: '', block: () => undefined })

export function LockProvider({ value, children }: { value: LockApi; children: ReactNode }) {
  return <LockContext.Provider value={value}>{children}</LockContext.Provider>
}

export function useLock(): LockApi {
  return useContext(LockContext)
}

/**
 * Wrap a control (or a group of them) that the lock disables. While locked, clicking anywhere on
 * it explains the lock instead of doing nothing. `inline` keeps the wrapper inline for header and
 * toolbar buttons.
 */
export function LockShield({
  what,
  refs,
  children,
  inline = false,
  className = '',
  badge = false,
  locked: lockedOverride,
}: {
  what: string
  refs?: Partial<IssueRefs>
  children: ReactNode
  inline?: boolean
  className?: string
  /** Show a small lock badge in the corner while locked. */
  badge?: boolean
  /** Override the shared lock (the floorplan locks only while energized, not on a latched E-STOP). */
  locked?: boolean
}) {
  const lock = useLock()
  const { reason, block } = lock
  const locked = lockedOverride ?? lock.locked
  return (
    <div className={`relative ${inline ? 'inline-flex' : ''} ${className}`}>
      {children}
      {locked && (
        <button
          type="button"
          data-testid="lock-shield"
          aria-label={`${reason}: ${what}. Show why`}
          title={`${reason}. Click to see how to unlock.`}
          onClick={(e) => {
            e.stopPropagation()
            e.preventDefault()
            block(what, refs)
          }}
          onContextMenu={(e) => e.stopPropagation()}
          className="absolute inset-0 z-10 cursor-not-allowed bg-transparent"
        >
          {badge && (
            <span className="absolute top-0.5 right-0.5 h-4 w-4 rounded-full bg-panel-900/90 border border-panel-700 flex items-center justify-center">
              <Lock className="h-2.5 w-2.5 text-panel-300" aria-hidden />
            </span>
          )}
        </button>
      )}
    </div>
  )
}
