import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, X } from 'lucide-react'
import { benchApi, getWebSocketUrl, isCancelled } from './api/client'
import { BoardCanvas } from './components/BoardCanvas'
import { SchematicView } from './components/SchematicView'
import { EventConsole } from './components/EventConsole'
import { InstrumentRack } from './components/InstrumentRack'
import { StudioHeader, type StudioView } from './components/shell/StudioHeader'
import { TransportBar } from './components/shell/TransportBar'
import { HistoryControls } from './components/shell/HistoryControls'
import { MacroSheet } from './components/MacroSheet'
import { DesignMacroSheet } from './components/DesignMacroSheet'
import { DeltaAudit } from './components/DeltaAudit'
import { EventTimeline } from './components/EventTimeline'
import { FloatingWindow } from './components/shell/FloatingWindow'
import { ImportWizard } from './components/shell/ImportWizard'
import { DesignView, activeSubcct } from './components/DesignView'
import { EvaluationPanel } from './components/EvaluationPanel'
import { RecombinePanel } from './components/RecombinePanel'
import type { DeckRunState } from './components/DeckRunPanel'
import { useDeltaAudit } from './hooks/useDeltaAudit'
import { PARTITIONS_EVENT } from './hooks/usePartitions'
import { applyProject, buildProject, downloadText, parseProject, partitionsKey } from './lib/project'
import type { Waveform } from './lib/importers'
import { useGlobalEstop } from './hooks/useGlobalEstop'
import { useUndoRedoKeys } from './hooks/useUndoRedoKeys'
import type { BoardStateSnapshot, CatalogResponse, EventRecord, SimJob } from './types/bench'
import type { DesignView as DesignData } from './types/design'

