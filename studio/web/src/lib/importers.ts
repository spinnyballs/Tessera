/**
 * Netlist and waveform importers for the Import wizard. They only read and
 * map; placing tiles goes through the normal backend API afterwards.
 */

export interface ImportedPart {
  ref: string
  value: string
  footprint?: string
  /** SPICE: subcircuit name of an X instance, and the parts inside it (one level per nesting). */
  subckt?: string
  children?: ImportedPart[]
  /** SPICE: false when the deck instantiates a subcircuit it never defines. */
  defined?: boolean
  nodes?: string[]
  /** Resistor in series with a capacitor (its ESR), never a current shunt. */
  esr?: boolean
}

export interface ImportedNet {
  name: string
  nodes: Array<{ ref: string; pin: string }>
}

export interface ImportedNetlist {
  kind: 'kicad' | 'spice'
  parts: ImportedPart[]
  nets: ImportedNet[]
  /** SPICE: number of .subckt definitions, and the files named by top-level .include/.lib lines. */
  subcktCount?: number
  includes?: string[]
}

export interface Waveform {
  name: string
  t: number[]
  v: number[]
  /** Unit of `t` as read from the header, defaulting to seconds. */
  tUnit: string
}

// ---------- KiCad .net (S-expression) ----------

type SExpr = string | SExpr[]

function parseSExpr(text: string): SExpr[] {
  const tokens = text.match(/\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+/g) ?? []
  const stack: SExpr[][] = [[]]
  for (const tok of tokens) {
    if (tok === '(') stack.push([])
    else if (tok === ')') {
      const done = stack.pop()
      if (!done || !stack.length) throw new Error('Unbalanced parentheses in netlist.')
      stack[stack.length - 1].push(done)
    } else stack[stack.length - 1].push(tok.startsWith('"') ? tok.slice(1, -1) : tok)
  }
  if (stack.length !== 1) throw new Error('Unbalanced parentheses in netlist.')
  return stack[0]
}

const head = (e: SExpr) => (Array.isArray(e) && typeof e[0] === 'string' ? e[0] : null)
const child = (e: SExpr, name: string) => (Array.isArray(e) ? e.find((c) => head(c) === name) : undefined)
const children = (e: SExpr, name: string) => (Array.isArray(e) ? e.filter((c) => head(c) === name) : [])
const val = (e: SExpr | undefined) => (Array.isArray(e) && typeof e[1] === 'string' ? e[1] : '')

export function parseKicadNet(text: string): ImportedNetlist {
  const root = parseSExpr(text).find((e) => head(e) === 'export')
  if (!root) throw new Error('No (export …) block: is this a KiCad .net file?')
  const comps = child(root, 'components')
  const parts = children(comps ?? [], 'comp').map((c) => ({
    ref: val(child(c, 'ref')),
    value: val(child(c, 'value')),
    footprint: val(child(c, 'footprint')) || undefined,
  }))
  const netsBlock = child(root, 'nets')
  const nets = children(netsBlock ?? [], 'net').map((n) => ({
    name: val(child(n, 'name')),
    nodes: children(n, 'node').map((nd) => ({ ref: val(child(nd, 'ref')), pin: val(child(nd, 'pin')) })),
  }))
  return { kind: 'kicad', parts, nets }
}

// ---------- SPICE .cir / .subckt ----------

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

interface SpiceElement {
  ref: string
  kind: string
  nodes: string[]
  value: string
  /** Subcircuit name for X instances. */
  subckt?: string
}

function parseSpiceElement(line: string): SpiceElement | null {
  const tok = line.split(/\s+/)
  const ref = tok[0]
  const kind = ref[0].toUpperCase()
  if (kind === 'X') {
    // Xname n1 n2 … subckt_name [params]
    const rest = tok.slice(1).filter((t) => !t.includes('='))
    const subckt = rest[rest.length - 1] ?? ''
    return { ref, kind, nodes: rest.slice(0, -1), value: subckt, subckt }
  }
  if ('RCLDVIBSW'.includes(kind)) {
    const n = kind === 'S' ? 4 : 2
    return { ref, kind, nodes: tok.slice(1, 1 + n), value: tok.slice(1 + n).join(' ') }
  }
  if ('EG'.includes(kind)) return { ref, kind, nodes: tok.slice(1, 5), value: tok.slice(5).join(' ') }
  if ('FH'.includes(kind)) return { ref, kind, nodes: tok.slice(1, 3), value: tok.slice(3).join(' ') }
  if (kind === 'Q' || kind === 'M' || kind === 'J') {
    const n = kind === 'M' ? 4 : 3
    return { ref, kind, nodes: tok.slice(1, 1 + n), value: tok[1 + n] ?? '' }
  }
  return null
}

