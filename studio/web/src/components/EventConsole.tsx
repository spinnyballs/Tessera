import { useMemo, useState } from 'react'
import { ChevronDown, ChevronUp, Terminal, Trash2 } from 'lucide-react'
import type { EventRecord, EventSeverity } from '../types/bench'

interface EventConsoleProps {
  events: EventRecord[]
  onClearLocal: () => void
}

// Severity is carried by a coloured gutter tick and tag text, so the stream
// reads like an instrument log rather than a wall of pills.
const SEVERITY_TONE: Record<EventSeverity, { tick: string; tag: string }> = {
  INFO: { tick: 'bg-panel-600', tag: 'text-panel-400' },
  WARN: { tick: 'bg-safety-warn', tag: 'text-safety-warn' },
  ERC_BLOCK: { tick: 'bg-safety-warn', tag: 'text-safety-warn font-semibold' },
  SOA_TRIP: { tick: 'bg-safety-soa', tag: 'text-safety-soa' },
  ESTOP: { tick: 'bg-safety-estop', tag: 'text-safety-estop-hi font-bold' },
  SIM: { tick: 'bg-signal-400', tag: 'text-signal-300' },
  ERROR: { tick: 'bg-red-500', tag: 'text-red-300' },
}

const FILTER_LABEL: Record<'ALL' | EventSeverity, string> = {
  ALL: 'All',
  ERC_BLOCK: 'ERC',
  SOA_TRIP: 'SOA',
  ESTOP: 'E-STOP',
  SIM: 'Sim',
  WARN: 'Warn',
  INFO: 'Info',
  ERROR: 'Error',
}

const FILTERS: Array<'ALL' | EventSeverity> = [
  'ALL',
  'ERC_BLOCK',
  'SOA_TRIP',
  'ESTOP',
  'SIM',
  'WARN',
  'INFO',
]

export function EventConsole({ events, onClearLocal }: EventConsoleProps) {
  const [expanded, setExpanded] = useState(true)
  const [filter, setFilter] = useState<'ALL' | EventSeverity>('ALL')

  const filtered = useMemo(() => {
    const list = filter === 'ALL' ? events : events.filter((e) => e.severity === filter)
    return [...list].reverse()
  }, [events, filter])

  return (
    <section
      data-testid="event-console"
      className={`shrink-0 border-t border-panel-975 bg-panel-950 flex flex-col ${
        expanded ? 'h-44' : 'h-9'
      }`}
    >
      <div className="bezel h-9 shrink-0 px-3 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-expanded={expanded}
            className="flex items-center gap-1.5 text-[13px] font-semibold text-panel-100 hover:text-signal-300 cursor-pointer"
          >
            <Terminal className="h-3.5 w-3.5 text-signal-400" />
            <span>Event log</span>
            <span className="font-mono text-[11px] font-normal text-panel-500 tabular-nums">{events.length}</span>
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5 text-panel-500" />
            ) : (
              <ChevronUp className="h-3.5 w-3.5 text-panel-500" />
            )}
          </button>

          {expanded && (
            <div className="readout flex items-center gap-0.5 rounded p-[2px]" role="group" aria-label="Filter by severity">
              {FILTERS.map((f) => {
                const count = f === 'ALL' ? events.length : events.filter((e) => e.severity === f).length
                return (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setFilter(f)}
                    aria-pressed={filter === f}
                    className={`h-6 px-2 rounded-[3px] text-[12px] flex items-center gap-1.5 cursor-pointer ${
                      filter === f ? 'softkey text-panel-50' : 'text-panel-400 hover:text-panel-100'
                    }`}
                  >
                    {f !== 'ALL' && <span className={`h-1.5 w-1.5 rounded-full ${SEVERITY_TONE[f].tick}`} />}
                    {FILTER_LABEL[f]}
                    {count > 0 && f !== 'ALL' && (
                      <span className="font-mono text-[11px] text-panel-500 tabular-nums">{count}</span>
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {expanded && (
          <button
            type="button"
            onClick={onClearLocal}
            title="Clear the log display (events stay on the daemon)"
            className="text-[12px] text-panel-400 hover:text-panel-100 flex items-center gap-1 cursor-pointer"
          >
            <Trash2 className="h-3 w-3" />
            Clear
          </button>
        )}
      </div>

      {expanded && (
        <div className="readout flex-1 overflow-y-auto py-1 font-mono text-[11.5px]" role="log" aria-live="polite">
          {filtered.length === 0 ? (
            <div className="text-panel-500 py-4 text-center font-sans text-[13px]">
              {events.length === 0 ? 'No events yet. Load a scenario to start.' : 'No events match this filter.'}
            </div>
          ) : (
            filtered.map((ev) => {
              const tone = SEVERITY_TONE[ev.severity] ?? SEVERITY_TONE.INFO
              return (
                <div
                  key={ev.id}
                  className="relative grid grid-cols-[6.5rem_5.5rem_5.5rem_1fr] gap-2 pl-4 pr-3 py-[3px] hover:bg-panel-900/60"
                >
                  <span className={`absolute left-1.5 top-[7px] h-[9px] w-[3px] rounded-full ${tone.tick}`} aria-hidden />
                  <span className="text-panel-500 tabular-nums">{ev.timestamp.slice(11, 23)}</span>
                  <span className={tone.tag}>{ev.severity}</span>
                  <span className="text-panel-500 truncate">{ev.source}</span>
                  <span className="text-panel-200 break-words">{ev.message}</span>
                </div>
              )
            })
          )}
        </div>
      )}
    </section>
  )
}
