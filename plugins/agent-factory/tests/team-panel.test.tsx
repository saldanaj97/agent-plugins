import { describe, expect, mock, test } from 'claude-code/testing'

import type { Chief, Member } from '../types'
import { STALE_MS, headings, liveChiefs, parseChief, readChiefs, teamsDir } from '../hooks/team-share'
import { LINGER_MS, fit, layoutOf, settle, summary, visible } from '../hooks/team-view'

const T0 = 1_000_000

function member(id: string, name: string, status: string, parentId: string | null = null, extra: Partial<Member> = {}): Member {
  const rank = name.startsWith('lead-') ? 'lead' : name === 'brain' ? 'brain' : 'worker'
  return { id, parentId, name, rank, status, label: name + ' task', startTime: T0 + Number(id.replace(/\D/g, '') || 0), ...extra }
}

// The screenshot that started this: an idle brain, an idle lead with four done
// workers, and two done leads with their done workers.
function finishedTeam(): Member[] {
  return [
    member('b1', 'brain', 'idle'),
    member('l1', 'lead-eng', 'idle'),
    member('w1', 'worker-tester', 'completed', 'l1'),
    member('w2', 'worker-reviewer', 'completed', 'l1'),
    member('l2', 'lead-eng', 'completed'),
    member('w3', 'worker-implementer', 'completed', 'l2'),
  ]
}

const names = (rows: { m: Member }[]) => rows.map(r => r.m.id)

describe('quiet members drop off', () => {
  test('idle and done members stay until their linger runs out, then hide', async () => {
    const first = settle(finishedTeam(), T0)
    expect(first.every(m => m.since === T0 && !m.hidden)).toBe(true)

    const later = settle(first, T0 + LINGER_MS - 1)
    expect(later.some(m => m.hidden)).toBe(false)

    const gone = settle(later, T0 + LINGER_MS)
    expect(gone.every(m => m.hidden)).toBe(true)
    expect(visible(gone, 'pane')).toEqual([])
    // The history is kept: only the drawing leaves them out.
    expect(gone.length).toBe(6)
  })

  test('an idle lead whose worker still runs is not quiet', async () => {
    const team = settle([member('l1', 'lead-eng', 'idle'), member('w1', 'worker-tester', 'running', 'l1')], T0 + LINGER_MS * 10)
    expect(team.every(m => m.since === undefined && !m.hidden)).toBe(true)
  })

  test('a member that works again comes back', async () => {
    const hidden = settle(settle([member('l1', 'lead-eng', 'idle')], T0), T0 + LINGER_MS)
    expect(hidden[0]!.hidden).toBe(true)
    const back = settle([{ ...hidden[0]!, status: 'running' }], T0 + LINGER_MS + 1)
    expect(back[0]!.hidden).toBe(false)
    expect(back[0]!.since).toBe(undefined)
  })

  test('a failed member outlasts a done one', async () => {
    const team = settle(settle([member('w1', 'worker-tester', 'failed'), member('w2', 'worker-tester', 'completed')], T0), T0 + LINGER_MS)
    expect(team.map(m => Boolean(m.hidden))).toEqual([false, true])
  })
})

describe('layouts', () => {
  const working = () =>
    settle(
      [
        member('b1', 'brain', 'idle'),
        member('l1', 'lead-eng', 'waiting'),
        member('w1', 'worker-tester', 'completed', 'l1'),
        member('w2', 'worker-implementer', 'running', 'l1'),
        member('l2', 'lead-eng', 'completed'),
        member('w3', 'worker-implementer', 'completed', 'l2'),
        member('w4', 'worker-verifier', 'completed', 'l2'),
      ],
      T0,
    )

  test('live shows only working members, under their leads', async () => {
    expect(names(visible(working(), 'live'))).toEqual(['l1', 'w2'])
  })

  test('folded folds a quiet lead’s quiet workers into its row', async () => {
    const rows = visible(working(), 'folded')
    expect(names(rows)).toEqual(['b1', 'l1', 'w1', 'w2', 'l2'])
    expect(rows.find(r => r.m.id === 'l2')!.folded).toBe(2)
    expect(rows.find(r => r.m.id === 'l1')!.folded).toBe(0)
  })

  test('pane shows every member not yet hidden', async () => {
    expect(visible(working(), 'pane').length).toBe(7)
  })

  test('a band with no room keeps working rows ahead of old finished ones', async () => {
    const team = working()
    expect(names(fit(visible(team, 'pane'), team, 2))).toEqual(['l1', 'w2'])
  })

  test('the summary counts members that dropped off', async () => {
    const team = settle(working(), T0 + LINGER_MS)
    expect(summary(team)).toEqual({ leads: 2, workers: 4, working: 2, waiting: 0, idle: 1, done: 4, failed: 0 })
  })
})

