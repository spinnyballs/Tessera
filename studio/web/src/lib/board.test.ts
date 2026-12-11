import { describe, expect, it } from 'vitest'
import { bayRange, profileLabel, tapBudget, zoneBays, zoneBudget } from './board'
import { fabricClass } from './fabric'
import { fx } from '../test/fixtures'

describe('board profile helpers', () => {
  it('reads the 24-bay layout from the backend profile, not from constants', () => {
    const cat = fx.catalog()
    expect(zoneBudget(cat)).toEqual({ DIGITAL: 9, ANALOG: 9, POWER: 6 })
    expect(profileLabel(cat)).toBe('24-bay board (9D + 9A + 6P)')
    expect(bayRange(zoneBays(cat, 'DIGITAL'))).toBe('D0–D8')
    expect(tapBudget(cat).scope).toBe(cat.board_spec.scope_channels.length)
  })

  it('falls back to sorting bays by number when the profile has no zone list', () => {
    const cat = fx.catalog()
    delete cat.board_spec.zone_bays
    const analog = zoneBays(cat, 'ANALOG')
    expect(analog).toHaveLength(9)
    expect(analog[0]).toBe('A0')
    expect(analog.at(-1)).toBe('A8') // numeric, so A10 would sort after A9, not after A1
  })

  it('a different profile changes the bay count with no code change', () => {
    const cat = fx.catalog()
    cat.board_spec.zone_bays = { DIGITAL: ['D0', 'D1', 'D2'], ANALOG: ['A0', 'A1', 'A2'], POWER: ['P0', 'P1'] }
    expect(profileLabel(cat)).toBe('8-bay board (3D + 3A + 2P)')
    expect(bayRange([])).toBe('none')
  })

  it('classifies routing resources for the overlay (HV lanes are not plain ABUS)', () => {
    expect(fabricClass('HV_ABUS0')).toBe('HV_ABUS')
    expect(fabricClass('ABUS3')).toBe('ABUS')
    expect(fabricClass('PWR_RELAY_P0')).toBe('POWER_RELAY')
    expect(fabricClass('something')).toBe('OTHER')
  })
})
