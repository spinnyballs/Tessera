import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EvaluationPanel, summary } from './EvaluationPanel'
import type { EvalRow, EvaluationInfo, SubCctEvaluation } from '../types/design'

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
    expect(summary({ verdict: 'PASS', rows: [row({})] }, 2)).toBe('Every metric within 2 %.')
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
    expect(card1).toHaveTextContent('Every metric within 2 %.')
    expect(card2).not.toHaveTextContent('Every metric within')
    expect(card2).toHaveTextContent('Board run')
    expect(card2).toHaveTextContent('No Sub-CCT run finished.')
  })
})
