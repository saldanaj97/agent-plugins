import { atom, read, update } from 'claude-code'
import type { AgentInfo, EngineInterface, Register } from 'claude-code'

import type { Member } from '../types'

// The live team panel: the chief (this session), the leads it started, each lead's
// workers, and the brain, by rank color, with what each is doing.
//
// Terminal and desktop draw it above the prompt; collapsing that band leaves one summary
// line. The desktop app and VS Code also get it as a side pane. The plugin option
// team_panel turns it on or off for every session; /agent-factory:panel on|off|pane
// overrides that for the current one.
//
// One agent list at a time: while the team panel shows, the built-in agent list's rows
// are hidden (AgentRow isHidden), and they come back when the panel is off. A hidden
// row stays in Claude Code's full agent list.

const PANE = 'team'
const PREFIX = 'agent-factory:'
const REFRESH_MS = 2000
const KEEP = 40
const LIVE = new Set(['pending', 'running', 'waiting', 'idle'])

const COLORS = { chief: '#e5534b', lead: '#4c8fe8', worker: '#3fb27f', brain: '#a979e6' } as const

const chiefActive = atom({ plugin: 'agent-factory', key: 'chiefActive' } as const, false)
const override = atom({ plugin: 'agent-factory', key: 'panelOverride' } as const, 'none')
const team = atom({ plugin: 'agent-factory', key: 'team' } as const, [], { shape: 'team-1' })
const paneAsked = atom({ plugin: 'agent-factory', key: 'paneAsked' } as const, false)

type Rank = keyof typeof COLORS

function rankOf(name: string): Rank {
  if (name.startsWith('lead-')) return 'lead'
  if (name.startsWith('worker-')) return 'worker'
  if (name === 'brain') return 'brain'
  return 'worker'
}

function toMember(a: AgentInfo): Member {
  const name = a.type.slice(PREFIX.length)
  const label = (a.label || a.description || '').split('\n').find(line => line.trim()) ?? ''
  return {
    id: a.id,
    parentId: a.parentId ?? null,
    name,
    rank: rankOf(name),
    status: a.status,
    label: label.trim(),
    startTime: a.startTime,
  }
}

function sameTeam(a: Member[], b: Member[]): boolean {
  if (a.length !== b.length) return false
  return a.every((m, i) => {
    const o = b[i]
    return o !== undefined && o.id === m.id && o.status === m.status && o.label === m.label && o.parentId === m.parentId
  })
}

// The members m started that are still live. Claude Code holds a background agent as
// `waiting` on its own background work, a plan's approval or an Agent call, so a lead
// waiting on its worker is not waiting on the user.
function liveChildren(m: Member, members: Member[]): Member[] {
  return members.filter(o => o.parentId === m.id && LIVE.has(o.status) && o.status !== 'idle')
}

function stateWord(m: Member, members: Member[], now: number): { text: string; color: string; isLive: boolean } {
  const mins = Math.max(0, Math.floor((now - m.startTime) / 60000))
  const age = mins > 0 ? ' ' + mins + 'm' : ''
  switch (m.status) {
    case 'running':
      return { text: (m.rank === 'brain' ? 'background' : 'working') + age, color: COLORS.worker, isLive: true }
    case 'pending':
      return { text: 'starting', color: COLORS.worker, isLive: true }
    case 'waiting': {
      const kids = liveChildren(m, members)
      if (kids.length === 1) return { text: 'waiting on ' + kids[0]!.name + age, color: COLORS.worker, isLive: true }
      if (kids.length > 1) return { text: 'waiting on ' + kids.length + ' workers' + age, color: COLORS.worker, isLive: true }
      return { text: 'waiting' + age, color: '#d8a330', isLive: true }
    }
    case 'idle':
      return { text: 'idle', color: '#8a92a3', isLive: false }
    case 'completed':
      return { text: 'done', color: '#8a92a3', isLive: false }
    case 'failed':
      return { text: 'failed', color: '#e5534b', isLive: false }
    case 'killed':
      return { text: 'stopped', color: '#8a92a3', isLive: false }
  }
  return { text: m.status, color: '#8a92a3', isLive: false }
}

