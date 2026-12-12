import { pinLabel } from './pinLabels'
import type { BoardStateSnapshot, EndpointTuple, ZoneType } from '../types/bench'

export interface SchPin {
  key: string
  label: string
  x: number
  y: number
  side: 'L' | 'R'
}

export interface SchPart {
  id: string
  kind: 'tile' | 'external'
  title: string
  subtitle: string
  zone: ZoneType | null
  x: number
  y: number
  w: number
  h: number
  pins: SchPin[]
}

export interface SchNet {
  name: string
  points: Array<{ x: number; y: number; partId: string; side: 'L' | 'R' }>
  hub: { x: number; y: number }
}

export interface SchematicLayout {
  parts: SchPart[]
  nets: SchNet[]
  width: number
  height: number
}

const COL_X: Record<ZoneType, number> = { DIGITAL: 300, ANALOG: 640, POWER: 980 }
const PART_W = 180
const HEAD = 38
const ROW = 20
const GAP = 56

export function endpointKey(ep: EndpointTuple): string {
  return `${ep[0]}:${ep[1]}`
}

/**
 * Deterministic schematic layout over the same board state as the floorplan:
 * seated tiles in zone columns (D, A, P), instruments and RC banks on the
 * left, one hub per net with orthogonal wires to each pin.
 */
export function layoutSchematic(state: BoardStateSnapshot): SchematicLayout {
  const parts: SchPart[] = []
  const pinPos: Record<string, { x: number; y: number; partId: string; side: 'L' | 'R' }> = {}
  const colY: Record<ZoneType, number> = { DIGITAL: 40, ANALOG: 40, POWER: 40 }

  const bays = Object.keys(state.seated_tiles).sort()
  for (const bayId of bays) {
    const tile = state.seated_tiles[bayId]
    const zone = bayId.startsWith('D') ? 'DIGITAL' : bayId.startsWith('A') ? 'ANALOG' : 'POWER'
    const pins = Object.values(tile.pins).sort((a, b) => a.pin_num - b.pin_num)
    const left = pins.filter((_, i) => i % 2 === 0)
    const right = pins.filter((_, i) => i % 2 === 1)
    const rows = Math.max(left.length, right.length, 1)
    const x = COL_X[zone]
    const y = colY[zone]
    const h = HEAD + rows * ROW + 10
    const schPins: SchPin[] = []
    left.forEach((p, i) =>
      schPins.push({ key: `${bayId}:${p.pin_num}`, label: pinLabel(state, bayId, p.pin_num), x, y: y + HEAD + i * ROW + 10, side: 'L' }),
    )
    right.forEach((p, i) =>
      schPins.push({
        key: `${bayId}:${p.pin_num}`,
        label: pinLabel(state, bayId, p.pin_num),
        x: x + PART_W,
        y: y + HEAD + i * ROW + 10,
        side: 'R',
      }),
    )
    for (const p of schPins) pinPos[p.key] = { x: p.x, y: p.y, partId: bayId, side: p.side }
    parts.push({ id: bayId, kind: 'tile', title: tile.part_id, subtitle: bayId, zone, x, y, w: PART_W, h, pins: schPins })
    colY[zone] = y + h + GAP
  }

  // Instruments, RC banks and other non-bay endpoints referenced by nets.
  const external = new Map<string, Set<string>>()
  for (const net of state.nets) {
    for (const ep of net.endpoints) {
      if (state.seated_tiles[ep[0]]) continue
      if (!external.has(ep[0])) external.set(ep[0], new Set())
      external.get(ep[0])!.add(String(ep[1]))
    }
  }
  let ey = 40
  for (const [id, ports] of [...external.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    const list = [...ports].sort()
    const h = 30 + list.length * ROW
    const x = 40
    const schPins = list.map((port, i) => ({ key: `${id}:${port}`, label: port, x: x + 130, y: ey + 30 + i * ROW, side: 'R' as const }))
    for (const p of schPins) pinPos[p.key] = { x: p.x, y: p.y, partId: id, side: p.side }
    parts.push({
      id,
      kind: 'external',
      title: id,
      subtitle: id.startsWith('RC') ? 'RC bank' : 'instrument tap',
      zone: null,
      x,
      y: ey,
      w: 130,
      h,
      pins: schPins,
    })
    ey += h + 28
  }

  const nets: SchNet[] = []
  state.nets.forEach((net, i) => {
    const points = net.endpoints
      .map((ep) => pinPos[endpointKey(ep)])
      .filter((p): p is { x: number; y: number; partId: string; side: 'L' | 'R' } => !!p)
    if (points.length < 2) return
    const hx = points.reduce((a, p) => a + p.x, 0) / points.length
    const hy = points.reduce((a, p) => a + p.y, 0) / points.length + ((i % 3) - 1) * 12
    nets.push({ name: net.name, points, hub: { x: hx, y: hy } })
  })

  const width = Math.max(COL_X.POWER + PART_W + 80, 900)
  const height = Math.max(colY.DIGITAL, colY.ANALOG, colY.POWER, ey, 500) + 40
  return { parts, nets, width, height }
}
