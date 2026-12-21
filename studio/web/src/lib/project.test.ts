import { describe, expect, it } from 'vitest'
import { applyProject, buildProject, parseProject } from './project'
import { fx } from '../test/fixtures'
import { installFakeBackend } from '../test/fakeBackend'

describe('project files (*.tessera.json)', () => {
  it('round-trips a bench: tiles, rails with current limits, nets, profile', () => {
    const s = fx.ready()
    const p = buildProject(s, 'Op-amp lab')
    expect(p.format).toBe('tessera.project')
    expect(p.board_profile).toBe('tessera-24')
    expect(Object.keys(p.tiles)).toEqual(Object.keys(s.seated_tiles))
    expect(p.nets.map((n) => n.name)).toEqual(s.nets.map((n) => n.name))
    const back = parseProject(JSON.stringify(p))
    expect(back).toEqual(p)
  })

  it('rejects files that are not Tessera projects, or a newer version', () => {
    expect(() => parseProject('{"tiles":{}}')).toThrow(/Not a Tessera project/)
    expect(() => parseProject('{"format":"tessera.project","version":2}')).toThrow(/Unsupported project version 2/)
    expect(() => parseProject('{"format":"tessera.project","version":1}')).toThrow(/missing tiles/)
  })

  it('closes the undo group even when a step fails, so the half-open project is one undo step', async () => {
    const be = installFakeBackend()
    be.on('POST /api/tiles', () => {
      throw new Error('boom')
    })
    await expect(applyProject(buildProject(fx.ready(), 'x'), fx.empty())).rejects.toThrow()
    expect(be.called('POST /api/history/group').map((c) => (c.body as { action: string }).action)).toEqual(['begin', 'end'])
  })

  it('refuses to open a project while the bench is live', async () => {
    const be = installFakeBackend()
    const p = buildProject(fx.ready(), 'x')
    await expect(applyProject(p, fx.energized())).rejects.toThrow(/De-energize/)
    await expect(applyProject(p, fx.estop())).rejects.toThrow(/De-energize/)
    expect(be.calls).toHaveLength(0)
  })

  it('rebuilds through the normal API in a safe order: reset, tiles, rails, nets, then route', async () => {
    const be = installFakeBackend()
    for (const r of ['POST /api/rails', 'POST /api/nets', 'POST /api/supply', 'POST /api/board-profile'])
      be.on(r, () => ({ state: be.state }))
    const p = buildProject(fx.ready(), 'x')
    const current = fx.empty()
    current.board_profile = 'rev1'
    await applyProject(p, current)
    // the whole open is one undo step: it is wrapped in a history group
    expect(be.calls[0]).toEqual({ method: 'POST', path: '/api/history/group', body: { action: 'begin', label: 'Open project x' } })
    expect(be.calls.at(-1)).toEqual({ method: 'POST', path: '/api/history/group', body: { action: 'end', label: '' } })
    const seq = be.calls.map((c) => `${c.method} ${c.path}`).filter((r) => r !== 'POST /api/history/group')
    const first = (r: string) => seq.indexOf(r)
    expect(seq[0]).toBe('POST /api/board-profile') // profile first, so the bays exist
    expect(first('POST /api/reset')).toBeLessThan(first('POST /api/tiles'))
    expect(first('POST /api/tiles')).toBeLessThan(first('POST /api/rails'))
    expect(first('POST /api/rails')).toBeLessThan(first('POST /api/nets'))
    expect(seq.at(-1)).toBe('POST /api/route')
    expect(be.called('POST /api/tiles')).toHaveLength(Object.keys(p.tiles).length)
  })

  it('passes on what the daemon left out of the saved design (ADR-005: it keeps only results it computed)', async () => {
    const be = installFakeBackend()
    be.on('POST /api/supply', () => ({ state: be.state }))
    be.on('PUT /api/design/workspace', () => ({ design: fx.designPartitioned(), notices: ['Left out the saved Δ audit: ...'] }))
    const p = buildProject(fx.empty(), 'x', undefined, { format: 'tessera.design_workspace' })
    expect(await applyProject(p, fx.empty())).toEqual(['Left out the saved Δ audit: ...'])
    expect(await applyProject(buildProject(fx.empty(), 'no design'), fx.empty())).toEqual([])
  })

  it('saves pin names and restores them after the tiles are seated', async () => {
    const s = fx.ready()
    s.pin_labels = { A0: { '6': 'Vout' } }
    const p = buildProject(s, 'x')
    expect(p.pin_labels).toEqual({ A0: { '6': 'Vout' } })
    expect(buildProject(fx.ready(), 'x')).not.toHaveProperty('pin_labels')
    const be = installFakeBackend()
    for (const r of ['POST /api/rails', 'POST /api/nets', 'POST /api/supply', 'PUT /api/tiles/*']) be.on(r, () => ({ state: be.state }))
    await applyProject(parseProject(JSON.stringify(p)), fx.empty())
    const seq = be.calls.map((c) => `${c.method} ${c.path}`)
    expect(seq.indexOf('PUT /api/tiles/A0/pin-labels')).toBeGreaterThan(seq.lastIndexOf('POST /api/tiles'))
    expect(be.called('PUT /api/tiles/A0/pin-labels')[0].body).toEqual({ labels: { '6': 'Vout' } })
  })
})
