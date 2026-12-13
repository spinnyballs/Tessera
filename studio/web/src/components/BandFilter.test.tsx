import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { BandFilter, FULL_BAND, bandError, bandLabel, hz, presetOf } from './BandFilter'
import type { BandSettings } from '../types/design'

function Harness({ start, rows, spy }: { start: BandSettings; rows: string[]; spy: (b: BandSettings) => void }) {
  const [band, setBand] = useState(start)
  return (
    <BandFilter
      value={band}
      rows={rows}
      onChange={(b) => {
        spy(b)
        setBand(b)
      }}
    />
  )
}

describe('band helpers', () => {
  it('labels corners in engineering units', () => {
    expect(hz(2e3)).toBe('2 kHz')
    expect(hz(20e6)).toBe('20 MHz')
    expect(hz(150)).toBe('150 Hz')
    expect(bandLabel({ f_lo: null, f_hi: null })).toBe('full band')
    expect(bandLabel({ f_lo: null, f_hi: 20e6 })).toBe('DC to 20 MHz')
    expect(bandLabel({ f_lo: 2e3, f_hi: 20e6 })).toBe('2 kHz to 20 MHz')
    expect(bandLabel({ f_lo: 2e3, f_hi: null })).toBe('2 kHz to no limit')
  })

  it('names presets and rejects a band upside down', () => {
    expect(presetOf({ f_lo: null, f_hi: null })).toBe('off')
    expect(presetOf({ f_lo: null, f_hi: 20e6 })).toBe('scope_20mhz')
    expect(presetOf({ f_lo: 2e3, f_hi: 20e6 })).toBe('ripple')
    expect(presetOf({ f_lo: 5e3, f_hi: 20e6 })).toBe('custom')
    expect(bandError({ f_lo: 2e3, f_hi: 20e6 })).toBeNull()
    expect(bandError({ f_lo: 20e6, f_hi: 2e3 })).toMatch(/below/)
    expect(bandError({ f_lo: 0, f_hi: null })).toMatch(/above 0/)
  })
})

describe('BandFilter', () => {
  it('picks a preset, then custom corners', () => {
    const spy = vi.fn()
    render(<Harness start={FULL_BAND} rows={['v12_pp', 'temp_amp_pp_s1']} spy={spy} />)
    const select = screen.getByTestId('band-preset')
    expect(select).toHaveValue('off')
    fireEvent.change(select, { target: { value: 'ripple' } })
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: 2e3, f_hi: 20e6 }, rows: {} })
    fireEvent.change(select, { target: { value: 'custom' } })
    // custom keeps the corners it had, and shows them for editing
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: 2e3, f_hi: 20e6 }, rows: {} })
    fireEvent.click(screen.getByLabelText('Ripple band: high-pass on'))
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: null, f_hi: 20e6 }, rows: {} })
    expect(screen.queryByLabelText('Ripple band: high-pass corner in Hz')).toBeNull()
    expect(screen.getByLabelText('Ripple band: low-pass corner in Hz')).toBeInTheDocument()
  })

  it('adds and removes a per-row override', () => {
    const spy = vi.fn()
    render(<Harness start={{ default: { f_lo: null, f_hi: 20e6 }, rows: {} }} rows={['v12_pp', 'temp_amp_pp_s1']} spy={spy} />)
    fireEvent.change(screen.getByLabelText('Row to give its own band'), { target: { value: 'temp_amp_pp_s1' } })
    fireEvent.click(screen.getByRole('button', { name: /Add/ }))
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: null, f_hi: 20e6 }, rows: { temp_amp_pp_s1: { f_lo: null, f_hi: 20e6 } } })
    expect(screen.getByTestId('band-row-temp_amp_pp_s1')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Band for temp_amp_pp_s1'), { target: { value: 'off' } })
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: null, f_hi: 20e6 }, rows: { temp_amp_pp_s1: { f_lo: null, f_hi: null } } })
    fireEvent.click(screen.getByLabelText('Remove the band override for temp_amp_pp_s1'))
    expect(spy).toHaveBeenLastCalledWith({ default: { f_lo: null, f_hi: 20e6 }, rows: {} })
    expect(screen.queryByTestId('band-row-temp_amp_pp_s1')).toBeNull()
  })

  it('warns about a band upside down', () => {
    render(<Harness start={{ default: { f_lo: 30e6, f_hi: 20e6 }, rows: {} }} rows={['v12_pp']} spy={() => {}} />)
    expect(screen.getByText(/must be below the low-pass corner/)).toBeInTheDocument()
  })
})
