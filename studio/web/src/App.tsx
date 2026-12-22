import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Lightbulb, X } from 'lucide-react'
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
import { LinkLostBanner } from './components/shell/LinkLostBanner'
import { ImportWizard } from './components/shell/ImportWizard'
import { DesignView, activeSubcct } from './components/DesignView'
import { EvaluationPanel } from './components/EvaluationPanel'
import { RecombinePanel } from './components/RecombinePanel'
import type { DeckRunState } from './components/DeckRunPanel'
import { useDeltaAudit } from './hooks/useDeltaAudit'
import { PARTITIONS_EVENT, type PartitionState } from './hooks/usePartitions'
import { applyProject, buildProject, downloadText, parseProject, partitionsKey } from './lib/project'
import type { Waveform } from './lib/importers'
import { useGlobalEstop } from './hooks/useGlobalEstop'
import { PanelBoundary } from './components/shell/ErrorBoundary'
import { shareStructure } from './lib/shareStructure'
import { boardTitle } from './lib/benchTitle'
import { IssueDialog, RefChips } from './components/shell/IssueDialog'
import {
  emptyRefs,
  energizeRefusal,
  issueFromError,
  withUndo,
  lockedIssue,
  unroutedIssue,
  type Issue,
  type IssueAction,
  type IssueRefs,
} from './lib/issues'
import { LockProvider, LockShield, type LockApi } from './lib/lock'
import { isCircuitLocked } from './lib/safety'
import { LinkProvider } from './lib/link'
import { moveNetToHv } from './lib/boardActions'
import type { BoardFocus } from './components/BoardCanvas'
import { useUndoRedoKeys } from './hooks/useUndoRedoKeys'
import type { BoardStateSnapshot, CatalogResponse, EventRecord, SimJob } from './types/bench'
import type { DesignView as DesignData } from './types/design'

const VIEW_NAMES: Record<StudioView, string> = {
  design: 'Design',
  macro: 'System Macro Sheet',
  schematic: 'Sub-CCT Schematic',
  floorplan: 'Floorplan',
  instruments: 'Instruments',
}

/** Keyboard bypass links (audit UX-07): hidden until focused, first in the tab order. */
function SkipLinks() {
  const jump = (id: string) => (e: React.MouseEvent | React.KeyboardEvent) => {
    e.preventDefault()
    document.getElementById(id)?.focus()
  }
  const cls =
    'sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[100] focus:px-3 focus:py-2 focus:rounded-md focus:bg-signal-800 focus:text-white focus:text-[14px] focus:font-semibold focus:outline-2 focus:outline-signal-300'
  return (
    <nav aria-label="Skip links" data-testid="skip-links">
      <a href="#estop-button" onClick={jump('estop-button')} className={cls}>
        Skip to E-STOP and safety controls
      </a>
      <a href="#main-view" onClick={jump('main-view')} className={cls}>
        Skip to main view
      </a>
      <a href="#transport-bar" onClick={jump('transport-bar')} className={cls}>
        Skip to Route, Energize and Run
      </a>
    </nav>
  )
}

