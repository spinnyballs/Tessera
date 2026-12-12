import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle, OctagonX, RotateCcw } from 'lucide-react'
import { benchApi } from '../../api/client'

interface PanelBoundaryProps {
  /** Shown in the fallback: "The Floorplan panel crashed". */
  name: string
  /** When this value changes (e.g. the user switches view) the panel gets a fresh try. */
  resetKey?: unknown
  children: ReactNode
}

interface PanelBoundaryState {
  error: Error | null
  resetKey: unknown
}

/**
 * Keeps a render error inside one panel (audit FE-02). The header with E-STOP, the transport bar
 * and the event console sit outside every panel boundary, so they stay usable when a panel fails.
 */
export class PanelBoundary extends Component<PanelBoundaryProps, PanelBoundaryState> {
  state: PanelBoundaryState = { error: null, resetKey: this.props.resetKey }

  static getDerivedStateFromError(error: Error): Partial<PanelBoundaryState> {
    return { error }
  }

  static getDerivedStateFromProps(props: PanelBoundaryProps, state: PanelBoundaryState): Partial<PanelBoundaryState> | null {
    // a new resetKey clears the error so switching views retries the panel
    if (props.resetKey !== state.resetKey) return { error: null, resetKey: props.resetKey }
    return null
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[Tessera Studio] ${this.props.name} panel crashed`, error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div role="alert" data-testid="panel-crash" className="flex-1 min-h-0 flex items-center justify-center p-6">
        <div className="bezel max-w-lg w-full rounded-lg border border-safety-warn/60 p-4 space-y-2">
          <div className="flex items-center gap-2 text-safety-warn font-semibold text-[15px]">
            <AlertTriangle className="h-4 w-4" aria-hidden />
            The {this.props.name} panel crashed
          </div>
          <p className="text-[13px] text-panel-200">
            The rest of Studio still works, including E-STOP. Nothing on the bench was changed by this error.
          </p>
          <pre className="readout rounded px-2 py-1.5 text-[12px] font-mono text-panel-300 whitespace-pre-wrap break-words max-h-40 overflow-auto">
            {error.message || String(error)}
          </pre>
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            className="softkey h-8 px-3 rounded-md border border-panel-975 text-panel-50 text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden />
            Try again
          </button>
        </div>
      </div>
    )
  }
}

interface RootBoundaryState {
  error: Error | null
  estop: 'idle' | 'sending' | 'sent' | 'failed'
}

/**
 * Last line of defence around the whole app: if the shell itself fails to render, keep an E-STOP
 * button and a reload button on screen (audit FE-02). The Shift+Esc hotkey lives inside App, so it
 * is gone in this state; the button here talks to the daemon directly.
 */
export class RootBoundary extends Component<{ children: ReactNode }, RootBoundaryState> {
  state: RootBoundaryState = { error: null, estop: 'idle' }

  static getDerivedStateFromError(error: Error): Partial<RootBoundaryState> {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('[Tessera Studio] the app crashed', error, info.componentStack)
  }

  private estop = () => {
    this.setState({ estop: 'sending' })
    benchApi.estop('operator_estop').then(
      () => this.setState({ estop: 'sent' }),
      () => this.setState({ estop: 'failed' }),
    )
  }

  render() {
    const { error, estop } = this.state
    if (!error) return this.props.children
    return (
      <div
        className="h-screen w-screen flex flex-col items-center justify-center gap-4 bg-panel-950 text-panel-100 p-6"
        data-testid="app-crash"
      >
        <button
          type="button"
          data-testid="estop-btn"
          onClick={this.estop}
          aria-label="Emergency stop"
          className="h-14 px-6 rounded-[6px] border-2 border-safety-estop-hi bg-safety-estop text-white font-bold tracking-[0.08em] text-[20px] flex items-center gap-3 cursor-pointer"
        >
          <OctagonX className="h-6 w-6" aria-hidden />
          E-STOP
        </button>
        <div role="status" className="text-[14px] font-mono min-h-5">
          {estop === 'sending' && 'Sending E-STOP…'}
          {estop === 'sent' && 'E-STOP latched: rails are off.'}
          {estop === 'failed' && 'E-STOP did not reach the daemon. Switch the bench off at the supply.'}
        </div>
        <div role="alert" className="max-w-xl text-center space-y-2">
          <div className="text-[16px] font-semibold">Studio hit an error and stopped drawing the screen.</div>
          <pre className="text-[12px] font-mono text-panel-300 whitespace-pre-wrap break-words">{error.message || String(error)}</pre>
        </div>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="softkey h-9 px-4 rounded-md border border-panel-975 text-panel-50 text-[14px] font-semibold flex items-center gap-2 cursor-pointer"
        >
          <RotateCcw className="h-4 w-4" aria-hidden />
          Reload Studio
        </button>
      </div>
    )
  }
}
