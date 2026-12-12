import { useEffect, useRef, useState } from 'react'
import { ChevronDown, Lock, Redo2, Undo2 } from 'lucide-react'
import type { HistoryInfo, HistoryStep } from '../../types/bench'

const MOD = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl+'

interface HistoryControlsProps {
  history: HistoryInfo | undefined
  busy: boolean
  onUndo: () => void
  onRedo: () => void
  /** Step back (or forward) several edits at once, from the history list. */
  onUndoSteps: (count: number) => void
  onRedoSteps: (count: number) => void
}

function hint(verb: 'Undo' | 'Redo', step: HistoryStep | undefined, blocked: string | null, keys: string) {
  if (!step) return `Nothing to ${verb.toLowerCase()} (${keys})`
  if (blocked) return blocked
  return `${verb}: ${step.label} (${keys})`
}

/**
 * Undo / Redo softkeys with a history list. Every enabled button can be pressed: when the daemon
 * would refuse the step (bench energized, simulation running) the button shows a lock and its
 * reason, and pressing it reports that reason instead of doing nothing.
 */
export function HistoryControls({ history, busy, onUndo, onRedo, onUndoSteps, onRedoSteps }: HistoryControlsProps) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.shiftKey) setOpen(false)
    }
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const h = history
  const nextUndo = h?.undo[0]
  const nextRedo = h?.redo[0]
  const undoHint = hint('Undo', nextUndo, h?.undo_blocked ?? null, `${MOD}Z`)
  const redoHint = hint('Redo', nextRedo, h?.redo_blocked ?? null, MOD === '⌘' ? '⇧⌘Z' : 'Ctrl+Y')
  const btn =
    'softkey h-8 px-2 border border-panel-975 text-panel-100 text-[13px] flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed'

  return (
    <div ref={root} className="relative flex items-center" data-testid="history-controls">
      <button
        type="button"
        data-testid="undo-btn"
        onClick={onUndo}
        disabled={!h?.can_undo || busy}
        title={undoHint}
        aria-label={undoHint}
        className={`${btn} rounded-l-md`}
      >
        {h?.undo_blocked ? <Lock className="h-3 w-3 text-safety-warn" aria-hidden /> : <Undo2 className="h-3.5 w-3.5" aria-hidden />}
        Undo
      </button>
      <button
        type="button"
        data-testid="redo-btn"
        onClick={onRedo}
        disabled={!h?.can_redo || busy}
        title={redoHint}
        aria-label={redoHint}
        className={`${btn} border-l-0`}
      >
        {h?.redo_blocked ? <Lock className="h-3 w-3 text-safety-warn" aria-hidden /> : <Redo2 className="h-3.5 w-3.5" aria-hidden />}
        Redo
      </button>
      <button
        type="button"
        data-testid="history-menu-btn"
        onClick={() => setOpen((o) => !o)}
        disabled={!h}
        aria-expanded={open}
        aria-label="Edit history"
        title="Edit history"
        className={`${btn} border-l-0 rounded-r-md px-1`}
      >
        <ChevronDown className="h-3.5 w-3.5" aria-hidden />
      </button>

      {open && h && (
        <div
          role="dialog"
          aria-label="Edit history"
          data-testid="history-menu"
          className="absolute right-0 top-9 z-40 w-[340px] rounded-md border border-panel-700 bg-panel-900 shadow-xl text-[12.5px] p-2"
        >
          <HistoryList
            title="Undo"
            steps={h.undo}
            more={h.undo_count - h.undo.length}
            disabled={busy}
            onPick={(n) => {
              setOpen(false)
              onUndoSteps(n)
            }}
          />
          <HistoryList
            title="Redo"
            steps={h.redo}
            more={h.redo_count - h.redo.length}
            disabled={busy}
            onPick={(n) => {
              setOpen(false)
              onRedoSteps(n)
            }}
          />
          <p className="mt-2 pt-2 border-t border-panel-800 text-panel-400 leading-snug" data-testid="not-undoable">
            {h.not_undoable}
          </p>
        </div>
      )}
    </div>
  )
}

function HistoryList({
  title,
  steps,
  more,
  disabled,
  onPick,
}: {
  title: 'Undo' | 'Redo'
  steps: HistoryStep[]
  more: number
  disabled: boolean
  onPick: (count: number) => void
}) {
  return (
    <section className="mb-1.5">
      <h3 className="font-mono text-[11px] uppercase tracking-[0.06em] text-panel-500 px-1 mb-0.5">{title}</h3>
      {steps.length === 0 ? (
        <p className="px-1 text-panel-500">Nothing to {title.toLowerCase()}.</p>
      ) : (
        <ol>
          {steps.map((s, i) => (
            <li key={`${s.at}-${i}`}>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onPick(i + 1)}
                title={i === 0 ? `${title} this step` : `${title} ${i + 1} steps, back to here`}
                className="w-full text-left px-1 py-0.5 rounded hover:bg-panel-800 text-panel-100 flex items-center gap-2 cursor-pointer disabled:opacity-40"
              >
                <span className="font-mono text-[11px] text-panel-500 w-4 text-right">{i + 1}</span>
                <span className="truncate">{s.label}</span>
                {s.live_ok && <span className="ml-auto text-[10.5px] text-panel-500 whitespace-nowrap">ok while live</span>}
              </button>
            </li>
          ))}
          {more > 0 && <li className="px-1 text-panel-500">…and {more} older</li>}
        </ol>
      )}
    </section>
  )
}
