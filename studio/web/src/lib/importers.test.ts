import { describe, expect, it } from 'vitest'
import { detectImportKind, parseCsvWaveform, spiceIncludes, spiceLogicalLines, waveformSeconds } from './importers'

describe('SPICE include detection (the wizard asks for these files)', () => {
  it('finds top-level .include and .lib files once each, quotes stripped', () => {
    const deck = ['* title', '.include "models/opa172.lib"', '.lib tps5430.lib', '.INC models/opa172.lib', 'R1 a b 1k'].join('\n')
    expect(spiceIncludes(deck)).toEqual(['models/opa172.lib', 'tps5430.lib'])
  })

  it('ignores includes inside a .subckt and in comments', () => {
    const deck = [
      '.subckt AMP in out',
      '.include inner.lib',
      '.ends',
      '* .include commented.lib',
      'R1 a b 1k ; .include trailing.lib',
    ].join('\n')
    expect(spiceIncludes(deck)).toEqual([])
  })

  it('joins "+" continuation lines and handles CRLF files from Windows', () => {
    const lines = spiceLogicalLines('R1 a b\r\n+ 1k\r\nC1 a 0 1n')
    expect(lines.map((l) => l.split(/\s+/))).toEqual([
      ['R1', 'a', 'b', '1k'],
      ['C1', 'a', '0', '1n'],
    ])
  })
})

describe('reference waveform CSV', () => {
  it('reads a header with a time unit and scales to seconds', () => {
    const w = parseCsvWaveform('time (ms),v(out)\n0,0\n1,2.5\n2,5', 'scope.csv')
    expect(w.tUnit).toBe('ms')
    expect(w.v).toEqual([0, 2.5, 5])
    expect(waveformSeconds(w)).toEqual([0, 1e-3, 2e-3])
  })

  it('accepts headerless, semicolon and tab separated files, skipping junk rows', () => {
    expect(parseCsvWaveform('0;1\n1;2\nfoo;bar', 'a.csv')).toMatchObject({ t: [0, 1], v: [1, 2], tUnit: 's' })
    expect(parseCsvWaveform('t_us\tv\n0\t1\n5\t2', 'b.tsv')).toMatchObject({ t: [0, 5], tUnit: 'us' })
  })

  it('explains what is wrong with a file it cannot use', () => {
    expect(() => parseCsvWaveform('time', 'x.csv')).toThrow(/header and at least one row/)
    expect(() => parseCsvWaveform('t,v\na,b\nc,d', 'x.csv')).toThrow(/No numeric/)
  })

  it('routes files by extension', () => {
    expect(detectImportKind('Board.NET')).toBe('kicad')
    expect(detectImportKind('dual_fan_demo.cir')).toBe('spice')
    expect(detectImportKind('capture.csv')).toBe('csv')
    expect(detectImportKind('notes.txt')).toBeNull()
  })
})
