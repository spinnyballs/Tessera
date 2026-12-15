import { describe, expect, it } from 'vitest'
import ercSource from '../../../../virtual-bench/virtual_bench/erc.py?raw'
import { ApiError } from '../api/client'
import { fx } from '../test/fixtures'
import { ERC_HINTS, energizeRefusal, issueFromErc, issueFromError, lockedIssue, refsFromText, unroutedIssue } from './issues'

describe('issues', () => {
  it('has a plain title and suggested fix for every ERC code the checker can emit', () => {
    const codes = new Set([...ercSource.matchAll(/add_(?:error|warning)\(\s*"([A-Z_]+)"/g)].map((m) => m[1]))
    expect(codes.size).toBeGreaterThan(30)
    const missing = [...codes].filter((c) => !ERC_HINTS[c])
    expect(missing).toEqual([])
  })

  it('finds the bay, pin and net an error message is about', () => {
    expect(refsFromText("Net 'I2C_SDA' effective swing [0.00V, 12.00V] exceeds 'RP2040_XIAO' D0.P1 (SDA) rating")).toEqual({
      bays: ['D0'],
      pins: ['D0.P1'],
      nets: ['I2C_SDA'],
    })
    expect(refsFromText("Net 'N1' references empty bay 'A3' pin P4.").pins).toEqual(['A3.P4'])
    expect(refsFromText("Bay 'D1' rail VDD_DIG=12.00V exceeds seated tile").bays).toEqual(['D1'])
  })

  it('turns an ERC finding into an issue with refs, hint and a fix action', () => {
    const [zone, over] = fx.ercFault().erc.errors
    const i = issueFromErc(over)
    expect(i.title).toBe('Rail above the tile rating')
    expect(i.hint).toMatch(/Lower the rail/)
    expect(i.refs.bays).toEqual(['D1'])
    expect(issueFromErc(zone).severity).toBe('error')
    const hv = issueFromErc({
      code: 'CROSSPOINT_OVERVOLTAGE',
      severity: 'ERROR',
      message: "Net 'VOUT' ...",
      bay_id: null,
      net_name: 'VOUT',
    })
    expect(hv.actions).toEqual([{ id: 'move_net_hv', label: 'Move VOUT to HV_ABUS', arg: 'VOUT' }])
  })

  it('uses the daemon’s structured error when there is one', () => {
    const err = new ApiError('Hardware interlock active: ...', 409, false, {
      code: 'INTERLOCK_ENERGIZED',
      title: 'Locked while the board is energized',
      message: 'Hardware interlock active: ...',
      hint: 'De-energize first.',
      refs: { bays: ['A1'] },
      actions: [
        { id: 'de_energize_retry', label: 'De-energize and retry' },
        { id: 'self_destruct', label: 'nope' },
      ],
      blocking: true,
    })
    const i = issueFromError(err, 'set A1.VPOS')
    expect(i).toMatchObject({ code: 'INTERLOCK_ENERGIZED', blocking: true, attempted: 'set A1.VPOS', hint: 'De-energize first.' })
    expect(i.refs.bays).toEqual(['A1'])
    // unknown action ids from the daemon are dropped
    expect(i.actions.map((a) => a.id)).toEqual(['de_energize_retry'])
    // a plain error still gets refs from its message
    expect(issueFromError(new Error("Bay 'P2' is hot")).refs.bays).toEqual(['P2'])
  })

  it('explains a local lock: energized offers De-energize, a latched E-STOP offers Clear', () => {
    expect(lockedIssue(fx.energized(), 'change A1 rails').actions[0].id).toBe('de_energize_retry')
    expect(lockedIssue(fx.estop(), 'energize').actions[0].id).toBe('clear_estop')
  })

  it('lists every reason Energize was refused, unrouted nets included', () => {
    const r = energizeRefusal({ energized: false, erc_errors: fx.ercFault().erc.errors, failed_nets: ['LOST'] })!
    expect(r.findings).toHaveLength(11)
    expect(r.findings!.at(-1)!.refs.nets).toEqual(['LOST'])
    expect(r.refs.bays).toEqual(expect.arrayContaining(['D0', 'D1']))
    expect(energizeRefusal({ energized: true })).toBeNull()
  })
})

describe('unroutedIssue (audit RT-04)', () => {
  it('blames the missing HV tap, not lane exhaustion, for an HV net on an untapped pin', () => {
    const i = unroutedIssue('Placed, but 1 net(s) did not route', [
      ['OUT', "HV_ANALOG net needs an ADG1414 HV_ABUS lane but endpoints ['A2.P2'] have no HV tap (taps: A0-A2 P1/P6/P7)"],
    ])
    expect(i.hint).toMatch(/HV tap/)
    expect(i.hint).not.toMatch(/ran out of lanes/)
    expect(i.message).toContain('OUT')
  })

  it('keeps the lane-exhaustion hint when the router says the fabric is full', () => {
    const i = unroutedIssue('x', [['N1', 'Analog bus exhaustion (all ABUS/BRIDGE lines occupied)']])
    expect(i.hint).toMatch(/ran out of lanes/)
  })

  it('says a net no lane reaches is a placement problem, not a full fabric', () => {
    const i = unroutedIssue('x', [
      [
        'LX',
        'No BRIDGE line reaches all endpoints (check digital bridge pins): P0.P2 has no switch onto any of these lanes. ' +
          'This is a placement problem, not a full fabric: move the part so the net joins pins that share a lane',
      ],
    ])
    expect(i.hint).toMatch(/freeing lanes will not help/)
    expect(i.hint).not.toMatch(/ran out of lanes/)
  })

  it('reads the rip-up pass naming the competing nets as a full fabric', () => {
    const i = unroutedIssue('x', [
      [
        'V5',
        'No available Power Zone relay bus reaches all endpoints; rip-up and reroute found no lane assignment: ' +
          '2 net(s) (V5, V12) compete for 1 lane(s) (PWR_VOUT_BUS), all occupied',
      ],
    ])
    expect(i.hint).toMatch(/ran out of lanes/)
  })
})
