import { atom, read, update } from 'claude-code'
import type { AgentInfo, EngineInterface, Register } from 'claude-code'

import type { Chief, Member } from '../types'
import { HEARTBEAT_MS, headings, readChiefs, sameChiefs, teamsDir } from './team-share'
import { fit, layoutOf, liveChildren, ordered, settle, summary, visible } from './team-view'
import type { Layout, Row } from './team-view'

// The live team panel: the chief (this session), the leads it started, each lead's
// workers, and the brain, by rank color, with what each is doing.
//
// Four layouts, chosen with the plugin option team_panel_layout or, for one session,
// /agent-factory:panel summary|pane|live|folded (each also turns the panel on):
//   summary: the band above the prompt is the summary line alone, and no pane opens:
//            for watching every chief in one place outside Claude Code, with
//            `agent-factory team` in a terminal of its own (lib/agent_factory/team.py).
//   pane:    the tree is in Claude Code's team pane, docked beside the transcript in a
//            fullscreen terminal, and the band above the prompt is one summary line.
//            Unasked, the pane opens only in a fullscreen terminal; where it isn't
//            placed (too narrow, or the person closed it) the band shows the live layout.
//   live:    the band shows only the members still working, under their leads.
//   folded:  the band shows the tree, each quiet lead folding its finished workers
//            into one row.
// The team pane groups every chief under a heading of its own: this session's first,
// then the other sessions' (each session shares its team through the data folder, see
// team-share.ts). Pressing a heading folds or unfolds that chief's roles.
//
// In every layout a quiet member (done, stopped, idle with nothing running) drops off
// after a few minutes; the summary line still counts it. The desktop app and VS Code
// get the tree as a side pane whatever the layout. The plugin option team_panel turns
// it all on or off; /agent-factory:panel off turns it off for one session, and a layout
// turns it back on.
//
// One agent list at a time: while the team panel shows, the built-in agent list's rows
// are hidden (AgentRow isHidden), and they come back when the panel is off. A hidden
// row stays in Claude Code's full agent list.

const PANE = 'team'
const PANE_COLUMNS = 40
// The fullscreen terminal docks a pane beside the transcript from this width.
const DOCK_COLUMNS = 110
const PREFIX = 'agent-factory:'
const REFRESH_MS = 2000
const KEEP = 40
const LIVE = new Set(['pending', 'running', 'waiting', 'idle'])
const ARGS = 'pane, summary, live, folded or off'

const COLORS = { chief: '#e5534b', lead: '#4c8fe8', worker: '#3fb27f', brain: '#a979e6' } as const
const GREY = '#8a92a3'
const AMBER = '#d8a330'

const chiefActive = atom({ plugin: 'agent-factory', key: 'chiefActive' } as const, false)
const override = atom({ plugin: 'agent-factory', key: 'panelOverride' } as const, 'none')
const layoutOverride = atom({ plugin: 'agent-factory', key: 'panelLayout' } as const, 'none')
const team = atom({ plugin: 'agent-factory', key: 'team' } as const, [], { shape: 'team-1' })
const paneDismissed = atom({ plugin: 'agent-factory', key: 'paneDismissed' } as const, false)
// Whether a surface draws the team pane now. The tick keeps it, so the band redraws
// when the pane is placed or closed; `$.ui.panes()` alone is no subscription.
const panePlaced = atom({ plugin: 'agent-factory', key: 'panePlaced' } as const, false)
const others = atom({ plugin: 'agent-factory', key: 'others' } as const, [], { shape: 'chiefs-1' })
const collapsed = atom({ plugin: 'agent-factory', key: 'collapsed' } as const, [])

// Where this session shares its team, resolved on first need. A failure is tried again
// after SHARE_RETRY_MS; a reload starts it all over.
type Share = { dir: string; sessionId: string; lastText: string; lastWrite: number }
let share: Share | undefined
let shareFailedAt = -Infinity
let shareLogged = false
const SHARE_RETRY_MS = 60_000

type Rank = keyof typeof COLORS