const BAND = {
  plugin: 'agent-factory',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 12,
    bodyColumns: 100,
    scroll: { offset: 0, bodyRows: 11 },
    view: {},
  },
} as const

// Seeds the values the panel reads; `team` is stored under its shape tag, as the
// panel's atom writes it.
function seed(on: any, values: Record<string, unknown>) {
  on('state.get', (_: unknown, e: { key: string }) => {
    if (!(e.key in values)) return { value: { value: undefined, version: 0 } }
    const shapes: Record<string, string> = { team: 'team-1', others: 'chiefs-1' }
    const value = e.key in shapes ? { shape: shapes[e.key], value: values[e.key] } : values[e.key]
    return { value: { value, version: 1 } }
  })
  on('clock.now', () => ({ value: T0 }))
  on('session.root', () => ({ value: '/work/career-ops-client' }))
}

test('the live band leaves out finished and idle roles', async ($, on) => {
  seed(on, {
    chiefActive: true,
    panelLayout: 'live',
    team: settle(
      [member('b1', 'brain', 'idle'), member('l1', 'lead-eng', 'waiting'), member('w1', 'worker-tester', 'completed', 'l1'), member('w2', 'worker-implementer', 'running', 'l1')],
      T0,
    ),
  })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^worker-tester$/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /^brain$/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /idle$/ }))?.text).toBe('1 idle')
  await ui.unmount()
})

test('the folded band shows a finished lead as one row', async ($, on) => {
  seed(on, {
    chiefActive: true,
    panelLayout: 'folded',
    team: settle([member('l2', 'lead-eng', 'completed'), member('w3', 'worker-implementer', 'completed', 'l2'), member('w4', 'worker-verifier', 'completed', 'l2')], T0),
  })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^done/ }))?.text).toBe('done · 2 workers')
  expect(await ui.find({ type: 'Text', text: /^worker-verifier$/ })).toBeUndefined()
  await ui.unmount()
})

const WORKING = () =>
  settle(
    [member('b1', 'brain', 'idle'), member('l1', 'lead-eng', 'waiting'), member('w1', 'worker-tester', 'completed', 'l1'), member('w2', 'worker-implementer', 'running', 'l1')],
    T0,
  )
const WIDE = { columns: 160, rows: 50, isFullscreen: true }

describe('the pane layout', () => {
  test('with the pane placed, the band is the summary line alone', async ($, on) => {
    seed(on, { chiefActive: true, panelLayout: 'pane', team: WORKING(), panePlaced: true })
    const opens: unknown[] = []
    on('ui.open', (_: unknown, e: unknown) => (opens.push(e), { value: { isPlaced: true } }))
    const ui = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: WIDE })
    expect(await ui.find({ type: 'Text', text: /chief · career-ops-client/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^lead-eng$/ })).toBeUndefined()
    expect(opens.length).toBe(0)
    await ui.unmount()
  })

  test('with no pane placed, the band shows the live roles and asks for the pane', async ($, on) => {
    seed(on, { chiefActive: true, panelLayout: 'pane', team: WORKING() })
    const opens: { id: string }[] = []
    on('ui.open', (_: unknown, e: { id: string }) => (opens.push(e), { value: { isPlaced: false, reason: 'narrow' } }))
    const ui = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: WIDE })
    expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^worker-tester$/ })).toBeUndefined()
    expect(opens.map(o => o.id)).toEqual(['team'])
    await ui.unmount()
  })

  test('a pane the person closed is not opened again', async ($, on) => {
    seed(on, { chiefActive: true, panelLayout: 'pane', team: WORKING(), paneDismissed: true })
    const opens: unknown[] = []
    on('ui.open', (_: unknown, e: unknown) => (opens.push(e), { value: { isPlaced: true } }))
    const ui = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: WIDE })
    expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
    expect(opens.length).toBe(0)
    await ui.unmount()
  })

  test('a main-screen terminal gets no pane, only the live band', async ($, on) => {
    seed(on, { chiefActive: true, panelLayout: 'pane', team: WORKING() })
    const opens: unknown[] = []
    on('ui.open', (_: unknown, e: unknown) => (opens.push(e), { value: { isPlaced: true } }))
    const ui = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: { ...WIDE, isFullscreen: false } })
    expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
    expect(opens.length).toBe(0)
    await ui.unmount()
  })
})

