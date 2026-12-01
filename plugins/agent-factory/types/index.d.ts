export type Member = {
  id: string
  parentId: string | null
  name: string
  rank: 'chief' | 'lead' | 'worker' | 'brain'
  status: string
  label: string
  startTime: number
  // When it went quiet (idle, done, stopped or failed); cleared when it works again.
  since?: number
  // Quiet past its linger: kept in the team's history, left out of the panel.
  hidden?: boolean
}

// Another session's chief and team, as it shares them through the data folder.
export type Chief = {
  sessionId: string
  project: string
  branch: string | null
  chiefActive: boolean
  members: Member[]
  updatedAt: number
  ended?: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'agent-factory': {
      chiefActive: boolean
      panelOverride: string
      panelLayout: string
      team: Shaped<Member[]>
      paneDismissed: boolean
      panePlaced: boolean
      // Other sessions' chiefs, for the team pane.
      others: Shaped<Chief[]>
      // Session ids whose heading the person folded in the team pane.
      collapsed: string[]
    }
  }
}
