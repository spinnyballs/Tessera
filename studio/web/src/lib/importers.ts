/**
 * Client-side helpers for the Import wizard: reference waveforms (.csv) and the list of
 * include files a SPICE deck needs. Netlists are parsed by the daemon into the design IR.
 */

export interface Waveform {
  name: string
  t: number[]
  v: number[]
  /** Unit of `t` as read from the header, defaulting to seconds. */
  tUnit: string
}

// ---------- SPICE include list ----------

/** One logical SPICE line: "+" continuations joined, comments removed. */
export function spiceLogicalLines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .reduce<string[]>((acc, line) => {
      if (/^\s*\+/.test(line) && acc.length) acc[acc.length - 1] += ' ' + line.replace(/^\s*\+/, '')
      else acc.push(line)
      return acc
    }, [])
    .map((l) => l.replace(/;.*$|\$\s.*$|\/\/.*$/, '').trim())
    .filter((l) => l && !l.startsWith('*'))
}

/**
 * Files a deck pulls in with top-level `.include` / `.lib` lines, so the wizard can ask for them.
 * Parsing itself happens in the daemon (design IR, ADR-002 stage 2).
 */
export function spiceIncludes(text: string): string[] {
  const out: string[] = []
  let depth = 0
  for (const line of spiceLogicalLines(text)) {
    const low = line.toLowerCase()
    if (low.startsWith('.subckt')) depth++
    else if (low.startsWith('.ends')) depth = Math.max(0, depth - 1)
    else if (!depth && /^\.(include|inc|lib)\s/.test(low)) {
      const target = line.split(/\s+/)[1]?.replace(/^["']|["']$/g, '')
      if (target && !out.includes(target)) out.push(target)
    }
  }
  return out
}

// ---------- Reference waveform CSV ----------

const UNIT_SCALE: Record<string, number> = { s: 1, ms: 1e-3, us: 1e-6, µs: 1e-6, ns: 1e-9 }

export function parseCsvWaveform(text: string, name: string): Waveform {
  const rows = text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
  if (rows.length < 2) throw new Error('CSV needs a header and at least one row.')
  const sep = rows[0].includes(';') ? ';' : rows[0].includes('\t') ? '\t' : ','
  const header = rows[0].split(sep).map((h) => h.trim().toLowerCase())
  const numeric = !Number.isNaN(Number(header[0]))
  const dataRows = numeric ? rows : rows.slice(1)
  const unitMatch = numeric ? null : header[0].match(/\((s|ms|us|µs|ns)\)|_(s|ms|us|ns)$/)
  const tUnit = unitMatch ? (unitMatch[1] ?? unitMatch[2]) : 's'
  const t: number[] = []
  const v: number[] = []
  for (const r of dataRows) {
    const cells = r.split(sep)
    const a = Number(cells[0])
    const b = Number(cells[1])
    if (Number.isFinite(a) && Number.isFinite(b)) {
      t.push(a)
      v.push(b)
    }
  }
  if (t.length < 2) throw new Error('No numeric time/value rows found (expected two columns: time, value).')
  return { name, t, v, tUnit }
}

export function waveformSeconds(w: Waveform): number[] {
  const k = UNIT_SCALE[w.tUnit] ?? 1
  return w.t.map((x) => x * k)
}

export function detectImportKind(filename: string): 'kicad' | 'spice' | 'csv' | null {
  const f = filename.toLowerCase()
  if (f.endsWith('.net')) return 'kicad'
  if (f.endsWith('.cir') || f.endsWith('.subckt') || f.endsWith('.sp') || f.endsWith('.spice')) return 'spice'
  if (f.endsWith('.csv') || f.endsWith('.tsv')) return 'csv'
  return null
}
