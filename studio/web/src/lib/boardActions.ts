import { benchApi } from '../api/client'
import type { BoardStateSnapshot } from '../types/bench'

/** Re-wire a net onto an ADG1414 HV_ABUS lane (±15 V) and route again: the fix for CROSSPOINT_OVERVOLTAGE. */
export async function moveNetToHv(state: BoardStateSnapshot, netName: string): Promise<void> {
  const net = state.nets.find((n) => n.name === netName)
  if (!net) throw new Error(`There is no net '${netName}' on the board.`)
  await benchApi.disconnectNet(net.name)
  await benchApi.connectNet({
    name: net.name,
    endpoints: net.endpoints,
    net_class: 'HV_ANALOG',
    est_current_ma: net.est_current_ma,
    max_voltage_v: net.max_voltage_v,
    min_voltage_v: net.min_voltage_v,
  })
  await benchApi.routeAll()
}
