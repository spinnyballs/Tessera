import { useMemo, useState } from 'react'
import { ChevronDown, ChevronUp, Terminal, Trash2 } from 'lucide-react'
import type { EventRecord, EventSeverity } from '../types/bench'

interface EventConsoleProps {
  events: EventRecord[]
  onClearLocal: () => void
}

const SEVERITY_BADGE: Record<EventSeverity, string> = {
  INFO: 'bg-slate-800 text-slate-300 border-slate-700',
  WARN: 'bg-amber-950/90 text-amber-300 border-amber-700/70',
  ERC_BLOCK: 'bg-rose-950/90 text-rose-300 border-rose-600/80',
  SOA_TRIP: 'bg-fuchsia-950/90 text-fuchsia-300 border-fuchsia-600/80',
  ESTOP: 'bg-red-600 text-white border-red-400 font-bold',
  SIM: 'bg-cyan-950/90 text-cyan-300 border-cyan-700/70',
  ERROR: 'bg-red-950/90 text-red-300 border-red-700/80',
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
      className={`shrink-0 border-t border-slate-800 bg-[#0b101d] flex flex-col transition-all ${
        expanded ? 'h-44' : 'h-9'
      }`}
    >
      {/* Header Bar */}
      <div className="h-9 shrink-0 px-3 flex items-center justify-between border-b border-slate-800/80 bg-[#0e1526]">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="flex items-center gap-1.5 text-xs font-semibold text-slate-200 hover:text-cyan-300 cursor-pointer"
          >
            <Terminal className="h-3.5 w-3.5 text-cyan-400" />
            <span>Live Event & Safety Console</span>
            <span className="font-mono text-[10px] text-slate-400">({events.length})</span>
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
            ) : (
              <ChevronUp className="h-3.5 w-3.5 text-slate-400" />
            )}
          </button>

          {expanded && (
            <div className="flex items-center gap-1 ml-2">
              {FILTERS.map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setFilter(f)}
                  className={`px-2 py-0.5 rounded text-[10px] font-mono border cursor-pointer ${
                    filter === f
                      ? 'bg-cyan-500/20 text-cyan-200 border-cyan-500/50'
                      : 'bg-slate-900/70 text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          )}
        </div>

        {expanded && (
          <button
            type="button"
            onClick={onClearLocal}
            title="Clear console display"
            className="text-[11px] text-slate-400 hover:text-slate-200 flex items-center gap-1 cursor-pointer"
          >
            <Trash2 className="h-3 w-3" />
            Clear
          </button>
        )}
      </div>

      {/* Scrollable Event Stream */}
      {expanded && (
        <div className="flex-1 overflow-y-auto px-3 py-1.5 font-mono text-[11px] space-y-1">
          {filtered.length === 0 ? (
            <div className="text-slate-500 py-4 text-center">No events matching filter.</div>
          ) : (
            filtered.map((ev) => (
              <div
                key={ev.id}
                className="flex items-start gap-2 py-0.5 border-b border-slate-800/40 last:border-0"
              >
                <span className="text-slate-500 shrink-0">
                  {ev.timestamp.slice(11, 23)}
                </span>
                <span
                  className={`px-1.5 py-0 rounded border text-[10px] shrink-0 ${
                    SEVERITY_BADGE[ev.severity] ?? SEVERITY_BADGE.INFO
                  }`}
                >
                  {ev.severity}
                </span>
                <span className="text-slate-400 shrink-0">[{ev.source}]</span>
                <span className="text-slate-200 break-words">{ev.message}</span>
              </div>
            ))
          )}
        </div>
      )}
    </section>
  )
}
