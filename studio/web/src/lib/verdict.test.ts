import { describe, expect, it } from 'vitest'
import { needsLook, uText, uncertaintyTitle, verdictShort, verdictText } from './verdict'

describe('verdict helpers', () => {
  it('names an inconclusive verdict by the verdicts either side', () => {
    const r = { verdict: 'INCONCLUSIVE' as const, verdict_range: ['WARN', 'FAIL'] as ['WARN', 'FAIL'] }
    expect(verdictShort(r)).toBe('WARN/FAIL?')
    expect(verdictText(r)).toBe('INCONCLUSIVE (WARN–FAIL)')
    expect(verdictText({ verdict: 'PASS' })).toBe('PASS')
  })

  it('treats inconclusive like WARN and FAIL: it needs a look', () => {
    expect(needsLook('INCONCLUSIVE')).toBe(true)
    expect(needsLook('PASS')).toBe(false)
    expect(needsLook('N/A')).toBe(false)
  })

  it('explains where U comes from', () => {
    const u = {
      U_pct: 12.345,
      u_c_pct: 6.17,
      k: 2,
      components: [{ source: 'spike', half_width_pct: 10, u_pct: 5.77, distribution: 'rectangular', basis: 'fast spike' }],
      missing: ['cut'],
    }
    expect(uText(u)).toBe('±12 %')
    expect(uText(undefined)).toBe('')
    // two significant digits (GUM 7.2.6)
    expect(uText({ ...u, U_pct: 7.214 })).toBe('±7.2 %')
    expect(uText({ ...u, U_pct: 0.1712 })).toBe('±0.17 %')
    const t = uncertaintyTitle(u, 'FAIL')!
    expect(t.split('\n')).toEqual([
      'U = ±12 % (k = 2, about 95 %)',
      'fast spike: u = 5.770 %, fast spike',
      'not estimated: cut',
      'bare 2 % / 10 % band alone: FAIL',
    ])
  })
})
