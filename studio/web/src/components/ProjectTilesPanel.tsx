import { useState } from 'react'
import { BadgeCheck, Download, Layers, Trash2 } from 'lucide-react'
import type { ProjectTileGroup, ProjectTilePart, ProjectTilesView } from '../types/design'

interface ProjectTilesPanelProps {
  view: ProjectTilesView | undefined
  busy: boolean
  locked: boolean
  /** Register the assembled tile: values it was built with (ref -> value), height, loop board. */
  onRegister: (group: string, values: Record<string, number>, heightMm: number | undefined, board: 'preset_cell' | 'blade') => void
  onRemove: (id: string) => void
  onDownloadSheet: () => void
  /** Split again with project tiles on (default) or off (loop parts through the matrix). */
  onToggle: (enabled: boolean) => void
}

const ACTION =
  'softkey h-6 px-2 rounded border border-panel-975 text-[11.5px] text-panel-100 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1'

const STATUS: Record<ProjectTileGroup['status'], { text: string; cls: string }> = {
  planned: { text: 'build and register', cls: 'text-safety-warn' },
  ok: { text: 'registered · check ok', cls: 'text-safety-live' },
  mismatch: { text: 'registered · check fails', cls: 'text-safety-estop-hi' },
  unavailable: { text: 'no project tile', cls: 'text-panel-400' },
}

export function fmtPart(v: number | null, kind: string): string {
  if (v === null || v === undefined) return '?'
  const unit = kind === 'R' ? 'Ω' : kind === 'C' ? 'F' : kind === 'L' ? 'H' : ''
  const a = Math.abs(v)
  const [k, s] =
    a >= 1e6
      ? [1e-6, 'M']
      : a >= 1e3
        ? [1e-3, 'k']
        : a >= 1 || a === 0
          ? [1, '']
          : a >= 1e-3
            ? [1e3, 'm']
            : a >= 1e-6
              ? [1e6, 'µ']
              : a >= 1e-9
                ? [1e9, 'n']
                : [1e12, 'p']
  return `${Number((v * k).toPrecision(4))} ${s}${unit}`
}

/** "4.7k" / "150" / "10n" -> number (SPICE-style suffixes). */
function parseValue(text: string): number | null {
  const m = text.trim().match(/^([-+]?\d*\.?\d+(?:e[-+]?\d+)?)\s*(meg|[tgkmunpf]|µ)?/i)
  if (!m) return null
  const scale: Record<string, number> = { t: 1e12, g: 1e9, meg: 1e6, k: 1e3, m: 1e-3, u: 1e-6, µ: 1e-6, n: 1e-9, p: 1e-12, f: 1e-15 }
  const v = Number(m[1]) * (m[2] ? (scale[m[2].toLowerCase()] ?? 1) : 1)
  return Number.isFinite(v) ? v : null
}

