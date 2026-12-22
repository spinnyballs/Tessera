/**
 * A stand-in for the BenchBackend daemon: `fetch` and `WebSocket` are stubbed so the real
 * `benchApi` client and the real App run unchanged. Each route returns a canned response
 * (by default built from the captured fixtures); every request is recorded for assertions.
 */
import { vi } from 'vitest'
import type { BoardStateSnapshot, CatalogResponse } from '../types/bench'
import type { DesignView } from '../types/design'
import { fx } from './fixtures'

export interface Call {
  method: string
  path: string
  body: unknown
}

type Handler = (body: any, path: string) => unknown

export class HttpError extends Error {
  constructor(
    public status: number,
    public detail: string,
    /** The daemon's structured `error` object (studio/backend/errors.py), when the test needs one. */
    public error?: Record<string, unknown>,
  ) {
    super(detail)
  }
}

export interface FakeBackend {
  calls: Call[]
  /** Override or add a route, e.g. `on('POST /api/energize', () => ...)`. */
  on: (route: string, handler: Handler) => void
  /** Requests made to one route. */
  called: (route: string) => Call[]
  state: BoardStateSnapshot
  catalog: CatalogResponse
  design: DesignView | null
  /** The daemon's event socket: `drop()` cuts it (and refuses reconnects), `restore()` lets the App back in. */
  link: { drop: () => void; restore: () => void }
}

export function installFakeBackend(
  init: { state?: BoardStateSnapshot; catalog?: CatalogResponse; design?: DesignView | null } = {},
): FakeBackend {
  let up = true
  const sockets = new Set<FakeWebSocket>()
  const be: FakeBackend = {
    calls: [],
    state: init.state ?? fx.empty(),
    catalog: init.catalog ?? fx.catalog(),
    design: init.design ?? null,
    on: (route, handler) => routes.set(route, handler),
    called: (route) => be.calls.filter((c) => `${c.method} ${c.path}` === route),
    link: {
      drop: () => {
        up = false
        for (const s of [...sockets]) s.end()
      },
      restore: () => {
        up = true
      },
    },
  }
  const withState = () => ({ state: be.state })
  const routes = new Map<string, Handler>([
    ['GET /api/catalog', () => be.catalog],
    ['GET /api/state', () => be.state],
    ['GET /api/design', () => ({ design: be.design })],
    ['POST /api/route', withState],
    ['POST /api/energize', () => ({ result: {}, state: be.state })],
    ['POST /api/de-energize', () => ({ result: {}, state: be.state })],
    ['POST /api/estop', () => ({ result: {}, state: be.state })],
    ['POST /api/estop/clear', withState],
    ['POST /api/reset', withState],
    ['POST /api/tiles', withState],
    ['POST /api/history/group', () => ({ history: be.state.history })],
  ])

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://studio.test')
      const method = (init?.method ?? 'GET').toUpperCase()
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      be.calls.push({ method, path: url.pathname, body })
      const exact = routes.get(`${method} ${url.pathname}`)
      const handler =
        exact ??
        [...routes.entries()].find(([r]) => {
          const [m, p] = r.split(' ')
          return m === method && p.endsWith('*') && url.pathname.startsWith(p.slice(0, -1))
        })?.[1]
      if (!handler) return json(404, { detail: `fake backend: no route for ${method} ${url.pathname}` })
      try {
        return json(200, await handler(body, url.pathname))
      } catch (err) {
        if (err instanceof HttpError) return json(err.status, { detail: err.detail, ...(err.error ? { error: err.error } : {}) })
        throw err
      }
    }),
  )
  vi.stubGlobal(
    'WebSocket',
    class extends FakeWebSocket {
      constructor(url: string) {
        super(url)
        // like the daemon: accept, then send the current state straight away
        queueMicrotask(() => {
          if (!up) return this.end()
          sockets.add(this)
          this.onopen?.()
          this.onmessage?.({ data: JSON.stringify({ type: 'state_snapshot', payload: be.state }) })
        })
      }
      end() {
        sockets.delete(this)
        this.onclose?.()
      }
      close() {
        sockets.delete(this)
      }
    },
  )
  return be
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: status === 200 ? 'OK' : 'Error',
    headers: { 'Content-Type': 'application/json' },
  })
}

class FakeWebSocket {
  onopen: (() => void) | null = null
  onmessage: ((e: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  constructor(public url: string) {}
  end() {}
  close() {}
  send() {}
}
