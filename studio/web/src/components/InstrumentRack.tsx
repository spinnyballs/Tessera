import { useEffect, useState } from 'react'
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  Cpu,
  FileCode2,
  Flame,
  GitCompare,
  Loader2,
  Play,
  Power,
  Radio,
  ShieldAlert,
  Waves,
  XCircle,
} from 'lucide-react'
import { benchApi } from '../api/client'
import type {
  BoardStateSnapshot,
  CosimCaptureResponse,
  FuzzerCaptureResponse,
  I2CCaptureResponse,
  LogicAnalyzerResponse,
  OpAmpCaptureResponse,
  PsrrCaptureResponse,
} from '../types/bench'
import { BenchSupply } from './BenchSupply'
import { DeckRunPanel, type DeckRunState } from './DeckRunPanel'
import type { Waveform } from '../lib/importers'
import { DigitalTimingPlot, LinePlot } from './SvgPlots'

interface InstrumentRackProps {
  state: BoardStateSnapshot
  onError: (msg: string) => void
  /** Latest "Simulate as-is" run of an imported deck (ADR-002 stage 1). */
  deckRun?: DeckRunState | null
  onDeckRerun?: (signals: string[]) => void
  onReference?: (w: Waveform) => void
}

type InstrumentTab = 'deck' | 'supply' | 'opamp' | 'i2c' | 'psrr' | 'cosim' | 'fuzzer' | 'la'

