import { useEffect, useState } from 'react'
import { Loader2, Square } from 'lucide-react'
import type { SimJob } from '../../types/bench'

function clock(s: number): string {
  const t = Math.max(0, Math.floor(s))
  const m = Math.floor(t / 60)
  return `${m}:${String(t % 60).padStart(2, '0')}`
}

interface SimJobProgressProps {
  job: SimJob
  onCancel: (jobId: string) => void
}

/**
 * Live progress of a long ngspice job (issue #67): which run is going, how many of how many are done,
 * how long it has taken, and a Cancel that stops ngspice and leaves the project as it was.
 */
export function SimJobProgress({ job, onCancel }: SimJobProgressProps) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [])
  const started = Date.parse(job.started_at)
  const elapsed = Number.isFinite(started) ? Math.max(job.elapsed_s, (now - started) / 1000) : job.elapsed_s
  const stopping = job.state === 'cancelling'
  const pct = job.total > 1 ? Math.round((100 * job.done) / job.total) : null
  return (
    <div
      data-testid="sim-job"
      data-state={job.state}
      className="flex items-center gap-2 border-l border-panel-800 pl-2.5 font-mono text-[11.5px] text-panel-200 whitespace-nowrap"
    >
      <Loader2 className="h-3.5 w-3.5 animate-spin text-signal-400" aria-hidden />
      <span className="text-panel-100 max-w-[220px] truncate" title={job.title}>
        {job.title}
      </span>
      {job.total > 1 && (
        <span
          role="progressbar"
          aria-label="Simulation runs finished"
          aria-valuemin={0}
          aria-valuemax={job.total}
          aria-valuenow={job.done}
          className="relative h-1.5 w-20 rounded-full bg-panel-850 overflow-hidden"
        >
          <span className="absolute inset-y-0 left-0 bg-signal-400 transition-[width]" style={{ width: `${pct}%` }} />
        </span>
      )}
      <span data-testid="sim-job-step" className="text-panel-300 max-w-[200px] truncate" title={job.label}>
        {stopping
          ? 'stopping ngspice…'
          : job.total > 1
            ? `run ${Math.min(job.done + 1, job.total)}/${job.total} · ${job.label}`
            : job.label}
      </span>
      <span className="text-panel-400 tabular-nums">{clock(elapsed)}</span>
      <button
        type="button"
        data-testid="sim-job-cancel"
        disabled={stopping}
        onClick={() => onCancel(job.id)}
        title="Stop ngspice now. The project keeps its previous results."
        className="softkey h-7 px-2 rounded-md border border-panel-975 text-[12px] font-semibold text-panel-50 inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
      >
        <Square className="h-3 w-3" aria-hidden /> {stopping ? 'Stopping' : 'Cancel'}
      </button>
    </div>
  )
}