// Depth-first order with tree prefixes. A member whose parent isn't on the team
// (the chief started it, or its parent was dropped) hangs off the chief.
function ordered(members: Member[]): { m: Member; prefix: string }[] {
  const ids = new Set(members.map(m => m.id))
  const kids = (parent: string | null) =>
    members
      .filter(m => (parent === null ? m.parentId === null || !ids.has(m.parentId) : m.parentId === parent))
      .sort((a, b) => a.startTime - b.startTime)
  const out: { m: Member; prefix: string }[] = []
  const walk = (parent: string | null, lead: string) => {
    const list = kids(parent)
    list.forEach((m, i) => {
      const last = i === list.length - 1
      out.push({ m, prefix: lead + (last ? '└─' : '├─') })
      walk(m.id, lead + (last ? '   ' : '│  '))
    })
  }
  walk(null, '')
  return out
}

function summary(members: Member[]) {
  const leads = members.filter(m => m.rank === 'lead').length
  const workers = members.filter(m => m.rank === 'worker').length
  const onChild = (m: Member) => m.status === 'waiting' && liveChildren(m, members).length > 0
  const waiting = members.filter(m => m.status === 'waiting' && !onChild(m)).length
  const working = members.filter(m => m.status === 'running' || m.status === 'pending' || onChild(m)).length
  return { leads, workers, waiting, working }
}

function plural(n: number, word: string) {
  return n + ' ' + word + (n === 1 ? '' : 's')
}

async function isOn($: EngineInterface, defaultOn: boolean) {
  const o = await read($, override)
  return o === 'on' ? true : o === 'off' ? false : defaultOn
}

// The panel shows when it is on and there is a chief or a team to show: the same test
// the AbovePrompt hook uses.
async function panelShowing($: EngineInterface, defaultOn: boolean) {
  if (!(await isOn($, defaultOn))) return false
  return (await read($, chiefActive)) || (await read($, team)).length > 0
}

async function refresh($: EngineInterface) {
  let agents: AgentInfo[] = []
  try {
    agents = await $.agent.list()
  } catch {
    return
  }
  const current = agents.filter(a => a.type.startsWith(PREFIX)).map(toMember)
  const before = await read($, team)
  // The engine drops a finished subagent from its list; keep it on the team as done,
  // so a lead's tree still shows the workers it ran.
  const seen = new Set(current.map(m => m.id))
  const gone = before
    .filter(m => !seen.has(m.id))
    .map(m => (LIVE.has(m.status) ? { ...m, status: 'completed' } : m))
  const members = [...gone, ...current].sort((a, b) => a.startTime - b.startTime).slice(-KEEP)
  if (!sameTeam(before, members)) {
    await update($, team, () => members)
  }
}

async function projectName($: EngineInterface): Promise<string> {
  try {
    const root = await $.session.root()
    return root.split('/').filter(Boolean).pop() ?? 'project'
  } catch {
    return 'project'
  }
}

// shown is the rows to draw; members is the whole team, so a lead's worker counts even
// when the band has no room for its row.
function rows($: EngineInterface, e: any, shown: Member[], members: Member[], now: number) {
  const { Box, Text } = $.ui.resolve(e)
  return (
    <Box flexDirection="column">
      {ordered(shown).map(({ m, prefix }) => {
        const st = stateWord(m, members, now)
        return (
          <Box key={m.id} flexDirection="row" gap={1}>
            <Box flexShrink={0}>
              <Text dimColor>{prefix}</Text>
            </Box>
            <Box flexShrink={0}>
              <Text color={COLORS[m.rank]} bold={m.rank === 'lead'}>{m.name}</Text>
            </Box>
            <Box flexShrink={0}>
              <Text color={st.color}>{(st.isLive ? '● ' : '') + st.text}</Text>
            </Box>
            {m.label ? (
              <Box flexShrink={1} minWidth={0}>
                <Text dimColor wrap="truncate-end">{m.label}</Text>
              </Box>
            ) : null}
          </Box>
        )
      })}
    </Box>
  )
}

