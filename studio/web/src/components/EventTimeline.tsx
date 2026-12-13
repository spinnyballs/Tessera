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
  const markGroups = groupMarks(marks, (t) => (t - t0) / (t1 - t0))

  return (
    <section
      aria-label="Shared timeline"
      className="bezel rounded-md border border-panel-800 px-3 py-2 space-y-1.5"
      data-testid="event-timeline"
    >
      <div className="flex items-center gap-2 min-w-0 text-[11px] font-semibold tracking-[0.1em] uppercase text-panel-400">
        <span className="shrink-0">Shared timeline</span>
        <span className="font-mono normal-case tracking-normal font-normal text-panel-500 truncate">
          {new Date(t0).toLocaleTimeString()} → {new Date(t1).toLocaleTimeString()}
        </span>
      </div>
      <div className="relative h-9 readout rounded overflow-hidden">
        {shown.map((e) => (
          <span
            key={e.id}
            title={`${new Date(e.timestamp).toLocaleTimeString()} ${e.severity} ${e.message}`}
            className={`absolute top-1.5 h-3 w-[3px] rounded-sm ${TONE[e.severity] ?? 'bg-panel-500'}`}
            style={{ left: pct(Date.parse(e.timestamp)) }}
          />
        ))}
        {markGroups.map((g) => (
          <span
            key={g.at}
            title={g.titles.join('\n')}
            data-testid="timeline-mark"
            className={`absolute bottom-1 font-mono text-[11px] text-signal-200 whitespace-nowrap ${
              g.pos > 0.85 ? '-translate-x-full' : g.pos < 0.15 ? '' : '-translate-x-1/2'
            }`}
            style={{ left: `${(g.pos * 100).toFixed(2)}%` }}
          >
            ▲ {g.label}
            {g.count > 1 ? ` ×${g.count}` : ''}
          </span>
        ))}
      </div>
    </section>
  )
}

/** Fraction of the axis inside which marks share one label, so labels never draw over each other. */
const MARK_MIN_GAP = 0.2

interface MarkGroup {
  at: string
  pos: number
  label: string
  count: number
  titles: string[]
}

/** Merge marks that would sit on top of each other into one label with a count; the tooltip lists them all. */
export function groupMarks(marks: AuditMark[], position: (t: number) => number): MarkGroup[] {
  const sorted = marks
    .map((m) => ({ m, t: Date.parse(m.at) }))
    .filter(({ t }) => Number.isFinite(t))
    .sort((a, b) => a.t - b.t)
  const groups: MarkGroup[] = []
  for (const { m, t } of sorted) {
    const pos = Math.min(Math.max(position(t), 0), 1)
    const title = `${new Date(t).toLocaleTimeString()} ${m.label}`
    const last = groups[groups.length - 1]
    if (last && pos - last.pos < MARK_MIN_GAP) {
      last.count += 1
      last.titles.push(title)
      if (last.label !== m.label) last.label = 'marks'
    } else {
      groups.push({ at: m.at, pos, label: m.label, count: 1, titles: [title] })
    }
  }
  return groups
}
