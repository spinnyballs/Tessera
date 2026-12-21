import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { EvaluationPanel, rowTitle, summary } from './EvaluationPanel'
import type { EvalRow, EvaluationInfo, PartitionInfo, SubCctEvaluation } from '../types/design'

function row(over: Partial<EvalRow>): EvalRow {
  return {
    id: 'meas:x',
    label: 'x',
    kind: 'meas',
    whole: 1,
    isolated: 1,
    matrix: 1,
    iso_delta_pct: 0,
    delta_pct: 0,
    verdict: 'PASS',
    ...over,
  }
}

function sub(index: number, over: Partial<SubCctEvaluation>): SubCctEvaluation {
  return { index, name: `S${index}`, verdict: 'PASS', rows: [], ports: [], notes: [], runs: {}, ...over }
}

function evaluation(subccts: SubCctEvaluation[]): EvaluationInfo {
  return {
    format: 'tessera.evaluation',
    version: 1,
    profile: 'tessera-24',
    bands: { pass_pct: 2, warn_pct: 10 },
    whole: { elapsed_s: 10, measurements: {}, ngspice: 'ngspice-47', meas_errors: {} },
    analyses: ['.tran 1u 1m'],
    subccts,
    verdict: 'FAIL',
    elapsed_s: 30,
  } as unknown as EvaluationInfo
}

describe('EvaluationPanel summary line', () => {
  it('only says "Every metric within" for a passing Sub-CCT', () => {
    expect(summary({ verdict: 'PASS', rows: [row({})] }, 2)).toBe('Every metric within 2 %, uncertainty included.')
    expect(summary({ verdict: 'FAIL', rows: [row({ verdict: 'N/A' })] }, 2)).not.toMatch(/within/)
    expect(summary({ verdict: 'N/A', rows: [row({ verdict: 'N/A' })] }, 2)).not.toMatch(/within/)
    expect(summary({ verdict: 'FAIL', rows: [] }, 2)).not.toMatch(/within/)
  })

  it('shows a failed board run as a FAIL row, never as a pass (dual-fan S2 regression)', () => {
    const s1 = sub(1, { rows: [row({ id: 'meas:a', label: 'v5_avg' })] })
    const s2 = sub(2, {
      verdict: 'FAIL',
      rows: [
        row({ id: 'port:FB', label: 'v(FB) waveform', kind: 'port', verdict: 'N/A', delta_pct: null, iso_delta_pct: null }),
        row({
          id: 'run:matrix',
          label: 'Board run',
          kind: 'run',
          whole: null,
          isolated: null,
          matrix: null,
          iso_delta_pct: null,
          delta_pct: null,
          verdict: 'FAIL',
          note: 'The board run failed: ngspice stopped',
        }),
      ],
      notes: ['matrix run failed: ngspice stopped', 'No Sub-CCT run finished.'],
      runs: { matrix: { ok: false, error: 'ngspice stopped' } },
    })
    render(
      <EvaluationPanel
        name="dual_fan"
        partition={null}
        evaluation={evaluation([s1, s2])}
        busy={false}
        simBusy={false}
        onEvaluate={() => {}}
      />,
    )
    const card1 = screen.getByTestId('evaluation-1')
    const card2 = screen.getByTestId('evaluation-2')
    expect(card1).toHaveTextContent('Every metric within 2 %, uncertainty included.')
    expect(card2).not.toHaveTextContent('Every metric within')
    expect(card2).toHaveTextContent('Board run')
    expect(card2).toHaveTextContent('No Sub-CCT run finished.')
  })
})