export default function App() {
  const [catalog, setCatalog] = useState<CatalogResponse | null>(null)
  const [state, setRawState] = useState<BoardStateSnapshot | null>(null)
  // Every snapshot goes through structural sharing: unchanged parts keep their identity, and an
  // identical snapshot does not re-render at all (audit FE-06).
  const setState = useCallback(
    (next: BoardStateSnapshot | null | ((prev: BoardStateSnapshot | null) => BoardStateSnapshot | null)) =>
      setRawState((prev) => {
        const n = typeof next === 'function' ? next(prev) : next
        return prev && n ? shareStructure(prev, n) : n
      }),
    [],
  )
  const [events, setEvents] = useState<EventRecord[]>([])
  // Up only once the daemon has sent its state over this connection: an open socket alone proves nothing.
  const [linkUp, setLinkUp] = useState(false)
  const [linkLostAt, setLinkLostAt] = useState<Date | null>(null)
  const [activeView, setActiveView] = useState<StudioView>('floorplan')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  // Non-blocking problems show in the banner; refusals caused by bench state open a dialog.
  const [banner, setBanner] = useState<Issue | null>(null)
  const setErrorBanner = useCallback((m: string | null) => setBanner(m ? issueFromError(new Error(m)) : null), [])
  const [issue, setIssue] = useState<Issue | null>(null)
  // what to run again after "De-energize and retry"
  const retryRef = useRef<(() => Promise<void>) | null>(null)
  const [boardFocus, setBoardFocus] = useState<BoardFocus | null>(null)

  const [importOpen, setImportOpen] = useState(false)
  const [reference, setReference] = useState<Waveform | null>(null)
  const [deckRun, setDeckRun] = useState<DeckRunState | null>(null)
  const [design, setDesign] = useState<DesignData | null>(null)
  const [auditFloating, setAuditFloating] = useState(false)
  const audit = useDeltaAudit(setErrorBanner)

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
          .catch((err: unknown) => {
            if (!cancelled) setBanner(issueFromError(err, 'load the imported design'))
          })
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorBanner(`Unable to connect to BenchBackend daemon (${err instanceof Error ? err.message : String(err)}).`)
        }
      })
    return () => {
      cancelled = true
    }
  }, [setErrorBanner, setState])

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
  }, [profileId, catalog, setErrorBanner])

  // Live WebSocket stream with auto-reconnect
  useEffect(() => {
    let active = true
    let retryTimer: number | null = null

    const connect = () => {
      if (!active) return
      const ws = new WebSocket(getWebSocketUrl())
      wsRef.current = ws
      let up = false

      ws.onmessage = (evt) => {
        if (!active) return
        try {
          const msg = JSON.parse(String(evt.data)) as { type: string; payload: unknown }
          if (msg.type === 'state_snapshot') {
            const snap = msg.payload as BoardStateSnapshot
            setState(snap)
            up = true
            setLinkUp(true)
            setLinkLostAt(null)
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
        } catch (err) {
          // a malformed frame must not take the stream down; leave a trace for debugging
          console.warn('[Tessera Studio] ignored a malformed WebSocket frame', err)
        }
      }

      ws.onclose = () => {
        if (!active) return
        setLinkUp(false)
        if (up) setLinkLostAt(new Date())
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
  }, [setState])

  // Several actions can be in flight (a WS-triggered refresh during an edit, a long simulation):
  // the busy label is the newest one still running, and clears only when all have finished (FE-04).
  const inflight = useRef(new Map<number, string>())
  const nextOp = useRef(0)
  const runAction = useCallback(async (label: string, fn: () => Promise<void>) => {
    setBanner(null)
    const op = ++nextOp.current
    inflight.current.set(op, label)
    setBusyAction(label)
    try {
      await fn()
    } catch (err) {
      // a run the user cancelled is not an error: the event console says it stopped and nothing changed
      if (!isCancelled(err)) {
        const iss = issueFromError(err, label)
        if (iss.blocking) {
          retryRef.current = fn
          setIssue(iss)
        } else setBanner(iss)
      }
    } finally {
      inflight.current.delete(op)
      const rest = Array.from(inflight.current.values())
      setBusyAction(rest.length ? rest[rest.length - 1] : null)
    }
  }, [])

  const showOnBoard = useCallback((refs: IssueRefs & { tab?: BoardFocus['tab'] }) => {
    setIssue(null)
    setActiveView('floorplan')
    setBoardFocus({ ...refs, nonce: Date.now() })
  }, [])

  const powerEnabled = state?.power_enabled ?? false
  const estopLatched = state?.estop_latched ?? false
  const hasState = state !== null
  const lockApi: LockApi = useMemo(
    () => ({
      locked: isCircuitLocked(hasState ? { power_enabled: powerEnabled, estop_latched: estopLatched } : null),
      reason: estopLatched && !powerEnabled ? 'Locked while E-STOP is latched' : 'Locked while energized',
      block: (attempted, refs) => {
        if (!hasState) return
        retryRef.current = null
        setIssue(lockedIssue({ power_enabled: powerEnabled, estop_latched: estopLatched }, attempted, refs))
      },
    }),
    [hasState, powerEnabled, estopLatched],
  )

  const runIssueAction = (a: IssueAction) => {
    const retry = retryRef.current
    retryRef.current = null
    setIssue(null)
    switch (a.id) {
      case 'de_energize':
      case 'de_energize_retry':
        void runAction(a.id === 'de_energize' ? 'de-energize' : 'de-energize and retry', async () => {
          setState((await benchApi.deEnergize()).state)
          if (a.id === 'de_energize_retry' && retry) await retry()
        })
        break
      case 'clear_estop':
        void runAction('clear-estop', async () => setState((await benchApi.clearEstop()).state))
        break
      case 'cancel_sim':
        benchApi.cancelSim(state?.sim_job?.id).catch((err) => setBanner(issueFromError(err, 'cancel the simulation')))
        break
      case 'open_design':
        setActiveView('design')
        break
      case 'open_import':
        setImportOpen(true)
        break
      case 'route_all':
        void runAction('route', async () => setState((await benchApi.routeAll()).state))
        break
      case 'move_net_hv':
        if (state && a.arg) {
          const net = a.arg
          void runAction(`move ${net} to HV_ABUS`, async () => {
            await moveNetToHv(state, net)
            setState(await benchApi.getState())
          })
        }
        break
      case 'stack_net':
        if (a.arg) {
          const net = a.arg
          void runAction(`stack ${net}`, async () => setState((await benchApi.setNetStack(net, a.paths ?? 2)).state))
        }
        break
      case 'undo':
        void stepHistory('undo')
        break
      case 'show_erc':
        showOnBoard({ bays: [], pins: [], nets: [], tab: 'erc' })
        break
      case 'load_subcct':
        if (a.arg) void doLoadSubcct(Number(a.arg))
        break
    }
  }

  // E-STOP does not go through runAction: it never waits for, or clears, another action's busy
  // state, and the request uses the client's priority lane (no queue, short timeout).
  const handleEstop = useCallback(() => {
    benchApi.estop('operator_estop').then(
      (res) => setState(res.state),
      (err: unknown) =>
        setBanner({
          ...issueFromError(err, 'trigger the E-STOP'),
          code: 'ESTOP_UNCONFIRMED',
          title: 'E-STOP not confirmed',
          hint: 'Press E-STOP again. If the daemon still does not answer, switch the bench supply off by hand.',
          blocking: false,
        }),
    )
  }, [setState])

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
    [runAction, setState],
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
    let partitions: PartitionState | undefined
    try {
      partitions = (JSON.parse(window.localStorage.getItem(partitionsKey(key)) ?? 'null') as PartitionState | null) ?? undefined
    } catch {
      partitions = undefined
    }
    const name = boardTitle(state, catalog?.presets ?? []) ?? design?.name ?? 'Untitled bench'
    const slug =
      name
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_|_$/g, '') || 'bench'
    downloadText(`${slug}.tessera.json`, JSON.stringify(buildProject(state, name, partitions, workspace), null, 2))
  }

  const openProject = (file: File) =>
    runAction('open project', async () => {
      const project = parseProject(await file.text())
      const notices = await applyProject(project, state)
      if (project.partitions) {
        window.localStorage.setItem(partitionsKey('custom'), JSON.stringify(project.partitions))
        window.dispatchEvent(new Event(PARTITIONS_EVENT))
      }
      const snap = await benchApi.getState()
      setState(snap)
      setDesign((await benchApi.getDesign()).design)
      if (notices.length) {
        setBanner({
          code: 'PROJECT_NOTICE',
          title: 'Project opened',
          message: notices.join(' '),
          refs: emptyRefs(),
          actions: [{ id: 'open_design', label: 'Open Design tab' }],
          blocking: false,
          severity: 'warning',
        })
      }
    })

  const placeDesign = (refs?: string[]) =>
    runAction('place design', async () => {
      const res = await benchApi.placeDesign(refs)
      setState(res.state)
      setDesign(res.design)
      if (res.routing && !res.routing.success) {
        const failed = res.routing.failed
        setBanner(withUndo(unroutedIssue(`Placed, but ${failed.length} net(s) did not route`, failed), res.state.history))
      }
    })

  const doLoadSubcct = (index: number) =>
    runAction('load sub-cct', async () => {
      const res = await benchApi.loadSubcct(index)
      setState(res.state)
      setDesign(res.design)
      setActiveView('floorplan')
      if (res.routing && !res.routing.success) {
        const failed = res.routing.failed
        setBanner(withUndo(unroutedIssue(`S${index} loaded, but ${failed.length} net(s) did not route`, failed), res.state.history))
      }
    })

  // Loading a Sub-CCT replaces whatever is on the board. Ask first when the board holds something
  // else (a preset, a hand-built bench, or another design), and say that Undo brings it back.
  const loadSubcct = (index: number) => {
    if (!state || !design) return
    const target = `${design.name} · S${index}`
    const onBoard = Object.keys(state.seated_tiles).length > 0 || state.nets.length > 0
    if (!onBoard || state.active_design === target || activeSubcct(state.active_design, design.name) !== null) {
      void doLoadSubcct(index)
      return
    }
    retryRef.current = null
    setIssue({
      code: 'CONFIRM_REPLACE_BOARD',
      title: `Replace the board with S${index}?`,
      message: `Loading S${index} of ${design.name} removes what is on the board now (${boardTitle(state, catalog?.presets ?? []) ?? 'a hand-built bench'}: ${Object.keys(state.seated_tiles).length} tile(s), ${state.nets.length} net(s)).`,
      hint: 'You can bring the current board back with Undo (Ctrl+Z), or save it first with Save.',
      refs: { bays: [], pins: [], nets: [] },
      actions: [{ id: 'load_subcct', label: `Replace with S${index}`, arg: String(index) }],
      blocking: true,
      severity: 'warning',
      attempted: `load S${index} on the board`,
    })
  }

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
    <LinkProvider up={linkUp}>
      <LockProvider value={lockApi}>
        <div className="h-screen w-screen flex flex-col overflow-hidden bg-panel-950 text-panel-100">
          <SkipLinks />
          <StudioHeader
            state={state}
            presets={catalog?.presets ?? []}
            linkUp={linkUp}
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
            designName={design?.name ?? null}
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

          {state && linkLostAt && <LinkLostBanner state={state} since={linkLostAt} />}

          {banner && (
            <div
              data-testid="error-banner"
              data-code={banner.code}
              className="shrink-0 bg-rose-950/90 border-b border-rose-600/80 px-4 py-2 text-[13px] text-rose-100 flex items-start justify-between gap-2"
            >
              <div className="flex items-start gap-2 min-w-0">
                <AlertCircle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
                <div className="space-y-1 min-w-0">
                  <div>
                    {banner.code !== 'ERROR' && !banner.code.startsWith('HTTP_') && (
                      <strong className="font-semibold text-rose-50 mr-1.5">{banner.title}:</strong>
                    )}
                    <span>{banner.message}</span>
                  </div>
                  {banner.hint && (
                    <div data-testid="error-banner-hint" className="flex items-start gap-1.5 text-rose-50/90">
                      <Lightbulb className="h-3.5 w-3.5 text-amber-300 shrink-0 mt-0.5" aria-hidden />
                      <span>
                        <span className="font-semibold">Suggested fix: </span>
                        {banner.hint}
                      </span>
                    </div>
                  )}
                  {(banner.actions.length > 0 || banner.refs.bays.length + banner.refs.pins.length + banner.refs.nets.length > 0) && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                      <RefChips refs={banner.refs} onShow={(r) => showOnBoard(r)} testid="banner-ref" />
                      {banner.actions.map((a) => (
                        <button
                          key={a.id}
                          type="button"
                          onClick={() => {
                            setBanner(null)
                            runIssueAction(a)
                          }}
                          className="h-6 px-2 rounded border border-rose-400/70 text-rose-50 text-[11.5px] font-semibold hover:bg-rose-900 cursor-pointer"
                        >
                          {a.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
              <button
                type="button"
                aria-label="Dismiss"
                onClick={() => setBanner(null)}
                className="text-rose-300 hover:text-white cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          )}

          <main id="main-view" tabIndex={-1} aria-label={VIEW_NAMES[activeView]} className="flex-1 min-h-0 flex flex-col outline-none">
            <PanelBoundary name={VIEW_NAMES[activeView]} resetKey={activeView}>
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
                      band={design.band}
                      bandRows={design.band_rows}
                      onEvaluate={(analyses, band, opts) =>
                        runAction('evaluate sub-ccts', async () => {
                          setDesign((await benchApi.evaluateDesign({ analyses, band, corners: opts?.corners })).design)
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
                    <div
                      className="shrink-0 px-3 py-1.5 border-b border-panel-850 flex items-center gap-1.5 text-[12px]"
                      data-testid="subcct-stepper"
                    >
                      <span className="text-panel-400 mr-1">{design.name} Sub-CCTs</span>
                      {design.partition.subccts.map((sc) => {
                        const on = activeSubcct(state.active_design, design.name) === sc.index
                        return (
                          <LockShield key={sc.index} inline locked={state.power_enabled && sc.fits} what={`load ${sc.name} on the board`}>
                            <button
                              type="button"
                              disabled={!sc.fits || busyAction !== null || state.power_enabled}
                              onClick={() => loadSubcct(sc.index)}
                              title={sc.fits ? `Load ${sc.name} on the board` : `${sc.name} does not fit the board`}
                              className={`h-6 px-2 rounded border font-mono cursor-pointer disabled:opacity-40 ${on ? 'border-signal-500 text-signal-100 bg-signal-900/40' : 'border-panel-700 text-panel-300'}`}
                            >
                              {sc.name}
                            </button>
                          </LockShield>
                        )
                      })}
                    </div>
                  )}
                  <BoardCanvas
                    catalog={catalog}
                    state={state}
                    onAction={runAction}
                    onDesign={setDesign}
                    focus={boardFocus}
                    onHistory={busyAction === null ? (verb) => void stepHistory(verb) : undefined}
                  />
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
              ) : design?.partition && design.partition.subccts.length > 0 ? (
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
              )}
            </PanelBoundary>
          </main>

          {state && auditFloating && (
            <FloatingWindow title="Δ Audit">
              <PanelBoundary name="Δ Audit">{auditPanel}</PanelBoundary>
            </FloatingWindow>
          )}

          {importOpen && catalog && state && (
            <PanelBoundary name="Import">
              <ImportWizard
                catalog={catalog}
                state={state}
                current={design}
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
                  void placeDesign()
                }}
                onOpenDesign={() => {
                  setImportOpen(false)
                  setActiveView('design')
                }}
              />
            </PanelBoundary>
          )}

          <TransportBar
            state={state}
            linkUp={linkUp}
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
                const refusal = energizeRefusal(res.result)
                if (refusal) {
                  retryRef.current = null
                  setIssue(withUndo(refusal, res.state.history))
                }
              })
            }
            onEnergizeBlocked={(reason) => {
              if (!state) return
              retryRef.current = null
              if (!linkUp)
                setIssue({
                  code: 'LINK_LOST',
                  title: "Can't energize without a link to the bench",
                  message: `${reason}, so Studio does not know what state it is in.`,
                  hint: 'Wait for Studio to reconnect, or restart it if it does not.',
                  refs: { bays: [], pins: [], nets: [] },
                  actions: [],
                  blocking: true,
                })
              else if (state.estop_latched) setIssue(lockedIssue(state, 'energize'))
              else if (state.erc.errors.length > 0 || (state.routing?.failed_nets.length ?? 0) > 0)
                setIssue(
                  withUndo(
                    energizeRefusal({ energized: false, erc_errors: state.erc.errors, failed_nets: state.routing?.failed_nets ?? [] })!,
                    state.history,
                  ),
                )
              else
                setIssue({
                  code: 'NOTHING_TO_ENERGIZE',
                  title: "Can't energize yet",
                  message: `${reason}.`,
                  hint: 'Drag a tile from the tile library onto a bay, set its rails, wire its pins, then Energize.',
                  refs: { bays: [], pins: [], nets: [] },
                  actions: [],
                  blocking: true,
                  attempted: 'energize',
                })
            }}
            onDeEnergize={() =>
              runAction('de-energize', async () => {
                const res = await benchApi.deEnergize()
                setState(res.state)
              })
            }
            onRunAudit={runAudit}
            auditRunning={audit.running}
            onCancelSim={(jobId) => {
              benchApi.cancelSim(jobId).catch((err) => setBanner(issueFromError(err, 'cancel the simulation')))
            }}
          />

          <EventConsole events={events} onClearLocal={() => setEvents([])} />

          {issue && (
            <IssueDialog
              issue={issue}
              busy={busyAction !== null}
              onClose={() => {
                retryRef.current = null
                setIssue(null)
              }}
              onAction={runIssueAction}
              onShow={(r) => showOnBoard(r)}
            />
          )}
        </div>
      </LockProvider>
    </LinkProvider>
  )
}
