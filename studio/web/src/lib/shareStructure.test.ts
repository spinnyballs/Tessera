import { describe, expect, it } from 'vitest'
import { shareStructure } from './shareStructure'

describe('shareStructure', () => {
  it('returns the previous object when nothing changed', () => {
    const prev = { a: 1, b: { c: [1, 2, { d: 'x' }] } }
    const next = JSON.parse(JSON.stringify(prev)) as typeof prev
    expect(shareStructure(prev, next)).toBe(prev)
  })

  it('keeps unchanged branches and replaces changed ones', () => {
    const prev = { nets: [{ name: 'A' }, { name: 'B' }], rails: { A0: { VPOS: 5 } }, n: 1 }
    const next = { nets: [{ name: 'A' }, { name: 'B' }], rails: { A0: { VPOS: 6 } }, n: 1 }
    const out = shareStructure(prev, next)
    expect(out).not.toBe(prev)
    expect(out.nets).toBe(prev.nets)
    expect(out.rails).not.toBe(prev.rails)
    expect(out).toEqual(next)
  })

  it('handles added and removed keys and array length changes', () => {
    const prev: Record<string, unknown> = { a: [1, 2], b: 1 }
    const next: Record<string, unknown> = { a: [1, 2, 3], c: null }
    const out = shareStructure(prev, next)
    expect(out).toEqual(next)
    expect('b' in out).toBe(false)
  })
})
