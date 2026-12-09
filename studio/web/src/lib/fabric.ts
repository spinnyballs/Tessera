/**
 * Routing-fabric classes for the floorplan overlay. Each class gets a colour
 * and a stroke pattern, so classes stay distinguishable without colour.
 * None of these reuse the locked safety hues (see index.css).
 */
export type FabricClass = 'ABUS' | 'HV_ABUS' | 'BRIDGE' | 'OD_BUS' | 'FPGA_CROSSBAR' | 'POWER_RELAY' | 'OTHER'

export interface FabricStyle {
  id: FabricClass
  label: string
  spec: string
  color: string
  width: number
  dash?: string
  /** Draw a dark core line on top: reads as a heavy, insulated HV lane. */
  core?: boolean
}

export const FABRIC_STYLES: Record<FabricClass, FabricStyle> = {
  ABUS: { id: 'ABUS', label: 'ABUS', spec: 'CH446Q ±6 V', color: '#b49cff', width: 2 },
  HV_ABUS: { id: 'HV_ABUS', label: 'HV_ABUS', spec: 'ADG1414 ±15 V', color: '#b49cff', width: 5, core: true },
  BRIDGE: { id: 'BRIDGE', label: 'BRIDGE', spec: 'A↔D', color: '#e3e5df', width: 1.6, dash: '6 3' },
  OD_BUS: { id: 'OD_BUS', label: 'OD_BUS', spec: 'SN74CB3Q', color: '#4fb3da', width: 2, dash: '2 3' },
  FPGA_CROSSBAR: { id: 'FPGA_CROSSBAR', label: 'FPGA_XBAR', spec: 'iCE40', color: '#4fb3da', width: 2 },
  POWER_RELAY: { id: 'POWER_RELAY', label: 'POWER_RELAY', spec: '5 A / 40 V', color: '#f0839a', width: 5 },
  OTHER: { id: 'OTHER', label: 'DIRECT', spec: '', color: '#a7aba0', width: 1.5, dash: '1 3' },
}

export const FABRIC_ORDER: FabricClass[] = ['ABUS', 'HV_ABUS', 'BRIDGE', 'OD_BUS', 'FPGA_CROSSBAR', 'POWER_RELAY']

export function fabricClass(resource: string): FabricClass {
  if (resource.startsWith('HV_ABUS')) return 'HV_ABUS'
  if (resource.startsWith('ABUS')) return 'ABUS'
  if (resource.startsWith('BRIDGE')) return 'BRIDGE'
  if (resource.startsWith('OD_BUS')) return 'OD_BUS'
  if (resource.startsWith('FPGA')) return 'FPGA_CROSSBAR'
  if (resource.startsWith('PWR_') || resource.startsWith('POWER')) return 'POWER_RELAY'
  return 'OTHER'
}

/** CH446Q crosspoint limit on ABUS since P0.7. */
export const ABUS_LIMIT_V = 6.0
