import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Lock } from 'lucide-react'

export type MenuItem =
  | {
      kind?: 'item'
      label: string
      icon?: ReactNode
      onSelect: () => void
      /** Greyed out and not selectable (with a reason in the tooltip). */
      disabled?: boolean | string
      /** Refused by the circuit lock: still selectable, and selecting it explains the lock. */
      locked?: boolean
      danger?: boolean
      hint?: string
    }
  | { kind: 'separator' }
  | { kind: 'header'; label: string; detail?: string }

export interface MenuState {
  x: number
  y: number
  items: MenuItem[]
}

/**
 * A right-click menu: opens at the pointer, stays inside the window, closes on Escape, on a click
 * elsewhere, on scroll or resize. Arrow keys move, Enter selects.
 */
export function ContextMenu({ menu, onClose }: { menu: MenuState; onClose: () => void }) {
  const ref = useRef<HTMLDivElement | null>(null)
  const [pos, setPos] = useState({ x: menu.x, y: menu.y })
  const selectable = menu.items
    .map((it, i) => ({ it, i }))
    .filter(({ it }) => (it.kind ?? 'item') === 'item' && !(it as { disabled?: unknown }).disabled)
    .map(({ i }) => i)
  const [active, setActive] = useState<number>(-1)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const r = el.getBoundingClientRect()
    const pad = 6
    setPos({
      x: Math.max(pad, Math.min(menu.x, window.innerWidth - r.width - pad)),
      y: Math.max(pad, Math.min(menu.y, window.innerHeight - r.height - pad)),
    })
    el.focus()
  }, [menu.x, menu.y])

  useEffect(() => {
    const close = () => onClose()
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose()
    }
    window.addEventListener('mousedown', onDown, true)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('blur', close)
    return () => {
      window.removeEventListener('mousedown', onDown, true)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('blur', close)
    }
  }, [onClose])

  const select = (i: number) => {
    const it = menu.items[i]
    if (!it || (it.kind ?? 'item') !== 'item') return
    const item = it as Extract<MenuItem, { onSelect: () => void }>
    if (item.disabled) return
    onClose()
    item.onSelect()
  }

  return (
    <div
      ref={ref}
      role="menu"
      tabIndex={-1}
      data-testid="context-menu"
      onContextMenu={(e) => e.preventDefault()}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          onClose()
        } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault()
          if (!selectable.length) return
          const cur = selectable.indexOf(active)
          const next = e.key === 'ArrowDown' ? (cur + 1) % selectable.length : (cur - 1 + selectable.length) % selectable.length
          setActive(selectable[cur === -1 && e.key === 'ArrowUp' ? selectable.length - 1 : next])
        } else if (e.key === 'Enter' && active >= 0) {
          e.preventDefault()
          select(active)
        }
      }}
      style={{ left: pos.x, top: pos.y }}
      className="fixed z-[70] min-w-[220px] max-w-[320px] py-1 rounded-md border border-panel-700 bg-panel-900/98 shadow-2xl outline-none text-[13px]"
    >
      {menu.items.map((it, i) => {
        if (it.kind === 'separator') return <div key={i} role="separator" className="my-1 border-t border-panel-800" />
        if (it.kind === 'header')
          return (
            <div key={i} className="px-3 pt-1 pb-1.5 flex items-baseline justify-between gap-3">
              <span className="font-mono text-[12px] font-bold text-panel-50 truncate">{it.label}</span>
              {it.detail && <span className="text-[11px] text-panel-400 truncate">{it.detail}</span>}
            </div>
          )
        const disabled = !!it.disabled
        return (
          <button
            key={i}
            type="button"
            role="menuitem"
            aria-disabled={disabled || undefined}
            title={typeof it.disabled === 'string' ? it.disabled : it.locked ? 'Locked while energized: select to see how to unlock' : it.hint}
            onMouseEnter={() => setActive(i)}
            onClick={() => select(i)}
            className={`w-full px-3 h-7 flex items-center gap-2 text-left cursor-pointer ${
              disabled
                ? 'text-panel-600 cursor-default'
                : it.locked
                  ? 'text-panel-400'
                  : it.danger
                    ? 'text-rose-300'
                    : 'text-panel-100'
            } ${active === i && !disabled ? 'bg-panel-800' : ''}`}
          >
            <span className="w-4 shrink-0 flex items-center justify-center text-panel-400">{it.icon}</span>
            <span className="flex-1 truncate">{it.label}</span>
            {it.locked && <Lock className="h-3 w-3 text-panel-500" aria-label="locked" />}
          </button>
        )
      })}
    </div>
  )
}
