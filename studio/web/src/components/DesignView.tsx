import { useMemo, useState } from 'react'
import { Download, LayoutGrid, Trash2 } from 'lucide-react'
import type { BoardStateSnapshot, CatalogResponse } from '../types/bench'
import { PART_CLASSES, PART_CLASS_INFO, type DesignView as Design, type MappedPart, type PartClass } from '../types/design'
import { downloadText } from '../lib/project'
import { profileLabel } from '../lib/board'
import { PartitionPanel } from './PartitionPanel'
import { ProjectTilesPanel } from './ProjectTilesPanel'

interface DesignViewProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
  design: Design | null
  busy: boolean
  onImport: () => void
  onPlace: (refs?: string[]) => void
  onSettings: (s: { overrides?: Record<string, string>; rail_voltages?: Record<string, number> }) => void
  onClear: () => void
  onDownloadDeck: () => Promise<{ name: string; deck: string }>
  /** Auto-partition (no argument) or re-check a manual Sub-CCT assignment. */
  onPartition: (assign?: Record<string, number>) => void
  onLoadSubcct: (index: number) => void
  onSimulateSubcct: (index: number, mode: 'matrix' | 'ideal') => void
  onDownloadSubcctDeck: (index: number, mode: 'matrix' | 'ideal') => void
  /** ADR-003 project tiles */
  onRegisterProjectTile: (
    group: string,
    values: Record<string, number>,
    heightMm: number | undefined,
    board: 'preset_cell' | 'blade',
  ) => void
  onRemoveProjectTile: (id: string) => void
  onDownloadBuildSheet: () => void
  onProjectTiles: (enabled: boolean) => void
  /** Stage 3+ panels (partition, Sub-CCTs, evaluation) render here. */
  children?: React.ReactNode
}

const TONE: Record<PartClass, string> = {
  TILE: 'text-signal-200',
  PASSIVE: 'text-panel-200',
  ABSORBED: 'text-panel-400',
  PARASITIC: 'text-panel-500',
  SOURCE: 'text-panel-200',
  OFFBOARD: 'text-panel-300',
  SKIPPED: 'text-safety-warn',
  BLANK: 'text-safety-warn',
  SIM_ONLY: 'text-panel-400',
  SUPPLY: 'text-panel-400',
}

/** "dual_fan_demo · S2" -> 2 when that design is the one on the board. */
export function activeSubcct(active: string | null | undefined, name: string): number | null {
  const m = active?.match(/^(.*) · S(\d+)$/)
  return m && m[1] === name ? Number(m[2]) : null
}

function fmtValue(p: MappedPart): string {
  if (p.value === null || p.value === undefined) return p.label
  const v = p.value
  const unit = p.kind === 'R' ? 'Ω' : p.kind === 'C' ? 'F' : p.kind === 'L' ? 'H' : ''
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
  return `${Number((v * k).toPrecision(3))} ${s}${unit}`
}

/**
 * Design view (ADR-002 pipeline): the imported design as the bench sees it. Every part's class
 * can be overridden, rail levels can be set, and the whole design (or, from stage 3 on, one
 * Sub-CCT) is placed and wired on the board through the tile pin maps.
 */
