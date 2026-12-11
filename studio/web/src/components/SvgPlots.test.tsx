import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { LinePlot } from './SvgPlots'

describe('LinePlot axes', () => {
  it('labels the y axis with readable values for a small current', () => {
    const xs = Array.from({ length: 50 }, (_, i) => i * 1e-6)
    const ys = xs.map((x) => 0.0008 * Math.sin(x * 2e5))
    render(<LinePlot title="i(L1)" xLabel="time (µs)" yLabel="i(L1) (A)" series={[{ id: 'i', label: 'i', color: '#fff', xs, ys }]} />)
    const y = screen.getAllByTestId('y-tick').map((t) => t.textContent)
    expect(y.length).toBeGreaterThanOrEqual(3)
    expect(y).toContain('0.5m')
    expect(y).toContain('-0.5m')
    expect(new Set(y).size).toBe(y.length) // no repeated "0.000" labels
    expect(screen.getAllByTestId('x-tick').length).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('i(L1) (A)')).toBeInTheDocument()
  })
})