const PANE = {
  plugin: 'agent-factory',
  component: 'Pane',
  requestId: 'team',
  props: { title: 'Team', isFocused: false, bodyColumns: 40, scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const

test('the docked pane shows every role not yet hidden; inline, only the live ones', async ($, on) => {
  seed(on, { chiefActive: true, team: WORKING() })
  const docked = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'dock' }, surface: 'terminal' })
  expect(await docked.find({ type: 'Text', text: /^worker-tester$/ })).toBeDefined()
  expect(await docked.find({ type: 'Text', text: /^brain$/ })).toBeDefined()
  await docked.unmount()

  const inline = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  expect(await inline.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
  expect(await inline.find({ type: 'Text', text: /^worker-tester$/ })).toBeUndefined()
  await inline.unmount()
})

function chief(sessionId: string, project: string, members: Member[], extra: Partial<Chief> = {}): Chief {
  return { sessionId, project, branch: null, chiefActive: true, members, updatedAt: T0, ...extra }
}

describe('sharing teams between sessions', () => {
  test('the teams folder follows the data_dir option, else ~/.agent-factory', async () => {
    expect(teamsDir('/data/af/', '/Users/me')).toBe('/data/af/teams')
    expect(teamsDir('~/af', '/Users/me')).toBe('/Users/me/af/teams')
    expect(teamsDir('', '/Users/me/')).toBe('/Users/me/.agent-factory/teams')
    // Never a folder relative to wherever the session runs.
    expect(teamsDir('af', '/Users/me')).toBe(null)
    expect(teamsDir('~/af', undefined)).toBe(null)
    expect(teamsDir(undefined, undefined)).toBe(null)
  })

  test('AGENT_FACTORY_DATA wins over the data_dir option, as it does for the CLI', async () => {
    expect(teamsDir('/data/af', '/Users/me', '/tmp/x')).toBe('/tmp/x/teams')
    expect(teamsDir('/data/af', '/Users/me', '~/x')).toBe('/Users/me/x/teams')
    expect(teamsDir('/data/af', '/Users/me', ' ')).toBe('/data/af/teams')
  })

  test('a file caught halfway through being written keeps its last good copy', async () => {
    const good = JSON.stringify(chief('bbbb', 'trading', [member('l1', 'lead-eng', 'running')], { updatedAt: T0 }))
    let text = good
    const fake = {
      fs: {
        list: async () => [{ name: 'bbbb.json', kind: 'file', mtimeMs: T0 }],
        read: async () => text,
      },
    } as any
    expect((await readChiefs(fake, '/d', 'self', T0)).map(c => c.sessionId)).toEqual(['bbbb'])
    text = good.slice(0, 20)
    expect((await readChiefs(fake, '/d', 'self', T0)).map(c => c.sessionId)).toEqual(['bbbb'])
  })

  test('a half-written or foreign file is not a chief', async () => {
    expect(parseChief('{"sessionId":"a"')).toBe(null)
    expect(parseChief(JSON.stringify({ sessionId: 'a', project: 'p', updatedAt: 1, members: [{ id: 1 }] }))).toBe(null)
    expect(parseChief(JSON.stringify(chief('a', 'p', [member('l1', 'lead-eng', 'running')])))?.members.length).toBe(1)
  })

  test('this session, ended, stale and empty chiefs get no heading', async () => {
    const now = T0 + 1000
    const all = [
      chief('self', 'p', [member('l1', 'lead-eng', 'running')]),
      chief('ended', 'p', [], { ended: true }),
      chief('stale', 'p', [member('l1', 'lead-eng', 'running')], { updatedAt: now - STALE_MS }),
      chief('empty', 'p', [], { chiefActive: false }),
      chief('b', 'zeta', []),
      chief('a', 'alpha', [member('l1', 'lead-eng', 'running')]),
    ]
    expect(liveChiefs(all, 'self', now).map(c => c.sessionId)).toEqual(['a', 'b'])
  })

  test('two chiefs in one project are told apart by session', async () => {
    const names = headings([chief('6ea38e49', 'career-ops-client', []), chief('e2fc5038', 'career-ops-client', []), chief('x', 'atlaris', [])])
    expect([...names.values()]).toEqual(['career-ops-client #6ea3', 'career-ops-client #e2fc', 'atlaris'])
  })
})

