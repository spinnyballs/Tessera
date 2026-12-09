/**
 * Netlist and waveform importers for the Import wizard. They only read and
 * map; placing tiles goes through the normal backend API afterwards.
 */

export interface ImportedPart {
  ref: string
  value: string
  footprint?: string
}

export interface ImportedNet {
  name: string
  nodes: Array<{ ref: string; pin: string }>
}

export interface ImportedNetlist {
  kind: 'kicad' | 'spice'
  parts: ImportedPart[]
  nets: ImportedNet[]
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

export function parseSpice(text: string): ImportedNetlist {
  const parts: ImportedPart[] = []
  const netNodes = new Map<string, ImportedNet['nodes']>()
  // Join "+" continuation lines, drop comments and dot-commands.
  const lines = text
    .split(/\r?\n/)
    .reduce<string[]>((acc, line) => {
      if (/^\s*\+/.test(line) && acc.length) acc[acc.length - 1] += ' ' + line.replace(/^\s*\+/, '')
      else acc.push(line)
      return acc
    }, [])
    .map((l) => l.replace(/[;$].*$/, '').trim())
    .filter((l) => l && !l.startsWith('*') && !l.startsWith('.'))
  for (const line of lines) {
    const tok = line.split(/\s+/)
    const ref = tok[0]
    const kind = ref[0].toUpperCase()
    let nodes: string[] = []
    let value = ''
    if (kind === 'X') {
      // Xname n1 n2 … subckt_name [params]
      const rest = tok.slice(1).filter((t) => !t.includes('='))
      value = rest[rest.length - 1] ?? ''
      nodes = rest.slice(0, -1)
    } else if ('RCLDVI'.includes(kind)) {
      nodes = tok.slice(1, 3)
      value = tok.slice(3).join(' ')
    } else if (kind === 'Q' || kind === 'M') {
      nodes = tok.slice(1, kind === 'M' ? 5 : 4)
      value = tok[kind === 'M' ? 5 : 4] ?? ''
    } else continue
    parts.push({ ref, value })
    nodes.forEach((n, i) => {
      if (!netNodes.has(n)) netNodes.set(n, [])
      netNodes.get(n)!.push({ ref, pin: String(i + 1) })
    })
  }
  const nets = [...netNodes.entries()].map(([name, nodes]) => ({ name, nodes }))
  return { kind: 'spice', parts, nets }
}

// ---------- Part → tile mapping ----------

/** Lower-case substrings that identify a Tessera tile from a part value. */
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
  ['INDUCTOR_10UH', ['10uh', '10µh']],
  ['SHUNT_100MOHM', ['0r1', '100m', '0.1']],
]

export function mapPartToTile(part: ImportedPart, knownTiles: string[]): string | null {
  const v = `${part.value} ${part.footprint ?? ''}`.toLowerCase()
  for (const [tile, aliases] of TILE_ALIASES) {
    if (!knownTiles.includes(tile)) continue
    if (tile === 'SHUNT_100MOHM' && !part.ref.toUpperCase().startsWith('R')) continue
    if (tile === 'INDUCTOR_10UH' && !part.ref.toUpperCase().startsWith('L')) continue
    if (aliases.some((a) => v.includes(a))) return tile
  }
  return null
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
