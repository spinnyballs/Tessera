import { useEffect, useMemo, useState } from 'react'
import { FileUp, X } from 'lucide-react'
import type { BoardStateSnapshot, CatalogResponse } from '../../types/bench'
import {
  detectImportKind,
  isRcBankCandidate,
  mapPartToTile,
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
}

type Row = { ref: string; value: string; tile: string | null; rc: boolean; instr: boolean; bay: string | null }

const ZONE_BAYS = { DIGITAL: ['D0', 'D1', 'D2'], ANALOG: ['A0', 'A1', 'A2'], POWER: ['P0', 'P1'] } as const

/**
 * Import wizard: SPICE (.cir/.subckt) and KiCad (.net) netlists map parts onto
 * the 13 tiles and free bays; unmapped parts go to the custom-tile queue
 * (P1.2 blank tiles). A .csv waveform becomes the Δ audit reference curve.
 */
export function ImportWizard({ catalog, state, onClose, onPlaceTiles, onReference }: ImportWizardProps) {
  const [fileName, setFileName] = useState<string | null>(null)
  const [netlist, setNetlist] = useState<ImportedNetlist | null>(null)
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
      const tile = mapPartToTile(p, tileIds)
      let bay: string | null = null
      if (tile) {
        const zone = catalog.tiles.find((t) => t.part_id === tile)?.preferred_zone ?? 'ANALOG'
        bay = ZONE_BAYS[zone].find((b) => !taken.has(b)) ?? null
        if (bay) taken.add(bay)
      }
      // Independent V / I sources become instrument taps (AWG, supply), not tiles.
      const instr = !tile && /^[VI]/i.test(p.ref)
      return { ref: p.ref, value: p.value, tile, rc: !tile && !instr && isRcBankCandidate(p), instr, bay }
    })
  }, [netlist, state.seated_tiles, catalog.tiles, tileIds])

  const onFile = async (f: File) => {
    setError(null)
    setNetlist(null)
    setWave(null)
    setFileName(f.name)
    try {
      const text = await f.text()
      const kind = detectImportKind(f.name)
      if (kind === 'kicad') setNetlist(parseKicadNet(text))
      else if (kind === 'spice') setNetlist(parseSpice(text))
      else if (kind === 'csv') setWave(parseCsvWaveform(text, f.name))
      else throw new Error('Unsupported file. Use .cir / .subckt / .sp, KiCad .net, or .csv.')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  const unmapped = rows.filter((r) => !r.tile && !r.rc && !r.instr)
  const placeable = rows.filter((r) => r.tile && r.bay)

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
              {netlist.kind === 'kicad' ? 'KiCad' : 'SPICE'} netlist: {netlist.parts.length} parts, {netlist.nets.length} nets. Nets are listed for wiring on
              the floorplan; they are not connected automatically because tile pin names differ from the source symbols.
            </p>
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
                    <td className="py-1">{r.value}</td>
                    <td className={`py-1 ${r.tile ? 'text-signal-200' : r.rc || r.instr ? 'text-panel-300' : 'text-safety-warn'}`}>
                      {r.tile ?? (r.rc ? 'RC bank' : r.instr ? 'instrument tap' : 'unmapped')}
                    </td>
                    <td className="py-1">{r.tile ? (r.bay ?? 'no free bay') : '—'}</td>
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
                  onPlaceTiles(placeable.map((r) => ({ bay: r.bay as string, part: r.tile as string })))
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
