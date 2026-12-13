import { describe, expect, it } from 'vitest'
import { fmtSI, fmtSIUnit, formatTicks, formatTicksWithUnit, niceStep, niceTicks, parseAxisLabel } from './axis'

describe('axis helpers', () => {
  it('rounds steps to 1/2/2.5/5 x 10^n', () => {
    expect(niceStep(0.3)).toBe(0.5)
    expect(niceStep(1.7)).toBe(2)
    expect(niceStep(2.2)).toBe(2.5)
    expect(niceStep(7)).toBe(10)
  })

  it('covers the data range with round ticks', () => {
    const t = niceTicks(0.03, 1.51, 5)
    expect(t.lo).toBeLessThanOrEqual(0.03)
    expect(t.hi).toBeGreaterThanOrEqual(1.51)
    expect(t.values).toEqual([0, 0.5, 1, 1.5, 2])
  })

  it('handles a flat signal', () => {
    const t = niceTicks(3.3, 3.3)
    expect(t.lo).toBeLessThan(3.3)
    expect(t.hi).toBeGreaterThan(3.3)
  })

  it('labels small currents with one SI prefix per axis instead of 0.000', () => {
    const t = niceTicks(0, 0.00086, 5)
    const labels = formatTicks(t.values, t.step)
    expect(labels[0]).toBe('0')
    expect(labels).toEqual(['0', '0.25m', '0.50m', '0.75m', '1.00m'])
    expect(new Set(labels).size).toBe(labels.length)
  })

  it('labels microsecond time ticks', () => {
    const t = niceTicks(0, 2.5e-6, 6)
    expect(formatTicks(t.values, t.step)).toEqual(['0', '0.5µ', '1.0µ', '1.5µ', '2.0µ', '2.5µ'])
  })

  it('formats single readouts', () => {
    expect(fmtSI(0.0001234)).toBe('123.4µ')
    expect(fmtSI(5)).toBe('5')
    expect(fmtSI(-0.02)).toBe('-20m')
    expect(fmtSI(0)).toBe('0')
  })

  it('parses axis units into SI base and scale', () => {
    expect(parseAxisLabel('Time (ns)')).toMatchObject({ name: 'Time', base: 's', factor: 1e-9, title: 'Time' })
    expect(parseAxisLabel('Frequency (Hz)')).toMatchObject({ base: 'Hz', factor: 1 })
    expect(parseAxisLabel('Load Current I_load (mA)')).toMatchObject({ name: 'Load Current I_load', base: 'A', factor: 1e-3 })
    expect(parseAxisLabel('Gain (dB)')).toMatchObject({ base: '', title: 'Gain (dB)' })
    expect(parseAxisLabel('V / A')).toMatchObject({ base: '', title: 'V / A' })
  })

  it('formats ticks and readouts with prefix and unit', () => {
    const t = niceTicks(0, 1.2e-6, 4)
    expect(formatTicksWithUnit(t.values, t.step, 's')).toEqual(['0 s', '0.5 µs', '1.0 µs', '1.5 µs'])
    expect(formatTicksWithUnit([0, 50e3, 100e3], 50e3, 'Hz', 6)).toEqual(['0 Hz', '0.05 MHz', '0.10 MHz'])
    expect(fmtSIUnit(100e3, 'Hz', 3, 6)).toBe('0.1 MHz')
    expect(fmtSIUnit(1500, 'Hz')).toBe('1.5 kHz')
    expect(fmtSIUnit(-0.0025, 'V')).toBe('-2.5 mV')
    expect(fmtSIUnit(3, '')).toBe('3')
  })
})
