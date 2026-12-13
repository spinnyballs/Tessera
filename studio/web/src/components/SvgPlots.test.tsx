import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { LinePlot } from './SvgPlots'

describe('LinePlot axes', () => {
  it('labels the y axis with readable values for a small current', () => {
    const xs = Array.from({ length: 50 }, (_, i) => i * 1e-6)
    const ys = xs.map((x) => 0.0008 * Math.sin(x * 2e5))
    render(<LinePlot title="i(L1)" xLabel="time (s)" yLabel="i(L1) (A)" series={[{ id: 'i', label: 'i', color: '#fff', xs, ys }]} />)
    const y = screen.getAllByTestId('y-tick').map((t) => t.textContent)
    expect(y.length).toBeGreaterThanOrEqual(3)
    expect(y).toContain('0.5 mA')
    expect(y).toContain('-0.5 mA')
    expect(new Set(y).size).toBe(y.length) // no repeated "0.000" labels
    expect(screen.getAllByTestId('x-tick').length).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('i(L1)', { selector: 'text' })).toBeInTheDocument()
  })

  it('puts the unit on every tick and rescales ns data to µs instead of "1.2k"', () => {
    const xs = Array.from({ length: 50 }, (_, i) => i * 25) // 0 .. 1225 ns
    const ys = xs.map(() => 1)
    render(<LinePlot title="step" xLabel="Time (ns)" yLabel="V_out (V)" series={[{ id: 's', label: 's', color: '#fff', xs, ys }]} />)
    const x = screen.getAllByTestId('x-tick').map((t) => t.textContent ?? '')
    expect(x.some((l) => l.endsWith(' µs'))).toBe(true)
    expect(x.every((l) => !/k/.test(l))).toBe(true)
    expect(screen.getAllByTestId('y-tick').every((t) => t.textContent?.endsWith('V'))).toBe(true)
    expect(screen.getByText('Time')).toBeInTheDocument()
  })

  it('labels a log frequency axis in Hz and kHz', () => {
    const xs = [10, 100, 1000, 10000, 100000]
    render(
      <LinePlot
        title="bode"
        xLabel="Frequency (Hz)"
        yLabel="Gain (dB)"
        logX
        series={[{ id: 'b', label: 'b', color: '#fff', xs, ys: xs.map(() => 0) }]}
      />,
    )
    const x = screen.getAllByTestId('x-tick').map((t) => t.textContent)
    expect(x).toEqual(['10 Hz', '100 Hz', '1 kHz', '10 kHz', '100 kHz'])
    // dB is not an SI unit: the title keeps it and ticks stay plain numbers.
    expect(screen.getByText('Gain (dB)')).toBeInTheDocument()
  })

  it('lets the user pick a bigger unit but never a smaller one', () => {
    const xs = Array.from({ length: 11 }, (_, i) => i * 10_000) // 0 .. 100 kHz
    render(
      <LinePlot
        title="sweep"
        xLabel="Frequency (Hz)"
        yLabel="Gain (dB)"
        series={[{ id: 'g', label: 'g', color: '#fff', xs, ys: xs.map(() => 0) }]}
      />,
    )
    const picker = screen.getByTestId('unit-x')
    const options = Array.from(picker.querySelectorAll('option')).map((o) => o.textContent)
    expect(options).toEqual(['Auto', 'MHz', 'GHz'])
    expect(screen.queryByTestId('unit-y')).toBeNull() // dB has no prefixes
    expect(screen.getAllByTestId('x-tick').at(-1)?.textContent).toBe('100 kHz')
    fireEvent.change(picker, { target: { value: '6' } })
    expect(screen.getAllByTestId('x-tick').at(-1)?.textContent).toBe('0.10 MHz')
  })
})
