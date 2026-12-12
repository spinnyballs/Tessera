import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, benchApi, longLaneStats, LONG_SLOTS } from './client'

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('api client request lanes (audit FE-03)', () => {
  it('times out a control call the daemon never answers', async () => {
    vi.useFakeTimers()
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_input: unknown, init?: RequestInit) =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
          }),
      ),
    )
    const p = benchApi.routeAll()
    const check = expect(p).rejects.toMatchObject({ timedOut: true, status: 0 })
    await vi.advanceTimersByTimeAsync(31_000)
    await check
    await expect(p).rejects.toBeInstanceOf(ApiError)
  })

  it('caps long jobs so the E-STOP always has a connection, and sends E-STOP without waiting', async () => {
    const pending: Array<() => void> = []
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input)
      if (path === '/api/estop') {
        expect((init as RequestInit & { priority?: string }).priority).toBe('high')
        return Promise.resolve(json({ result: {}, state: {} }))
      }
      return new Promise<Response>((resolve) => pending.push(() => resolve(json({ design: null }))))
    })
    vi.stubGlobal('fetch', fetchMock)

    const jobs = [0, 1, 2, 3].map(() => benchApi.evaluateDesign())
    await Promise.resolve()
    expect(fetchMock).toHaveBeenCalledTimes(LONG_SLOTS)
    expect(longLaneStats()).toEqual({ active: LONG_SLOTS, queued: 4 - LONG_SLOTS })

    await benchApi.estop()
    expect(fetchMock.mock.calls.filter(([p]) => p === '/api/estop')).toHaveLength(1)

    // finishing one job lets the next queued one start
    pending.shift()!()
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(LONG_SLOTS + 2))
    // drain: every job finishes, and the lane is empty again
    let settled = false
    void Promise.all(jobs).then(() => (settled = true))
    await vi.waitFor(() => {
      while (pending.length) pending.shift()!()
      expect(settled).toBe(true)
    })
    expect(longLaneStats().active).toBe(0)
  })
})