/**
 * Parse a SPICE deck. Only the top-level circuit becomes parts and nets; `.subckt`
 * definitions are kept as definitions (not flattened in), and each X instance carries the
 * values of the parts inside its subcircuit so it can map onto tiles.
 */
export function parseSpice(text: string): ImportedNetlist {
  const lines = spiceLogicalLines(text)
  // The first line of a SPICE deck is its title, unless the file starts straight with a dot-command.
  const raw = text.replace(/^﻿/, '').split(/\r?\n/).find((l) => l.trim()) ?? ''
  if (raw.trim() && !raw.trim().startsWith('*') && !raw.trim().startsWith('.') && lines[0] === raw.trim()) lines.shift()

  const subckts = new Map<string, SpiceElement[]>()
  const top: SpiceElement[] = []
  const stack: string[] = []
  const includes: string[] = []
  for (const line of lines) {
    const low = line.toLowerCase()
    if (low.startsWith('.subckt')) {
      const name = line.split(/\s+/)[1]?.toUpperCase() ?? ''
      stack.push(name)
      subckts.set(name, [])
      continue
    }
    if (low.startsWith('.ends')) {
      stack.pop()
      continue
    }
    if (/^\.(include|inc|lib)\s/.test(low) && !stack.length) {
      const target = line.split(/\s+/)[1]?.replace(/^["']|["']$/g, '')
      if (target && !includes.includes(target)) includes.push(target)
      continue
    }
    if (low.startsWith('.')) continue
    const el = parseSpiceElement(line)
    if (!el) continue
    if (stack.length) subckts.get(stack[stack.length - 1])?.push(el)
    else top.push(el)
  }

  // A pure .subckt library has no top-level circuit: show the parts of its outermost subcircuits.
  let circuit = top
  if (!circuit.length && subckts.size) {
    const used = new Set([...subckts.values()].flat().flatMap((e) => (e.subckt ? [e.subckt.toUpperCase()] : [])))
    circuit = [...subckts.entries()].filter(([n]) => !used.has(n)).flatMap(([, els]) => els)
  }

  const contents = (name: string, seen: Set<string>): ImportedPart[] => {
    const els = subckts.get(name.toUpperCase())
    if (!els || seen.has(name.toUpperCase())) return []
    const next = new Set(seen).add(name.toUpperCase())
    return els.map((e) => toPart(e, next))
  }
  const toPart = (e: SpiceElement, seen: Set<string>): ImportedPart => ({
    ref: e.ref,
    value: e.value,
    ...(e.subckt ? { subckt: e.subckt, children: contents(e.subckt, seen), defined: subckts.has(e.subckt.toUpperCase()) } : {}),
    nodes: e.nodes,
  })

  const parts = circuit.map((e) => toPart(e, new Set()))
  const netNodes = new Map<string, ImportedNet['nodes']>()
  circuit.forEach((e) =>
    e.nodes.forEach((n, i) => {
      if (!netNodes.has(n)) netNodes.set(n, [])
      netNodes.get(n)!.push({ ref: e.ref, pin: String(i + 1) })
    }),
  )
  const nets = [...netNodes.entries()].map(([name, nodes]) => ({ name, nodes }))
  return markEsrResistors({ kind: 'spice', parts, nets, subcktCount: subckts.size, includes })
}

// ---------- Part → tile mapping ----------

const SI_SCALE: Record<string, number> = { t: 1e12, g: 1e9, meg: 1e6, k: 1e3, m: 1e-3, u: 1e-6, µ: 1e-6, n: 1e-9, p: 1e-12, f: 1e-15 }

/** Read a SPICE / BOM component value: "100m", "0.1", "0R1", "10uH", "4k7". NaN if it is not a number. */
export function parseSpiceValue(raw: string): number {
  const v = raw.trim().toLowerCase().replace(/^\{|\}$/g, '')
  // R/K/M-notation with the multiplier as decimal point: 0r1, 4k7, 2u2
  const rk = v.match(/^(\d+)(r|k|meg|m|u|µ|n|p)(\d+)(?:ohm|Ω|h|f)?$/)
  if (rk) return Number(`${rk[1]}.${rk[3]}`) * (rk[2] === 'r' ? 1 : SI_SCALE[rk[2]])
  const m = v.match(/^([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|t|g|k|m|u|µ|n|p|f)?/)
  if (!m) return Number.NaN
  return Number(m[1]) * (m[2] ? SI_SCALE[m[2]] : 1)
}

const near = (x: number, target: number, tol = 0.01) => Number.isFinite(x) && Math.abs(x - target) <= tol * target

/** Lower-case substrings that identify a Tessera tile from a part value or subcircuit name. */
const TILE_ALIASES: Array<[string, string[]]> = [
  ['RP2040_XIAO', ['rp2040', 'xiao']],
  ['ESP32C3_MINI', ['esp32-c3', 'esp32c3']],
  ['BME280_I2C', ['bme280']],
  ['SHT40_I2C', ['sht40', 'sht4x']],
  ['MCP3202_SPI_ADC', ['mcp3202']],
  ['ADS1115_ADC', ['ads1115', 'ads111']],
  ['OPA172_OPAMP', ['opa172']],
  ['LM358_DUAL_OPAMP', ['lm358']],
  ['INA219_CSA', ['ina219', 'ina180']],
  ['TPS5430_BUCK', ['tps5430']],
]

/** Tiles that hold more than one instance of a part (both halves of a dual op-amp). */
const TILE_CHANNELS: Record<string, number> = { LM358_DUAL_OPAMP: 2 }

/** Map one part by its own value (no hierarchy). */
export function mapPartToTile(part: ImportedPart, knownTiles: string[]): string | null {
  const v = `${part.value} ${part.footprint ?? ''}`.toLowerCase()
  const kind = part.ref[0]?.toUpperCase()
  for (const [tile, aliases] of TILE_ALIASES) {
    if (knownTiles.includes(tile) && aliases.some((a) => v.includes(a))) return tile
  }
  // Passives by value, not by substring: "0.15" or "0.12" is not a 0.1 R shunt.
  if (kind === 'L' && knownTiles.includes('INDUCTOR_10UH') && near(parseSpiceValue(part.value), 10e-6)) return 'INDUCTOR_10UH'
  if (kind === 'R' && knownTiles.includes('SHUNT_100MOHM') && near(parseSpiceValue(part.value), 0.1) && !part.esr) return 'SHUNT_100MOHM'
  return null
}

/**
 * Map a part, looking inside its subcircuit when the instance itself does not name a tile:
 * an X instance of BUCK_STAGE becomes the TPS5430 and 10 uH tiles it contains.
 */
export function mapPartToTiles(part: ImportedPart, knownTiles: string[]): string[] {
  const own = mapPartToTile(part, knownTiles)
  if (own) return [own]
  if (!part.children?.length) return []
  const found = part.children.flatMap((c) => mapPartToTiles(c, knownTiles))
  const counts = new Map<string, number>()
  found.forEach((t) => counts.set(t, (counts.get(t) ?? 0) + 1))
  return [...counts.entries()].flatMap(([t, n]) => Array<string>(Math.ceil(n / (TILE_CHANNELS[t] ?? 1))).fill(t))
}

/**
 * Mark resistors that are the ESR of a capacitor (a node shared only with one capacitor), so a
 * low-value ESR resistor is not mistaken for a current shunt.
 */
export function markEsrResistors(netlist: ImportedNetlist): ImportedNetlist {
  const byNet = new Map(netlist.nets.map((n) => [n.name, n.nodes]))
  const byRef = new Map(netlist.parts.map((p) => [p.ref, p]))
  for (const p of netlist.parts) {
    if (p.ref[0]?.toUpperCase() !== 'R' || !p.nodes) continue
    p.esr = p.nodes.some((n) => {
      if (n === '0') return false
      const others = (byNet.get(n) ?? []).filter((x) => x.ref !== p.ref)
      return others.length === 1 && others[0].ref[0]?.toUpperCase() === 'C' && !!byRef.get(others[0].ref)
    })
  }
  return netlist
}

/** Plain resistors and capacitors map onto the RC banks instead of a tile. */
export function isRcBankCandidate(part: ImportedPart): boolean {
  const k = part.ref[0]?.toUpperCase()
  return (k === 'R' || k === 'C') && mapPartToTile(part, ['SHUNT_100MOHM']) === null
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
