import { useEffect, useLayoutEffect, useRef } from 'react'

/** True when the key press belongs to a text field, so its own text undo should win. */
function isTextEntry(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (tag !== 'INPUT') return false
  const type = (target as HTMLInputElement).type
  return !['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color', 'file'].includes(type)
}

/**
 * Studio-wide Ctrl+Z (undo), Ctrl+Y and Ctrl+Shift+Z (redo); Cmd on macOS.
 *
 * Inside a text field the browser keeps its own text undo. Key repeat is ignored, so holding
 * the keys steps once per press rather than flooding the daemon.
 */
export function useUndoRedoKeys(onUndo: () => void, onRedo: () => void) {
  const cb = useRef({ onUndo, onRedo })
  useLayoutEffect(() => {
    cb.current = { onUndo, onRedo }
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return
      const key = e.key.toLowerCase()
      const redo = (key === 'z' && e.shiftKey) || (key === 'y' && !e.shiftKey)
      const undo = key === 'z' && !e.shiftKey
      if (!undo && !redo) return
      if (isTextEntry(e.target)) return
      e.preventDefault()
      if (e.repeat) return
      if (redo) cb.current.onRedo()
      else cb.current.onUndo()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}
