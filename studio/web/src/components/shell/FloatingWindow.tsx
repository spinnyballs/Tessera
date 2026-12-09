import { useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'

/**
 * Draggable window over the canvas. The title strip is the drag handle; the
 * content keeps its own controls (including the dock button). Global
 * Shift+Esc still fires because that listener runs in the capture phase.
 */
export function FloatingWindow({ title, children, width = 560 }: { title: string; children: ReactNode; width?: number }) {
  const [pos, setPos] = useState({ x: Math.max(16, window.innerWidth - width - 40), y: 150 })
  const drag = useRef<{ sx: number; sy: number; px: number; py: number } | null>(null)

  const onDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    drag.current = { sx: e.clientX, sy: e.clientY, px: pos.x, py: pos.y }
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const onMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (!d) return
    const x = Math.min(window.innerWidth - 80, Math.max(0, d.px + e.clientX - d.sx))
    const y = Math.min(window.innerHeight - 40, Math.max(0, d.py + e.clientY - d.sy))
    setPos({ x, y })
  }

  return (
    <div
      role="dialog"
      aria-label={title}
      className="fixed z-40 rounded-md border border-panel-600 bg-panel-875 shadow-[0_16px_40px_rgb(0_0_0/0.6)]"
      style={{ left: pos.x, top: pos.y, width }}
      data-testid="floating-window"
    >
      <div
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={() => (drag.current = null)}
        className="h-5 rounded-t-md bg-panel-800 cursor-move flex items-center justify-center touch-none"
        title="Drag to move"
      >
        <span className="h-1 w-10 rounded bg-panel-600" aria-hidden />
      </div>
      <div className="max-h-[70vh] overflow-y-auto">{children}</div>
    </div>
  )
}