function rankOf(name: string): Rank {
  if (name.startsWith('lead-')) return 'lead'
  if (name.startsWith('worker-')) return 'worker'
  if (name === 'brain') return 'brain'
  return 'worker'
}

function toMember(a: AgentInfo, before: Member | undefined): Member {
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
    since: before?.since,
    hidden: before?.hidden,
  }
}

function sameTeam(a: Member[], b: Member[]): boolean {
  if (a.length !== b.length) return false
  return a.every((m, i) => {
    const o = b[i]
    return (
      o !== undefined &&
      o.id === m.id &&
      o.status === m.status &&
      o.label === m.label &&
      o.parentId === m.parentId &&
      o.since === m.since &&
      Boolean(o.hidden) === Boolean(m.hidden)
    )
  })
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
      return { text: 'waiting' + age, color: AMBER, isLive: true }
    }
    case 'idle':
      return { text: 'idle', color: GREY, isLive: false }
    case 'completed':
      return { text: 'done', color: GREY, isLive: false }
    case 'failed':
      return { text: 'failed', color: COLORS.chief, isLive: false }
    case 'killed':
      return { text: 'stopped', color: GREY, isLive: false }
  }
  return { text: m.status, color: GREY, isLive: false }
}

function plural(n: number, word: string) {
  return n + ' ' + word + (n === 1 ? '' : 's')
}

async function isOn($: EngineInterface, defaultOn: boolean) {
  const o = await read($, override)
  return o === 'on' ? true : o === 'off' ? false : defaultOn
}

async function layoutFor($: EngineInterface, defaultLayout: Layout): Promise<Layout> {
  return layoutOf(await read($, layoutOverride)) ?? defaultLayout
}

// The panel shows when it is on and there is a chief or a team to show: the same test
// the AbovePrompt hook uses.
async function panelShowing($: EngineInterface, defaultOn: boolean) {
  if (!(await isOn($, defaultOn))) return false
  return (await read($, chiefActive)) || (await read($, team)).length > 0
}

// Whether the team pane is open (placed or waiting), after updating panePlaced.
async function refreshPane($: EngineInterface): Promise<boolean> {
  let panes: Awaited<ReturnType<EngineInterface['ui']['panes']>>
  try {
    panes = await $.ui.panes()
  } catch {
    return false
  }
  const placed = panes.some(p => p.id === PANE && p.isPlaced)
  if (placed !== (await read($, panePlaced))) {
    await update($, panePlaced, () => placed)
  }
  return panes.some(p => p.id === PANE)
}

async function shareFor($: EngineInterface, dataDir: unknown, now: number): Promise<Share | null> {
  if (share) return share
  if (now - shareFailedAt < SHARE_RETRY_MS) return null
  let why = ''
  try {
    const dir = teamsDir(dataDir, await $.env.get('HOME'), await $.env.get('AGENT_FACTORY_DATA'))
    if (!dir) {
      why = 'no absolute data folder (set HOME, or an absolute data_dir option)'
    } else {
      const made = await $.process.run(['mkdir', '-p', dir])
      if (made.exitCode === 0) {
        share = { dir, sessionId: await $.session.id(), lastText: '', lastWrite: 0 }
        // Files of sessions gone for over a day: nothing reads them any more.
        void $.process.run(['find', dir, '-maxdepth', '1', '-name', '*.json', '-mmin', '+1440', '-delete']).catch(() => undefined)
        return share
      }
      why = 'could not make ' + dir + ': ' + made.stderr.trim()
    }
  } catch (err) {
    why = String(err)
  }
  shareFailedAt = now
  if (!shareLogged) {
    shareLogged = true
    $.ui.log('agent-factory: the team pane shows only this session; sharing teams failed: ' + why)
  }
  return null
}

