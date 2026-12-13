import { useMemo } from 'react'
import type { BoardStateSnapshot, CatalogResponse, ZoneType } from '../types/bench'
import { profileLabel, tapBudget } from '../lib/board'
import { usePartitions, type CouplingMode } from '../hooks/usePartitions'

interface MacroSheetProps {
  catalog: CatalogResponse
  state: BoardStateSnapshot
  onOpenSchematic: () => void
}

const COUPLING: Record<CouplingMode, { label: string; hint: string }> = {
  AWG_REPLAY: { label: 'AWG Replay', hint: 'Simulated output recorded, then replayed into the board on an AWG channel' },
  SCOPE_PWL: { label: 'Scope → PWL', hint: 'Board output captured on a scope channel, then fed to the simulation as a PWL source' },
  TWO_PORT: { label: '2-Port Load', hint: 'Power or load crossing modelled as a characterised 2-port' },
}

const BLOCK_W = 250
const BLOCK_GAP = 170

/**
 * System Macro Sheet: each Sub-CCT as one block, wired by its boundary nets.
 * Read-only for the circuit itself until the backend supports multi-board
 * coupling; choosing a coupling mode here is planning data only.
 */
export function MacroSheet({ catalog, state, onOpenSchematic }: MacroSheetProps) {
  // Physical tap budget of the one HW board, from the board profile.
  const { awg: AWG_BUDGET, scope: SCOPE_BUDGET } = tapBudget(catalog)
  const { part, subcctOf, setCoupling } = usePartitions(state.active_preset ?? 'custom')
  const ks = Array.from({ length: part.count }, (_, i) => i + 1)
  const hwK = ks.find((k) => part.exec[k] === 'HW') ?? null

  const blocks = ks.map((k, i) => {
    const bays = Object.keys(state.seated_tiles)
      .filter((b) => subcctOf(b) === k)
      .sort()
    const zones: Record<ZoneType, number> = { DIGITAL: 0, ANALOG: 0, POWER: 0 }
    for (const b of bays) zones[b.startsWith('D') ? 'DIGITAL' : b.startsWith('A') ? 'ANALOG' : 'POWER']++
    return { k, x: 40 + i * (BLOCK_W + BLOCK_GAP), bays, zones, hw: part.exec[k] === 'HW' }
  })

  const boundary = useMemo(() => {
    const out: Array<{ name: string; from: number; to: number; touchesPower: boolean }> = []
    for (const net of state.nets) {
      const groups = [...new Set(net.endpoints.filter((ep) => state.seated_tiles[ep[0]]).map((ep) => subcctOf(ep[0])))].sort()
      for (let i = 1; i < groups.length; i++) {
        out.push({
          name: net.name,
          from: groups[0],
          to: groups[i],
          touchesPower: net.endpoints.some((ep) => String(ep[0]).startsWith('P')),
        })
      }
    }
    return out
  }, [state.nets, state.seated_tiles, subcctOf])

  const modeOf = (b: (typeof boundary)[number]): CouplingMode => part.coupling?.[b.name] ?? (b.touchesPower ? 'TWO_PORT' : 'SCOPE_PWL')

  // Tap budget on the HW board: AWG Replay feeds it, Scope → PWL reads from it.
  const awgUsed = boundary.filter((b) => hwK !== null && (b.from === hwK || b.to === hwK) && modeOf(b) === 'AWG_REPLAY').length
  const scopeUsed = boundary.filter((b) => hwK !== null && (b.from === hwK || b.to === hwK) && modeOf(b) === 'SCOPE_PWL').length

  const width = Math.max(blocks.length * (BLOCK_W + BLOCK_GAP), 600)
  const blockTop = 60 + boundary.length * 26
  const portY = (i: number) => blockTop + 110 + i * 22

  return (
    <div className="flex-1 min-h-0 flex" data-testid="macro-sheet">
      <main className="flex-1 min-w-0 flex flex-col p-3 gap-2">
        <div
          role="note"
          className="shrink-0 flex flex-wrap items-center gap-2.5 px-3 py-2 rounded-md border border-panel-700 bg-panel-900 text-[13px] text-panel-200"
        >
          <span className="font-mono text-[11px] border border-panel-400 rounded px-1.5 py-0.5 text-panel-50">READ-ONLY PREVIEW</span>
          Multi-board coupling needs backend support that lands after P1. Until then this sheet shows the plan; edit circuits on the
          Schematic and Floorplan tabs.
        </div>
        <div className="relative flex-1 min-h-0 rounded-lg border border-panel-800 overflow-auto baseboard">
          <div className="relative" style={{ width, height: blockTop + 320 }}>
            <svg className="absolute inset-0 pointer-events-none" width={width} height={blockTop + 320} aria-hidden>
              {boundary.map((b, i) => {
                const a = blocks.find((x) => x.k === b.from)!
                const c = blocks.find((x) => x.k === b.to)!
                const x1 = a.x + BLOCK_W
                const x2 = c.x
                const y1 = portY(i)
                const lift = 40 + i * 26
                const mode = modeOf(b)
                return (
                  <path
                    key={`${b.name}-${b.to}`}
                    d={`M ${x1} ${y1} C ${x1 + 60} ${y1}, ${x1 + 40} ${blockTop - lift}, ${(x1 + x2) / 2} ${blockTop - lift} S ${x2 - 60} ${y1}, ${x2} ${y1}`}
                    fill="none"
                    stroke={mode === 'TWO_PORT' ? '#f0839a' : '#c8cbc2'}
                    strokeWidth={mode === 'TWO_PORT' ? 3.5 : 1.6}
                    strokeDasharray={mode === 'SCOPE_PWL' ? '5 4' : undefined}
                  />
                )
              })}
            </svg>

            {boundary.map((b, i) => {
              const a = blocks.find((x) => x.k === b.from)!
              const c = blocks.find((x) => x.k === b.to)!
              const mid = (a.x + BLOCK_W + c.x) / 2
              const mode = modeOf(b)
              return (
                <label
                  key={`badge-${b.name}-${b.to}`}
                  className="absolute -translate-x-1/2 flex items-center gap-1.5 rounded-full border border-panel-600 bg-well px-2 py-0.5 font-mono text-[11px] text-panel-100"
                  style={{ left: mid, top: blockTop - (40 + i * 26) - 11 }}
                  title={COUPLING[mode].hint}
                >
                  {b.name}
                  <select
                    aria-label={`Coupling for ${b.name}`}
                    value={mode}
                    onChange={(e) => setCoupling(b.name, e.target.value as CouplingMode)}
                    className="bg-transparent text-signal-200 cursor-pointer focus:outline-none"
                  >
                    {(Object.keys(COUPLING) as CouplingMode[]).map((m) => (
                      <option key={m} value={m} className="bg-panel-900">
                        {COUPLING[m].label}
                      </option>
                    ))}
                  </select>
                </label>
              )
            })}

            {blocks.map((blk) => (
              <button
                key={blk.k}
                type="button"
                onDoubleClick={onOpenSchematic}
                title="Double-click to open the schematic"
                data-testid={`macro-block-${blk.k}`}
                className={`absolute text-left rounded-md bezel p-3 space-y-1.5 cursor-default ${
                  blk.hw ? 'border-2 border-signal-400' : 'border border-dashed border-panel-600'
                }`}
                style={{ left: blk.x, top: blockTop, width: BLOCK_W }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[15px] font-semibold text-panel-50">Sub-CCT #{blk.k}</span>
                  <span
                    className={`font-mono text-[11px] rounded px-1.5 py-0.5 border ${blk.hw ? 'border-signal-500 text-signal-200' : 'border-panel-600 text-panel-300'}`}
                  >
                    {blk.hw ? 'HW BOARD #1' : 'SIMULATED'}
                  </span>
                </div>
                <div className="font-mono text-[11.5px] text-panel-300">
                  {blk.bays.length ? blk.bays.map((b) => `${b} ${state.seated_tiles[b].part_id}`).join(' · ') : 'no tiles'}
                </div>
                <div className="font-mono text-[11px] text-panel-400">
                  {blk.zones.DIGITAL}D · {blk.zones.ANALOG}A · {blk.zones.POWER}P
                </div>
                {blk.hw && (
                  <div className="pt-2 mt-1 border-t border-panel-800 space-y-1.5 font-mono text-[11px]" data-testid="tap-budget">
                    <div className="text-[11px] text-panel-400">TAP BUDGET · {profileLabel(catalog).toUpperCase()}</div>
                    <Budget label="AWG inputs" used={awgUsed} max={AWG_BUDGET} />
                    <Budget label="Scope outputs" used={scopeUsed} max={SCOPE_BUDGET} />
                  </div>
                )}
              </button>
            ))}
          </div>
          {blocks.length === 1 && (
            <p className="absolute left-4 bottom-3 text-[13px] text-panel-400">
              One Sub-CCT so far. Split the circuit on the Schematic tab to plan multi-board coupling.
            </p>
          )}
        </div>
      </main>

      <aside aria-label="Boundary ports" className="w-80 shrink-0 border-l border-panel-975 bg-panel-900 overflow-y-auto p-3 space-y-3">
        <h2 className="text-[14px] font-semibold text-panel-50">Boundary ports</h2>
        <p className="text-[13px] text-panel-300 leading-snug">
          Each crossing is record-then-replay, never real-time lockstep. The mode says which way data moves and on which tap.
        </p>
        {boundary.length === 0 ? (
          <p className="text-[13px] text-panel-400">No nets cross a Sub-CCT boundary.</p>
        ) : (
          <table className="w-full font-mono text-[11.5px]">
            <thead>
              <tr className="text-left text-[11px] text-panel-400">
                <th className="font-medium py-1">NET</th>
                <th className="font-medium py-1">BLOCKS</th>
                <th className="font-medium py-1">MODE</th>
              </tr>
            </thead>
            <tbody>
              {boundary.map((b) => (
                <tr key={`${b.name}-${b.to}`} className="border-t border-panel-850 text-panel-200">
                  <td className="py-1.5">{b.name}</td>
                  <td className="py-1.5">
                    #{b.from}↔#{b.to}
                  </td>
                  <td className="py-1.5">{COUPLING[modeOf(b)].label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {(awgUsed > AWG_BUDGET || scopeUsed > SCOPE_BUDGET) && (
          <div className="rounded-md border border-safety-warn bg-safety-warn-bg p-2.5 text-[13px] text-safety-warn">
            The HW board needs more taps than this board has ({AWG_BUDGET} AWG, {SCOPE_BUDGET} scope). Move a crossing to another mode or
            keep it inside one Sub-CCT.
          </div>
        )}
      </aside>
    </div>
  )
}

function Budget({ label, used, max }: { label: string; used: number; max: number }) {
  const over = used > max
  return (
    <div className="space-y-1">
      <div className={`flex justify-between ${over ? 'text-safety-warn' : 'text-panel-200'}`}>
        <span>{label}</span>
        <span>
          {used} / {max}
        </span>
      </div>
      <div className="h-1 rounded bg-panel-800">
        <div
          className={`h-1 rounded ${over ? 'bg-safety-warn' : 'bg-signal-400'}`}
          style={{ width: `${Math.min(100, (used / max) * 100)}%` }}
        />
      </div>
    </div>
  )
}
