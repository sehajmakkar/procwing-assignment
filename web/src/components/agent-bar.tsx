import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { changeAgent, getAgent, getGmailConnection, getHealth } from '@/lib/api'
import { formatTime } from '@/lib/format'

const READER = { saved: 'Saved answers', gemini: 'Gemini' }
const SPEEDS: Record<number, string> = {
  1: 'Real time',
  60: 'An hour a minute',
  1440: 'A day a minute',
  8640: 'A day in 10 seconds',
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <dt className="text-xs text-muted-foreground">{name}</dt>
      <dd className="flex flex-wrap items-center gap-x-2 gap-y-1">{children}</dd>
    </div>
  )
}

export function AgentBar() {
  const queries = useQueryClient()
  const health = useQuery({ queryKey: ['health'], queryFn: getHealth, refetchInterval: 5000 })
  const agent = useQuery({ queryKey: ['agent'], queryFn: getAgent, refetchInterval: 2000 })
  const gmail = useQuery({ queryKey: ['gmail'], queryFn: getGmailConnection, refetchInterval: 5000 })
  const change = useMutation({
    mutationFn: changeAgent,
    onSettled: () => queries.invalidateQueries({ queryKey: ['agent'] }),
  })

  if (health.isError || agent.isError) {
    return (
      <p role="alert" className="text-destructive">
        Can’t reach the agent. Check that it is running.
      </p>
    )
  }
  if (health.isPending || agent.isPending) {
    return <p className="text-muted-foreground">Connecting to the agent…</p>
  }

  const { paused, speed, problem, reading_problem, sending, sent_today, daily_limit } = agent.data
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl p-4 text-sm ring-1 ring-foreground/10 lg:grid-cols-4">
        <Fact name="Agent">
          <Badge variant={paused || problem ? 'secondary' : 'default'}>
            {problem ? 'Held up' : paused ? 'Paused' : 'Running'}
          </Badge>
          <Button
            size="xs"
            variant="outline"
            disabled={change.isPending}
            onClick={() => change.mutate({ paused: !paused })}
          >
            {paused ? 'Continue' : 'Pause'}
          </Button>
        </Fact>
        <Fact name="Agent’s time">
          <span>
            {formatTime(agent.data.time)}
            {speed !== 1 && ` (${speed}× speed)`}
          </span>
          <NativeSelect
            size="sm"
            aria-label="Speed"
            value={speed}
            disabled={change.isPending}
            onChange={(event) => change.mutate({ speed: Number(event.target.value) })}
          >
            {!(speed in SPEEDS) && <NativeSelectOption value={speed}>{speed}×</NativeSelectOption>}
            {Object.entries(SPEEDS).map(([value, label]) => (
              <NativeSelectOption key={value} value={value}>
                {label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Fact>
        <Fact name="Sending">
          {sending
            ? `On, ${sent_today} of ${daily_limit} emails in the last 24 hours`
            : 'Off. Set SENDING=on to start.'}
        </Fact>
        <Fact name="Email and replies">
          {health.data.mailbox === 'local' && <span>Local mailbox</span>}
          {gmail.data?.connected && (
            <>
              <Badge variant="secondary">Connected</Badge>
              <span className="break-all">{gmail.data.email}</span>
            </>
          )}
          <span className="text-muted-foreground">read by</span>
          <span>{READER[health.data.reader]}</span>
        </Fact>
      </dl>
      {paused && (
        <p className="text-sm text-muted-foreground">
          While paused, time stands still and no email is sent. Replies are still read.
        </p>
      )}
      {[problem && `Held up: ${problem}`, reading_problem, change.error?.message]
        .filter(Boolean)
        .map((text) => (
          <p key={text} role="alert" className="text-sm text-destructive">
            {text}
          </p>
        ))}
    </div>
  )
}
