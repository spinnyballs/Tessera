import { useCallback, useState } from 'react'
import { benchApi } from '../api/client'
import type { I2CCaptureResponse, OpAmpCaptureResponse, PsrrCaptureResponse } from '../types/bench'

export type Verdict = 'PASS' | 'WARN' | 'FAIL' | 'N/A'

export interface AuditMetric {
  id: string
  label: string
  ideal: string
  predicted: string
  live: string
  delta: string
  verdict: Verdict
  note?: string
}

export interface AuditResult {
  ranAt: string
  opamp: OpAmpCaptureResponse
  i2c: I2CCaptureResponse
  psrr: PsrrCaptureResponse
}

export interface AuditMark {
  at: string
  label: string
}

const fmt = (x: number, d = 2) => (Number.isFinite(x) ? x.toFixed(d) : '—')

function band(value: number, pass: number, warn: number): Verdict {
  const a = Math.abs(value)
  if (a <= pass) return 'PASS'
  if (a <= warn) return 'WARN'
  return 'FAIL'
}

/**
 * Pass / warn / fail scorecard from one audit run. "Predicted" is the routed
 * matrix model; "live" (the MEASURED column) stays empty until a backend can read a real board.
 */
export function scoreAudit(r: AuditResult, caseIdx: number): AuditMetric[] {
  const c = r.opamp.cases[Math.min(caseIdx, r.opamp.cases.length - 1)]
  const bwDeltaPct = ((c.matrix.bw_3db_mhz - c.ideal.bw_3db_mhz) / c.ideal.bw_3db_mhz) * 100
  const i2c = r.i2c.scenarios[0]
  const sw = i2c?.CB3Q
  const out: AuditMetric[] = [
    {
      id: 'gain',
      label: 'Gain error',
      ideal: `${fmt(c.ideal.dc_gain_db)} dB`,
      predicted: `${fmt(c.matrix.dc_gain_db)} dB`,
      live: '—',
      delta: `${fmt(c.dc_gain_error_db)} dB`,
      verdict: band(c.dc_gain_error_db, 0.5, 1.5),
    },
    {
      id: 'peaking',
      label: 'AC peaking',
      ideal: `${fmt(c.ideal.peaking_db)} dB`,
      predicted: `${fmt(c.matrix.peaking_db)} dB`,
      live: '—',
      delta: `${fmt(c.matrix.peaking_db - c.ideal.peaking_db)} dB`,
      verdict: band(c.matrix.peaking_db, 1, 3),
    },
    {
      id: 'bw',
      label: '−3 dB bandwidth',
      ideal: `${fmt(c.ideal.bw_3db_mhz)} MHz`,
      predicted: `${fmt(c.matrix.bw_3db_mhz)} MHz`,
      live: '—',
      delta: `${fmt(bwDeltaPct, 0)} %`,
      verdict: bwDeltaPct >= -20 ? 'PASS' : bwDeltaPct >= -50 ? 'WARN' : 'FAIL',
    },
    {
      id: 'overshoot',
      label: 'Step overshoot',
      ideal: `${fmt(c.ideal.overshoot_pct, 1)} %`,
      predicted: `${fmt(c.matrix.overshoot_pct, 1)} %`,
      live: '—',
      delta: `${fmt(c.matrix.overshoot_pct - c.ideal.overshoot_pct, 1)} %`,
      verdict: c.matrix.overshoot_pct <= 10 ? 'PASS' : c.matrix.overshoot_pct <= 25 ? 'WARN' : 'FAIL',
    },
  ]
  if (sw && i2c) {
    out.push(
      {
        id: 'rise',
        label: 'I²C rise 30–70 %',
        ideal: `≤ ${fmt(i2c.tr_limit_ns, 0)} ns`,
        predicted: `${fmt(sw.t_rise_30_70_ns, 0)} ns`,
        live: '—',
        delta: `${fmt(sw.t_rise_30_70_ns - i2c.tr_limit_ns, 0)} ns`,
        verdict: sw.passes_timing ? 'PASS' : 'FAIL',
        note: `${i2c.mode} · ${fmt(i2c.freq_hz / 1000, 0)} kHz on SN74CB3Q`,
      },
      {
        id: 'vol',
        label: 'V_OL (sensor ACK)',
        ideal: `≤ ${fmt(i2c.vol_limit_v)} V`,
        predicted: `${fmt(sw.v_ol_sensor_ack_v)} V`,
        live: '—',
        delta: `${fmt(sw.v_ol_sensor_ack_v - i2c.vol_limit_v)} V`,
        verdict: sw.passes_vol ? 'PASS' : 'FAIL',
      },
    )
  }
  out.push({
    id: 'ripple',
    label: 'Output ripple (PSRR)',
    ideal: `${fmt(r.psrr.naive_dc_output_noise_mvpp, 3)} mVpp`,
    predicted: `${fmt(r.psrr.filtered_output_noise_mvpp, 3)} mVpp`,
    live: '—',
    delta: `${fmt(r.psrr.filtered_output_noise_mvpp - r.psrr.naive_dc_output_noise_mvpp, 3)} mVpp`,
    verdict: r.psrr.awg_buffer_required ? 'WARN' : 'PASS',
    note: `Raw injected ${fmt(r.psrr.injected_raw_output_noise_mvpp, 2)} mVpp, ${fmt(r.psrr.attenuation_db, 1)} dB filter${
      r.psrr.awg_buffer_required ? '; AWG Bias-T needs a buffer' : ''
    }`,
  })
  out.push({
    id: 'soa',
    label: 'SOA headroom',
    ideal: '—',
    predicted: '—',
    live: '—',
    delta: '—',
    verdict: 'N/A',
    note: 'Run the Fuzzer instrument for SOA',
  })
  return out
}

export function useDeltaAudit(onError: (msg: string) => void) {
  const [result, setResult] = useState<AuditResult | null>(null)
  const [running, setRunning] = useState(false)
  const [marks, setMarks] = useState<AuditMark[]>([])

  const run = useCallback(async () => {
    setRunning(true)
    try {
      const opamp = await benchApi.captureScope<OpAmpCaptureResponse>({ mode: 'opamp_parasitics' })
      const i2c = await benchApi.captureScope<I2CCaptureResponse>({ mode: 'i2c' })
      const psrr = await benchApi.captureScope<PsrrCaptureResponse>({ mode: 'psrr_replay' })
      const ranAt = new Date().toISOString()
      setResult({ ranAt, opamp, i2c, psrr })
      setMarks((m) => [...m, { at: ranAt, label: 'Δ audit' }].slice(-20))
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err))
    } finally {
      setRunning(false)
    }
  }, [onError])

  return { result, running, marks, run }
}
