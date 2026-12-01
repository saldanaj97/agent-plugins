import type { Member } from '../types'

// What the team panel draws, apart from how: which members show in each layout, and
// when a quiet member drops off. Pure, so it can be tested without the engine.

export type Layout = 'summary' | 'pane' | 'live' | 'folded'

export const LAYOUTS: readonly Layout[] = ['summary', 'pane', 'live', 'folded']

// A finished, stopped or idle member stays on screen this long after it went quiet.
export const LINGER_MS = 3 * 60_000
// A failed member stays longer, so a failure isn't missed.
export const FAILED_LINGER_MS = 15 * 60_000

// Claude Code holds a background agent as `waiting` on its own background work, a
// plan's approval or an Agent call, so a lead waiting on its worker is not waiting on
// the user.
const ACTIVE = new Set(['pending', 'running', 'waiting'])

// `sidebar` is what the pane layout was first called, before it shipped: a session
// that stored it still gets the pane.
export function layoutOf(value: unknown): Layout | null {
  if (value === 'sidebar') return 'pane'
  return typeof value === 'string' && (LAYOUTS as readonly string[]).includes(value) ? (value as Layout) : null
}

export function isActive(m: Member): boolean {
  return ACTIVE.has(m.status)
}

// The members m started that are still working.
export function liveChildren(m: Member, members: Member[]): Member[] {
  return members.filter(o => o.parentId === m.id && isActive(o))
}

// Quiet: nothing more will happen unless someone sends it work. An idle lead whose
// workers still run is not quiet.
export function isQuiet(m: Member, members: Member[]): boolean {
  if (m.status === 'completed' || m.status === 'killed' || m.status === 'failed') return true
  return m.status === 'idle' && liveChildren(m, members).length === 0
}

// Stamps `since` on members that just went quiet, clears it on those that came back,
// and hides those quiet for longer than their linger. Returns new objects only where
// something changed.
export function settle(members: Member[], now: number): Member[] {
  return members.map(m => {
    if (!isQuiet(m, members)) {
      return m.since === undefined && !m.hidden ? m : { ...m, since: undefined, hidden: false }
    }
    const since = m.since ?? now
    const linger = m.status === 'failed' ? FAILED_LINGER_MS : LINGER_MS
    const hidden = now - since >= linger
    return since === m.since && hidden === Boolean(m.hidden) ? m : { ...m, since, hidden }
  })
}

function withAncestors(keep: Set<string>, members: Member[]): Set<string> {
  const byId = new Map(members.map(m => [m.id, m]))
  const out = new Set(keep)
  for (const id of keep) {
    let parent = byId.get(id)?.parentId ?? null
    while (parent !== null && byId.has(parent) && !out.has(parent)) {
      out.add(parent)
      parent = byId.get(parent)!.parentId ?? null
    }
  }
  return out
}

export type Row = { m: Member; folded: number }

// The rows a layout draws, before tree order. `folded` is how many workers a folded
// row stands for.
//   summary: none; the summary line alone.
//   live:    only members still working (or failed and not yet hidden), with the leads
//            above them for context.
//   folded:  every member not yet hidden; a quiet lead's quiet workers fold into its row.
//   pane:    every member not yet hidden, one row each (the pane has the room).
export function visible(members: Member[], layout: Layout): Row[] {
  if (layout === 'summary') return []
  const shown = members.filter(m => !m.hidden)
  if (layout === 'live') {
    const keep = new Set(shown.filter(m => isActive(m) || m.status === 'failed').map(m => m.id))
    const ids = withAncestors(keep, members)
    return members.filter(m => ids.has(m.id)).map(m => ({ m, folded: 0 }))
  }
  if (layout === 'folded') {
    const byId = new Map(members.map(m => [m.id, m]))
    const foldsInto = (m: Member): Member | null => {
      const parent = m.parentId === null ? undefined : byId.get(m.parentId)
      return parent && isQuiet(parent, members) && isQuiet(m, members) && m.status !== 'failed' ? parent : null
    }
    const counts = new Map<string, number>()
    const rows: Member[] = []
    for (const m of shown) {
      const into = foldsInto(m)
      if (into) counts.set(into.id, (counts.get(into.id) ?? 0) + 1)
      else rows.push(m)
    }
    // A folded worker's lead may itself be hidden; its count then has no row.
    return rows.map(m => ({ m, folded: counts.get(m.id) ?? 0 }))
  }
  return shown.map(m => ({ m, folded: 0 }))
}

// Depth-first order with tree prefixes. A row whose parent isn't drawn (the chief
// started it, or its parent was dropped or hidden) hangs off the chief.
export function ordered(rows: Row[]): (Row & { prefix: string })[] {
  const ids = new Set(rows.map(r => r.m.id))
  const kids = (parent: string | null) =>
    rows
      .filter(r => (parent === null ? r.m.parentId === null || !ids.has(r.m.parentId) : r.m.parentId === parent))
      .sort((a, b) => a.m.startTime - b.m.startTime)
  const out: (Row & { prefix: string })[] = []
  const walk = (parent: string | null, lead: string) => {
    const list = kids(parent)
    list.forEach((r, i) => {
      const last = i === list.length - 1
      out.push({ ...r, prefix: lead + (last ? '└─' : '├─') })
      walk(r.m.id, lead + (last ? '   ' : '│  '))
    })
  }
  walk(null, '')
  return out
}

// Keeps at most `room` rows for a band: working rows first, then the newest of the
// rest, so a lead that is still working is never cut for an old finished one.
export function fit(rows: Row[], members: Member[], room: number): Row[] {
  if (rows.length <= room) return rows
  const rank = (r: Row) => (isQuiet(r.m, members) ? 1 : 0)
  const kept = [...rows].sort((a, b) => rank(a) - rank(b) || b.m.startTime - a.m.startTime).slice(0, room)
  const ids = new Set(kept.map(r => r.m.id))
  return rows.filter(r => ids.has(r.m.id))
}

export function summary(members: Member[]) {
  const leads = members.filter(m => m.rank === 'lead').length
  const workers = members.filter(m => m.rank === 'worker').length
  const onChild = (m: Member) => m.status === 'waiting' && liveChildren(m, members).length > 0
  const waiting = members.filter(m => m.status === 'waiting' && !onChild(m)).length
  const working = members.filter(m => m.status === 'running' || m.status === 'pending' || onChild(m)).length
  const idle = members.filter(m => m.status === 'idle' && isQuiet(m, members)).length
  const done = members.filter(m => m.status === 'completed' || m.status === 'killed').length
  const failed = members.filter(m => m.status === 'failed').length
  return { leads, workers, working, waiting, idle, done, failed }
}