export default function App() {
  const [catalog, setCatalog] = useState<CatalogResponse | null>(null)
  const [state, setState] = useState<BoardStateSnapshot | null>(null)
  const [events, setEvents] = useState<EventRecord[]>([])
  const [wsConnected, setWsConnected] = useState(false)
  const [activeView, setActiveView] = useState<StudioView>('floorplan')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [errorBanner, setErrorBanner] = useState<string | null>(null)

  const [importOpen, setImportOpen] = useState(false)
  const [reference, setReference] = useState<Waveform | null>(null)
  const [deckRun, setDeckRun] = useState<DeckRunState | null>(null)
  const [design, setDesign] = useState<DesignData | null>(null)
  const [auditFloating, setAuditFloating] = useState(false)
  const audit = useDeltaAudit(useCallback((m: string) => setErrorBanner(m), []))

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
        benchApi
          .getDesign()
          .then((d) => !cancelled && setDesign(d.design))
          .catch(() => undefined)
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

  // The board profile can change at runtime (24-bay default, Rev-1 proof board): refetch the catalog.
  const profileId = state?.board_profile
  useEffect(() => {
    if (!profileId || !catalog || catalog.board_spec.profile_id === profileId) return
    let cancelled = false
    benchApi
      .getCatalog()
      .then((cat) => {
        if (!cancelled) setCatalog(cat)
      })
      .catch((err) => setErrorBanner(`Unable to reload the board catalog (${err instanceof Error ? err.message : String(err)}).`))
    return () => {
      cancelled = true
    }
  }, [profileId, catalog])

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
          } else if (msg.type === 'sim_job') {
            const job = msg.payload as SimJob
            const live = job.state === 'running' || job.state === 'cancelling'
            setState((prev) => (prev ? { ...prev, sim_job: live ? job : null } : prev))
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
      // a run the user cancelled is not an error: the event console says it stopped and nothing changed
      if (!isCancelled(err)) setErrorBanner(err instanceof Error ? err.message : String(err))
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

  // Undo / redo run in the daemon, so they pass the same interlocks as the edits they revert.
  // A refused step (bench energized, simulation running) surfaces the daemon's reason.
  const stepHistory = useCallback(
    (verb: 'undo' | 'redo', count = 1) =>
      runAction(verb, async () => {
        let res: { state: BoardStateSnapshot; design: DesignData | null } | null = null
        for (let i = 0; i < count; i++) res = verb === 'undo' ? await benchApi.undo() : await benchApi.redo()
        if (!res) return
        setState(res.state)
        setDesign(res.design)
        // undoing a project-tile registration or a board switch changes the tile library
        setCatalog(await benchApi.getCatalog())
      }),
    [runAction],
  )
  const canStep = busyAction === null
  useUndoRedoKeys(
    () => canStep && state?.history?.can_undo && void stepHistory('undo'),
    () => canStep && state?.history?.can_redo && void stepHistory('redo'),
  )

  const saveProject = async () => {
    if (!state) return
    let workspace: Record<string, unknown> | null = null
    if (design) {
      try {
        workspace = (await benchApi.exportDesign()).workspace
      } catch (err) {
        setErrorBanner(`Design not saved: ${err instanceof Error ? err.message : String(err)}`)
      }
    }
    const key = state.active_preset ?? 'custom'
    let partitions
    try {
      partitions = JSON.parse(window.localStorage.getItem(partitionsKey(key)) ?? 'null') ?? undefined
    } catch {
      partitions = undefined
    }
    const name =
      catalog?.presets.find((p) => p.id === state.active_preset)?.name ?? design?.name ?? 'Untitled bench'
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'bench'
    downloadText(`${slug}.tessera.json`, JSON.stringify(buildProject(state, name, partitions, workspace), null, 2))
  }

  const openProject = (file: File) =>
    runAction('open project', async () => {
      const project = parseProject(await file.text())
      await applyProject(project, state)
      if (project.partitions) {
        window.localStorage.setItem(partitionsKey('custom'), JSON.stringify(project.partitions))
        window.dispatchEvent(new Event(PARTITIONS_EVENT))
      }
      const snap = await benchApi.getState()
      setState(snap)
      setDesign((await benchApi.getDesign()).design)
    })

  const placeDesign = (refs?: string[]) =>
    runAction('place design', async () => {
      const res = await benchApi.placeDesign(refs)
      setState(res.state)
      setDesign(res.design)
      if (res.routing && !res.routing.success) {
        const failed = res.routing.failed.map(([net]) => net)
        setErrorBanner(`Placed, but ${failed.length} net(s) did not route: ${failed.slice(0, 6).join(', ')}`)
      }
    })

  const loadSubcct = (index: number) =>
    runAction('load sub-cct', async () => {
      const res = await benchApi.loadSubcct(index)
      setState(res.state)
      setDesign(res.design)
      setActiveView('floorplan')
      if (res.routing && !res.routing.success) {
        const failed = res.routing.failed.map(([net]) => net)
        setErrorBanner(`S${index} loaded, but ${failed.length} net(s) did not route: ${failed.slice(0, 6).join(', ')}`)
      }
    })

  const simulateSubcct = (index: number, mode: 'matrix' | 'ideal') =>
    runAction('sub-cct deck', async () => {
      const d = await benchApi.getSubcctDeck(index, mode)
      void simulateDeck(d.name, { [d.name]: d.text })
    })

  const runAudit = () => {
    if (!auditFloating) setActiveView('instruments')
    void audit.run()
  }

  const auditPanel = (
    <DeltaAudit
      state={state as NonNullable<typeof state>}
      result={audit.result}
      running={audit.running}
      onRun={() => void audit.run()}
      reference={reference}
      floating={auditFloating}
      onToggleFloat={() => setAuditFloating((f) => !f)}
    />
  )

  // "Simulate as-is" (ADR-002 stage 1): run an imported deck in sandboxed batch ngspice. The run
  // lives here, not in the wizard, so it keeps going and lands in the instrument dock.
  const simulateDeck = useCallback(async (deck: string, files: Record<string, string>, signals?: string[]) => {
    const startedAt = Date.now()
    setDeckRun({ deck, files, startedAt, status: 'running' })
    setActiveView('instruments')
    try {
      const result = await benchApi.runSpiceDeck({ deck_name: deck, files, ...(signals ? { signals } : {}) })
      setDeckRun((r) => (r && r.startedAt === startedAt ? { ...r, status: 'done', result } : r))
    } catch (err) {
      const error = err instanceof Error ? err.message : String(err)
      setDeckRun((r) => (r && r.startedAt === startedAt ? { ...r, status: 'error', error } : r))
    }
  }, [])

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
        onOpenProject={openProject}
        onSaveProject={saveProject}
        onImport={() => setImportOpen(true)}
        historyControls={
          <HistoryControls
            history={state?.history}
            busy={busyAction !== null}
            onUndo={() => void stepHistory('undo')}
            onRedo={() => void stepHistory('redo')}
            onUndoSteps={(n) => void stepHistory('undo', n)}
            onRedoSteps={(n) => void stepHistory('redo', n)}
          />
        }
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
      ) : activeView === 'design' ? (
        <DesignView
          catalog={catalog}
          state={state}
          design={design}
          busy={busyAction !== null}
          onImport={() => setImportOpen(true)}
          onPlace={placeDesign}
          onSettings={(settings) =>
            runAction('design settings', async () => {
              setDesign((await benchApi.updateDesignSettings(settings)).design)
            })
          }
          onClear={() =>
            runAction('clear design', async () => {
              await benchApi.clearDesign()
              setDesign(null)
              setState(await benchApi.getState())
            })
          }
          onDownloadDeck={() => benchApi.getDesignDeck()}
          onLoadSubcct={loadSubcct}
          onSimulateSubcct={simulateSubcct}
          onDownloadSubcctDeck={(index, mode) =>
            runAction('sub-cct deck', async () => {
              const d = await benchApi.getSubcctDeck(index, mode)
              downloadText(d.name, d.text)
            })
          }
          onPartition={(assign) =>
            runAction('partition design', async () => {
              setDesign((await benchApi.partitionDesign(assign)).design)
            })
          }
          onProjectTiles={(enabled) =>
            runAction('project tiles', async () => {
              setDesign((await benchApi.partitionDesign(undefined, true, enabled)).design)
            })
          }
          onRegisterProjectTile={(group, values, height_mm, board) =>
            runAction('register project tile', async () => {
              setDesign((await benchApi.registerProjectTile({ group, values, height_mm, board })).design)
              setCatalog(await benchApi.getCatalog())
            })
          }
          onRemoveProjectTile={(id) =>
            runAction('remove project tile', async () => {
              setDesign((await benchApi.removeProjectTile(id)).design)
            })
          }
          onDownloadBuildSheet={() =>
            runAction('build sheet', async () => {
              const r = await benchApi.getBuildSheet()
              downloadText(r.name, r.markdown)
            })
          }
        >
          {design?.partition && (
            <EvaluationPanel
              name={design.name}
              partition={design.partition}
              evaluation={design.evaluation ?? null}
              busy={busyAction !== null}
              simBusy={!!state.sim_busy}
              onEvaluate={(analyses) =>
                runAction('evaluate sub-ccts', async () => {
                  setDesign((await benchApi.evaluateDesign({ analyses })).design)
                })
              }
            />
          )}
          {design?.partition && (
            <RecombinePanel
              partition={design.partition}
              recombination={design.recombination ?? null}
              busy={busyAction !== null}
              simBusy={!!state.sim_busy}
              onRecombine={() =>
                runAction('recombine', async () => {
                  setDesign((await benchApi.recombineDesign()).design)
                })
              }
              onReport={() =>
                runAction('design report', async () => {
                  const r = await benchApi.getDesignReport()
                  downloadText(r.name, r.markdown)
                })
              }
            />
          )}
        </DesignView>
      ) : activeView === 'floorplan' ? (
        <div className="flex-1 min-h-0 flex flex-col">
          {design?.partition && design.partition.subccts.length > 0 && (
            <div className="shrink-0 px-3 py-1.5 border-b border-panel-850 flex items-center gap-1.5 text-[12px]" data-testid="subcct-stepper">
              <span className="text-panel-400 mr-1">{design.name} Sub-CCTs</span>
              {design.partition.subccts.map((sc) => {
                const on = activeSubcct(state.active_design, design.name) === sc.index
                return (
                  <button
                    key={sc.index}
                    type="button"
                    disabled={!sc.fits || busyAction !== null || state.power_enabled}
                    onClick={() => loadSubcct(sc.index)}
                    title={sc.fits ? `Load ${sc.name} on the board` : `${sc.name} does not fit the board`}
                    className={`h-6 px-2 rounded border font-mono cursor-pointer disabled:opacity-40 ${on ? 'border-signal-500 text-signal-100 bg-signal-900/40' : 'border-panel-700 text-panel-300'}`}
                  >
                    {sc.name}
                  </button>
                )
              })}
            </div>
          )}
          <BoardCanvas catalog={catalog} state={state} onAction={runAction} onDesign={setDesign} />
        </div>
      ) : activeView === 'schematic' ? (
        <SchematicView catalog={catalog} state={state} />
      ) : activeView === 'instruments' ? (
        <div className="flex-1 min-h-0 flex flex-col gap-2 p-2" data-testid="instrument-dock">
          <div className="flex-1 min-h-0 flex gap-2">
            {!auditFloating && <div className="w-[540px] shrink-0 overflow-y-auto">{auditPanel}</div>}
            <div className="flex-1 min-w-0 flex flex-col rounded-md border border-panel-800 overflow-hidden">
              <InstrumentRack
                state={state}
                onError={(m) => setErrorBanner(m)}
                deckRun={deckRun}
                onDeckRerun={(signals) => deckRun && void simulateDeck(deckRun.deck, deckRun.files, signals)}
                onReference={setReference}
              />
            </div>
          </div>
          <EventTimeline events={events} marks={audit.marks} />
        </div>
      ) : (
        design?.partition && design.partition.subccts.length > 0 ? (
          <DesignMacroSheet
            catalog={catalog}
            design={design}
            activeIndex={activeSubcct(state.active_design, design.name)}
            onOpenDesign={() => setActiveView('design')}
            onLoad={loadSubcct}
            locked={state.power_enabled || state.estop_latched}
          />
        ) : (
          <MacroSheet catalog={catalog} state={state} onOpenSchematic={() => setActiveView('schematic')} />
        )
      )}

      {state && auditFloating && <FloatingWindow title="Δ Audit">{auditPanel}</FloatingWindow>}

      {importOpen && catalog && state && (
        <ImportWizard
          catalog={catalog}
          state={state}
          onClose={() => setImportOpen(false)}
          onReference={setReference}
          onSimulate={(deck, files) => void simulateDeck(deck, files)}
          onImported={(d) => {
            setDesign(d)
            void benchApi.getState().then(setState)
          }}
          onPlaceDesign={() => {
            setImportOpen(false)
            setActiveView('floorplan')
            placeDesign()
          }}
          onOpenDesign={() => {
            setImportOpen(false)
            setActiveView('design')
          }}
        />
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
        onRunAudit={runAudit}
        auditRunning={audit.running}
        onCancelSim={(jobId) => {
          benchApi.cancelSim(jobId).catch((err) => setErrorBanner(err instanceof Error ? err.message : String(err)))
        }}
      />

      <EventConsole events={events} onClearLocal={() => setEvents([])} />
    </div>
  )
}