export const register: Register = (on, options) => {
  const defaultOn = options.team_panel !== false

  on('session.start', async ($, e, next) => {
    $.clock.every(REFRESH_MS, () => {
      void refresh($)
    })
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (typeof e.text === 'string' && e.text.trimStart().startsWith('/agent-factory:chief')) {
      await update($, chiefActive, () => true)
    }
    return next(e)
  })

  on('agent.spawn', async ($, e, next) => {
    const result = await next(e)
    void refresh($)
    return result
  })

  // /agent-factory:panel is the plugin's panel skill; answering it here means the skill
  // only runs (and explains) where this module isn't loaded.
  on('command.run', { command: 'agent-factory:panel' }, async ($, e) => {
    const arg = e.args.trim().toLowerCase()
    if (arg === 'on' || arg === 'off') {
      await update($, override, () => arg)
      return { text: 'Team panel ' + arg + ' for this session.' }
    }
    if (arg === 'pane') {
      await update($, override, () => 'on')
      const opened = await $.ui.open({ id: PANE, title: 'Team · chief · ' + (await projectName($)) })
      return { text: opened.isPlaced ? 'Team pane opened.' : 'Team pane will open when the window is wide enough.' }
    }
    const state = (await isOn($, defaultOn)) ? 'on' : 'off'
    return { text: 'Team panel is ' + state + '. Use /agent-factory:panel on, off or pane.' }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const members = await read($, team)
    const shown = (await read($, chiefActive)) || members.length > 0
    if (e.props.hasSurvey || !shown || !(await isOn($, defaultOn))) {
      return next(e)
    }
    const surface = e.surface
    // Off the terminal, the tree lives in the side pane; open it once, unasked.
    if (surface !== 'terminal' && members.length > 0 && !(await read($, paneAsked))) {
      await update($, paneAsked, () => true)
      void $.ui.open({ id: PANE, title: 'Team · chief · ' + (await projectName($)) })
    }
    const { Box, Text } = $.ui.resolve(e)
    const s = summary(members)
    const now = await $.clock.now()
    const name = await projectName($)
    const head = (
      <Box flexDirection="row" gap={2}>
        <Text color={COLORS.chief} bold>{'chief · ' + name}</Text>
        <Text dimColor>{plural(s.leads, 'lead')}</Text>
        <Text dimColor>{plural(s.workers, 'worker')}</Text>
        {s.working > 0 ? <Text color={COLORS.worker}>{s.working + ' working'}</Text> : null}
        {s.waiting > 0 ? <Text color="#d8a330">{s.waiting + ' waiting'}</Text> : null}
        {members.length === 0 ? <Text dimColor>no leads started yet</Text> : null}
      </Box>
    )
    if (e.props.isCollapsed || surface !== 'terminal' || members.length === 0) {
      return head
    }
    const room = Math.max(3, (e.props.maxRows ?? 12) - 2)
    const list = members.length > room ? members.slice(-room) : members
    return (
      <Box flexDirection="column">
        {head}
        {rows($, e, list, members, now)}
      </Box>
    )
  })

  // Only one agent list on screen: hide the built-in one's rows while the team panel
  // shows, and leave them as the person's settings have them otherwise.
  on('ui.render', { component: 'AgentRow' }, async ($, e, next) => {
    if (!(await panelShowing($, defaultOn))) {
      return next(e)
    }
    return next({ ...e, props: { ...e.props, isHidden: true } })
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text } = $.ui.resolve(e)
    const members = await read($, team)
    if (!(await isOn($, defaultOn))) {
      return <Text dimColor>Team panel is off. Turn it on with /agent-factory:panel on.</Text>
    }
    if (members.length === 0) {
      return <Text dimColor>No factory roles running in this session yet.</Text>
    }
    const now = await $.clock.now()
    return (
      <Box flexDirection="column">
        <Text color={COLORS.chief} bold>{'chief · ' + (await projectName($))}</Text>
        {rows($, e, members, members, now)}
      </Box>
    )
  })
}
