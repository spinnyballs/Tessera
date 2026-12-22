import type { ReadingSource } from '../types/bench'

/** How a reading's source is written next to the number, and what the tooltip says about it. */
export const READING_SOURCE: Record<ReadingSource, { tag: string; title: string }> = {
  SIMULATED: {
    tag: 'SIM',
    title: "Simulated: the voltage you set and the tile's typical supply current. Nothing was measured.",
  },
  MEASURED: { tag: 'MEAS', title: 'Measured on the board' },
}
