export type Health = {
  status: string
  mailbox: 'local' | 'gmail'
  reader: 'saved' | 'gemini'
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
export const getGmailConnection = () => get<GmailConnection>('/api/gmail')
