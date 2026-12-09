import { Lock } from 'lucide-react'
import type { StudioView } from './StudioHeader'

const COPY: Partial<Record<StudioView, { title: string; body: string; stage: string }>> = {
  macro: {
    title: 'System Macro Sheet',
    stage: 'Stage 4',
    body: 'Each Sub-CCT as a macro block with its boundary ports (AWG Replay, Scope → PWL, 2-Port Load) and the Rev-1 tap budget. Read-only until the backend supports multi-board coupling.',
  },
  schematic: {
    title: 'Sub-CCT Schematic',
    stage: 'Stage 3',
    body: 'Editable schematic of the circuit or one Sub-CCT, with lasso partitioning and live V, mA and H/L badges on pins and nets.',
  },
}

/** Placeholder for document tabs that later redesign stages fill in. */
export function StagedView({ view, onOpenFloorplan }: { view: StudioView; onOpenFloorplan: () => void }) {
  const copy = COPY[view]
  if (!copy) return null
  return (
    <div className="flex-1 min-h-0 baseboard flex items-center justify-center p-6">
      <div className="bezel max-w-md rounded-lg border border-panel-800 p-6 space-y-3">
        <div className="flex items-center gap-2 text-panel-400 font-mono text-[11px] tracking-[0.08em] uppercase">
          <Lock className="h-3.5 w-3.5" aria-hidden />
          Arrives in {copy.stage}
        </div>
        <h2 className="text-[20px] font-semibold text-panel-50">{copy.title}</h2>
        <p className="text-[14px] leading-relaxed text-panel-300">{copy.body}</p>
        <button
          type="button"
          onClick={onOpenFloorplan}
          className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-100 text-[13px] font-medium cursor-pointer"
        >
          Open the 8-Bay Floorplan
        </button>
      </div>
    </div>
  )
}
