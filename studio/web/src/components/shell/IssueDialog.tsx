import { useEffect, useRef } from 'react'
import { AlertTriangle, Crosshair, Lightbulb, Lock, ShieldAlert, X } from 'lucide-react'
import { hasRefs, type Issue, type IssueAction, type IssueRefs } from '../../lib/issues'

interface IssueDialogProps {
  issue: Issue
  onClose: () => void
  onAction: (action: IssueAction) => void
  /** Highlight a bay, pin or net on the floorplan (closes the dialog). */
  onShow: (refs: IssueRefs) => void
  busy?: boolean
}

const ICON: Record<string, typeof Lock> = {
  INTERLOCK_ENERGIZED: Lock,
  ESTOP_LATCHED: ShieldAlert,
}

/** Chips that jump to what an issue is about: "A1", "A1.P3", "VOUT". */
export function RefChips({ refs, onShow, testid }: { refs: IssueRefs; onShow: (r: IssueRefs) => void; testid?: string }) {
  if (!hasRefs(refs)) return null
  const chip = (label: string, r: IssueRefs, kind: string) => (
    <button
      key={`${kind}-${label}`}
      type="button"
      data-testid={testid ? `${testid}-${label}` : undefined}
      onClick={(e) => {
        e.stopPropagation()
        onShow(r)
      }}
      title={`Show ${label} on the board`}
      className="h-6 px-2 rounded border border-signal-500/50 bg-signal-950/40 text-signal-200 hover:bg-signal-900/60 font-mono text-[11px] flex items-center gap-1 cursor-pointer"
    >
      <Crosshair className="h-3 w-3" aria-hidden />
      {label}
    </button>
  )
  // a pin already names its bay, so skip the bare bay chip for it
  const pinBays = new Set(refs.pins.map((p) => p.split('.')[0]))
  return (
    <div className="flex flex-wrap gap-1.5">
      {refs.pins.map((p) => chip(p, { bays: [p.split('.')[0]], pins: [p], nets: [] }, 'pin'))}
      {refs.bays.filter((b) => !pinBays.has(b)).map((b) => chip(b, { bays: [b], pins: [], nets: [] }, 'bay'))}
      {refs.nets.map((n) => chip(n, { bays: [], pins: [], nets: [n] }, 'net'))}
    </div>
  )
}

/**
 * The "you can't do that right now" popup: what was blocked, why, a suggested fix, one-click
 * fixes, and chips that highlight the offending bay, pin or net. Used for blocked actions and
 * for Energize refusals (one entry per ERC finding).
 */
export function IssueDialog({ issue, onClose, onAction, onShow, busy = false }: IssueDialogProps) {
  const primary = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    primary.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const Icon = ICON[issue.code] ?? AlertTriangle
  const tone = issue.code === 'INTERLOCK_ENERGIZED' ? 'text-safety-live' : 'text-safety-warn'

  return (
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions -- backdrop click closes; keyboard users have Escape and the Close button
    <div className="fixed inset-0 z-[60] bg-black/55 flex items-center justify-center p-6" onMouseDown={onClose}>
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- only stops the backdrop handler */}
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="issue-title"
        aria-describedby="issue-message"
        data-testid="issue-dialog"
        data-code={issue.code}
        onMouseDown={(e) => e.stopPropagation()}
        className="bezel w-full max-w-lg max-h-[85vh] flex flex-col rounded-lg border border-panel-700 shadow-2xl"
      >
        <div className="flex items-start gap-3 px-4 pt-4 pb-3 border-b border-panel-800">
          <span className={`mt-0.5 h-8 w-8 shrink-0 rounded-full border border-current flex items-center justify-center ${tone}`}>
            <Icon className="h-4 w-4" aria-hidden />
          </span>
          <div className="flex-1 min-w-0">
            <h2 id="issue-title" className="text-[16px] font-semibold text-panel-50 leading-tight">
              {issue.title}
            </h2>
            {issue.attempted && (
              <div className="text-[12px] text-panel-400 mt-0.5">
                You tried to <span className="text-panel-200">{issue.attempted}</span>
              </div>
            )}
          </div>
          <button type="button" aria-label="Close" onClick={onClose} className="text-panel-400 hover:text-panel-50 cursor-pointer">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="px-4 py-3 space-y-3 overflow-y-auto">
          <p id="issue-message" className="text-[13.5px] text-panel-200 leading-snug">
            {issue.message}
          </p>

          {issue.hint && (
            <div data-testid="issue-hint" className="rounded-md border border-signal-500/40 bg-signal-950/30 px-3 py-2 flex gap-2">
              <Lightbulb className="h-4 w-4 text-signal-300 shrink-0 mt-0.5" aria-hidden />
              <div className="text-[13px] text-panel-100 leading-snug">
                <span className="font-semibold text-signal-200">Suggested fix: </span>
                {issue.hint}
              </div>
            </div>
          )}

          {!issue.findings?.length && <RefChips refs={issue.refs} onShow={onShow} testid="issue-ref" />}

          {issue.findings && issue.findings.length > 0 && (
            <ul className="space-y-2" data-testid="issue-findings">
              {issue.findings.map((f, i) => (
                <li
                  key={`${f.code}-${i}`}
                  data-testid={`issue-finding-${f.code}`}
                  className="relative pl-3 pr-2.5 py-2 rounded-md bg-panel-875 border border-panel-800 space-y-1.5"
                >
                  <span aria-hidden className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-sm bg-safety-warn" />
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-[13px] font-semibold text-panel-50">{f.title}</span>
                    <span className="font-mono text-[11px] text-safety-warn shrink-0">{f.code}</span>
                  </div>
                  <p className="text-[12.5px] text-panel-300 leading-snug">{f.message}</p>
                  {f.hint && (
                    <p className="text-[12.5px] text-panel-100 leading-snug flex gap-1.5">
                      <Lightbulb className="h-3.5 w-3.5 text-signal-300 shrink-0 mt-0.5" aria-hidden />
                      {f.hint}
                    </p>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5">
                    <RefChips refs={f.refs} onShow={onShow} />
                    {f.actions.map((a) => (
                      <button
                        key={a.id + (a.arg ?? '')}
                        type="button"
                        disabled={busy}
                        onClick={() => onAction(a)}
                        className="h-6 px-2 rounded border border-safety-warn text-safety-warn text-[11.5px] font-semibold hover:bg-safety-warn-bg cursor-pointer disabled:opacity-40"
                      >
                        {a.label}
                      </button>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="px-4 py-3 border-t border-panel-800 flex flex-wrap justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-200 text-[13px] cursor-pointer"
          >
            {issue.actions.length ? 'Cancel' : 'OK'}
          </button>
          {[...issue.actions].reverse().map((a, i, arr) => {
            const isPrimary = i === arr.length - 1
            return (
              <button
                key={a.id + (a.arg ?? '')}
                ref={isPrimary ? primary : undefined}
                type="button"
                data-testid={`issue-action-${a.id}`}
                disabled={busy}
                onClick={() => onAction(a)}
                className={`h-8 px-3 rounded-md text-[13px] font-semibold cursor-pointer disabled:opacity-40 ${
                  isPrimary
                    ? 'bg-signal-600 hover:bg-signal-500 text-white'
                    : 'softkey border border-panel-975 text-panel-100'
                }`}
              >
                {a.label}
              </button>
            )
          })}
        </div>
      </div>
    </div>
  )
}
