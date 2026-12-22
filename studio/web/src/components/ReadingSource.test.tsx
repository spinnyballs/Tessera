/**
 * No panel may pass off a simulated number as a measurement, or an old one as current. Every rail
 * reading names its source, and none is shown while the link to the daemon is down.
 */
import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { BenchSupply } from './BenchSupply'
import { BoardCanvas } from './BoardCanvas'
import { DeltaAudit } from './DeltaAudit'
import { SchematicView } from './SchematicView'
import type { AuditResult } from '../hooks/useDeltaAudit'
import { LinkProvider } from '../lib/link'
import { fx } from '../test/fixtures'
import { installFakeBackend } from '../test/fakeBackend'
import type { BoardStateSnapshot, ReadingSource } from '../types/bench'

const FOCUS_A0 = { bays: ['A0'], pins: [], nets: [], nonce: 1 }

function energized(source: ReadingSource): BoardStateSnapshot {
  const s = fx.energized()
  for (const t of Object.values(s.telemetry)) t.source = source
  return s
}

function show(state: BoardStateSnapshot, ui: (s: BoardStateSnapshot) => ReactNode, linkUp = true) {
  installFakeBackend({ state })
  render(<LinkProvider up={linkUp}>{ui(state)}</LinkProvider>)
}

const board = (s: BoardStateSnapshot) => (
  <BoardCanvas catalog={fx.catalog()} state={s} onAction={vi.fn(async () => undefined)} focus={FOCUS_A0} />
)
const schematic = (s: BoardStateSnapshot) => <SchematicView catalog={fx.catalog()} state={s} />
const supply = (s: BoardStateSnapshot) => <BenchSupply state={s} onError={vi.fn()} />

describe('rail readings', () => {
  it('are marked as simulated on the simulator', () => {
    show(fx.energized(), board)
    expect(screen.getByTestId('bay-card-A0')).toHaveTextContent('5mA')
    expect(screen.getByTestId('reading-source-A0')).toHaveTextContent('SIM')
    const reading = screen.getByTestId('rail-reading-VPOS')
    expect(reading).toHaveTextContent('SIM 12.00 V')
    expect(reading).not.toHaveTextContent('LIVE')
  })

  it('are marked as measured only when the daemon says a board measured them', () => {
    show(energized('MEASURED'), board)
    expect(screen.getByTestId('reading-source-A0')).toHaveTextContent('MEAS')
    expect(screen.getByTestId('rail-reading-VPOS')).toHaveTextContent('MEAS 12.00 V')
  })

  it('carry the same mark on the schematic', () => {
    show(fx.energized(), schematic)
    expect(screen.getByTestId('sch-part-A0')).toHaveTextContent('VPOS SIM 12.00 V · 5.0 mA')
  })
})

describe('with the link to the daemon down', () => {
  it('the floorplan shows no readings', () => {
    show(fx.energized(), board, false)
    expect(screen.getByTestId('bay-card-A0')).not.toHaveTextContent(/\dmA/)
    expect(screen.queryByTestId('reading-source-A0')).toBeNull()
    expect(screen.queryByTestId('rail-reading-VPOS')).toBeNull()
  })

  it('the schematic shows no readings and does not call the rails live', () => {
    show(fx.energized(), schematic, false)
    expect(screen.getByTestId('sch-part-A0')).not.toHaveTextContent(/\d mA/)
    expect(screen.getByTestId('schematic-lock-banner')).not.toHaveTextContent('RAILS LIVE')
    expect(screen.getByTestId('schematic-lock-banner')).toHaveTextContent('STATE UNKNOWN')
  })

  it('the bench supply is neither on nor off', () => {
    show(fx.energized(), supply, false)
    expect(screen.getByTestId('supply-mode')).toHaveTextContent('UNKNOWN')
  })

  it('a supply last seen off is not reported as off', () => {
    show(fx.ready(), supply, false)
    expect(screen.getByTestId('supply-mode')).toHaveTextContent('UNKNOWN')
  })
})

/** One op-amp case, the smallest result the scorecard accepts. */
function auditResult(): AuditResult {
  const run = { dc_gain_db: 20, peaking_db: 0, bw_3db_mhz: 1, overshoot_pct: 0, time_ns: [0, 100], v_step: [0, 1] }
  const c = { rf_ohm: 9000, ideal: run, matrix: run, dc_gain_error_db: 0 }
  const psrr = { naive_dc_output_noise_mvpp: 0, filtered_output_noise_mvpp: 0, injected_raw_output_noise_mvpp: 0, attenuation_db: 0 }
  return { ranAt: '2026-12-22T00:00:00Z', opamp: { cases: [c] }, i2c: { scenarios: [] }, psrr } as unknown as AuditResult
}

describe('Δ audit', () => {
  it('does not offer a measured curve just because the backend is not the simulator', () => {
    const s = fx.ready()
    s.backend_mode = 'HARDWARE'
    const audit = { result: auditResult(), running: false, onRun: vi.fn(), reference: null, floating: false, onToggleFloat: vi.fn() }
    show(s, (st) => <DeltaAudit state={st} {...audit} />)
    expect(screen.getByRole('button', { name: 'Measured' })).toBeDisabled()
    expect(screen.getByText(/cannot read a real board yet/)).toBeInTheDocument()
  })
})
