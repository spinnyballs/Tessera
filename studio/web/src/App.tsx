import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, X } from 'lucide-react'
import { benchApi, getWebSocketUrl } from './api/client'
import { BoardCanvas } from './components/BoardCanvas'
import { SchematicView } from './components/SchematicView'
import { EventConsole } from './components/EventConsole'
import { InstrumentRack } from './components/InstrumentRack'
import { StudioHeader, type StudioView } from './components/shell/StudioHeader'
import { TransportBar } from './components/shell/TransportBar'
import { StagedView } from './components/shell/StagedView'
import { useGlobalEstop } from './hooks/useGlobalEstop'
import type { BoardStateSnapshot, CatalogResponse, EventRecord } from './types/bench'

export default function App() {
  const [catalog, setCatalog] = useState<CatalogResponse | null>(null)
  const [state, setState] = useState<BoardStateSnapshot | null>(null)
  const [events, setEvents] = useState<EventRecord[]>([])
  const [wsConnected, setWsConnected] = useState(false)
  const [activeView, setActiveView] = useState<StudioView>('floorplan')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [errorBanner, setErrorBanner] = useState<string | null>(null)

  const wsRef = useRef<WebSocket | null>(null)

  // Initial REST hydration
  useEffect(() => {
    let cancelled = false
    Promise.all([benchApi.getCatalog(), benchApi.getState()])
      .then(([cat, snap]) => {
        if (cancelled) return
        setCatalog(cat)
        setState(snap)
        setEvents(snap.recent_events ?? [])
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorBanner(
            `Unable to connect to BenchBackend daemon (${err instanceof Error ? err.message : String(err)}).`,
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Live WebSocket stream with auto-reconnect
  useEffect(() => {
    let active = true
    let retryTimer: number | null = null

    const connect = () => {
      if (!active) return
      const ws = new WebSocket(getWebSocketUrl())
      wsRef.current = ws

      ws.onopen = () => {
        if (!active) return
        setWsConnected(true)
      }

      ws.onmessage = (evt) => {
        if (!active) return
        try {
          const msg = JSON.parse(evt.data) as { type: string; payload: unknown }
          if (msg.type === 'state_snapshot') {
            const snap = msg.payload as BoardStateSnapshot
            setState(snap)
            if (snap.recent_events && snap.recent_events.length > 0) {
              setEvents((prev) => {
                const byId = new Map<number, EventRecord>()
                for (const e of prev) byId.set(e.id, e)
                for (const e of snap.recent_events) byId.set(e.id, e)
                return Array.from(byId.values())
                  .sort((a, b) => a.id - b.id)
                  .slice(-250)
              })
            }
          } else if (msg.type === 'event') {
            const ev = msg.payload as EventRecord
            setEvents((prev) => {
              if (prev.some((p) => p.id === ev.id)) return prev
              return [...prev, ev].slice(-250)
            })
          } else if (msg.type === 'sim_status') {
            const st = msg.payload as { sim_busy?: boolean; sim_active_job?: string | null }
            if (typeof st.sim_busy === 'boolean') {
              setState((prev) =>
                prev
                  ? {
                      ...prev,
                      sim_busy: st.sim_busy ?? false,
                      sim_active_job: st.sim_active_job ?? null,
                    }
                  : prev,
              )
            }
          }
        } catch {
          // ignore malformed frames
        }
      }

      ws.onclose = () => {
        if (!active) return
        setWsConnected(false)
        retryTimer = window.setTimeout(connect, 1500)
      }

      ws.onerror = () => {
        ws.close()
      }
    }

    connect()
    return () => {
      active = false
      if (retryTimer !== null) window.clearTimeout(retryTimer)
      wsRef.current?.close()
    }
  }, [])

  const runAction = useCallback(async (label: string, fn: () => Promise<void>) => {
    setErrorBanner(null)
    setBusyAction(label)
    try {
      await fn()
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyAction(null)
    }
  }, [])

  const handleEstop = useCallback(() => {
    runAction('estop', async () => {
      const res = await benchApi.estop('operator_estop')
      setState(res.state)
    })
  }, [runAction])

  useGlobalEstop(handleEstop)

  return (
    <div className="h-screen w-screen flex flex-col overflow-hidden bg-panel-950 text-panel-100">
      <StudioHeader
        state={state}
        presets={catalog?.presets ?? []}
        wsConnected={wsConnected}
        view={activeView}
        onSelectView={setActiveView}
        onLoadPreset={(presetId) =>
          runAction('preset', async () => {
            const res = await benchApi.loadPreset(presetId)
            setState(res.state)
          })
        }
        onEstop={handleEstop}
        onClearEstop={() =>
          runAction('clear-estop', async () => {
            const res = await benchApi.clearEstop()
            setState(res.state)
          })
        }
        onReset={() =>
          runAction('reset', async () => {
            const res = await benchApi.resetBoard()
            setState(res.state)
          })
        }
        busyAction={busyAction}
      />

      {errorBanner && (
        <div
          data-testid="error-banner"
          className="shrink-0 bg-rose-950/90 border-b border-rose-600/80 px-4 py-2 text-[13px] text-rose-100 flex items-center justify-between gap-2"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 text-rose-400 shrink-0" />
            <span>{errorBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorBanner(null)}
            className="text-rose-300 hover:text-white cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {!catalog || !state ? (
        <div className="flex-1 flex items-center justify-center text-sm font-mono text-panel-400">
          Connecting to Tessera BenchBackend daemon...
        </div>
      ) : activeView === 'floorplan' ? (
        <BoardCanvas catalog={catalog} state={state} onAction={runAction} />
      ) : activeView === 'schematic' ? (
        <SchematicView state={state} />
      ) : activeView === 'instruments' ? (
        <InstrumentRack state={state} onError={(m) => setErrorBanner(m)} />
      ) : (
        <StagedView view={activeView} onOpenFloorplan={() => setActiveView('floorplan')} />
      )}

      <TransportBar
        state={state}
        busyAction={busyAction}
        onRoute={() =>
          runAction('route', async () => {
            const res = await benchApi.routeAll()
            setState(res.state)
          })
        }
        onEnergize={() =>
          runAction('energize', async () => {
            const res = await benchApi.energize()
            setState(res.state)
          })
        }
        onDeEnergize={() =>
          runAction('de-energize', async () => {
            const res = await benchApi.deEnergize()
            setState(res.state)
          })
        }
      />

      <EventConsole events={events} onClearLocal={() => setEvents([])} />
    </div>
  )
}
