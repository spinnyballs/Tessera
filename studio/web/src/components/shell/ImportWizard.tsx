import { useEffect, useMemo, useState } from 'react'
import { ArrowLeft, Check, FileUp, LayoutGrid, Loader2, Play, Puzzle, X } from 'lucide-react'
import type { BoardStateSnapshot, CatalogResponse } from '../../types/bench'
import { PART_CLASS_INFO, type DesignStage, type DesignView, type MatchLevel, type PartClass } from '../../types/design'
import { benchApi } from '../../api/client'
import { detectImportKind, parseCsvWaveform, spiceIncludes, type Waveform } from '../../lib/importers'

const QUEUE_KEY = 'tessera.customTileQueue.v1'

export interface QueuedPart {
  ref: string
  value: string
  source: string
}

export function loadCustomQueue(): QueuedPart[] {
  try {
    return JSON.parse(window.localStorage.getItem(QUEUE_KEY) ?? '[]') as QueuedPart[]
  } catch {
    return []
  }
}

interface ImportWizardProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
  /** The design already in the workspace: the wizard picks up at its stage (e.g. a confirmed netlist). */
  current?: DesignView | null
  onClose: () => void
  onReference: (w: Waveform) => void
  /** Run the SPICE deck as it is (ADR-002 stage 1); `files` holds the deck and its include files. */
  onSimulate: (deckName: string, files: Record<string, string>) => void
  /** The design in the daemon's pipeline workspace changed (imported, confirmed, tiles made). */
  onImported: (design: DesignView) => void
  /** Place and wire the imported design on the board (ADR-002 stage 2). */
  onPlaceDesign: () => void
  /** Open the Design view. */
  onOpenDesign: () => void
}

const MAX_DECK_BYTES = 2 * 1024 * 1024

