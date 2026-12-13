import type { BoardStateSnapshot, PresetSummary } from '../types/bench'

/**
 * What is on the board, for the header and the Save file name (audit UX-09): the lab preset, or
 * the imported design / Sub-CCT that was placed ("dual_fan_demo › S2"), or null for a hand-built
 * bench.
 */
export function boardTitle(
  state: Pick<BoardStateSnapshot, 'active_preset' | 'active_design'> | null,
  presets: PresetSummary[],
): string | null {
  if (!state) return null
  const preset = presets.find((p) => p.id === state.active_preset)
  if (preset) return preset.name
  if (state.active_design) return state.active_design.replace(/ · (S\d+)$/, ' › $1')
  return null
}
