import { useCallback, useEffect, useState } from 'react'
import { partitionsKey } from '../lib/project'

export type ExecTarget = 'HW' | 'SIM'

/** How a boundary net crosses between Sub-CCTs. Never real-time lockstep. */
export type CouplingMode = 'AWG_REPLAY' | 'SCOPE_PWL' | 'TWO_PORT'

export const PARTITIONS_EVENT = 'tessera:partitions'

export interface PartitionState {
  /** bay id → Sub-CCT number. Unassigned bays belong to #1. */
  assign: Record<string, number>
  /** Sub-CCT number → where it runs. Rev-1 allows at most one HW board. */
  exec: Record<number, ExecTarget>
  count: number
  /** boundary net → coupling mode chosen on the macro sheet */
  coupling?: Record<string, CouplingMode>
}

const EMPTY: PartitionState = { assign: {}, exec: { 1: 'HW' }, count: 1 }

function load(key: string): PartitionState {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return EMPTY
    const parsed = JSON.parse(raw) as PartitionState
    if (typeof parsed.count !== 'number' || typeof parsed.assign !== 'object') return EMPTY
    return parsed
  } catch {
    return EMPTY
  }
}

/**
 * Sub-CCT partitioning, kept client-side per preset until the backend grows a
 * SystemProject model (stage 4 saves it into *.tessera.json).
 */
export function usePartitions(projectKey: string) {
  const storageKey = partitionsKey(projectKey)
  const [part, setPart] = useState<PartitionState>(() => load(storageKey))

  const [seenKey, setSeenKey] = useState(storageKey)
  if (seenKey !== storageKey) {
    setSeenKey(storageKey)
    setPart(load(storageKey))
  }

  useEffect(() => {
    // A project open writes partitions straight to storage; pick them up.
    const onExternal = () => setPart(load(storageKey))
    window.addEventListener(PARTITIONS_EVENT, onExternal)
    return () => window.removeEventListener(PARTITIONS_EVENT, onExternal)
  }, [storageKey])

  useEffect(() => {
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(part))
    } catch {
      // storage full or disabled: partitions stay in memory
    }
  }, [storageKey, part])

  const subcctOf = useCallback((bayId: string) => part.assign[bayId] ?? 1, [part.assign])

  const assign = useCallback((bays: string[], k: number) => {
    setPart((prev) => {
      const next = { ...prev.assign }
      for (const b of bays) next[b] = k
      return { ...prev, assign: next, count: Math.max(prev.count, k), exec: { ...prev.exec, [k]: prev.exec[k] ?? 'SIM' } }
    })
  }, [])

  const addSubcct = useCallback(() => {
    const created = part.count + 1
    setPart((prev) => ({ ...prev, count: Math.max(prev.count, created), exec: { ...prev.exec, [created]: prev.exec[created] ?? 'SIM' } }))
    return created
  }, [part.count])

  /** Move the single HW board to Sub-CCT k; every other Sub-CCT becomes simulated. */
  const setHardware = useCallback((k: number) => {
    setPart((prev) => {
      const exec: Record<number, ExecTarget> = {}
      for (let i = 1; i <= prev.count; i++) exec[i] = i === k ? 'HW' : 'SIM'
      return { ...prev, exec }
    })
  }, [])

  const setCoupling = useCallback((net: string, mode: CouplingMode) => {
    setPart((prev) => ({ ...prev, coupling: { ...(prev.coupling ?? {}), [net]: mode } }))
  }, [])

  const reset = useCallback(() => setPart(EMPTY), [])

  return { part, subcctOf, assign, addSubcct, setHardware, setCoupling, reset }
}
