import { useQuery } from '@tanstack/react-query'

import { GmailStatus } from '@/components/gmail-status'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { getHealth } from '@/lib/api'

const MAILBOX = { local: 'Local mailbox', gmail: 'Gmail' }
const READER = { saved: 'Saved answers', gemini: 'Gemini' }

function AgentStatus() {
  const health = useQuery({ queryKey: ['health'], queryFn: getHealth, refetchInterval: 5000 })

  if (health.isPending) return <p className="text-muted-foreground">Connecting to the agent…</p>
  if (health.isError) {
    return (
      <p role="alert" className="text-destructive">
        Can’t reach the agent. Check that it is running.
      </p>
    )
  }
  return (
    <dl className="grid grid-cols-[auto_1fr] items-center gap-x-6 gap-y-3">
      <dt className="text-muted-foreground">Agent</dt>
      <dd>
        <Badge>Running</Badge>
      </dd>
      <dt className="text-muted-foreground">Email</dt>
      <dd>{MAILBOX[health.data.mailbox]}</dd>
      <dt className="text-muted-foreground">Reply reader</dt>
      <dd>{READER[health.data.reader]}</dd>
    </dl>
  )
}

export default function App() {
  return (
    <main className="mx-auto max-w-2xl space-y-6 px-4 py-12">
      <h1 className="text-2xl font-semibold">Follow-up agent</h1>
      <Card>
        <CardHeader>
          <CardTitle>Status</CardTitle>
        </CardHeader>
        <CardContent>
          <AgentStatus />
        </CardContent>
      </Card>
      <GmailStatus />
    </main>
  )
}
