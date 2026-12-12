import { useEffect, useLayoutEffect, useRef } from 'react'

/**
 * Global Shift+Escape E-STOP.
 *
 * The listener sits on window in the capture phase, so it runs before any
 * element handler: a focused input, modal or floating instrument window
 * cannot swallow the key with stopPropagation(). Key repeat is ignored so
 * holding the keys sends one request.
 */
export function useGlobalEstop(onEstop: () => void) {
  const cb = useRef(onEstop)
  // keep the latest callback without re-binding the listener (refs are updated after render)
  useLayoutEffect(() => {
    cb.current = onEstop
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !e.shiftKey || e.repeat) return
      e.preventDefault()
      e.stopPropagation()
      cb.current()
    }
    window.addEventListener('keydown', onKey, { capture: true })
    return () => window.removeEventListener('keydown', onKey, { capture: true })
  }, [])
}
