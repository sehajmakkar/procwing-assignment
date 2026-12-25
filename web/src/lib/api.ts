export type Health = {
  status: string
  mailbox: 'local' | 'gmail'
  reader: 'saved' | 'gemini'
}

export async function getHealth(): Promise<Health> {
  const response = await fetch('/api/health')
  if (!response.ok) throw new Error(`The agent answered with status ${response.status}`)
  return response.json()
}
