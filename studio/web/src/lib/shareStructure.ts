/**
 * Structural sharing for daemon snapshots (audit FE-06).
 *
 * Every WebSocket `state_snapshot` is a freshly parsed object, so every field is a new reference
 * even when nothing changed. Components that memoise on `state.nets`, `state.routing` and so on
 * then recompute (and BoardCanvas re-measured every pin) on every frame. `shareStructure(prev,
 * next)` returns `next` with every sub-tree that is deep-equal to the same sub-tree of `prev`
 * replaced by the `prev` object. When the whole snapshot is unchanged it returns `prev` itself,
 * so React skips the render entirely.
 *
 * Only plain JSON data (objects, arrays, primitives) is expected, which is what the daemon sends.
 */
export function shareStructure<T>(prev: T, next: T): T {
  if (Object.is(prev, next)) return prev
  if (typeof prev !== 'object' || typeof next !== 'object' || prev === null || next === null) return next

  if (Array.isArray(prev) || Array.isArray(next)) {
    if (!Array.isArray(prev) || !Array.isArray(next)) return next
    const pa = prev as unknown[]
    const out = (next as unknown[]).map((v, i) => (i < pa.length ? shareStructure(pa[i], v) : v))
    const same = pa.length === out.length && out.every((v, i) => Object.is(v, pa[i]))
    return (same ? prev : out) as T
  }

  const p = prev as Record<string, unknown>
  const n = next as Record<string, unknown>
  const out: Record<string, unknown> = {}
  const nKeys = Object.keys(n)
  let same = nKeys.length === Object.keys(p).length
  for (const k of nKeys) {
    const v = k in p ? shareStructure(p[k], n[k]) : n[k]
    out[k] = v
    if (same && (!(k in p) || !Object.is(v, p[k]))) same = false
  }
  return (same ? prev : out) as T
}