export function DesignView({
  catalog,
  state,
  design,
  busy,
  onImport,
  onPlace,
  onSettings,
  onClear,
  onDownloadDeck,
  onPartition,
  onLoadSubcct,
  onSimulateSubcct,
  onDownloadSubcctDeck,
  onRegisterProjectTile,
  onRemoveProjectTile,
  onDownloadBuildSheet,
  onProjectTiles,
  children,
}: DesignViewProps) {
  const [filter, setFilter] = useState<PartClass | 'ALL' | 'BENCH'>('BENCH')
  const locked = state.power_enabled || state.estop_latched

  const parts = useMemo(() => {
    const all = design?.map?.parts ?? []
    if (filter === 'ALL') return all
    if (filter === 'BENCH') return all.filter((p) => !['PARASITIC', 'ABSORBED', 'SIM_ONLY', 'SUPPLY'].includes(p.cls))
    return all.filter((p) => p.cls === filter)
  }, [design, filter])

  if (!design) {
    return (
      <div className="flex-1 flex items-center justify-center" data-testid="design-view">
        <div className="max-w-lg text-center space-y-3">
          <p className="text-[15px] text-panel-100">No design imported yet.</p>
          <p className="text-[13px] text-panel-400">
            Import a SPICE deck or KiCad netlist drawn in your own tools. Studio reads it into one design model, maps parts onto tiles,
            wires the nets through the tile pin maps and, for designs larger than one board, splits it into Sub-CCTs.
          </p>
          <button
            type="button"
            onClick={onImport}
            className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer"
          >
            Import a design…
          </button>
        </div>
      </div>
    )
  }

  if (!design.map) {
    // import not finished: the netlist is read (maybe confirmed) but no tiles are made yet
    return (
      <div className="flex-1 flex items-center justify-center" data-testid="design-view">
        <div className="max-w-lg text-center space-y-3" data-testid="design-not-tiled">
          <p className="text-[15px] text-panel-100">
            <span className="font-semibold">{design.name}</span>:{' '}
            {design.stage === 'read' ? 'the netlist is waiting for your check.' : 'the netlist is confirmed; tiles are not made yet.'}
          </p>
          <p className="text-[13px] text-panel-400">
            {design.summary.top_level_parts} top-level parts, {design.summary.nets} nets. Finish the import to place it, split it into
            Sub-CCTs and evaluate it: check the netlist, confirm it, then make tiles.
          </p>
          <button
            type="button"
            data-testid="design-continue-import"
            onClick={onImport}
            className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer"
          >
            Continue the import…
          </button>
        </div>
      </div>
    )
  }

  const map = design.map
  const classes = map.summary.classes
  const rails = map.nets.filter((n) => n.kind === 'rail' || n.kind === 'power')
  const issues = design.report.filter((r) => r.severity !== 'info')
  const pl = design.placement
  const part = design.partition
  const subcctCount = part ? Math.max(0, ...part.subccts.map((s) => s.index)) : 0
  const setSubcct = (ref: string, k: number) => {
    if (!part) return
    onPartition({ ...part.assign, [ref]: k })
  }

  const setOverride = (ref: string, cls: string) => {
    const next = { ...design.overrides }
    if (cls) next[ref] = cls
    else delete next[ref]
    onSettings({ overrides: next })
  }

  return (
    <div className="flex-1 min-h-0 flex gap-2 p-2 overflow-hidden" data-testid="design-view">
      <section className="flex-1 min-w-0 flex flex-col rounded-md border border-panel-800 overflow-hidden">
        <header className="shrink-0 px-3 py-2 border-b border-panel-800 flex flex-wrap items-center gap-2">
          <h2 className="text-[15px] font-semibold text-panel-50 mr-1" data-testid="design-name">
            {design.name}
          </h2>
          <span className="text-[12px] text-panel-400 font-mono">
            {design.summary.source_kind.toUpperCase()} · {design.summary.top_level_parts} top-level parts · {map.summary.parts} after
            expansion · {design.summary.nets} nets
          </span>
          <div className="ml-auto flex gap-1.5">
            <button
              type="button"
              data-testid="design-place"
              disabled={busy || locked}
              title={locked ? 'Locked while energized' : `Seat and wire the whole design on the ${profileLabel(catalog)}`}
              onClick={() => onPlace()}
              className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
            >
              <LayoutGrid className="h-3.5 w-3.5" /> Place &amp; wire whole design
            </button>
            <button
              type="button"
              title="Download the design IR written back as one self-contained SPICE deck"
              onClick={() => void onDownloadDeck().then((d) => downloadText(d.name, d.deck))}
              className="softkey h-8 px-2.5 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer inline-flex items-center gap-1.5"
            >
              <Download className="h-3.5 w-3.5" /> IR deck
            </button>
            <button
              type="button"
              aria-label="Remove the imported design"
              title="Remove the imported design (the board is left as it is)"
              onClick={onClear}
              className="softkey h-8 px-2.5 rounded-md border border-panel-975 text-[13px] text-panel-300 cursor-pointer"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </header>

        <div className="shrink-0 px-3 py-2 flex flex-wrap gap-1.5 border-b border-panel-850" role="tablist" aria-label="Part classes">
          {(['BENCH', 'ALL', ...PART_CLASSES] as const).map((c) => {
            const n = c === 'ALL' ? map.summary.parts : c === 'BENCH' ? undefined : classes[c]
            if (c !== 'ALL' && c !== 'BENCH' && !n) return null
            return (
              <button
                key={c}
                type="button"
                role="tab"
                aria-selected={filter === c}
                onClick={() => setFilter(c)}
                title={c === 'BENCH' ? 'Parts that need a bay or an instrument' : c === 'ALL' ? 'Every part' : PART_CLASS_INFO[c].hint}
                className={`h-7 px-2.5 rounded-full border text-[12px] font-mono cursor-pointer ${filter === c ? 'border-signal-500 text-signal-100 bg-signal-900/40' : 'border-panel-700 text-panel-300'}`}
              >
                {c === 'BENCH' ? 'On the bench' : c === 'ALL' ? 'All' : PART_CLASS_INFO[c].label}
                {n !== undefined && <span className="ml-1 text-panel-400">{n}</span>}
              </button>
            )
          })}
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto">
          <table className="w-full font-mono text-[12px]" data-testid="design-parts">
            <thead className="sticky top-0 bg-panel-950">
              <tr className="text-left text-[11px] text-panel-400">
                <th className="font-medium px-3 py-1">PART</th>
                <th className="font-medium py-1">VALUE / MODEL</th>
                <th className="font-medium py-1">CLASS</th>
                <th className="font-medium py-1">TILE · PINS</th>
                {part && <th className="font-medium py-1">SUB-CCT</th>}
                <th className="font-medium py-1 pr-3">WHERE</th>
              </tr>
            </thead>
            <tbody>
              {parts.map((p) => {
                const site = pl?.sites[p.ref]
                const where = site
                  ? site.type === 'tile'
                    ? `${site.bay}${site.channel ? ` ch${String.fromCharCode(65 + site.channel)}` : ''}`
                    : site.type === 'rc_bank'
                      ? site.rc
                      : site.type === 'pair'
                        ? `${site.bay} P${site.pins?.join('-')}`
                        : site.type === 'ptile'
                          ? `${site.bay} ${site.part_id?.replace('_', '-')} #${site.position}${site.jumper === 'VPOS' || site.jumper === 'VNEG' ? ` (to ${site.jumper} pad)` : ''}`
                          : site.type === 'project'
                            ? `${site.bay} ${site.part_id}`
                            : site.type === 'loop'
                              ? `${site.bay} on ${site.part_id} (loop board)`
                              : site.type === 'blank'
                                ? `${site.bay} (reserved)`
                                : ''
                  : pl?.unplaced.find((u) => u.ref === p.ref)
                    ? 'did not fit'
                    : ''
                return (
                  <tr key={p.ref} className="border-t border-panel-850 text-panel-200 align-top">
                    <td className="px-3 py-1">{p.ref}</td>
                    <td className="py-1">{fmtValue(p)}</td>
                    <td className="py-1">
                      <select
                        aria-label={`Class of ${p.ref}`}
                        value={design.overrides[p.ref] ?? ''}
                        onChange={(e) => setOverride(p.ref, e.target.value)}
                        title={p.reason || PART_CLASS_INFO[p.cls].hint}
                        className={`bg-transparent cursor-pointer focus:outline-none ${TONE[p.cls]}`}
                      >
                        <option value="" className="bg-panel-900">
                          {PART_CLASS_INFO[p.cls].label}
                          {p.override ? '' : ' (auto)'}
                        </option>
                        {PART_CLASSES.filter((c) => c !== p.cls || p.override).map((c) => (
                          <option key={c} value={c} className="bg-panel-900">
                            → {PART_CLASS_INFO[c].label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="py-1 text-panel-300">
                      {p.tile ? (
                        <span
                          title={
                            p.assignment ? p.pins.map((pin, i) => `${pin}→${p.assignment!.functions[i] ?? 'sim only'}`).join(', ') : ''
                          }
                        >
                          {p.tile}
                          {p.assignment?.virtual.length ? (
                            <span className="text-panel-500"> · {p.assignment.virtual.length} sim-only pins</span>
                          ) : null}
                        </span>
                      ) : (
                        (p.instrument ?? (p.absorbed_by ? `on ${p.absorbed_by}` : p.zone ? `${p.zone.toLowerCase()} bay` : ''))
                      )}
                      {p.reason && !p.tile && (
                        <span className="block text-[11px] text-panel-500">{p.reason.replace(/^link:[^:]+:/, '')}</span>
                      )}
                    </td>
                    {part && (
                      <td className="py-1">
                        {part.assign[p.ref] !== undefined && ['TILE', 'PASSIVE', 'BLANK', 'SKIPPED'].includes(p.cls) ? (
                          <select
                            aria-label={`Sub-CCT of ${p.ref}`}
                            value={part.assign[p.ref]}
                            disabled={busy}
                            onChange={(e) => setSubcct(p.ref, Number(e.target.value))}
                            className="bg-transparent cursor-pointer focus:outline-none text-signal-200"
                          >
                            {Array.from({ length: subcctCount + 1 }, (_, i) => i + 1).map((k) => (
                              <option key={k} value={k} className="bg-panel-900">
                                {k <= subcctCount ? `S${k}` : `new S${k}`}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="text-panel-500">{part.assign[p.ref] !== undefined ? `S${part.assign[p.ref]}` : ''}</span>
                        )}
                      </td>
                    )}
                    <td className={`py-1 pr-3 ${where === 'did not fit' ? 'text-safety-warn' : 'text-panel-300'}`}>{where}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      <aside className="w-[420px] shrink-0 flex flex-col gap-2 overflow-y-auto">
        <PartitionPanel
          partition={part}
          profileLabel={profileLabel(catalog)}
          busy={busy}
          locked={locked}
          onAuto={() => onPartition()}
          onLoad={onLoadSubcct}
          onSimulate={onSimulateSubcct}
          onDownloadDeck={onDownloadSubcctDeck}
          activeIndex={activeSubcct(state.active_design, design.name)}
        />
        <ProjectTilesPanel
          view={design.project_tiles}
          busy={busy}
          locked={locked}
          onRegister={onRegisterProjectTile}
          onRemove={onRemoveProjectTile}
          onDownloadSheet={onDownloadBuildSheet}
          onToggle={onProjectTiles}
        />
        {children}

        <section className="rounded-md border border-panel-800 p-3 space-y-2">
          <h3 className="text-[13px] font-semibold text-panel-100">Supply and power nets</h3>
          <p className="text-[12px] text-panel-400">
            Rails feed the bay power pads; set a level if it could not be read from the net name.
          </p>
          <table className="w-full font-mono text-[12px]" data-testid="design-rails">
            <tbody>
              {rails.map((n) => (
                <tr key={n.name} className="border-t border-panel-850">
                  <td className="py-1 text-panel-200">{n.name}</td>
                  <td className="py-1 text-panel-400">{n.kind}</td>
                  <td className="py-1 text-right">
                    <input
                      type="number"
                      step="0.1"
                      aria-label={`Voltage of ${n.name}`}
                      defaultValue={design.rail_voltages[n.name] ?? n.voltage ?? ''}
                      placeholder="?"
                      onBlur={(e) => {
                        const v = Number(e.target.value)
                        if (e.target.value !== '' && Number.isFinite(v) && v !== n.voltage)
                          onSettings({ rail_voltages: { ...design.rail_voltages, [n.name]: v } })
                      }}
                      className={`readout w-20 px-1.5 py-0.5 rounded text-right ${n.voltage === null ? 'text-safety-warn' : 'text-panel-100'}`}
                    />{' '}
                    V
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        {pl && (
          <section className="rounded-md border border-panel-800 p-3 space-y-2" data-testid="design-placement">
            <h3 className="text-[13px] font-semibold text-panel-100">Last placement · {pl.profile}</h3>
            <p className="text-[12px] text-panel-300">
              {Object.keys(pl.tiles).length} tiles, {pl.nets.length} nets, {pl.taps.filter((t) => !t.sim_only).length} instrument taps
              {pl.unplaced.length ? (
                <span className="text-safety-warn">, {pl.unplaced.length} parts did not fit (split the design into Sub-CCTs)</span>
              ) : null}
              .
            </p>
            {pl.taps.length > 0 && (
              <ul className="text-[12px] font-mono text-panel-300 space-y-0.5">
                {pl.taps.map((t, i) => (
                  <li key={i} className={t.sim_only ? 'text-safety-warn' : ''}>
                    {t.instrument ?? 'SIM-ONLY'} · {t.role} · {t.net} <span className="text-panel-500">{t.reason}</span>
                  </li>
                ))}
              </ul>
            )}
            {pl.unplaced.length > 0 && (
              <details className="text-[12px] text-panel-300">
                <summary className="cursor-pointer">Parts that did not fit</summary>
                <ul className="font-mono mt-1 space-y-0.5">
                  {pl.unplaced.map((u) => (
                    <li key={u.ref}>
                      {u.ref} <span className="text-panel-500">· {u.reason}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {pl.sim_links.length > 0 && (
              <details className="text-[12px] text-panel-300">
                <summary className="cursor-pointer">Simulation-only links ({pl.sim_links.length})</summary>
                <ul className="font-mono mt-1 space-y-0.5">
                  {pl.sim_links.map((s, i) => (
                    <li key={i}>
                      {s.net ?? s.ref} <span className="text-panel-500">· {s.reason}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        )}

        <section className="rounded-md border border-panel-800 p-3 space-y-1.5">
          <h3 className="text-[13px] font-semibold text-panel-100">Import report · {issues.length}</h3>
          {issues.length === 0 ? (
            <p className="text-[12px] text-panel-400">Every element was read and mapped.</p>
          ) : (
            <ul className="text-[12px] space-y-0.5" data-testid="design-report">
              {issues.map((r, i) => (
                <li key={i} className={r.severity === 'error' ? 'text-safety-estop-hi' : 'text-safety-warn'}>
                  {r.message}
                  {r.where && <span className="text-panel-500"> · {r.where}</span>}
                </li>
              ))}
            </ul>
          )}
        </section>
      </aside>
    </div>
  )
}