const CLASS_TONE: Record<PartClass, string> = {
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

const MATCH_LABEL: Record<MatchLevel, string> = {
  EXACT: 'exact',
  EQUIVALENT: 'equivalent',
  CORE: 'core chip',
  CORE_SUBSTITUTE: 'substitute?',
}

const STEPS: Array<{ stage: DesignStage; label: string }> = [
  { stage: 'read', label: 'Check netlist' },
  { stage: 'confirmed', label: 'Make tiles' },
  { stage: 'tiled', label: 'Studio-ise' },
]

/** "My deck (v2).cir" -> "My_deck__v2_.cir": the sandbox and the importer take plain file names. */
const safeName = (name: string, fallback: string) => name.replace(/[^A-Za-z0-9._-]/g, '_').replace(/^[^A-Za-z0-9]+/, '') || fallback

/**
 * Import wizard, in three steps (docs/research/part-identity-in-eda.md section 6):
 *
 * 1. Check netlist: a SPICE deck (.cir/.sp/.subckt, with its .include/.lib files) or a KiCad .net
 *    is parsed only. The user reads the parts and nets (and can Simulate as-is), then presses
 *    "Netlist is correct".
 * 2. Make tiles: every part is matched to a tile. Parts with no tile in the library are skipped
 *    with a warning; they stay in simulation.
 * 3. Studio-ise: place and wire on the board, or open the Design view to split into Sub-CCTs.
 *
 * A .csv waveform becomes the Δ audit reference curve.
 */
export function ImportWizard({
  catalog,
  state,
  current = null,
  onClose,
  onReference,
  onSimulate,
  onImported,
  onPlaceDesign,
  onOpenDesign,
}: ImportWizardProps) {
  const [fileName, setFileName] = useState<string | null>(null)
  const [kind, setKind] = useState<'spice' | 'kicad' | null>(null)
  const [deckText, setDeckText] = useState<string | null>(null)
  const [includeFiles, setIncludeFiles] = useState<Record<string, string>>({})
  // pick up an unfinished import (the wizard closed before tiles were made)
  const [design, setDesign] = useState<DesignView | null>(current && current.stage !== 'tiled' ? current : null)
  const [parsing, setParsing] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [wave, setWave] = useState<Waveform | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [queue, setQueue] = useState<QueuedPart[]>(loadCustomQueue)
  const locked = state.power_enabled || state.estop_latched

  // Plain Escape closes; Shift+Escape is left to the global E-STOP (capture phase).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.shiftKey) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const deckName = safeName(fileName ?? 'deck.cir', 'deck.cir')
  const includes = useMemo(() => (kind === 'spice' && deckText ? spiceIncludes(deckText) : []), [kind, deckText])
  const missingIncludes = includes.filter((f) => !(f.replace(/\\/g, '/') in includeFiles))
  const deckTooBig = (deckText?.length ?? 0) > MAX_DECK_BYTES

  const runImport = async (name: string, text: string, k: 'spice' | 'kicad', extra: Record<string, string>) => {
    setParsing(true)
    setError(null)
    try {
      const res = await benchApi.importDesign(name, { ...extra, [name]: text }, k)
      setDesign(res.design)
      onImported(res.design)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setParsing(false)
    }
  }

  const onFile = async (f: File) => {
    setError(null)
    setDesign(null)
    setWave(null)
    setDeckText(null)
    setIncludeFiles({})
    setFileName(f.name)
    try {
      const text = await f.text()
      const k = detectImportKind(f.name)
      if (k === 'kicad' || k === 'spice') {
        setKind(k)
        setDeckText(text)
        await runImport(safeName(f.name, k === 'kicad' ? 'design.net' : 'deck.cir'), text, k, {})
      } else if (k === 'csv') setWave(parseCsvWaveform(text, f.name))
      else throw new Error('Unsupported file. Use .cir / .subckt / .sp, KiCad .net, or .csv.')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  /** Run one stage call; the new design goes to the wizard and the app. */
  const step = async (what: string, call: () => Promise<{ design: DesignView }>) => {
    setBusy(what)
    setError(null)
    try {
      const res = await call()
      setDesign(res.design)
      onImported(res.design)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(null)
    }
  }

  const setPartClass = (ref: string, cls: PartClass) =>
    design && step('settings', () => benchApi.updateDesignSettings({ overrides: { ...design.overrides, [ref]: cls } }))

  const addIncludes = async (list: FileList) => {
    const next = { ...includeFiles }
    for (const f of Array.from(list)) {
      // Key the file by the path the deck uses (".include models/opa.lib"), so ngspice finds it.
      const path = includes.find((inc) => inc.split(/[\\/]/).pop() === f.name)
      next[path ? path.replace(/\\/g, '/') : f.name] = await f.text()
    }
    setIncludeFiles(next)
    if (deckText !== null && kind) await runImport(deckName, deckText, kind, next)
  }

  const stage = design?.stage ?? null
  const parts = design?.map?.parts ?? []
  const skipped = parts.filter((p) => p.cls === 'SKIPPED')
  const blanks = parts.filter((p) => p.cls === 'BLANK')
  const waiting = [...skipped, ...blanks]
  const classes = design?.map?.summary.classes
  // skipped parts have their own box (with the reason as a tooltip): leave their warnings out of the list
  const skippedRefs = new Set(skipped.map((p) => p.ref))
  const issues = (design?.report ?? []).filter((r) => r.severity !== 'info' && !skippedRefs.has(r.where))
  const netlist = design?.netlist
  const signalNets = (netlist?.nets ?? []).filter((n) => !n.ground)

  const queueWaiting = () => {
    const next = [...queue, ...waiting.map((p) => ({ ref: p.ref, value: p.label, source: fileName ?? design?.name ?? 'import' }))]
    setQueue(next)
    window.localStorage.setItem(QUEUE_KEY, JSON.stringify(next))
  }

  return (
    // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- backdrop click closes; Escape does the same from the keyboard
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-6" onClick={onClose}>
      {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions -- only stops the backdrop handler */}
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Import wizard"
        data-testid="import-wizard"
        onClick={(e) => e.stopPropagation()}
        className="bezel w-full max-w-4xl max-h-[88vh] overflow-y-auto rounded-lg border border-panel-700 p-5 space-y-4"
      >
        <div className="flex items-center justify-between">
          <h2 className="text-[18px] font-semibold text-panel-50">Import</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="text-panel-400 hover:text-panel-50 cursor-pointer">
            <X className="h-4 w-4" />
          </button>
        </div>

        <label className="flex items-center gap-3 rounded-md border border-dashed border-panel-600 p-4 cursor-pointer hover:border-signal-500">
          <FileUp className="h-5 w-5 text-signal-400" aria-hidden />
          <span className="text-[14px] text-panel-200">
            {fileName ?? 'Choose a SPICE deck (.cir, .sp, .subckt), KiCad netlist (.net) or reference waveform (.csv)'}
          </span>
          <input
            type="file"
            accept=".cir,.subckt,.sp,.spice,.net,.csv,.tsv"
            className="sr-only"
            data-testid="import-file"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) void onFile(f)
            }}
          />
        </label>

        {error && <p className="text-[13px] text-safety-warn whitespace-pre-wrap">{error}</p>}
        {parsing && (
          <p className="text-[13px] text-panel-300 inline-flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Reading the design…
          </p>
        )}

        {kind === 'spice' && deckText !== null && includes.length > 0 && (
          <div className="space-y-1">
            <p className="text-[12px] text-panel-300 font-mono">
              {includes.map((f) => (
                <span key={f} className={`mr-3 ${missingIncludes.includes(f) ? 'text-safety-warn' : 'text-signal-200'}`}>
                  {missingIncludes.includes(f) ? '✗' : '✓'} {f}
                </span>
              ))}
            </p>
            <label className="text-[12px] text-panel-300 inline-flex items-center gap-2 cursor-pointer">
              <span className="softkey h-7 px-2.5 rounded-md border border-panel-975 inline-flex items-center">
                Add .include / .lib files
              </span>
              <input
                type="file"
                multiple
                className="sr-only"
                data-testid="import-includes"
                onChange={(e) => e.target.files && void addIncludes(e.target.files)}
              />
            </label>
          </div>
        )}

        {design && stage && (
          <div className="space-y-3" data-testid="import-design" data-stage={stage}>
            <ol className="flex items-center gap-2 text-[12px]" aria-label="Import steps" data-testid="import-steps">
              {STEPS.map((st, i) => {
                const at = STEPS.findIndex((x) => x.stage === stage)
                const status = i < at ? 'done' : i === at ? 'current' : 'todo'
                return (
                  <li
                    key={st.stage}
                    aria-current={status === 'current' ? 'step' : undefined}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 ${
                      status === 'current'
                        ? 'border-signal-500 text-signal-100'
                        : status === 'done'
                          ? 'border-panel-700 text-panel-300'
                          : 'border-panel-800 text-panel-500'
                    }`}
                  >
                    {status === 'done' ? <Check className="h-3 w-3" aria-hidden /> : <span className="font-mono">{i + 1}</span>}
                    {st.label}
                  </li>
                )
              })}
            </ol>

            <p className="text-[13px] text-panel-300">
              {design.summary.source_kind === 'kicad' ? 'KiCad' : 'SPICE'} design{' '}
              <span className="text-panel-50 font-semibold">{design.name}</span>: {design.summary.top_level_parts} top-level parts,{' '}
              {design.summary.subckts} subcircuits, {design.summary.nets} nets
              {design.summary.analyses.length ? `, analyses ${design.summary.analyses.join(', ')}` : ''}
              {design.summary.meas ? `, ${design.summary.meas} .meas` : ''}.
            </p>

            {issues.length > 0 && (
              <ul className="text-[12px] space-y-0.5 max-h-28 overflow-y-auto" data-testid="import-issues">
                {issues.slice(0, 30).map((r, i) => (
                  <li key={i} className={r.severity === 'error' ? 'text-safety-estop-hi' : 'text-safety-warn'}>
                    {r.severity === 'error' ? '✗' : '!'} {r.message}
                    {r.where && <span className="text-panel-500"> · {r.where}</span>}
                  </li>
                ))}
              </ul>
            )}

            {kind === 'spice' && deckText !== null && (
              <div className="rounded-md border border-panel-700 p-3 space-y-2" data-testid="import-simulate">
                <p className="text-[13px] text-panel-200">
                  <span className="font-semibold text-panel-50">Simulate as-is</span> runs the deck's own analyses and .meas lines in
                  ngspice (batch mode, sandboxed: no .control blocks, includes only from the files you upload). Nothing is placed on the
                  board. Results open in the instrument dock.
                </p>
                <button
                  type="button"
                  data-testid="import-simulate-run"
                  disabled={state.sim_busy || missingIncludes.length > 0 || deckTooBig}
                  title={
                    state.sim_busy
                      ? 'Another simulation is running'
                      : missingIncludes.length
                        ? 'Upload the include files first'
                        : deckTooBig
                          ? 'Deck is larger than 2 MB'
                          : undefined
                  }
                  onClick={() => {
                    onSimulate(deckName, { ...includeFiles, [deckName]: deckText })
                    onClose()
                  }}
                  className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                >
                  <Play className="h-3.5 w-3.5" /> Simulate as-is
                </button>
              </div>
            )}

            {stage !== 'tiled' && netlist && (
              <>
                <p className="text-[13px] text-panel-200">
                  {stage === 'read' ? (
                    <>
                      <span className="font-semibold text-panel-50">Check the netlist.</span> Nothing is turned into tiles yet. Read the
                      parts and nets below; when they match your schematic, press Netlist is correct.
                    </>
                  ) : (
                    <>
                      <span className="font-semibold text-panel-50">Netlist confirmed.</span> Make tiles matches every part to a tile in the
                      library. Parts with no tile are skipped with a warning: they stay in simulation but are not placed.
                    </>
                  )}
                </p>
                <div className="max-h-64 overflow-y-auto">
                  <table className="w-full font-mono text-[12px]" data-testid="import-netlist">
                    <thead className="sticky top-0 bg-panel-900">
                      <tr className="text-left text-[11px] text-panel-400">
                        <th className="font-medium py-1">PART</th>
                        <th className="font-medium py-1">VALUE / MODEL</th>
                        <th className="font-medium py-1">FOOTPRINT</th>
                        <th className="font-medium py-1">MPN</th>
                        <th className="font-medium py-1 text-right">PINS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {netlist.parts.map((p) => (
                        <tr
                          key={p.ref}
                          className="border-t border-panel-850 text-panel-200"
                          title={[p.description, p.lib_part, p.manufacturer, ...p.skus.map(([s, v]) => `${s} ${v}`)]
                            .filter(Boolean)
                            .join(' · ')}
                        >
                          <td className="py-1">{p.ref}</td>
                          <td className="py-1 max-w-[16rem] truncate">{p.value || '—'}</td>
                          <td className="py-1 max-w-[14rem] truncate text-panel-300">{p.footprint.split(':').pop() || '—'}</td>
                          <td className="py-1 text-panel-300">{p.mpn || '—'}</td>
                          <td className="py-1 text-right">{p.pins}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <details className="text-[12px]" data-testid="import-nets">
                  <summary className="cursor-pointer text-panel-300">
                    {signalNets.length} net{signalNets.length === 1 ? '' : 's'} (plus ground)
                  </summary>
                  <ul className="font-mono text-panel-300 max-h-40 overflow-y-auto mt-1 space-y-0.5">
                    {signalNets.map((n) => (
                      <li key={n.name}>
                        <span className="text-panel-100">{n.name}</span>: {n.pins.join(', ')}
                      </li>
                    ))}
                  </ul>
                </details>
                <div className="flex flex-wrap gap-2">
                  {stage === 'read' ? (
                    <button
                      type="button"
                      data-testid="import-confirm"
                      disabled={busy !== null}
                      onClick={() => void step('confirm', () => benchApi.confirmDesign())}
                      className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                    >
                      <Check className="h-3.5 w-3.5" /> Netlist is correct
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        data-testid="import-make-tiles"
                        disabled={busy !== null}
                        onClick={() => void step('tiles', () => benchApi.makeDesignTiles())}
                        className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                      >
                        {busy === 'tiles' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Puzzle className="h-3.5 w-3.5" />} Make
                        tiles
                      </button>
                      <button
                        type="button"
                        data-testid="import-back"
                        disabled={busy !== null}
                        onClick={() => void step('back', () => benchApi.confirmDesign(false))}
                        className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                      >
                        <ArrowLeft className="h-3.5 w-3.5" /> Back to netlist
                      </button>
                    </>
                  )}
                </div>
              </>
            )}

            {stage === 'tiled' && classes && (
              <>
                <p className="text-[13px] text-panel-300">
                  Tiles made: <span className="text-signal-200">{classes.TILE} on tiles</span>, {classes.PASSIVE} passives,{' '}
                  {classes.ABSORBED} carried by tiles, {classes.SOURCE + classes.OFFBOARD} stood in by instruments,{' '}
                  {classes.SIM_ONLY + classes.PARASITIC + classes.SUPPLY} simulation only
                  {classes.BLANK ? `, ${classes.BLANK} reserved for blank tiles` : ''}. Nets wire automatically through the tile pin maps.
                </p>
                {skipped.length > 0 && (
                  <div className="rounded-md border border-safety-warn/50 p-3 space-y-1.5" data-testid="import-skipped">
                    <p className="text-[13px] text-safety-warn">
                      ! {skipped.length} part{skipped.length === 1 ? ' has' : 's have'} no tile in the library and{' '}
                      {skipped.length === 1 ? 'was' : 'were'} skipped. {skipped.length === 1 ? 'It stays' : 'They stay'} in simulation but{' '}
                      {skipped.length === 1 ? 'is' : 'are'} not placed on the board.
                    </p>
                    <ul className="font-mono text-[12px] text-panel-200 space-y-1 max-h-40 overflow-y-auto">
                      {skipped.map((p) => (
                        <li key={p.ref} className="flex flex-wrap items-center gap-2" title={p.reason}>
                          <span>
                            {p.ref} <span className="text-panel-400">{p.label}</span>
                          </span>
                          {p.substitute && (
                            <button
                              type="button"
                              data-testid={`import-accept-${p.ref}`}
                              disabled={busy !== null}
                              onClick={() => void setPartClass(p.ref, 'TILE')}
                              title={`${p.substitute} is a module built around this chip. Check its pin map before you use it.`}
                              className="softkey h-6 px-2 rounded border border-panel-975 text-[11px] text-panel-100 cursor-pointer disabled:opacity-40"
                            >
                              Use {p.substitute}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void setPartClass(p.ref, 'BLANK')}
                            title="Reserve a bay for a blank tile (P1.2); the part is still simulated with its model"
                            className="softkey h-6 px-2 rounded border border-panel-975 text-[11px] text-panel-100 cursor-pointer disabled:opacity-40"
                          >
                            Reserve blank tile
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <div className="max-h-72 overflow-y-auto">
                  <table className="w-full font-mono text-[12px]" data-testid="import-mapping">
                    <thead className="sticky top-0 bg-panel-900">
                      <tr className="text-left text-[11px] text-panel-400">
                        <th className="font-medium py-1">PART</th>
                        <th className="font-medium py-1">VALUE / MODEL</th>
                        <th className="font-medium py-1">CLASS</th>
                        <th className="font-medium py-1">TILE / INSTRUMENT</th>
                        <th className="font-medium py-1">MATCH</th>
                      </tr>
                    </thead>
                    <tbody>
                      {parts
                        .filter((p) => p.cls !== 'PARASITIC')
                        .map((p) => (
                          <tr
                            key={p.ref}
                            className="border-t border-panel-850 text-panel-200"
                            title={p.reason || PART_CLASS_INFO[p.cls].hint}
                          >
                            <td className="py-1">{p.ref}</td>
                            <td className="py-1">{p.label}</td>
                            <td className={`py-1 ${CLASS_TONE[p.cls]}`}>{PART_CLASS_INFO[p.cls].label}</td>
                            <td className="py-1 text-panel-300">
                              {p.cls === 'SKIPPED'
                                ? 'not placed'
                                : (p.tile ?? p.instrument ?? (p.absorbed_by ? `on ${p.absorbed_by}` : p.zone ? p.zone.toLowerCase() : '—'))}
                            </td>
                            <td className="py-1 text-panel-400" title={p.match?.evidence}>
                              {p.match ? MATCH_LABEL[p.match.level] : ''}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    data-testid="import-place"
                    disabled={locked || classes.TILE + classes.PASSIVE === 0}
                    title={locked ? 'Locked while energized' : `Seat the tiles on the ${catalog.board_spec.name} and wire every net`}
                    onClick={() => {
                      onPlaceDesign()
                      onClose()
                    }}
                    className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                  >
                    <LayoutGrid className="h-3.5 w-3.5" /> Place &amp; wire on the board
                  </button>
                  <button
                    type="button"
                    data-testid="import-open-design"
                    onClick={() => {
                      onOpenDesign()
                      onClose()
                    }}
                    className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer"
                  >
                    Open Design view
                  </button>
                  <button
                    type="button"
                    disabled={waiting.length === 0}
                    onClick={queueWaiting}
                    className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer disabled:opacity-40"
                  >
                    Queue {waiting.length} part{waiting.length === 1 ? '' : 's'} for blank tiles
                  </button>
                  <button
                    type="button"
                    data-testid="import-back"
                    disabled={busy !== null}
                    onClick={() => void step('back', () => benchApi.confirmDesign(false))}
                    title="Go back to checking the netlist. Tiles, placement and Sub-CCTs are dropped (Undo brings them back)."
                    className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                  >
                    <ArrowLeft className="h-3.5 w-3.5" /> Back to netlist
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {wave && (
          <div className="space-y-2">
            <p className="text-[13px] text-panel-300">
              Waveform: {wave.t.length} samples, time in {wave.tUnit}. It replaces the ideal curve in the Δ audit.
            </p>
            <button
              type="button"
              data-testid="import-reference"
              onClick={() => {
                onReference(wave)
                onClose()
              }}
              className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer"
            >
              Use as Δ audit reference
            </button>
          </div>
        )}

        <div className="border-t border-panel-800 pt-3 space-y-1.5">
          <h3 className="text-[13px] font-semibold text-panel-100">Blank-tile queue · {queue.length}</h3>
          {queue.length === 0 ? (
            <p className="text-[12px] text-panel-400">Parts with no tile wait here for the P1.2 blank-tile editor.</p>
          ) : (
            <ul className="font-mono text-[12px] text-panel-300 space-y-0.5">
              {queue.slice(-8).map((q, i) => (
                <li key={`${q.ref}-${i}`}>
                  {q.ref} {q.value} <span className="text-panel-500">· {q.source}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