describe('the team pane groups roles by chief', () => {
  const otherTeam = settle([member('l9', 'lead-design', 'running'), member('w9', 'worker-writer', 'running', 'l9')], T0)

  test('each chief gets a heading with its own roles under it', async ($, on) => {
    seed(on, { chiefActive: true, team: WORKING(), others: [chief('e2fc5038', 'atlaris', otherTeam)] })
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'dock' }, surface: 'terminal' })
    expect((await ui.find({ type: 'Text', text: /career-ops-client/ }))?.text).toBe('▾ chief · career-ops-client (here)')
    expect((await ui.find({ type: 'Text', text: /atlaris/ }))?.text).toBe('▾ chief · atlaris')
    expect(await ui.find({ type: 'Text', text: /^lead-design$/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
    await ui.unmount()
  })

  test('a folded heading hides its roles, and pressing it unfolds them', async ($, on) => {
    seed(on, { chiefActive: true, team: WORKING(), others: [chief('e2fc5038', 'atlaris', otherTeam)], collapsed: ['e2fc5038'] })
    const writes: { key: string; value: unknown }[] = []
    on('state.set', (_: unknown, e: { key: string; value: unknown }) => (writes.push(e), { value: { isSet: true, version: 2 } }))
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'dock' }, surface: 'terminal' })
    expect((await ui.find({ type: 'Text', text: /atlaris/ }))?.text).toBe('▸ chief · atlaris')
    expect(await ui.find({ type: 'Text', text: /^lead-design$/ })).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: /^worker-implementer$/ })).toBeDefined()
    await ui.press({ key: 'fold-e2fc5038' })
    expect(writes.find(w => w.key === 'collapsed')?.value).toEqual([])
    await ui.unmount()
  })
})

