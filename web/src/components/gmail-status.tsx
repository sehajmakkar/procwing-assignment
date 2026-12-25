import { useQuery } from '@tanstack/react-query'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { getGmailConnection } from '@/lib/api'

/** Shown only when Gmail needs the person to do something. */
export function GmailStatus() {
  const gmail = useQuery({
    queryKey: ['gmail'],
    queryFn: getGmailConnection,
    refetchInterval: 5000,
  })

  // The bar above already says so when the agent cannot be reached.
  if (!gmail.data?.in_use) return null
  const { connected, email, problem } = gmail.data
  if (connected && !problem) return null

  return (
    <Card>
      <CardHeader>
        <CardTitle>Gmail</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {!connected && (
          <p>
            {email
              ? `The agent has lost access to ${email}. No email is sent or read until you reconnect.`
              : 'Connect the mailbox the agent sends from. It can send and read email, but not delete or change anything.'}
          </p>
        )}
        {problem && (
          <p role="alert" className="text-destructive">
            {problem}
          </p>
        )}
        {!connected && (
          <Button asChild>
            <a href="/api/gmail/connect">{email ? 'Reconnect Gmail' : 'Connect Gmail'}</a>
          </Button>
        )}
      </CardContent>
    </Card>
  )
}
