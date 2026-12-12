import type { EventRecord, EventSeverity } from '../types/bench'
import type { AuditMark } from '../hooks/useDeltaAudit'

const TONE: Partial<Record<EventSeverity, string>> = {
  ESTOP: 'bg-safety-estop',
  SOA_TRIP: 'bg-safety-soa',
  ERC_BLOCK: 'bg-safety-warn',
  WARN: 'bg-safety-warn',
  SIM: 'bg-signal-400',
}

/**
 * Shared timeline: bench events and instrument captures on one time axis, so
 * a capture lines up with the event that caused it.
 */
export function EventTimeline({ events, marks }: { events: EventRecord[]; marks: AuditMark[] }) {
  const times = [...events.map((e) => Date.parse(e.timestamp)), ...marks.map((m) => Date.parse(m.at))].filter(Number.isFinite)
  if (times.length < 2) {
    return <div className="text-[12px] text-panel-400 px-3 py-2">The timeline fills in as the bench reports events.</div>
  }
  const t0 = Math.min(...times)
  const t1 = Math.max(...times, t0 + 1000)
  const pct = (t: number) => `${(((t - t0) / (t1 - t0)) * 100).toFixed(2)}%`
  const shown = events.filter((e) => e.severity !== 'INFO' || /energiz|route/i.test(e.message)).slice(-80)

  return (
    <section
      aria-label="Shared timeline"
      className="bezel rounded-md border border-panel-800 px-3 py-2 space-y-1.5"
      data-testid="event-timeline"
    >
      <div className="flex items-center gap-2 text-[11px] font-semibold tracking-[0.1em] uppercase text-panel-400">
        Shared timeline
        <span className="font-mono normal-case tracking-normal font-normal text-panel-500">
          {new Date(t0).toLocaleTimeString()} → {new Date(t1).toLocaleTimeString()}
        </span>
      </div>
      <div className="relative h-9 readout rounded">
        {shown.map((e) => (
          <span
            key={e.id}
            title={`${new Date(e.timestamp).toLocaleTimeString()} ${e.severity} ${e.message}`}
            className={`absolute top-1.5 h-3 w-[3px] rounded-sm ${TONE[e.severity] ?? 'bg-panel-500'}`}
            style={{ left: pct(Date.parse(e.timestamp)) }}
          />
        ))}
        {marks.map((m) => (
          <span
            key={m.at}
            className={`absolute bottom-1 font-mono text-[11px] text-signal-200 whitespace-nowrap ${
              (Date.parse(m.at) - t0) / (t1 - t0) > 0.85 ? '-translate-x-full' : '-translate-x-1/2'
            }`}
            style={{ left: pct(Date.parse(m.at)) }}
          >
            ▲ {m.label}
          </span>
        ))}
      </div>
    </section>
  )
}
