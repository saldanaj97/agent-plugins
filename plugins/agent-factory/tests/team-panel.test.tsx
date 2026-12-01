import { describe, expect, test } from 'claude-code/testing'

import type { Member } from '../types'
import { LINGER_MS, fit, settle, summary, visible } from '../hooks/team-view'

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
    expect(visible(gone, 'sidebar')).toEqual([])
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

  test('sidebar shows every member not yet hidden', async () => {
    expect(visible(working(), 'sidebar').length).toBe(7)
  })

  test('a band with no room keeps working rows ahead of old finished ones', async () => {
    const team = working()
    expect(names(fit(visible(team, 'sidebar'), team, 2))).toEqual(['l1', 'w2'])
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
    const value = e.key === 'team' ? { shape: 'team-1', value: values[e.key] } : values[e.key]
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
