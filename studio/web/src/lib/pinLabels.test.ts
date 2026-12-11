import { describe, expect, it } from 'vitest'
import { endpointText, isRenamed, pinAlias, pinLabel } from './pinLabels'
import { layoutSchematic } from './schematicLayout'
import { fx } from '../test/fixtures'

describe('pin labels', () => {
  it('falls back from design alias to the tile label to the canonical name', () => {
    const s = fx.ready()
    expect(pinLabel(s, 'A0', 6)).toBe('OUT')
    expect(isRenamed(s, 'A0', 6)).toBe(false)
    s.seated_tiles.A0.pins['6'].label = 'Amp out'
    expect(pinLabel(s, 'A0', 6)).toBe('Amp out')
    s.pin_labels = { A0: { '6': 'Vout' } }
    expect(pinAlias(s, 'A0', '6')).toBe('Vout')
    expect(pinLabel(s, 'A0', '6')).toBe('Vout')
    expect(s.seated_tiles.A0.pins['6'].name).toBe('OUT')
    expect(pinLabel(s, 'A5', 1)).toBe('P1') // empty bay
  })

  it('adds the new name to bay endpoints only once a pin is renamed', () => {
    const s = fx.ready()
    s.pin_labels = { A0: { '3': 'Vin' } }
    expect(endpointText(s, ['A0', 3])).toBe('A0:3 Vin')
    expect(endpointText(s, ['A0', 6])).toBe('A0:6')
    expect(endpointText(s, ['AWG1', 'OUT'])).toBe('AWG1:OUT')
  })

  it('labels schematic pins with the new names, keyed by pin number', () => {
    const s = fx.ready()
    s.pin_labels = { A0: { '6': 'Vout' } }
    const a0 = layoutSchematic(s).parts.find((p) => p.id === 'A0')!
    const pin = a0.pins.find((p) => p.key === 'A0:6')!
    expect(pin.label).toBe('Vout')
    // wiring still runs to the same pin
    expect(layoutSchematic(s).nets).toEqual(layoutSchematic(fx.ready()).nets)
  })
})