test('a refresh shares this team and reads the other chiefs while the pane is open', async ($, on) => {
  const store: Record<string, unknown> = { chiefActive: true }
  on('state.get', (_: unknown, e: { key: string }) => {
    const shapes: Record<string, string> = { team: 'team-1', others: 'chiefs-1' }
    if (!(e.key in store)) return { value: { value: undefined, version: 0 } }
    const value = e.key in shapes ? { shape: shapes[e.key], value: store[e.key] } : store[e.key]
    return { value: { value, version: 1 } }
  })
  on('state.set', (_: unknown, e: { key: string; value: any }) => {
    store[e.key] = e.value && typeof e.value === 'object' && 'shape' in e.value ? e.value.value : e.value
    return { value: { isSet: true, version: 2 } }
  })
  // The engine's answers, typed loosely: a test answers only the fields the panel reads.
  const loose = on as any
  const clock = mock.clock(on, { now: T0 })
  on('session.root', () => ({ value: '/work/career-ops-client' }))
  on('session.id', () => ({ value: 'self-1234' }))
  mock.env(on, { HOME: '/Users/me' })
  const runs: (readonly string[])[] = []
  loose('process.run', (_: unknown, e: { argv: readonly string[] }) => (runs.push(e.argv), { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  loose('ui.panes', () => ({ value: [{ id: 'team', title: 'Team', isShown: true, isFocused: false, isPlaced: true }] }))
  loose('agent.list', () => ({
    value: [{ id: 'l1', type: 'agent-factory:lead-eng', status: 'running', label: 'Fix it', description: 'Fix it', startTime: T0, kind: 'local_agent', taskStatus: 'running', cwd: '/' }],
  }))
  const written: Record<string, string> = {}
  loose('fs.write', (_: unknown, e: { path: string; text: string }) => ((written[e.path] = e.text), { value: undefined }))
  const other = chief('e2fc5038', 'atlaris', [member('l9', 'lead-design', 'running')], { updatedAt: T0 + 1000 })
  loose('fs.list', () => ({
    value: [
      { name: 'self-1234.json', kind: 'file', size: 1, mtimeMs: T0, isLink: false },
      { name: 'e2fc5038.json', kind: 'file', size: 1, mtimeMs: T0 + 1000, isLink: false },
      { name: 'old.json', kind: 'file', size: 1, mtimeMs: T0 - STALE_MS, isLink: false },
    ],
  }))
  loose('fs.read', () => ({ value: JSON.stringify(other) }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(2000)

  expect(runs).toEqual([
    ['mkdir', '-p', '/Users/me/.agent-factory/teams'],
    ['find', '/Users/me/.agent-factory/teams', '-maxdepth', '1', '-name', '*.json', '-mmin', '+1440', '-delete'],
  ])
  const mine = JSON.parse(written['/Users/me/.agent-factory/teams/self-1234.json']!)
  expect(mine.project).toBe('career-ops-client')
  expect(mine.members.map((m: Member) => m.name)).toEqual(['lead-eng'])
  expect((store.others as Chief[]).map(c => c.project)).toEqual(['atlaris'])
})

test('a session with no chief and no pane leaves the teams folder alone', async ($, on) => {
  on('state.get', () => ({ value: { value: undefined, version: 0 } }))
  on('session.root', () => ({ value: '/work/other' }))
  const clock = mock.clock(on, { now: T0 })
  mock.env(on, { HOME: '/Users/me' })
  const loose = on as any
  const touched: string[] = []
  loose('process.run', (_: unknown, e: { argv: readonly string[] }) => (touched.push(e.argv.join(' ')), { value: { exitCode: 0, stdout: '', stderr: '' } }))
  loose('fs.write', (_: unknown, e: { path: string }) => (touched.push(e.path), { value: undefined }))
  loose('fs.list', () => (touched.push('list'), { value: [] }))
  loose('ui.panes', () => ({ value: [] }))
  loose('agent.list', () => ({ value: [] }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  loose('session.end', (_: unknown, e: { sessionId: string }) => ({ sessionId: e.sessionId }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(4000)
  await ($ as any).session.end({ reason: 'other', sessionId: 's', resume: { id: 's' } })
  expect(touched).toEqual([])
})

test('the grouped pane draws on every surface', async ($, on) => {
  seed(on, { chiefActive: true, team: WORKING(), others: [chief('e2fc5038', 'atlaris', [member('l9', 'lead-design', 'running')])] })
  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'dock' }, surface })
    expect(await ui.find({ type: 'Text', text: /chief · atlaris/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^lead-design$/ })).toBeDefined()
    await ui.unmount()
  }
})

describe('the panel command', () => {
  test('takes pane, live, folded or off, and no longer on or sidebar', async ($, on) => {
    seed(on, {})
    const writes: Record<string, unknown> = {}
    on('state.set', (_: unknown, e: { key: string; value: unknown }) => ((writes[e.key] = e.value), { value: { isSet: true, version: 2 } }))
    const loose = on as any
    loose('session.surfaces', () => ({ value: ['terminal'] }))
    loose('ui.panes', () => ({ value: [] }))
    const run = (args: string) =>
      ($ as any).command.run({ command: 'agent-factory:panel', args, presentation: { isFullscreen: true, columns: 160 } })

    expect((await run('off')).text).toMatch(/^Team panel off/)
    expect(writes.panelOverride).toBe('off')
    expect((await run('folded')).text).toBe('Team panel layout: folded for this session.')
    expect(writes.panelOverride).toBe('on')
    expect(writes.panelLayout).toBe('folded')
    expect((await run('on')).text).toMatch(/Use \/agent-factory:panel pane, summary, live, folded or off\.$/)
  })

  test('an old sidebar value means the pane', async () => {
    expect(layoutOf('sidebar')).toBe('pane')
    expect(layoutOf('on')).toBe(null)
  })
})

test('the summary layout keeps the band to the summary line, and opens no pane', async ($, on) => {
  seed(on, { chiefActive: true, panelLayout: 'summary', team: WORKING() })
  const opens: unknown[] = []
  on('ui.open', (_: unknown, e: unknown) => (opens.push(e), { value: { isPlaced: true } }))
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: WIDE })
  expect(await ui.find({ type: 'Text', text: /chief · career-ops-client/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^lead-eng$/ })).toBeUndefined()
  expect(opens.length).toBe(0)
  await ui.unmount()
})

test('with the summary layout, the panel command says how to start the team view', async ($, on) => {
  seed(on, { chiefActive: true, panelLayout: 'summary' })
  mock.env(on, { HOME: '/Users/me' })
  const reply = await ($ as any).command.run({ command: 'agent-factory:panel', args: '', presentation: { isFullscreen: true, columns: 160 } })
  expect(reply.text).toContain('run /Users/me/.agent-factory/bin/agent-factory team in a terminal split or window of its own')
})

test('by default the pane layout is used', async ($, on) => {
  seed(on, { chiefActive: true })
  const reply = await ($ as any).command.run({ command: 'agent-factory:panel', args: '', presentation: { isFullscreen: true, columns: 160 } })
  expect(reply.text).toMatch(/^Team panel is on, layout pane\. Use /)
})
