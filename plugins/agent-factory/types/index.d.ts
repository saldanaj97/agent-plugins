export type Member = {
  id: string
  parentId: string | null
  name: string
  rank: 'chief' | 'lead' | 'worker' | 'brain'
  status: string
  label: string
  startTime: number
}

declare module 'claude-code' {
  interface PluginState {
    'agent-factory': {
      chiefActive: boolean
      panelOverride: string
      team: Shaped<Member[]>
      paneAsked: boolean
    }
  }
}
