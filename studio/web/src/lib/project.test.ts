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

  it('refuses to open a project while the bench is live', async () => {
    const be = installFakeBackend()
    const p = buildProject(fx.ready(), 'x')
    await expect(applyProject(p, fx.energized())).rejects.toThrow(/De-energize/)
    await expect(applyProject(p, fx.estop())).rejects.toThrow(/De-energize/)
    expect(be.calls).toHaveLength(0)
  })

  it('rebuilds through the normal API in a safe order: reset, tiles, rails, nets, then route', async () => {
    const be = installFakeBackend()
    for (const r of ['POST /api/rails', 'POST /api/nets', 'POST /api/supply', 'POST /api/board-profile']) be.on(r, () => ({ state: be.state }))
    const p = buildProject(fx.ready(), 'x')
    const current = fx.empty()
    current.board_profile = 'rev1'
    await applyProject(p, current)
    const seq = be.calls.map((c) => `${c.method} ${c.path}`)
    const first = (r: string) => seq.indexOf(r)
    expect(seq[0]).toBe('POST /api/board-profile') // profile first, so the bays exist
    expect(first('POST /api/reset')).toBeLessThan(first('POST /api/tiles'))
    expect(first('POST /api/tiles')).toBeLessThan(first('POST /api/rails'))
    expect(first('POST /api/rails')).toBeLessThan(first('POST /api/nets'))
    expect(seq.at(-1)).toBe('POST /api/route')
    expect(be.called('POST /api/tiles')).toHaveLength(Object.keys(p.tiles).length)
  })
})
