import { describe, expect, it } from 'vitest'
import { bringUpSteps, energizeBlockReason, isCircuitLocked, systemStatus } from './safety'
import { fx } from '../test/fixtures'

const stepStates = (s: Parameters<typeof bringUpSteps>[0]) => Object.fromEntries(bringUpSteps(s, true).map((x) => [x.id, x.state]))

describe('safety gating (what the header pill and the Energize button are built on)', () => {
  it('refuses to energize an empty or disconnected bench', () => {
    expect(energizeBlockReason(null, false)).toBe('Not connected to the bench')
    expect(energizeBlockReason(fx.empty(), true)).toBe('Place a tile first')
    expect(systemStatus(null, false)).toBe('UNKNOWN')
  })

  it('blocks Energize on a bench with ERC errors and says how many', () => {
    const s = fx.ercFault()
    expect(s.erc.errors.length).toBe(10)
    expect(energizeBlockReason(s, true)).toBe('Blocked by 10 ERC errors')
    expect(systemStatus(s, true)).toBe('ERC_BLOCKED')
    s.erc.errors = s.erc.errors.slice(0, 1)
    expect(energizeBlockReason(s, true)).toBe('Blocked by 1 ERC error')
  })

  it('allows Energize on a routed, ERC-clean bench', () => {
    const s = fx.ready()
    expect(energizeBlockReason(s, true)).toBeNull()
    expect(systemStatus(s, true)).toBe('DE_ENERGIZED')
    expect(isCircuitLocked(s)).toBe(false)
  })

  it('locks circuit edits while energized and while E-STOP is latched', () => {
    expect(isCircuitLocked(fx.energized())).toBe(true)
    expect(energizeBlockReason(fx.energized(), true)).toBe('Already energized')
    expect(isCircuitLocked(fx.estop())).toBe(true)
    expect(energizeBlockReason(fx.estop(), true)).toBe('Clear the E-STOP first')
  })

  it('E-STOP outranks every other status, even with rails reported live or ERC errors', () => {
    const s = fx.ercFault()
    s.estop_latched = true
    s.power_enabled = true
    expect(systemStatus(s, true)).toBe('ESTOP_LATCHED')
    expect(energizeBlockReason(s, true)).toBe('Clear the E-STOP first')
  })

  it('claims nothing about power while the link is down, whatever was seen last', () => {
    for (const s of [fx.ready(), fx.energized(), fx.estop(), fx.ercFault()]) {
      expect(systemStatus(s, false)).toBe('UNKNOWN')
      expect(energizeBlockReason(s, false)).toBe('Link to the bench lost')
      const steps = Object.fromEntries(bringUpSteps(s, false).map((x) => [x.id, x]))
      expect(steps.energize).toMatchObject({ state: 'blocked', detail: 'unknown' })
      expect(steps.measure.state).toBe('locked')
    }
    // edits stay locked on the last word we had: a bench that was live may still be live
    expect(isCircuitLocked(fx.energized())).toBe(true)
  })

  it('bring-up steps follow the real backend snapshots', () => {
    expect(stepStates(fx.empty())).toEqual({ place: 'active', route: 'locked', check: 'locked', energize: 'locked', measure: 'locked' })
    expect(stepStates(fx.ercFault())).toMatchObject({ place: 'done', check: 'blocked', energize: 'locked' })
    expect(stepStates(fx.ready())).toEqual({ place: 'done', route: 'done', check: 'done', energize: 'active', measure: 'locked' })
    expect(stepStates(fx.energized())).toMatchObject({ energize: 'done', measure: 'active' })
    expect(stepStates(fx.estop())).toMatchObject({ energize: 'blocked', measure: 'locked' })
  })

  it('never shows Route done while a net failed to route', () => {
    const s = fx.ready()
    s.routing!.failed_nets = ['VOUT']
    const route = bringUpSteps(s, true).find((x) => x.id === 'route')!
    expect(route).toMatchObject({ state: 'blocked', detail: '1 unrouted' })
    expect(stepStates(s).energize).toBe('locked')
  })
})
