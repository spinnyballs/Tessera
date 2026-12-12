import { useMemo, useState } from 'react'
import { Tag } from 'lucide-react'
import { benchApi } from '../api/client'
import { PIN_LABEL_MAX, pinAlias } from '../lib/pinLabels'
import type { BoardStateSnapshot } from '../types/bench'
import type { DesignView } from '../types/design'

interface PinLabelEditorProps {
  state: BoardStateSnapshot
  bay: string
  onAction: (label: string, fn: () => Promise<void>) => void
  /** A project tile's labels change the design's record: hand the refreshed design back. */
  onDesign?: (d: DesignView) => void
}

type Target = 'design' | 'tile'

/**
 * Rename a seated tile's pins. Labels are display only: nets, routing and ERC keep using pin
 * numbers, so renaming is allowed while energized.
 *
 * - "This design" stores an alias on the board (saved in the project file, dropped when the bay
 *   gets another part).
 * - "On the tile" (registered project tiles only) writes the label to the tile's record / ID chip,
 *   so it shows wherever that tile is seated, in any design. The tile keeps its ID.
 */
export function PinLabelEditor({ state, bay, onAction, onDesign }: PinLabelEditorProps) {
  const tile = state.seated_tiles[bay]
  const registered = !!tile?.project_tile && tile.project_tile !== 'planned'
  const [target, setTarget] = useState<Target>('design')
  const pins = useMemo(
    () => (tile ? Object.values(tile.pins).sort((a, b) => a.pin_num - b.pin_num) : []),
    [tile],
  )
  // Saved value per pin for the chosen target: the alias, or the label on the tile.
  const saved = useMemo(() => {
    const out: Record<string, string> = {}
    for (const p of pins) {
      out[String(p.pin_num)] = target === 'design' ? (pinAlias(state, bay, p.pin_num) ?? '') : (p.label ?? '')
    }
    return out
  }, [pins, state, bay, target])
  const [draft, setDraft] = useState<Record<string, string>>(saved)
  // Reset the draft only when the saved names really change; a snapshot about something else
  // (a rail, a net, another tab) must not wipe what is being typed (same bug as audit FE-05).
  const savedKey = JSON.stringify(saved)
  const [seenSaved, setSeenSaved] = useState(savedKey)
  if (savedKey !== seenSaved) {
    setSeenSaved(savedKey)
    setDraft(saved)
  }
  if (!registered && target !== 'design') setTarget('design')

  if (!tile) return null
  // Only a project tile's connected pins are on its record.
  const tileOnly = new Set(pins.filter((p) => p.role !== 'NC').map((p) => String(p.pin_num)))
  const changed = Object.entries(draft).filter(([k, v]) => v.trim() !== (saved[k] ?? '').trim())
  const tooLong = Object.values(draft).some((v) => v.trim().length > PIN_LABEL_MAX)

  const save = () =>
    onAction(`rename pins ${bay}`, async () => {
      const labels = Object.fromEntries(changed.map(([k, v]) => [k, v.trim()]))
      if (target === 'tile' && tile.project_tile) {
        const res = await benchApi.setProjectTilePinLabels(tile.project_tile, labels)
        onDesign?.(res.design)
      } else {
        await benchApi.setPinLabels(bay, labels)
      }
    })

  return (
    <div className="bezel rounded-md border border-panel-800 p-3 space-y-2" data-testid="pin-label-editor">
      <div className="text-[13px] font-bold text-panel-100 flex items-center gap-1.5">
        <Tag className="h-3.5 w-3.5 text-signal-400" />
        Pin names on {bay}
      </div>
      <p className="text-[11.5px] text-panel-400 leading-snug">
        Names are for display. Nets, routes and ERC keep using pin numbers, so renaming never changes the circuit.
      </p>
      {registered && (
        <div className="readout rounded-md p-[3px] grid grid-cols-2 gap-0.5" role="group" aria-label="Where to store pin names">
          {(
            [
              ['design', 'This design'],
              ['tile', `On tile ${tile.project_tile}`],
            ] as const
          ).map(([t, text]) => (
            <button
              key={t}
              type="button"
              aria-pressed={target === t}
              onClick={() => setTarget(t)}
              className={`h-6 rounded-[4px] text-[11.5px] cursor-pointer truncate px-1 ${
                target === t ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
              }`}
            >
              {text}
            </button>
          ))}
        </div>
      )}
      {target === 'tile' && (
        <p className="text-[11px] text-panel-400 leading-snug">
          Stored on the tile&apos;s ID chip: the names follow this tile into any design. A design&apos;s own names still win.
        </p>
      )}
      <div className="grid grid-cols-[2rem_1fr_1.3fr] gap-x-2 gap-y-1 items-center">
        {pins.map((p) => {
          const k = String(p.pin_num)
          const locked = target === 'tile' && !tileOnly.has(k)
          const placeholder = target === 'design' ? (p.label || p.name) : p.name
          const v = draft[k] ?? ''
          return (
            <label key={k} className="contents">
              <span className="font-mono text-[11px] text-panel-500">P{k}</span>
              <span className="font-mono text-[11px] text-panel-300 truncate" title={`Canonical name: ${p.name}`}>
                {p.name}
              </span>
              <input
                type="text"
                aria-label={`Name for ${bay} pin ${k}`}
                value={v}
                disabled={locked}
                placeholder={placeholder}
                maxLength={PIN_LABEL_MAX + 8}
                onChange={(e) => setDraft((d) => ({ ...d, [k]: e.target.value }))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && changed.length && !tooLong) save()
                }}
                className={`h-6 px-1.5 rounded-sm bg-panel-950 border font-mono text-[11px] text-panel-100 placeholder:text-panel-500 disabled:opacity-40 ${
                  v.trim().length > PIN_LABEL_MAX ? 'border-rose-500' : 'border-panel-800 focus:border-signal-500'
                }`}
              />
            </label>
          )
        })}
      </div>
      {tooLong && <p className="text-[11px] text-rose-300">Keep names to {PIN_LABEL_MAX} characters.</p>}
      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={!changed.length || tooLong}
          onClick={save}
          className="softkey h-7 px-3 rounded text-[12px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 disabled:cursor-default"
        >
          Save names
        </button>
        {changed.length > 0 && (
          <button
            type="button"
            onClick={() => setDraft(saved)}
            className="text-[11.5px] text-panel-400 hover:text-panel-100 cursor-pointer"
          >
            Discard
          </button>
        )}
        <span className="ml-auto text-[11px] text-panel-500">Clear a box to go back to the pin&apos;s own name.</span>
      </div>
    </div>
  )
}
