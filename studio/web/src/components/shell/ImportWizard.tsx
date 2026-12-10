import { useEffect, useMemo, useState } from 'react'
import { FileUp, Play, X } from 'lucide-react'
import type { BoardStateSnapshot, CatalogResponse } from '../../types/bench'
import { zoneBays } from '../../lib/board'
import {
  detectImportKind,
  isRcBankCandidate,
  mapPartToTiles,
  parseCsvWaveform,
  parseKicadNet,
  parseSpice,
  type ImportedNetlist,
  type Waveform,
} from '../../lib/importers'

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
  onClose: () => void
  onPlaceTiles: (placements: Array<{ bay: string; part: string }>) => void
  onReference: (w: Waveform) => void
  /** Run the SPICE deck as it is (ADR-002 stage 1); `files` holds the deck and its include files. */
  onSimulate: (deckName: string, files: Record<string, string>) => void
}

type Row = {
  ref: string
  value: string
  detail: string
  tiles: Array<{ tile: string; bay: string | null }>
  rc: boolean
  instr: boolean
  behavioural: boolean
}

const MAX_DECK_BYTES = 2 * 1024 * 1024


/**
 * Import wizard: SPICE (.cir/.subckt) and KiCad (.net) netlists map parts onto
 * the 13 tiles and free bays; unmapped parts go to the custom-tile queue
 * (P1.2 blank tiles). A .csv waveform becomes the Δ audit reference curve.
 */