async function publish($: EngineInterface, s: Share, members: Member[], now: number, ended = false) {
  const isChief = await read($, chiefActive)
  if (!ended && !isChief && members.length === 0) return
  const body = { sessionId: s.sessionId, project: await projectName($), branch: null, chiefActive: isChief, members, ended }
  const text = JSON.stringify(body)
  if (text === s.lastText && now - s.lastWrite < HEARTBEAT_MS) return
  const chief: Chief = { ...body, updatedAt: now }
  try {
    await $.fs.write(s.dir + '/' + s.sessionId + '.json', JSON.stringify(chief))
    s.lastText = text
    s.lastWrite = now
  } catch {
    // The next tick tries again.
  }
}

async function refresh($: EngineInterface, dataDir: unknown) {
  const paneOpen = await refreshPane($)
  let agents: AgentInfo[] = []
  try {
    agents = await $.agent.list()
  } catch {
    return
  }
  const before = await read($, team)
  const prior = new Map(before.map(m => [m.id, m]))
  const current = agents.filter(a => a.type.startsWith(PREFIX)).map(a => toMember(a, prior.get(a.id)))
  // The engine drops a finished subagent from its list; keep it on the team as done,
  // so a lead's tree still shows the workers it ran.
  const seen = new Set(current.map(m => m.id))
  const gone = before
    .filter(m => !seen.has(m.id))
    .map(m => (LIVE.has(m.status) ? { ...m, status: 'completed' } : m))
  const sorted = [...gone, ...current].sort((a, b) => a.startTime - b.startTime).slice(-KEEP)
  // Each tick also ages quiet members, so one drops off when its linger runs out
  // rather than at the next unrelated change.
  const now = await $.clock.now()
  const members = settle(sorted, now)
  if (!sameTeam(before, members)) {
    await update($, team, () => members)
  }
  // Only a session with a chief or a team shares it, and only one whose team pane is
  // open reads the others': any other session leaves the folder alone.
  const sharing = (await read($, chiefActive)) || members.length > 0
  const s = sharing || paneOpen ? await shareFor($, dataDir, now) : null
  if (s && sharing) await publish($, s, members, now)
  const next = s && paneOpen ? await readChiefs($, s.dir, s.sessionId, now) : []
  if (!sameChiefs(await read($, others), next)) {
    await update($, others, () => next)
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

async function openPane($: EngineInterface) {
  return $.ui.open({ id: PANE, title: 'Team', columns: PANE_COLUMNS })
}

// The summary line: always the whole team, so a member that dropped off the rows is
// still counted.
function head($: EngineInterface, e: any, members: Member[], name: string) {
  const { Box, Text } = $.ui.resolve(e)
  const s = summary(members)
  return (
    <Box flexDirection="row" gap={2}>
      <Text color={COLORS.chief} bold>{'chief · ' + name}</Text>
      <Text dimColor>{plural(s.leads, 'lead')}</Text>
      <Text dimColor>{plural(s.workers, 'worker')}</Text>
      {s.working > 0 ? <Text color={COLORS.worker}>{s.working + ' working'}</Text> : null}
      {s.waiting > 0 ? <Text color={AMBER}>{s.waiting + ' waiting'}</Text> : null}
      {s.failed > 0 ? <Text color={COLORS.chief}>{s.failed + ' failed'}</Text> : null}
      {s.idle > 0 ? <Text dimColor>{s.idle + ' idle'}</Text> : null}
      {s.done > 0 ? <Text dimColor>{s.done + ' done'}</Text> : null}
      {members.length === 0 ? <Text dimColor>no leads started yet</Text> : null}
    </Box>
  )
}

// shown is the rows to draw; members is the whole team, so a lead's worker counts even
// when there is no room for its row.
function rows($: EngineInterface, e: any, shown: Row[], members: Member[], now: number) {
  const { Box, Text } = $.ui.resolve(e)
  return (
    <Box flexDirection="column">
      {ordered(shown).map(({ m, folded, prefix }) => {
        const st = stateWord(m, members, now)
        const text = (st.isLive ? '● ' : '') + st.text + (folded > 0 ? ' · ' + plural(folded, 'worker') : '')
        return (
          <Box key={m.id} flexDirection="row" gap={1}>
            <Box flexShrink={0}>
              <Text dimColor>{prefix}</Text>
            </Box>
            <Box flexShrink={0}>
              <Text color={COLORS[m.rank]} bold={m.rank === 'lead'}>{m.name}</Text>
            </Box>
            <Box flexShrink={0}>
              <Text color={st.color}>{text}</Text>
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
  const defaultLayout = layoutOf(options.team_panel_layout) ?? 'pane'
  const dataDir = options.data_dir

  on('session.start', async ($, e, next) => {
    $.clock.every(REFRESH_MS, () => {
      void refresh($, dataDir)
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
    void refresh($, dataDir)
    return result
  })

  // Tell the other sessions' panes this chief is gone, rather than leave it to go stale.
  on('session.end', async ($, e, next) => {
    // Only a session that shared a team says it ended.
    if (share && share.lastWrite > 0) await publish($, share, [], await $.clock.now(), true)
    return next(e)
  })

  // A pane the person closed stays closed until they ask for it again.
  on('ui.close', async ($, e, next) => {
    const result = await next(e)
    if (e.id === PANE) {
      await update($, panePlaced, () => false)
      if (e.origin.kind === 'person') await update($, paneDismissed, () => true)
    }
    return result
  })

  // /agent-factory:panel is the plugin's panel skill; answering it here means the skill
  // only runs (and explains) where this module isn't loaded.
  on('command.run', { command: 'agent-factory:panel' }, async ($, e) => {
    const arg = e.args.trim().toLowerCase()
    if (arg === 'off') {
      await update($, override, () => 'off')
      return { text: 'Team panel off for this session. /agent-factory:panel pane, summary, live or folded turns it back on.' }
    }
    const layout = layoutOf(arg)
    if (layout) {
      await update($, override, () => 'on')
      await update($, layoutOverride, () => layout)
      if (layout === 'pane') {
        // Asked for, the pane opens at any width: docked beside the transcript in a
        // fullscreen terminal from 110 columns, above the prompt otherwise.
        await update($, paneDismissed, () => false)
        const opened = await openPane($)
        void refreshPane($)
        const docks = e.presentation?.isFullscreen !== false && (e.presentation?.columns ?? DOCK_COLUMNS) >= DOCK_COLUMNS
        return {
          text: !opened.isPlaced
            ? 'Team pane will open when the window is wide enough.'
            : docks
              ? 'Team pane opened.'
              : 'Team pane opened above the prompt, with the roles still working. A fullscreen terminal at least ' +
                DOCK_COLUMNS +
                ' columns wide docks it beside the transcript instead.',
        }
      }
      // Off the terminal the side pane stays whatever the layout; in it, the band
      // takes over from the pane.
      const surfaces = await $.session.surfaces()
      if (surfaces.every(s => s === 'terminal') && (await $.ui.panes()).some(p => p.id === PANE)) {
        await $.ui.close({ id: PANE })
      }
      return { text: 'Team panel layout: ' + layout + ' for this session.' }
    }
    const state = (await isOn($, defaultOn)) ? 'on' : 'off'
    const current = await layoutFor($, defaultLayout)
    let watchHint = ''
    if (current === 'summary') {
      const dir = teamsDir(dataDir, await $.env.get('HOME'), await $.env.get('AGENT_FACTORY_DATA'))
      const cli = dir ? dir.replace(/\/teams$/, '/bin/agent-factory') : 'agent-factory'
      watchHint = ' To watch every chief in one place, run ' + cli + ' team in a terminal split or window of its own.'
    }
    return { text: 'Team panel is ' + state + ', layout ' + current + '.' + watchHint + ' Use /agent-factory:panel ' + ARGS + '.' }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const members = await read($, team)
    const shown = (await read($, chiefActive)) || members.length > 0
    if (e.props.hasSurvey || !shown || !(await isOn($, defaultOn))) {
      return next(e)
    }
    const surface = e.surface
    const name = await projectName($)
    const summaryLine = head($, e, members, name)
    // Off the terminal, the tree lives in the side pane; open it unless the person
    // closed it.
    if (surface !== 'terminal') {
      if (members.length > 0 && !(await read($, paneDismissed)) && !(await read($, panePlaced))) {
        void openPane($)
      }
      return summaryLine
    }
    if (e.props.isCollapsed || members.length === 0) {
      return summaryLine
    }
    let layout = await layoutFor($, defaultLayout)
    if (layout === 'summary') {
      return summaryLine
    }
    // A placed pane holds the rows (docked, the tree; inline, the live roles), so the
    // band keeps to its summary line whatever the layout.
    if (await read($, panePlaced)) {
      return summaryLine
    }
    if (layout === 'pane') {
      // Only a fullscreen terminal docks a pane; elsewhere an unasked one would sit
      // inline above the prompt, a second band. Unasked, the engine places it from
      // 144 columns and leaves it waiting below that.
      if (e.viewport?.isFullscreen === true && !(await read($, paneDismissed))) {
        void openPane($)
      }
      layout = 'live'
    }
    const now = await $.clock.now()
    const room = Math.max(3, (e.props.maxRows ?? 12) - 2)
    const list = fit(visible(members, layout), members, room)
    if (list.length === 0) {
      return summaryLine
    }
    const { Box } = $.ui.resolve(e)
    return (
      <Box flexDirection="column">
        {summaryLine}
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
    const { Box, Text, Button } = $.ui.resolve(e)
    if (!(await isOn($, defaultOn))) {
      return <Text dimColor>Team panel is off. Turn it on with /agent-factory:panel pane.</Text>
    }
    const members = await read($, team)
    const isChief = await read($, chiefActive)
    const self = share ? share.sessionId : 'self'
    const name = await projectName($)
    const groups: Chief[] = [
      ...(isChief || members.length > 0
        ? [{ sessionId: self, project: name, branch: null, chiefActive: isChief, members, updatedAt: 0 }]
        : []),
      ...(await read($, others)),
    ]
    if (groups.length === 0) {
      return <Text dimColor>No factory roles running yet.</Text>
    }
    const folded = await read($, collapsed)
    const names = headings(groups)
    const now = await $.clock.now()
    // Inline, the pane sits above the prompt in the band's place: only the live roles.
    const layout: Layout = e.props.placement === 'inline' ? 'live' : 'pane'
    return (
      <Box flexDirection="column">
        {groups.map((g, i) => {
          const isFolded = folded.includes(g.sessionId)
          const s = summary(g.members)
          const counts = [
            s.working > 0 ? s.working + ' working' : '',
            s.waiting > 0 ? s.waiting + ' waiting' : '',
            s.failed > 0 ? s.failed + ' failed' : '',
            s.idle > 0 ? s.idle + ' idle' : '',
            s.done > 0 ? s.done + ' done' : '',
          ].filter(Boolean)
          const list = visible(g.members, layout)
          const toggle = () =>
            update($, collapsed, ids => (ids.includes(g.sessionId) ? ids.filter(id => id !== g.sessionId) : [...ids, g.sessionId]))
          return (
            <Box key={'g-' + g.sessionId} flexDirection="column">
              <Button key={'fold-' + g.sessionId} onPress={toggle} {...(i < 9 ? { hotkey: String(i + 1) } : {})}>
                <Text color={COLORS.chief} bold wrap="truncate-end">
                  {(isFolded ? '▸ ' : '▾ ') + 'chief · ' + (names.get(g.sessionId) ?? g.project) + (g.sessionId === self ? ' (here)' : '')}
                </Text>
                {counts.length > 0 ? <Text dimColor>{'  ' + counts.join(' · ')}</Text> : null}
              </Button>
              {isFolded ? null : list.length > 0 ? (
                rows($, e, list, g.members, now)
              ) : (
                <Text dimColor>{g.members.length > 0 ? '   nothing running' : '   no leads started yet'}</Text>
              )}
            </Box>
          )
        })}
        {groups.length > 1 ? (
          <Text dimColor>{e.props.isFocused ? '1–9 fold a chief' : 'ctrl+x tab, then 1–9 folds a chief'}</Text>
        ) : null}
      </Box>
    )
  })
}