describe('EvaluationPanel ripple band', () => {
  const ripple = { f_lo: 2e3, f_hi: 20e6 }
  const filtered = row({
    id: 'meas:v12_pp',
    label: 'v12_pp',
    unit: 'V',
    whole: 0.05,
    isolated: 0.05,
    matrix: 0.047,
    delta_pct: -6,
    verdict: 'WARN',
    band: ripple,
    raw: { whole: 0.049, isolated: 0.05, matrix: 0.064 },
  })

  it('marks filtered rows and keeps the full-band values in the row title', () => {
    expect(rowTitle(filtered)).toMatch(/^scored in 2 kHz to 20 MHz · ngspice's .meas: whole .*board /)
    expect(rowTitle(row({ note: 'n' }))).toBe('n')
    const ev = { ...evaluation([sub(2, { verdict: 'WARN', rows: [filtered] })]), band: { default: ripple, rows: {} } } as EvaluationInfo
    render(<EvaluationPanel name="d" partition={null} evaluation={ev} busy={false} simBusy={false} onEvaluate={() => {}} />)
    expect(screen.getByTestId('evaluation-band')).toHaveTextContent('scored in 2 kHz to 20 MHz')
    expect(screen.getByLabelText('scored in 2 kHz to 20 MHz')).toBeInTheDocument()
    // no PP/RMS rows in the design: no band selector
    expect(screen.queryByTestId('band-filter')).toBeNull()
  })

  it('sends the chosen band with Evaluate and blocks a band upside down', () => {
    const onEvaluate = vi.fn()
    const partition = { subccts: [{ fits: true }] } as unknown as PartitionInfo
    render(
      <EvaluationPanel
        name="d"
        partition={partition}
        evaluation={null}
        busy={false}
        simBusy={false}
        band={{ default: { f_lo: null, f_hi: 20e6 }, rows: {} }}
        bandRows={['v12_pp']}
        onEvaluate={onEvaluate}
      />,
    )
    expect(screen.getByTestId('band-preset')).toHaveValue('scope_20mhz')
    fireEvent.change(screen.getByTestId('band-preset'), { target: { value: 'ripple' } })
    fireEvent.click(screen.getByTestId('design-evaluate'))
    expect(onEvaluate).toHaveBeenLastCalledWith(undefined, { default: ripple, rows: {} }, { corners: false })
    fireEvent.change(screen.getByTestId('band-preset'), { target: { value: 'custom' } })
    fireEvent.change(screen.getByLabelText('Ripple band: high-pass corner in Hz'), { target: { value: '30e6' } })
    fireEvent.blur(screen.getByLabelText('Ripple band: high-pass corner in Hz'))
    expect(screen.getByTestId('design-evaluate')).toBeDisabled()
  })
})

describe('EvaluationPanel spike flag', () => {
  it('flags a row with a fast spike and says to check it on the board', () => {
    const spiky = row({
      id: 'meas:v12_pp',
      label: 'v12_pp',
      whole: 0.05,
      isolated: 0.05,
      matrix: 0.065,
      delta_pct: 30,
      verdict: 'FAIL',
      band: null,
      raw: { whole: 0.05, isolated: 0.05, matrix: 0.065 },
      spike: { run: 'board', t: 1.2e-3, width_s: 1.5e-9, full_band: 0.064, at_limit: 0.047, limit_hz: 20e6, unit: 'V' },
    })
    render(
      <EvaluationPanel
        name="d"
        partition={null}
        evaluation={evaluation([sub(2, { verdict: 'FAIL', rows: [spiky] })])}
        busy={false}
        simBusy={false}
        onEvaluate={() => {}}
      />,
    )
    expect(screen.getByTestId('evaluation-spike')).toHaveTextContent('check it on the real board')
    expect(
      screen.getByRole('img', {
        name: 'Fast spike, check on the real board: 1.5 ns spike at 1.2 ms in the board run: 64 mV full band, 47 mV below 20 MHz',
      }),
    ).toBeInTheDocument()
    // full band with zero-length rows dropped: no band mark
    expect(screen.queryByLabelText(/^scored in/)).toBeNull()
  })
})

describe('EvaluationPanel verdict uncertainty (ADR-005)', () => {
  const u = {
    U_pct: 0.51,
    u_c_pct: 0.255,
    k: 2,
    components: [
      {
        source: 'switch_r',
        half_width_pct: 0.42,
        u_pct: 0.243,
        distribution: 'rectangular',
        basis: 'the board adds -2.04 %, scaled by ±46 %',
      },
      { source: 'solver', half_width_pct: 0.1, u_pct: 0.082, distribution: '2 × rectangular', basis: 'ngspice RELTOL 0.001' },
    ],
  }
  const edge = row({
    id: 'meas:out_pp',
    label: 'out_pp',
    delta_pct: -2.04,
    verdict: 'INCONCLUSIVE',
    verdict_range: ['PASS', 'WARN'],
    nominal_verdict: 'WARN',
    uncertainty: u,
  })

  it('shows Δ ± U and an inconclusive verdict with the verdicts either side', () => {
    const ev = {
      ...evaluation([
        sub(1, { verdict: 'INCONCLUSIVE', verdict_range: ['PASS', 'WARN'], rows: [edge, row({ id: 'meas:t', label: 't' })] }),
      ]),
      verdict: 'INCONCLUSIVE',
      verdict_range: ['PASS', 'WARN'],
      decision_rule: { name: 'guard band w = U', k: 2, pass_pct: 2, warn_pct: 10, text: 'PASS when |Δ| + U ≤ 2 %' },
    } as EvaluationInfo
    render(<EvaluationPanel name="d" partition={null} evaluation={ev} busy={false} simBusy={false} onEvaluate={() => {}} />)
    expect(screen.getByTestId('design-evaluation-verdict')).toHaveTextContent('INCONCLUSIVE (PASS–WARN)')
    const card = screen.getByTestId('evaluation-1')
    // collapsed: the inconclusive row is shown (it needs a look), the confident PASS is not
    expect(card).toHaveTextContent('out_pp')
    expect(within(card).queryByText('t')).toBeNull()
    expect(card).toHaveTextContent('-2.04 %')
    expect(card).toHaveTextContent('±0.51 %')
    expect(card).toHaveTextContent('1 inconclusive · 1 PASS')
    expect(screen.getByLabelText('INCONCLUSIVE (PASS–WARN)')).toHaveTextContent('PASS/WARN?')
    expect(screen.getByTitle(/^U = ±0.51 % \(k = 2/)).toHaveAttribute('title', expect.stringContaining('bare 2 % / 10 % band alone: WARN'))
    expect(screen.getByTestId('evaluation-inconclusive')).toHaveTextContent('run again with switch corners')
  })

  it('names the Sub-CCTs a partial run left out', () => {
    const ev = { ...evaluation([sub(1, {})]), verdict: 'INCONCLUSIVE', verdict_range: ['PASS', 'FAIL'], not_evaluated: ['S2', 'S3'] }
    render(
      <EvaluationPanel name="d" partition={null} evaluation={ev as EvaluationInfo} busy={false} simBusy={false} onEvaluate={() => {}} />,
    )
    expect(screen.getByTestId('evaluation-partial')).toHaveTextContent('S2, S3 not evaluated in this run')
  })

  it('sends switch corners with Evaluate when ticked', () => {
    const onEvaluate = vi.fn()
    const partition = { subccts: [{ fits: true }] } as unknown as PartitionInfo
    render(<EvaluationPanel name="d" partition={partition} evaluation={null} busy={false} simBusy={false} onEvaluate={onEvaluate} />)
    fireEvent.click(screen.getByTestId('design-eval-corners'))
    fireEvent.click(screen.getByTestId('design-evaluate'))
    expect(onEvaluate).toHaveBeenLastCalledWith(undefined, expect.anything(), { corners: true })
  })
})