export function InstrumentRack({ state, onError, deckRun, onDeckRerun, onReference }: InstrumentRackProps) {
  const [tab, setTab] = useState<InstrumentTab>(deckRun ? 'deck' : 'opamp')
  // A new imported-deck run brings its tab to the front.
  const deckStartedAt = deckRun?.startedAt
  useEffect(() => {
    if (deckStartedAt) setTab('deck')
  }, [deckStartedAt])
  const [loading, setLoading] = useState<string | null>(null)

  // Op-Amp Lab state
  const [opampData, setOpampData] = useState<OpAmpCaptureResponse | null>(null)
  const [opampCaseIdx, setOpampCaseIdx] = useState<number>(1)

  // I2C Lab state
  const [i2cPullup, setI2cPullup] = useState<number>(2200)
  const [i2cFreqKhz, setI2cFreqKhz] = useState<number>(400)
  const [i2cData, setI2cData] = useState<I2CCaptureResponse | null>(null)
  const [i2cScenarioIdx, setI2cScenarioIdx] = useState<number>(0)

  // PSRR Replay state
  const [psrrData, setPsrrData] = useState<PsrrCaptureResponse | null>(null)

  // 2-Port Co-Sim state
  const [cosimData, setCosimData] = useState<CosimCaptureResponse | null>(null)

  // Adaptive Fuzzer state
  const [fuzzIMin, setFuzzIMin] = useState<number>(0.1)
  const [fuzzIMax, setFuzzIMax] = useState<number>(2.0)
  const [fuzzCoarse, setFuzzCoarse] = useState<number>(8)
  const [fuzzZoom, setFuzzZoom] = useState<number>(16)
  const [fuzzSoa, setFuzzSoa] = useState<number>(2.2)
  const [fuzzKnee, setFuzzKnee] = useState<number>(1.35)
  const [fuzzData, setFuzzData] = useState<FuzzerCaptureResponse | null>(null)

  // FPGA Logic Analyzer state
  const [laIncludeYosys, setLaIncludeYosys] = useState<boolean>(false)
  const [laData, setLaData] = useState<LogicAnalyzerResponse | null>(null)

  const runJob = async (jobName: string, fn: () => Promise<void>) => {
    setLoading(jobName)
    try {
      await fn()
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(null)
    }
  }

  const tabs: Array<{ id: InstrumentTab; label: string; engine: string; icon: typeof Activity }> = [
    ...(deckRun ? [{ id: 'deck' as const, label: 'Imported Deck', engine: 'ngspice', icon: FileCode2 }] : []),
    { id: 'supply', label: 'Bench Supply', engine: 'model', icon: Power },
    { id: 'opamp', label: 'Op-Amp Bode / Step', engine: 'ngspice', icon: Waves },
    { id: 'i2c', label: 'I²C Bus Eye', engine: 'ngspice', icon: Radio },
    { id: 'psrr', label: 'PSRR Ripple Replay', engine: 'ngspice', icon: Activity },
    { id: 'cosim', label: '2-Port Co-Sim', engine: 'ngspice', icon: GitCompare },
    { id: 'fuzzer', label: 'Adaptive Fuzzer', engine: 'ngspice', icon: Flame },
    { id: 'la', label: 'FPGA Logic Analyzer', engine: 'iverilog', icon: Cpu },
  ]

  const isBusy = loading !== null || state.sim_busy

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-panel-950">
      {/* Instrument Sub-Navigation */}
      <div className="bezel shrink-0 border-b border-panel-975 px-4 py-2 flex items-center justify-between gap-2 flex-wrap">
        <div className="readout rounded-md p-[3px] flex items-center gap-0.5 flex-wrap" role="tablist" aria-label="Instruments">
          {tabs.map((t) => {
            const Icon = t.icon
            const active = tab === t.id
            return (
              <button
                key={t.id}
                type="button"
                data-testid={`inst-tab-${t.id}`}
                role="tab"
                aria-selected={active}
                onClick={() => setTab(t.id)}
                className={`h-8 px-3 rounded-[4px] text-[13px] font-medium flex items-center gap-1.5 transition-colors cursor-pointer ${
                  active ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
                }`}
              >
                <Icon className={`h-3.5 w-3.5 ${active ? 'text-signal-400' : ''}`} />
                <span>{t.label}</span>
                <span className="text-[10px] font-mono text-panel-500">
                  {t.engine}
                </span>
              </button>
            )
          })}
        </div>

        <div className="text-[12px] text-panel-400 flex items-center gap-2" title="Every capture runs the simulator live; nothing is replayed from cached results">
          <span className="lamp text-emerald-400" aria-hidden />
          <span>Live simulation, no cached results</span>
        </div>
      </div>

      {/* Main Instrument Viewport */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {tab === 'deck' && deckRun && (
          <DeckRunPanel
            run={deckRun}
            busy={isBusy || deckRun.status === 'running'}
            onRerun={(signals) => onDeckRerun?.(signals)}
            onReference={(w) => onReference?.(w)}
          />
        )}
        {tab === 'supply' && <BenchSupply state={state} onError={onError} />}

        {/* 1. OP-AMP LAB */}
        {tab === 'opamp' && (
          <div className="space-y-4">
            <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-[16px] font-semibold text-panel-50">
                  10× Non-Inverting Op-Amp Matrix Parasitics Lab (Back-Annotated P0.5 CH446Q)
                </h2>
                <p className="text-[13px] text-panel-400 mt-0.5">
                  Batched ngspice AC Bode + Transient Step comparing Ideal PCB vs. 6-IC CH446Q routed feedback (2kΩ–100kΩ).
                </p>
              </div>
              <button
                type="button"
                data-testid="run-opamp-btn"
                disabled={isBusy}
                onClick={() =>
                  runJob('opamp', async () => {
                    const res = await benchApi.captureScope<OpAmpCaptureResponse>({
                      mode: 'opamp_parasitics',
                    })
                    setOpampData(res)
                    setOpampCaseIdx(1)
                  })
                }
                className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {loading === 'opamp' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                Run Live ngspice Capture
              </button>
            </div>

            {opampData ? (
              <>
                {/* Summary Strip */}
                <div className="grid grid-cols-2 lg:grid-cols-5 gap-2">
                  {opampData.cases.map((c, idx) => (
                    <button
                      key={c.rf_ohm}
                      type="button"
                      onClick={() => setOpampCaseIdx(idx)}
                      className={`p-2.5 rounded-lg border text-left transition-all cursor-pointer ${
                        opampCaseIdx === idx
                          ? 'border-signal-400 bg-panel-900 ring-1 ring-signal-400/40'
                          : 'border-panel-800 bg-panel-875 hover:border-panel-600'
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs font-mono">
                        <strong className="text-panel-100">Rf = {c.rf_ohm / 1000} kΩ</strong>
                        {c.safe_for_matrix ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5 text-rose-400" />
                        )}
                      </div>
                      <div className="text-[10px] font-mono text-panel-400 mt-1 space-y-0.5">
                        <div>DC Err: {c.dc_gain_error_db.toFixed(2)} dB</div>
                        <div>Peak: {c.matrix.peaking_db.toFixed(2)} dB</div>
                        <div>
                          OS: {c.matrix.overshoot_pct.toFixed(1)}%{' '}
                          {!c.matrix.settled && <span className="text-rose-400">(UNSETTLED)</span>}
                        </div>
                      </div>
                    </button>
                  ))}
                </div>

                {opampData.cases[opampCaseIdx] && (
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                    <LinePlot
                      title={`AC Bode Magnitude (Rf = ${opampData.cases[opampCaseIdx].rf_ohm / 1000} kΩ)`}
                      xLabel="Frequency (Hz)"
                      yLabel="Gain (dB)"
                      logX
                      series={[
                        {
                          id: 'ideal',
                          label: 'Ideal Custom PCB',
                          color: '#34d399',
                          xs: opampData.cases[opampCaseIdx].ideal.freq_hz,
                          ys: opampData.cases[opampCaseIdx].ideal.gain_db,
                          dashed: true,
                        },
                        {
                          id: 'matrix',
                          label: 'CH446Q Routed Matrix',
                          color: '#f59e0b',
                          xs: opampData.cases[opampCaseIdx].matrix.freq_hz,
                          ys: opampData.cases[opampCaseIdx].matrix.gain_db,
                        },
                      ]}
                    />
                    <LinePlot
                      title={`Transient 0.1V → 1.0V Step Response (Rf = ${opampData.cases[opampCaseIdx].rf_ohm / 1000} kΩ)`}
                      xLabel="Time (ns)"
                      yLabel="V_out (V)"
                      refLines={[{ y: 1.0, label: 'Target 1.0V', color: '#696d63' }]}
                      series={[
                        {
                          id: 'ideal',
                          label: 'Ideal Custom PCB',
                          color: '#34d399',
                          xs: opampData.cases[opampCaseIdx].ideal.time_ns,
                          ys: opampData.cases[opampCaseIdx].ideal.v_step,
                          dashed: true,
                        },
                        {
                          id: 'matrix',
                          label: 'CH446Q Routed Matrix',
                          color: '#f43f5e',
                          xs: opampData.cases[opampCaseIdx].matrix.time_ns,
                          ys: opampData.cases[opampCaseIdx].matrix.v_step,
                        },
                      ]}
                    />
                  </div>
                )}

                <div className="p-3 rounded-lg border border-amber-500/40 bg-amber-950/20 text-[13px] text-amber-200 flex items-start justify-between gap-4">
                  <span>
                    <strong>Engineering Rule:</strong> {opampData.engineering_rule}
                  </span>
                  <span className="font-mono text-[10px] text-amber-300 shrink-0">
                    {opampData.elapsed_ms} ms
                  </span>
                </div>
              </>
            ) : (
              <div className="graticule readout rounded-md py-16 text-center text-[13px] text-panel-400">
                Click <strong>Run Live ngspice Capture</strong> to execute the live back-annotated Op-Amp sweep.
              </div>
            )}
          </div>
        )}

        {/* 2. I2C BUS EYE */}
        {tab === 'i2c' && (
          <div className="space-y-4">
            <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-[16px] font-semibold text-panel-50">
                  I²C Open-Drain Bus Integrity (SN74CB3Q OD_BUS0 vs. CH446Q ABUS0)
                </h2>
                <p className="text-[13px] text-panel-400 mt-0.5">
                  NXP UM10204 30%–70% rise time + MCU & 3mA/FM+ sensor ACK V_OL verification.
                </p>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <label className="text-xs font-mono text-panel-300 flex items-center gap-1">
                  R_pu:
                  <input
                    type="number"
                    value={i2cPullup}
                    step={100}
                    onChange={(e) => setI2cPullup(Number(e.target.value))}
                    className="w-20 bg-panel-900 border border-panel-700 rounded px-2 py-1 text-[13px]"
                  />
                  Ω
                </label>
                <label className="text-xs font-mono text-panel-300 flex items-center gap-1">
                  Speed:
                  <input
                    type="number"
                    value={i2cFreqKhz}
                    step={100}
                    onChange={(e) => setI2cFreqKhz(Number(e.target.value))}
                    className="w-20 bg-panel-900 border border-panel-700 rounded px-2 py-1 text-[13px]"
                  />
                  kHz
                </label>
                <button
                  type="button"
                  data-testid="run-i2c-btn"
                  disabled={isBusy}
                  onClick={() =>
                    runJob('i2c', async () => {
                      const res = await benchApi.captureScope<I2CCaptureResponse>({
                        mode: 'i2c',
                        pullup_ohms: i2cPullup,
                        bus_freq_hz: i2cFreqKhz * 1000,
                      })
                      setI2cData(res)
                    })
                  }
                  className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  {loading === 'i2c' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Play className="h-4 w-4" />
                  )}
                  Capture I²C Waveforms
                </button>
              </div>
            </div>

            {i2cData ? (
              <>
                <div className="flex items-center gap-2">
                  {i2cData.scenarios.map((sc, idx) => (
                    <button
                      key={sc.mode}
                      type="button"
                      onClick={() => setI2cScenarioIdx(idx)}
                      className={`px-3 py-1.5 rounded-lg border text-xs font-mono cursor-pointer ${
                        i2cScenarioIdx === idx
                          ? 'border-signal-400 bg-signal-500/15 text-signal-200'
                          : 'border-panel-800 bg-panel-900 text-panel-400'
                      }`}
                    >
                      {sc.mode} (R_pu={sc.pullup_ohm}Ω)
                    </button>
                  ))}
                  <span className="ml-auto text-[11px] font-mono text-panel-400">
                    Completed in {i2cData.elapsed_ms} ms
                  </span>
                </div>

                {i2cData.scenarios[i2cScenarioIdx] && (() => {
                  const sc = i2cData.scenarios[i2cScenarioIdx]
                  return (
                    <div className="space-y-3">
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {(['CB3Q', 'CH446Q'] as const).map((kind) => {
                          const d = sc[kind]
                          return (
                            <div
                              key={kind}
                              className={`p-3 rounded-md border ${
                                d.passes_i2c_spec
                                  ? 'border-emerald-600/60 bg-emerald-950/20'
                                  : 'border-rose-600/60 bg-rose-950/20'
                              }`}
                            >
                              <div className="flex items-center justify-between text-xs font-mono mb-1.5">
                                <strong className="text-panel-100">
                                  {kind === 'CB3Q' ? 'SN74CB3Q (OD_BUS0)' : 'CH446Q (ABUS0)'}
                                </strong>
                                <span
                                  className={`px-2 py-0.5 rounded font-bold ${
                                    d.passes_i2c_spec
                                      ? 'bg-emerald-600 text-white'
                                      : 'bg-rose-600 text-white'
                                  }`}
                                >
                                  {d.passes_i2c_spec ? 'PASS NXP SPEC' : 'FAIL SPEC'}
                                </span>
                              </div>
                              <div className="grid grid-cols-2 gap-1 text-[11px] font-mono text-panel-300">
                                <span>t_rise (30–70%): {d.t_rise_30_70_ns} ns (≤{sc.tr_limit_ns})</span>
                                <span>Bus C_tot: {d.total_bus_c_pf} pF</span>
                                <span>MCU V_OL: {d.v_ol_mcu_v} V</span>
                                <span>Sensor ACK V_OL: {d.v_ol_sensor_ack_v} V (≤0.40V)</span>
                              </div>
                            </div>
                          )
                        })}
                      </div>

                      <LinePlot
                        title={`SDA Waveform Comparison — ${sc.mode} (Cycle 1: MCU Drive · Cycle 2: Sensor ACK)`}
                        xLabel="Time (ns)"
                        yLabel="Voltage (V)"
                        refLines={[
                          { y: 0.4, label: 'V_OL Max 0.40V', color: '#f43f5e' },
                          { y: 2.31, label: '70% V_IH (2.31V)', color: '#696d63' },
                        ]}
                        series={[
                          {
                            id: 'cb3q',
                            label: 'SN74CB3Q (OD_BUS0)',
                            color: '#34d399',
                            xs: sc.CB3Q.time_ns,
                            ys: sc.CB3Q.v_sda,
                          },
                          {
                            id: 'ch446q',
                            label: 'CH446Q (ABUS0)',
                            color: '#f59e0b',
                            xs: sc.CH446Q.time_ns,
                            ys: sc.CH446Q.v_sda,
                          },
                        ]}
                      />
                    </div>
                  )
                })()}
              </>
            ) : (
              <div className="graticule readout rounded-md py-16 text-center text-[13px] text-panel-400">
                Click <strong>Capture I²C Waveforms</strong> to compare routed SN74CB3Q vs. CH446Q live in ngspice.
              </div>
            )}
          </div>
        )}

        {/* 3. PSRR RIPPLE REPLAY */}
        {tab === 'psrr' && (
          <div className="space-y-4">
            <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-[16px] font-semibold text-panel-50">
                  Stage-1 Buck Ripple Capture → Stage-2 PSRR Injection & RC Rail Filter
                </h2>
                <p className="text-[13px] text-panel-400 mt-0.5">
                  352 µs settled buck → 2.5 ns PWL replay across Naive DC, 50Ω AWG+Bias-T, Low-Z Buffered, and 10Ω/10µF RC Filter.
                </p>
              </div>
              <button
                type="button"
                data-testid="run-psrr-btn"
                disabled={isBusy}
                onClick={() =>
                  runJob('psrr', async () => {
                    const res = await benchApi.captureScope<PsrrCaptureResponse>({
                      mode: 'psrr_replay',
                    })
                    setPsrrData(res)
                  })
                }
                className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {loading === 'psrr' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                Run Live PSRR Replay
              </button>
            </div>

            {psrrData ? (
              <>
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs font-mono">
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Stage-1 Settled Ripple</div>
                    <div className="text-base font-bold text-amber-300">
                      {psrrData.stage1_ripple_vpp_mv} mVpp
                    </div>
                    <div className="text-[11px] text-panel-500">
                      Drift: {psrrData.stage1_startup_drift_mv} mV ({psrrData.pwl_dt_ns} ns PWL)
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">50Ω AWG+Bias-T Loss</div>
                    <div className="text-base font-bold text-rose-300">
                      −{psrrData.awg_biast_attenuation_db} dB
                    </div>
                    <div className="text-[11px] text-panel-500">Low-Z power buffer required</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Buffered → RC Filtered</div>
                    <div className="text-base font-bold text-emerald-300">
                      −{psrrData.attenuation_db} dB
                    </div>
                    <div className="text-[11px] text-panel-500">
                      {psrrData.injected_raw_output_noise_mvpp} → {psrrData.filtered_output_noise_mvpp} mVpp
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">RC Filter IR Drop @ {psrrData.stage2_load_ma}mA</div>
                    <div className="text-base font-bold text-signal-300">
                      {psrrData.rc_filter_dc_drop_mv} mV
                    </div>
                    <div className="text-[11px] text-panel-500">Runtime: {psrrData.elapsed_ms} ms</div>
                  </div>
                </div>

                <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                  <LinePlot
                    title="Stage-2 Supply Rail Waveforms"
                    xLabel="Time (µs)"
                    yLabel="Rail Voltage (V)"
                    series={[
                      {
                        id: 'raw',
                        label: 'Low-Z Buffered Buck Rail',
                        color: '#f59e0b',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.stage1_rail_v,
                      },
                      {
                        id: 'bt',
                        label: '50Ω AWG + Bias-T (Attenuated)',
                        color: '#38bdf8',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.awg_biast_rail_v,
                        dashed: true,
                      },
                      {
                        id: 'filt',
                        label: '10Ω / 10µF RC Filtered Rail',
                        color: '#34d399',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.filtered_rail_v,
                      },
                    ]}
                  />
                  <LinePlot
                    title="Stage-2 Analog Pre-Amp Output Feedthrough"
                    xLabel="Time (µs)"
                    yLabel="Amp Output (V)"
                    series={[
                      {
                        id: 'raw_out',
                        label: 'Unfiltered Ripple Injection',
                        color: '#f43f5e',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.raw_amp_out_v,
                      },
                      {
                        id: 'filt_out',
                        label: 'RC-Filtered Output',
                        color: '#34d399',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.filtered_amp_out_v,
                      },
                      {
                        id: 'naive_out',
                        label: 'Naive Ideal DC',
                        color: '#878b80',
                        xs: psrrData.waveforms.time_us,
                        ys: psrrData.waveforms.naive_amp_out_v,
                        dashed: true,
                      },
                    ]}
                  />
                </div>
              </>
            ) : (
              <div className="graticule readout rounded-md py-16 text-center text-[13px] text-panel-400">
                Click <strong>Run Live PSRR Replay</strong> to execute Stage-1 + Stage-2 batched ngspice transient analysis.
              </div>
            )}
          </div>
        )}

        {/* 4. 2-PORT IMPEDANCE CO-SIM */}
        {tab === 'cosim' && (
          <div className="space-y-4">
            <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-[16px] font-semibold text-panel-50">
                  2-Port Impedance-Corrected Subcircuit Co-Simulation
                </h2>
                <p className="text-[13px] text-panel-400 mt-0.5">
                  Extracts Thévenin Z_out(jω) + Stage-B Z_in(jω) in a single batched ngspice AC pass to eliminate loading errors.
                </p>
              </div>
              <button
                type="button"
                data-testid="run-cosim-btn"
                disabled={isBusy}
                onClick={() =>
                  runJob('cosim', async () => {
                    const res = await benchApi.captureScope<CosimCaptureResponse>({
                      mode: 'cosim',
                    })
                    setCosimData(res)
                  })
                }
                className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {loading === 'cosim' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                Run Live 2-Port Co-Sim
              </button>
            </div>

            {cosimData ? (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 font-mono text-xs">
                  <div className="p-3 rounded-lg border border-rose-500/40 bg-rose-950/20">
                    <div className="text-panel-400 text-[11px]">Naive Capture & Replay Max Error</div>
                    <div className="text-lg font-bold text-rose-300">
                      {cosimData.naive_max_complex_error_pct.toFixed(2)}%
                    </div>
                  </div>
                  <div className="p-3 rounded-lg border border-emerald-500/50 bg-emerald-950/20">
                    <div className="text-panel-400 text-[11px]">2-Port Co-Sim Max Complex Error</div>
                    <div className="text-lg font-bold text-emerald-300">
                      {cosimData.cosim_max_complex_error_pct.toFixed(4)}%
                    </div>
                  </div>
                  <div className="p-3 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Single-Spawn ngspice Runtime</div>
                    <div className="text-lg font-bold text-signal-300">{cosimData.elapsed_ms} ms</div>
                  </div>
                </div>

                <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                  <LinePlot
                    title="Transfer Magnitude |H(jω)| (True vs. Naive vs. 2-Port Co-Sim)"
                    xLabel="Frequency (Hz)"
                    yLabel="Magnitude (dB)"
                    logX
                    series={[
                      {
                        id: 'true',
                        label: 'True Simultaneous 2-Stage',
                        color: '#f2f3ef',
                        xs: cosimData.freq_hz,
                        ys: cosimData.true_mag_db,
                      },
                      {
                        id: 'naive',
                        label: 'Naive Unloaded Replay',
                        color: '#f43f5e',
                        xs: cosimData.freq_hz,
                        ys: cosimData.naive_mag_db,
                        dashed: true,
                      },
                      {
                        id: 'cosim',
                        label: '2-Port Impedance-Corrected',
                        color: '#4fb3da',
                        xs: cosimData.freq_hz,
                        ys: cosimData.cosim_mag_db,
                        dashed: true,
                      },
                    ]}
                  />
                  <LinePlot
                    title="Transfer Phase ∠H(jω)"
                    xLabel="Frequency (Hz)"
                    yLabel="Phase (deg)"
                    logX
                    series={[
                      {
                        id: 'true',
                        label: 'True 2-Stage',
                        color: '#f2f3ef',
                        xs: cosimData.freq_hz,
                        ys: cosimData.true_phase_deg,
                      },
                      {
                        id: 'naive',
                        label: 'Naive Replay',
                        color: '#f43f5e',
                        xs: cosimData.freq_hz,
                        ys: cosimData.naive_phase_deg,
                        dashed: true,
                      },
                      {
                        id: 'cosim',
                        label: '2-Port Co-Sim',
                        color: '#4fb3da',
                        xs: cosimData.freq_hz,
                        ys: cosimData.cosim_phase_deg,
                        dashed: true,
                      },
                    ]}
                  />
                </div>
              </>
            ) : (
              <div className="graticule readout rounded-md py-16 text-center text-[13px] text-panel-400">
                Click <strong>Run Live 2-Port Co-Sim</strong> to compare Naive Replay vs. 2-Port Impedance De-Embedding.
              </div>
            )}
          </div>
        )}

        {/* 5. ADAPTIVE HARDWARE FUZZER */}
        {tab === 'fuzzer' && (
          <div className="space-y-4">
            <div className="rounded-md border border-panel-800 bg-panel-875 p-3.5 space-y-3">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-[16px] font-semibold text-panel-50">
                    Target-Agnostic Adaptive Hardware Fuzzer (with Hard SOA Guard)
                  </h2>
                  <p className="text-[13px] text-panel-400 mt-0.5">
                    Zero hardcoded knee priors — actively zooms onto inductor saturation & op-amp phase-reversal corners.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    data-testid="test-soa-trip-btn"
                    disabled={isBusy}
                    onClick={() =>
                      runJob('fuzzer-soa', async () => {
                        const res = await benchApi.runFuzzer({
                          i_min: fuzzIMin,
                          i_max: fuzzIMax,
                          coarse_points: fuzzCoarse,
                          zoom_points: fuzzZoom,
                          soa_max_a: fuzzSoa,
                          knee_current_a: fuzzKnee,
                          test_soa_trip: true,
                        })
                        setFuzzData(res)
                      })
                    }
                    className="px-3 py-2 rounded-lg border border-fuchsia-500/60 bg-fuchsia-950/60 hover:bg-fuchsia-900/70 text-fuchsia-200 text-[13px] font-bold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                  >
                    <ShieldAlert className="h-3.5 w-3.5" />
                    Test SOA Trip
                  </button>
                  <button
                    type="button"
                    data-testid="run-fuzzer-btn"
                    disabled={isBusy}
                    onClick={() =>
                      runJob('fuzzer', async () => {
                        const res = await benchApi.runFuzzer({
                          i_min: fuzzIMin,
                          i_max: fuzzIMax,
                          coarse_points: fuzzCoarse,
                          zoom_points: fuzzZoom,
                          soa_max_a: fuzzSoa,
                          knee_current_a: fuzzKnee,
                          test_soa_trip: false,
                        })
                        setFuzzData(res)
                      })
                    }
                    className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
                  >
                    {loading === 'fuzzer' ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Play className="h-4 w-4" />
                    )}
                    Run Live Fuzzer
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-3 md:grid-cols-6 gap-2 text-[11px] font-mono">
                {[
                  { label: 'I_min (A)', val: fuzzIMin, set: setFuzzIMin, step: 0.1 },
                  { label: 'I_max (A)', val: fuzzIMax, set: setFuzzIMax, step: 0.1 },
                  { label: 'Coarse Pts', val: fuzzCoarse, set: setFuzzCoarse, step: 1 },
                  { label: 'Zoom Pts', val: fuzzZoom, set: setFuzzZoom, step: 2 },
                  { label: 'SOA Max (A)', val: fuzzSoa, set: setFuzzSoa, step: 0.1 },
                  { label: 'DUT Knee (A)', val: fuzzKnee, set: setFuzzKnee, step: 0.05 },
                ].map((f) => (
                  <label key={f.label} className="flex flex-col gap-0.5 text-panel-400">
                    <span>{f.label}</span>
                    <input
                      type="number"
                      step={f.step}
                      value={f.val}
                      onChange={(e) => f.set(Number(e.target.value))}
                      className="bg-panel-900 border border-panel-700 rounded px-2 py-1 text-panel-100"
                    />
                  </label>
                ))}
              </div>
            </div>

            {fuzzData && fuzzData.soa_tripped && (
              <div
                data-testid="soa-trip-banner"
                className="p-4 rounded-md border border-fuchsia-500 bg-fuchsia-950/40 text-fuchsia-100 flex items-center gap-3"
              >
                <AlertOctagon className="h-6 w-6 text-fuchsia-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold font-mono uppercase">
                    Hardware SOA Guard Tripped & Blocked Probe
                  </div>
                  <div className="text-[13px] text-fuchsia-200/90 mt-0.5">{fuzzData.reason}</div>
                </div>
              </div>
            )}

            {fuzzData && !fuzzData.soa_tripped && fuzzData.adaptive_samples && (
              <>
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs font-mono">
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Detected Saturation Knee</div>
                    <div className="text-base font-bold text-signal-300">
                      {fuzzData.detected_knee_a?.toFixed(3)} A
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">5% Droop I_crit</div>
                    <div className="text-base font-bold text-amber-300">
                      {fuzzData.adaptive_icrit_a?.toFixed(3)} A
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Total Evaluations</div>
                    <div className="text-base font-bold text-panel-100">
                      {fuzzData.eval_count} pts ({fuzzData.elapsed_ms} ms)
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-emerald-600/50 bg-emerald-950/20">
                    <div className="text-panel-400 text-[11px]">Hard SOA Clamp Verified</div>
                    <div className="text-base font-bold text-emerald-300">
                      {fuzzData.soa_clamp_verified ? `PASS (≤${fuzzData.soa_max_a}A)` : 'UNVERIFIED'}
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                  <LinePlot
                    title="Buck Load Regulation: Ideal vs. Nonlinear Silicon (Coarse + Adaptive Zoom)"
                    xLabel="Load Current I_load (A)"
                    yLabel="Output Voltage V_out (V)"
                    refLines={[{ y: 4.75, label: '5% Droop (4.75V)', color: '#878b80' }]}
                    series={[
                      {
                        id: 'ideal',
                        label: 'Ideal Linear Model',
                        color: '#34d399',
                        xs: fuzzData.adaptive_samples.map((s) => s.i_load_a),
                        ys: fuzzData.adaptive_samples.map((s) => s.v_ideal_v),
                        dashed: true,
                      },
                      {
                        id: 'real_line',
                        label: 'Real Nonlinear Silicon',
                        color: '#f59e0b',
                        xs: fuzzData.adaptive_samples.map((s) => s.i_load_a),
                        ys: fuzzData.adaptive_samples.map((s) => s.v_real_v),
                      },
                      {
                        id: 'zoom_dots',
                        label: 'Adaptive Zoom Probes',
                        color: '#f43f5e',
                        xs: fuzzData.adaptive_samples
                          .filter((s) => s.phase === 'zoom')
                          .map((s) => s.i_load_a),
                        ys: fuzzData.adaptive_samples
                          .filter((s) => s.phase === 'zoom')
                          .map((s) => s.v_real_v),
                        dotsOnly: true,
                        dotRadius: 3.6,
                      },
                    ]}
                  />
                  {fuzzData.opamp_phase_reversal_corner && (
                    <LinePlot
                      title={`Op-Amp Overdrive / Phase-Reversal Corner (Knee @ ${fuzzData.opamp_phase_reversal_corner.detected_threshold_v}V)`}
                      xLabel="Input Voltage V_in (V)"
                      yLabel="Output Voltage V_out (V)"
                      series={[
                        {
                          id: 'ideal_ovd',
                          label: 'Ideal Unity Follower',
                          color: '#34d399',
                          xs: fuzzData.opamp_phase_reversal_corner.points.map((p) => p.v_in),
                          ys: fuzzData.opamp_phase_reversal_corner.points.map((p) => p.v_ideal),
                          dashed: true,
                        },
                        {
                          id: 'real_ovd',
                          label: 'Real Silicon (Phase Reversal)',
                          color: '#c084fc',
                          xs: fuzzData.opamp_phase_reversal_corner.points.map((p) => p.v_in),
                          ys: fuzzData.opamp_phase_reversal_corner.points.map((p) => p.v_real),
                        },
                      ]}
                    />
                  )}
                </div>
              </>
            )}
          </div>
        )}

        {/* 6. FPGA LOGIC ANALYZER (iverilog) */}
        {tab === 'la' && (
          <div className="space-y-4">
            <div className="bezel rounded-md border border-panel-800 p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-[16px] font-semibold text-panel-50">
                  24-Pin FPGA Soft Crossbar & 1024×24 BRAM Logic Analyzer (Live Icarus Verilog)
                </h2>
                <p className="text-[13px] text-panel-400 mt-0.5">
                  Compiles and simulates <code className="text-signal-300">rtl/fpga_crossbar.v</code> live via iverilog/vvp: SPI 1:3 fanout, glitch injector, contention cutoff, and BRAM trigger capture.
                </p>
              </div>
              <div className="flex items-center gap-3">
                <label className="text-[13px] text-panel-300 flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={laIncludeYosys}
                    onChange={(e) => setLaIncludeYosys(e.target.checked)}
                    className="accent-signal-400"
                  />
                  Include Yosys iCE40 synth stats
                </label>
                <button
                  type="button"
                  data-testid="run-la-btn"
                  disabled={isBusy}
                  onClick={() =>
                    runJob('la', async () => {
                      const res = await benchApi.captureLogicAnalyzer(laIncludeYosys)
                      setLaData(res)
                    })
                  }
                  className="h-9 px-4 rounded-md bg-signal-600 hover:bg-signal-500 text-white text-[13px] font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.2),0_1px_2px_rgb(0_0_0/0.6)] flex items-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  {loading === 'la' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Play className="h-4 w-4" />
                  )}
                  Run Live iverilog Capture
                </button>
              </div>
            </div>

            {laData ? (
              <>
                <div className="grid grid-cols-2 lg:grid-cols-5 gap-2 text-xs font-mono">
                  <div className="p-2.5 rounded-lg border border-emerald-600/50 bg-emerald-950/20">
                    <div className="text-panel-400 text-[11px]">RTL Verification</div>
                    <div className="text-sm font-bold text-emerald-300">
                      {Number(laData.summary.errors ?? 0) === 0 ? '8/8 TESTS PASS' : 'ERRORS'}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">SPI RX / BRAM LA Byte</div>
                    <div className="text-sm font-bold text-signal-300">
                      {String(laData.summary.spi_rx_hex ?? '—')} / {String(laData.summary.la_rx_hex ?? '—')}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Exact User IOs</div>
                    <div className="text-sm font-bold text-panel-100">
                      {String(laData.summary.total_ios ?? 56)} IOs (iCE40HX4K)
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Active Board FPGA Nets</div>
                    <div className="text-sm font-bold text-signal-200">
                      {laData.active_fpga_nets.length} net(s)
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-panel-800 bg-panel-875">
                    <div className="text-panel-400 text-[11px]">Live Compile + Sim</div>
                    <div className="text-sm font-bold text-panel-100">{laData.elapsed_ms} ms</div>
                  </div>
                </div>

                {laData.yosys_ice40_synth && (
                  <div className="p-2.5 rounded-lg border border-signal-500/40 bg-signal-950/20 text-xs font-mono text-signal-200 flex items-center gap-4 flex-wrap">
                    <strong>Yosys {laData.yosys_ice40_synth.target_fpga}:</strong>
                    <span>SB_LUT4={laData.yosys_ice40_synth.sb_lut4}</span>
                    <span>SB_DFF={laData.yosys_ice40_synth.sb_dff_total}</span>
                    <span>SB_IO={laData.yosys_ice40_synth.sb_io}</span>
                    <span>SB_RAM40_4K={laData.yosys_ice40_synth.sb_ram40_4k}</span>
                  </div>
                )}

                <DigitalTimingPlot samples={laData.trace} />

                <div className="rounded-lg border border-panel-800 bg-panel-975 p-3 font-mono text-[11px] text-emerald-300/90 space-y-0.5 max-h-40 overflow-y-auto">
                  {laData.stdout_lines.map((ln, idx) => (
                    <div key={idx}>{ln}</div>
                  ))}
                </div>
              </>
            ) : (
              <div className="graticule readout rounded-md py-16 text-center text-[13px] text-panel-400">
                Click <strong>Run Live iverilog Capture</strong> to compile and simulate <code>rtl/fpga_crossbar.v</code> on demand.
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
