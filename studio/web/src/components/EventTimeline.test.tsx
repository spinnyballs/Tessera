import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EventTimeline, groupMarks } from './EventTimeline'
import type { EventRecord } from '../types/bench'

const ev = (id: number, at: string): EventRecord => ({ id, timestamp: at, severity: 'WARN', source: 'bench', message: 'x', data: {} })

describe('EventTimeline marks', () => {
  it('merges marks that would overlap into one label with a count', () => {
    const marks = [0, 1, 2].map((s) => ({ at: `2026-12-13T02:15:1${s}Z`, label: 'Δ audit' }))
    const groups = groupMarks(marks, (t) => (t - Date.parse('2026-12-13T02:15:10Z')) / 60_000)
    expect(groups).toHaveLength(1)
    expect(groups[0]).toMatchObject({ label: 'Δ audit', count: 3 })
    expect(groups[0].titles).toHaveLength(3)
  })

  it('keeps marks far apart as separate labels', () => {
    const t0 = Date.parse('2026-12-13T02:00:00Z')
    const marks = [
      { at: '2026-12-13T02:00:00Z', label: 'A' },
      { at: '2026-12-13T02:10:00Z', label: 'B' },
    ]
    expect(groupMarks(marks, (t) => (t - t0) / 600_000).map((g) => g.label)).toEqual(['A', 'B'])
  })

  it('draws one label for a burst of audit runs', () => {
    const events = [ev(1, '2026-12-13T02:15:00Z'), ev(2, '2026-12-13T02:25:00Z')]
    const marks = ['02:15:13', '02:15:14', '02:15:15'].map((t) => ({ at: `2026-12-13T${t}Z`, label: 'Δ audit' }))
    render(<EventTimeline events={events} marks={marks} />)
    const shown = screen.getAllByTestId('timeline-mark')
    expect(shown).toHaveLength(1)
    expect(shown[0].textContent).toContain('×3')
  })
})
