import { useQuery } from '@tanstack/react-query'

import { GmailStatus } from '@/components/gmail-status'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { getAgent, getHealth } from '@/lib/api'

const MAILBOX = { local: 'Local mailbox', gmail: 'Gmail' }
const READER = { saved: 'Saved answers', gemini: 'Gemini' }

const formatTime = (time: string) =>
  new Date(time).toLocaleString('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  })

function AgentStatus() {
  const health = useQuery({ queryKey: ['health'], queryFn: getHealth, refetchInterval: 5000 })
  const agent = useQuery({ queryKey: ['agent'], queryFn: getAgent, refetchInterval: 2000 })

  if (health.isPending || agent.isPending) return <p className="text-muted-foreground">Connecting to the agent…</p>
  if (health.isError || agent.isError) {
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
        {agent.data.problem ? (
          <span role="alert" className="text-destructive">
            Held up: {agent.data.problem}
          </span>
        ) : (
          <Badge>{agent.data.paused ? 'Paused' : 'Running'}</Badge>
        )}
      </dd>
      <dt className="text-muted-foreground">Agent’s time</dt>
      <dd>
        {formatTime(agent.data.time)}
        {agent.data.speed !== 1 && ` (${agent.data.speed}× speed)`}
      </dd>
      <dt className="text-muted-foreground">Sending</dt>
      <dd>
        {agent.data.sending
          ? `On, ${agent.data.sent_today} of ${agent.data.daily_limit} emails in the last 24 hours`
          : 'Off. Set SENDING=on to start.'}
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