export function ImportWizard({ catalog, state, onClose, onPlaceTiles, onReference, onSimulate }: ImportWizardProps) {
  const [fileName, setFileName] = useState<string | null>(null)
  const [netlist, setNetlist] = useState<ImportedNetlist | null>(null)
  const [deckText, setDeckText] = useState<string | null>(null)
  const [includeFiles, setIncludeFiles] = useState<Record<string, string>>({})
  const [wave, setWave] = useState<Waveform | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [queue, setQueue] = useState<QueuedPart[]>(loadCustomQueue)
  const locked = state.power_enabled || state.estop_latched
  const tileIds = catalog.tiles.map((t) => t.part_id)

  // Plain Escape closes; Shift+Escape is left to the global E-STOP (capture phase).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.shiftKey) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const rows: Row[] = useMemo(() => {
    if (!netlist) return []
    const taken = new Set(Object.keys(state.seated_tiles))
    return netlist.parts.map((p) => {
      // An X instance maps through its subcircuit: BUCK_STAGE -> TPS5430 + 10 uH tiles.
      const tiles = mapPartToTiles(p, tileIds).map((tile) => {
        const zone = catalog.tiles.find((t) => t.part_id === tile)?.preferred_zone ?? 'ANALOG'
        const bay = zoneBays(catalog, zone).find((b) => !taken.has(b)) ?? null
        if (bay) taken.add(bay)
        return { tile, bay }
      })
      // Independent V / I sources become instrument taps (AWG, supply), not tiles.
      const instr = !tiles.length && /^[VI]/i.test(p.ref)
      // Behavioural sources (B/E/G/F/H) model physics or test gear; they only exist in simulation.
      const behavioural = !tiles.length && /^[BEGFH]/i.test(p.ref)
      const detail = p.subckt
        ? p.defined === false
          ? 'subcircuit not defined in this file'
          : `subcircuit · ${p.children?.length ?? 0} parts`
        : p.esr
          ? 'capacitor ESR'
          : ''
      return { ref: p.ref, value: p.value, detail, tiles, rc: !tiles.length && !instr && isRcBankCandidate(p), instr, behavioural }
    })
  }, [netlist, state.seated_tiles, catalog.tiles, tileIds])

  const onFile = async (f: File) => {
    setError(null)
    setNetlist(null)
    setWave(null)
    setDeckText(null)
    setIncludeFiles({})
    setFileName(f.name)
    try {
      const text = await f.text()
      const kind = detectImportKind(f.name)
      if (kind === 'kicad') setNetlist(parseKicadNet(text))
      else if (kind === 'spice') {
        setNetlist(parseSpice(text))
        setDeckText(text)
      }
      else if (kind === 'csv') setWave(parseCsvWaveform(text, f.name))
      else throw new Error('Unsupported file. Use .cir / .subckt / .sp, KiCad .net, or .csv.')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  const unmapped = rows.filter((r) => !r.tiles.length && !r.rc && !r.instr && !r.behavioural)
  const placeable = rows.flatMap((r) => r.tiles.filter((t) => t.bay).map((t) => ({ bay: t.bay as string, part: t.tile })))
  const tileCount = rows.reduce((n, r) => n + r.tiles.length, 0)
  const missingIncludes = (netlist?.includes ?? []).filter((f) => !(f.replace(/\\/g, '/') in includeFiles))
  const deckTooBig = (deckText?.length ?? 0) > MAX_DECK_BYTES

  const addIncludes = async (list: FileList) => {
    const next = { ...includeFiles }
    for (const f of Array.from(list)) {
      // Key the file by the path the deck uses (".include models/opa.lib"), so ngspice finds it.
      const path = (netlist?.includes ?? []).find((inc) => inc.split(/[\\/]/).pop() === f.name)
      next[path ? path.replace(/\\/g, '/') : f.name] = await f.text()
    }
    setIncludeFiles(next)
  }

  const queueUnmapped = () => {
    const next = [...queue, ...unmapped.map((r) => ({ ref: r.ref, value: r.value, source: fileName ?? 'import' }))]
    setQueue(next)
    window.localStorage.setItem(QUEUE_KEY, JSON.stringify(next))
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-6" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Import wizard"
        data-testid="import-wizard"
        onClick={(e) => e.stopPropagation()}
        className="bezel w-full max-w-3xl max-h-[85vh] overflow-y-auto rounded-lg border border-panel-700 p-5 space-y-4"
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
            {fileName ?? 'Choose a SPICE netlist (.cir, .subckt), KiCad netlist (.net) or reference waveform (.csv)'}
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

        {error && <p className="text-[13px] text-safety-warn">{error}</p>}

        {netlist && (
          <div className="space-y-3">
            <p className="text-[13px] text-panel-300">
              {netlist.kind === 'kicad' ? 'KiCad' : 'SPICE'} netlist: {netlist.parts.length} top-level parts
              {netlist.subcktCount ? ` (${netlist.subcktCount} subcircuit definitions)` : ''}, {netlist.nets.length} nets, {tileCount} tile
              {tileCount === 1 ? '' : 's'}. Nets are listed for wiring on the floorplan; they are not connected automatically yet because
              tile pin names differ from the source symbols.
            </p>
            {netlist.kind === 'spice' && deckText !== null && (
              <div className="rounded-md border border-panel-700 p-3 space-y-2" data-testid="import-simulate">
                <p className="text-[13px] text-panel-200">
                  <span className="font-semibold text-panel-50">Simulate as-is</span> runs the deck's own analyses and .meas lines in
                  ngspice (batch mode, sandboxed: no .control blocks, includes only from the files you upload). Nothing is placed on
                  the board. Results open in the instrument dock.
                </p>
                {(netlist.includes?.length ?? 0) > 0 && (
                  <div className="space-y-1">
                    <p className="text-[12px] text-panel-300 font-mono">
                      {netlist.includes!.map((f) => (
                        <span key={f} className={`mr-3 ${missingIncludes.includes(f) ? 'text-safety-warn' : 'text-signal-200'}`}>
                          {missingIncludes.includes(f) ? '✗' : '✓'} {f}
                        </span>
                      ))}
                    </p>
                    <label className="text-[12px] text-panel-300 inline-flex items-center gap-2 cursor-pointer">
                      <span className="softkey h-7 px-2.5 rounded-md border border-panel-975 inline-flex items-center">Add .include / .lib files</span>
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
                    // The sandbox only takes plain file names: "My deck (v2).cir" -> "My_deck__v2_.cir".
                    const deckName = (fileName ?? 'deck.cir').replace(/[^A-Za-z0-9._-]/g, '_').replace(/^[^A-Za-z0-9]+/, '') || 'deck.cir'
                    onSimulate(deckName, { ...includeFiles, [deckName]: deckText })
                    onClose()
                  }}
                  className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40 inline-flex items-center gap-1.5"
                >
                  <Play className="h-3.5 w-3.5" /> Simulate as-is
                </button>
              </div>
            )}
            <table className="w-full font-mono text-[12px]" data-testid="import-mapping">
              <thead>
                <tr className="text-left text-[10px] text-panel-400">
                  <th className="font-medium py-1">REF</th>
                  <th className="font-medium py-1">VALUE</th>
                  <th className="font-medium py-1">MAPS TO</th>
                  <th className="font-medium py-1">BAY</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.ref} className="border-t border-panel-850 text-panel-200">
                    <td className="py-1">{r.ref}</td>
                    <td className="py-1">
                      {r.value}
                      {r.detail && <span className="block text-[10px] text-panel-500">{r.detail}</span>}
                    </td>
                    <td
                      className={`py-1 ${r.tiles.length ? 'text-signal-200' : r.rc || r.instr || r.behavioural ? 'text-panel-300' : 'text-safety-warn'}`}
                    >
                      {r.tiles.length
                        ? r.tiles.map((t, i) => <span key={i} className="block">{t.tile}</span>)
                        : r.rc
                          ? 'RC bank'
                          : r.instr
                            ? 'instrument tap'
                            : r.behavioural
                              ? 'simulation only'
                              : 'unmapped'}
                    </td>
                    <td className="py-1">
                      {r.tiles.length ? r.tiles.map((t, i) => <span key={i} className="block">{t.bay ?? 'no free bay'}</span>) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                data-testid="import-place"
                disabled={locked || placeable.length === 0}
                title={locked ? 'Locked while energized' : undefined}
                onClick={() => {
                  onPlaceTiles(placeable)
                  onClose()
                }}
                className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] font-semibold text-panel-50 cursor-pointer disabled:opacity-40"
              >
                Place {placeable.length} mapped tile{placeable.length === 1 ? '' : 's'}
              </button>
              <button
                type="button"
                disabled={unmapped.length === 0}
                onClick={queueUnmapped}
                className="softkey h-8 px-3 rounded-md border border-panel-975 text-[13px] text-panel-100 cursor-pointer disabled:opacity-40"
              >
                Queue {unmapped.length} unmapped for custom tiles
              </button>
            </div>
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
          <h3 className="text-[13px] font-semibold text-panel-100">Custom tile queue · {queue.length}</h3>
          {queue.length === 0 ? (
            <p className="text-[12px] text-panel-400">Unmapped parts wait here for the P1.2 blank-tile editor.</p>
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
