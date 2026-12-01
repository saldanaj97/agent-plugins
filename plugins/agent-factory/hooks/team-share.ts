import type { EngineInterface } from 'claude-code'

import type { Chief, Member } from '../types'

// Sharing teams between sessions, so one team pane can show every chief.
//
// Each session with a chief or a team writes its team to <data dir>/teams/<session>.json,
// again whenever it changes and at least every HEARTBEAT_MS. A session whose team pane
// is open reads the others' files. A file not written for STALE_MS belongs to a session
// that closed or hung, and is left out; one marked `ended` is left out at once.

export const HEARTBEAT_MS = 10_000
export const STALE_MS = 30_000

// The factory's data folder, as lib/agent_factory/paths.py resolves it: AGENT_FACTORY_DATA,
// then the data_dir option (each with ~ expanded), else ~/.agent-factory. Null where no
// absolute folder comes of it: sharing is then off rather than writing under whatever
// folder the session happens to be in.
export function teamsDir(dataDirOption: unknown, home: string | undefined, envData?: string): string | null {
  const homeDir = home && home.startsWith('/') ? home.replace(/\/+$/, '') : null
  let base: string | null = null
  const chosen = typeof envData === 'string' && envData.trim() ? envData : dataDirOption
  if (typeof chosen === 'string' && chosen.trim()) {
    const raw = chosen.trim()
    base = raw === '~' || raw.startsWith('~/') ? (homeDir ? homeDir + raw.slice(1) : null) : raw
  } else {
    base = homeDir ? homeDir + '/.agent-factory' : null
  }
  if (!base || !base.startsWith('/')) return null
  return base.replace(/\/+$/, '') + '/teams'
}

function isMember(v: unknown): v is Member {
  const m = v as Member
  return (
    typeof m === 'object' &&
    m !== null &&
    typeof m.id === 'string' &&
    typeof m.name === 'string' &&
    typeof m.status === 'string' &&
    typeof m.startTime === 'number' &&
    (m.parentId === null || typeof m.parentId === 'string')
  )
}

// A file another session wrote, or null when it isn't one (half written, or another
// version's shape).
export function parseChief(text: string): Chief | null {
  let v: unknown
  try {
    v = JSON.parse(text)
  } catch {
    return null
  }
  const c = v as Chief
  if (typeof c !== 'object' || c === null) return null
  if (typeof c.sessionId !== 'string' || typeof c.project !== 'string' || typeof c.updatedAt !== 'number') return null
  if (!Array.isArray(c.members) || !c.members.every(isMember)) return null
  return {
    sessionId: c.sessionId,
    project: c.project,
    branch: typeof c.branch === 'string' ? c.branch : null,
    chiefActive: c.chiefActive === true,
    members: c.members.map(m => ({ ...m, label: typeof m.label === 'string' ? m.label : '', rank: m.rank ?? 'worker' })),
    updatedAt: c.updatedAt,
    ended: c.ended === true,
  }
}

// The other chiefs worth a heading: live, not ended, and with a chief or a team.
export function liveChiefs(chiefs: Chief[], self: string, now: number): Chief[] {
  return chiefs
    .filter(c => c.sessionId !== self && !c.ended && now - c.updatedAt < STALE_MS)
    .filter(c => c.chiefActive || c.members.length > 0)
    .sort((a, b) => a.project.localeCompare(b.project) || a.sessionId.localeCompare(b.sessionId))
}

// A heading's name: the project, the branch when it isn't the default, and a short
// session id where two headings would otherwise read the same.
export function headings(chiefs: Chief[]): Map<string, string> {
  const base = (c: Chief) => c.project + (c.branch && c.branch !== 'main' && c.branch !== 'master' ? ' · ' + c.branch : '')
  const counts = new Map<string, number>()
  for (const c of chiefs) counts.set(base(c), (counts.get(base(c)) ?? 0) + 1)
  return new Map(chiefs.map(c => [c.sessionId, base(c) + ((counts.get(base(c)) ?? 0) > 1 ? ' #' + c.sessionId.slice(0, 4) : '')]))
}

export function sameChiefs(a: Chief[], b: Chief[]): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

// The last copy of each file that parsed, so a file read halfway through being written
// keeps its chief for that tick rather than dropping it and renumbering the headings.
const lastGood = new Map<string, Chief>()

// Reads the other sessions' fresh files. Rejects nothing: a folder or file it can't
// read is left out, or kept as its last good copy.
export async function readChiefs($: EngineInterface, dir: string, self: string, now: number): Promise<Chief[]> {
  let entries: Awaited<ReturnType<EngineInterface['fs']['list']>> = []
  try {
    entries = await $.fs.list(dir)
  } catch {
    return []
  }
  const fresh = entries.filter(
    e => e.kind === 'file' && e.name.endsWith('.json') && e.name !== self + '.json' && now - e.mtimeMs < STALE_MS,
  )
  const chiefs: Chief[] = []
  for (const e of fresh) {
    let c: Chief | null = null
    try {
      c = parseChief(await $.fs.read(dir + '/' + e.name))
    } catch {
      // Removed or being written: the last good copy stands in.
    }
    if (c) lastGood.set(e.name, c)
    else c = lastGood.get(e.name) ?? null
    if (c) chiefs.push(c)
  }
  for (const name of lastGood.keys()) {
    if (!fresh.some(e => e.name === name)) lastGood.delete(name)
  }
  return liveChiefs(chiefs, self, now)
}
