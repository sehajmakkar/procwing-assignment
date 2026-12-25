export type Health = {
  status: string
  mailbox: 'local' | 'gmail'
  reader: 'saved' | 'gemini'
}

export type Agent = {
  time: string
  speed: number
  paused: boolean
  sending: boolean
  sent_today: number
  daily_limit: number
  problem: string | null
}

export type GmailConnection = {
  in_use: boolean
  connected: boolean
  email: string | null
  problem: string | null
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(path)
  if (!response.ok) throw new Error(`The agent answered with status ${response.status}`)
  return response.json()
}

export const getHealth = () => get<Health>('/api/health')
export const getAgent = () => get<Agent>('/api/agent')
export const getGmailConnection = () => get<GmailConnection>('/api/gmail')