function GroupCard({
  g,
  busy,
  locked,
  onRegister,
  onRemove,
}: { g: ProjectTileGroup } & Pick<ProjectTilesPanelProps, 'busy' | 'locked' | 'onRegister' | 'onRemove'>) {
  const [open, setOpen] = useState(false)
  const [built, setBuilt] = useState<Record<string, string>>({})
  const [height, setHeight] = useState<string>('')
  const [board, setBoard] = useState<'preset_cell' | 'blade'>(g.board)
  const st = STATUS[g.status]
  const rec = g.record

  const submit = () => {
    const values: Record<string, number> = {}
    for (const [ref, text] of Object.entries(built)) {
      const v = parseValue(text)
      if (v !== null) values[ref] = v
    }
    const h = Number(height)
    onRegister(g.group, values, height && Number.isFinite(h) ? h : undefined, board)
    setOpen(false)
    setBuilt({})
  }

  const partRow = (p: ProjectTilePart) => (
    <tr key={p.ref} className="border-t border-panel-850">
      <td className="py-0.5 text-panel-200">{p.ref}</td>
      <td className="py-0.5 text-right">{fmtPart(p.value, p.kind)}</td>
      <td className="py-0.5 text-right text-panel-400">±{(p.tolerance * 100).toPrecision(2)} %</td>
      <td className="py-0.5 text-right text-panel-400">{p.layer === 0 ? 'bottom' : `layer ${p.layer}`}</td>
      {open && (
        <td className="py-0.5 pl-2 text-right">
          <input
            aria-label={`Built value of ${p.ref}`}
            placeholder={fmtPart(p.value, p.kind).replace(/\s/g, '')}
            value={built[p.ref] ?? ''}
            onChange={(e) => setBuilt({ ...built, [p.ref]: e.target.value })}
            className="readout w-20 px-1 rounded text-right text-panel-100"
          />
        </td>
      )}
    </tr>
  )

  return (
    <li className="rounded border border-panel-850 p-2 space-y-1.5" data-testid={`project-tile-${g.group}`}>
      <div className="flex items-baseline gap-2">
        <span className="font-semibold text-panel-50 text-[13px]">{g.group}</span>
        <span className="text-[12px] text-panel-300">{g.topology_name}</span>
        <span className={`ml-auto text-[11.5px] ${st.cls}`}>{st.text}</span>
      </div>
      {!g.feasible ? (
        <p className="text-[12px] text-safety-warn">No project tile: {g.reason}. Its loop parts go through the matrix.</p>
      ) : (
        <>
          <p className="text-[12px] text-panel-300">
            <span className="text-panel-100">{g.base_tile}</span> ({g.header_class} header) with{' '}
            {g.board === 'blade' ? 'one blade' : 'one preset loop cell'} on top, about {g.height_mm} mm tall. Amplifiers {g.amps.join(', ')}
            .
          </p>
          <p className="text-[12px] text-panel-400 font-mono">
            Bay pins:{' '}
            {Object.entries(g.pins)
              .map(([pin, i]) => {
                const label = g.record?.pins[pin]?.label
                return `P${pin} ${label ? `${label} [${i.name}]` : i.name} (${i.net})`
              })
              .join(' · ')}
          </p>
          <table className="w-full font-mono text-[12px]">
            <thead>
              <tr className="text-left text-[11px] text-panel-400">
                <th className="font-medium">PART</th>
                <th className="font-medium text-right">VALUE</th>
                <th className="font-medium text-right">TOL</th>
                <th className="font-medium text-right">LAYER</th>
                {open && <th className="font-medium text-right pl-2">AS BUILT</th>}
              </tr>
            </thead>
            <tbody>{g.parts.map(partRow)}</tbody>
          </table>
          <p className="text-[11.5px] text-panel-400">
            Check before power:{' '}
            {g.expected.map((x) => `${x.from}→${x.to} gain ${x.gain.toPrecision(4)}${x.via_test_r ? ' (through 100 kΩ)' : ''}`).join('; ')}{' '}
            within ±{((g.expected[0]?.tol ?? 0) * 100).toFixed(0)} %.
          </p>
          {rec && (
            <div className="text-[12px] text-panel-300 space-y-0.5">
              <div className="flex items-center gap-1.5">
                <BadgeCheck size={13} className={g.status === 'ok' ? 'text-safety-live' : 'text-safety-estop-hi'} />
                <span className="font-mono text-panel-100">{rec.id}</span>
                <span className="text-panel-400">
                  registered {rec.registered_at.replace('T', ' ').replace('Z', ' UTC')} · {rec.height_mm} mm
                </span>
                <button
                  type="button"
                  className={`${ACTION} ml-auto`}
                  disabled={busy || locked}
                  onClick={() => onRemove(rec.id)}
                  title="Remove this registration"
                >
                  <Trash2 size={12} />
                </button>
              </div>
              {g.check && !g.check.ok && (
                <ul className="text-safety-estop-hi space-y-0.5" data-testid={`project-tile-problems-${g.group}`}>
                  {g.check.problems.map((m, i) => (
                    <li key={i}>{m}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {open ? (
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <label className="text-panel-300">
                Height{' '}
                <input
                  aria-label={`Height of the ${g.group} project tile`}
                  placeholder={String(g.height_mm)}
                  value={height}
                  onChange={(e) => setHeight(e.target.value)}
                  className="readout w-14 px-1 rounded text-right text-panel-100"
                />{' '}
                mm
              </label>
              <select
                aria-label="Loop board"
                value={board}
                onChange={(e) => setBoard(e.target.value as 'preset_cell' | 'blade')}
                className="bg-transparent text-panel-200 cursor-pointer"
              >
                <option value="preset_cell" className="bg-panel-900">
                  preset loop cell
                </option>
                <option value="blade" className="bg-panel-900">
                  blade
                </option>
              </select>
              <button
                type="button"
                className={ACTION}
                disabled={busy || locked}
                onClick={submit}
                data-testid={`project-tile-submit-${g.group}`}
              >
                Register
              </button>
              <button type="button" className={ACTION} onClick={() => setOpen(false)}>
                Cancel
              </button>
              <span className="w-full text-panel-500">Leave a value empty when the part matches the sheet.</span>
            </div>
          ) : (
            <button
              type="button"
              className={ACTION}
              disabled={busy || locked}
              onClick={() => setOpen(true)}
              data-testid={`project-tile-register-${g.group}`}
              title="Record the assembled IC tile + loop board as one tile"
            >
              <Layers size={12} /> {rec ? 'Register again (parts changed)' : 'Register assembled tile'}
            </button>
          )}
        </>
      )}
    </li>
  )
}

/**
 * ADR-003 §4b project tiles: after the digital run, Studio lists every IC whose feedback loop has
 * to stay off the matrix, prints a build sheet, records the assembled tile, and checks it before
 * ENERGIZE.
 */
export function ProjectTilesPanel({ view, busy, locked, onRegister, onRemove, onDownloadSheet, onToggle }: ProjectTilesPanelProps) {
  if (!view) return null
  const groups = view.groups
  const pending = groups.filter((g) => g.status === 'planned' || g.status === 'mismatch').length
  return (
    <section className="rounded-md border border-panel-800 p-3 space-y-2" data-testid="project-tiles">
      <div className="flex items-center gap-2">
        <h3 className="text-[13px] font-semibold text-panel-100">Project tiles · {groups.length}</h3>
        <label
          className="ml-auto text-[12px] text-panel-300 inline-flex items-center gap-1 cursor-pointer"
          title="Split again with loop parts on their IC tile (on) or through the matrix (off)"
        >
          <input type="checkbox" checked={view.enabled} disabled={busy || locked} onChange={(e) => onToggle(e.target.checked)} />
          keep loops on the tile
        </label>
        <button
          type="button"
          className={ACTION}
          disabled={busy || groups.length === 0}
          onClick={onDownloadSheet}
          data-testid="build-sheet-download"
        >
          <Download size={12} /> Build sheet
        </button>
      </div>
      {groups.length === 0 ? (
        <p className="text-[12px] text-panel-400">No amplifier in this design has loop parts that must stay next to it.</p>
      ) : (
        <>
          <p className="text-[12px] text-panel-400">
            These ICs have their feedback parts on a small board on top of the IC tile, so the matrix never sits inside the loop. Build each
            one once from the sheet, latch it, and register it. ENERGIZE stays blocked while a seated tile is not registered or does not
            match the design{pending ? ` (${pending} to do)` : ''}.
          </p>
          <ul className="space-y-2">
            {groups.map((g) => (
              <GroupCard key={g.group} g={g} busy={busy} locked={locked} onRegister={onRegister} onRemove={onRemove} />
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
