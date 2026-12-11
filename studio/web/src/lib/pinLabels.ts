import type { BoardStateSnapshot, EndpointTuple } from '../types/bench'

/** Longest pin label the bench accepts (matches `PIN_LABEL_MAX_LEN` in spec.py). */
export const PIN_LABEL_MAX = 24

/** The design's alias for a pin (per board, saved with the project), if any. */
export function pinAlias(state: BoardStateSnapshot, bay: string, pin: number | string): string | undefined {
  return state.pin_labels?.[bay]?.[String(pin)] || undefined
}

/** The label the tile itself carries (a project tile's ID chip), if any. */
export function tilePinLabel(state: BoardStateSnapshot, bay: string, pin: number | string): string | undefined {
  return state.seated_tiles[bay]?.pins[String(pin)]?.label || undefined
}

/**
 * What a pin is called on screen: the design alias, else the tile's own label, else the
 * canonical pin name. Nets, routing and ERC never use this: they work on pin numbers.
 */
export function pinLabel(state: BoardStateSnapshot, bay: string, pin: number | string): string {
  const def = state.seated_tiles[bay]?.pins[String(pin)]
  return pinAlias(state, bay, pin) || def?.label || def?.name || `P${pin}`
}

/** True when the pin shows a user's name rather than the tile's canonical one. */
export function isRenamed(state: BoardStateSnapshot, bay: string, pin: number | string): boolean {
  return !!(pinAlias(state, bay, pin) ?? tilePinLabel(state, bay, pin))
}

/** `A0:6`, or `A0:6 Vout` once the pin has been renamed. Instruments and RC ports stay as they are. */
export function endpointText(state: BoardStateSnapshot, ep: EndpointTuple): string {
  const key = `${ep[0]}:${ep[1]}`
  return state.seated_tiles[ep[0]] && isRenamed(state, ep[0], ep[1]) ? `${key} ${pinLabel(state, ep[0], ep[1])}` : key
}
