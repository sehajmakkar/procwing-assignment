import { useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'

import { ActionDialog, type Asked } from '@/components/action-dialog'
import { UnmatchedReplyCard } from '@/components/unmatched-reply'
import { ViewState, Words } from '@/components/view-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { ACTION } from '@/lib/actions'
import { getAttention, type AttentionItem } from '@/lib/api'
import { formatDate, formatRupees, formatTime, STATUS } from '@/lib/format'
import { historyOf } from '@/lib/view'

function Item({ item, ask }: { item: AttentionItem; ask: (asked: Asked) => void }) {
  const partPaid = item.outstanding_inr < item.amount_inr
  return (
    <Card role="listitem" aria-label={`${item.customer}, ${item.invoice_no}`}>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
          <div className="space-y-1">
            <h3 className="text-base font-medium">{item.customer}</h3>
            <p className="text-muted-foreground">
              <a className="underline underline-offset-4" href={historyOf(item.invoice_no)}>
                {item.invoice_no}
              </a>
              , due {formatDate(item.due_date)}, contact {item.contact_name}
            </p>
          </div>
          <div className="space-y-1 sm:text-right">
            <p className="text-base font-medium tabular-nums">{formatRupees(item.outstanding_inr)}</p>
            {partPaid && (
              <p className="text-muted-foreground">left of {formatRupees(item.amount_inr)}</p>
            )}
          </div>
        </div>
        <p className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">{item.why}</Badge>
          <span className="text-muted-foreground">
            Waiting since {formatTime(item.waiting_since)}
          </span>
        </p>
        {item.customer_words && <Words>{item.customer_words}</Words>}
        <p className="break-words text-muted-foreground">{item.details}</p>
        {item.promises.length > 0 && (
          <p>
            Still promised:{' '}
            {item.promises
              .map((part) => `${formatRupees(part.amount_inr)} by ${formatDate(part.due_on)}`)
              .join(' and ')}
          </p>
        )}
        {item.also_on_hold.length > 0 && (
          <p>No email goes out about {item.also_on_hold.join(', ')} until you decide.</p>
        )}
        <div className="flex flex-wrap gap-2 pt-1">
          {item.actions.map((action, index) => (
            <Button
              key={action}
              variant={index === 0 ? 'default' : 'outline'}
              onClick={() =>
                ask({
                  invoice: item,
                  action,
                  claimed: item.claimed_inr,
                  noteNeeded: action === 'close' && item.close_needs_note,
                })
              }
            >
              {ACTION[action].label}
            </Button>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}

export function AttentionView() {
  const attention = useQuery({
    queryKey: ['attention'],
    queryFn: getAttention,
    refetchInterval: 2000,
  })
  const [asked, setAsked] = useState<Asked>()
  const [done, setDone] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)

  function finished(message: string) {
    setAsked(undefined)
    setDone(message)
    // The button that was used is gone, so keyboard users continue from the top of the list.
    setTimeout(() => heading.current?.focus())
  }

  const { invoices = [], replies = [] } = attention.data ?? {}
  return (
    <section className="space-y-4">
      <h2 ref={heading} tabIndex={-1} className="text-lg font-medium outline-none">
        Needs attention
      </h2>
      <p role="status" className="text-sm empty:hidden">
        {done}
      </p>
      {!attention.data ? (
        <ViewState failed={attention.isError} what="what needs attention" />
      ) : invoices.length + replies.length === 0 ? (
        <p className="py-8 text-center text-muted-foreground">
          Nothing needs you right now. The agent will add cases here.
        </p>
      ) : (
        <div role="list" className="space-y-4">
          {replies.map((reply) => (
            <UnmatchedReplyCard key={reply.message_id} reply={reply} onDone={finished} />
          ))}
          {invoices.map((item) => (
            <Item key={item.invoice_no} item={item} ask={setAsked} />
          ))}
        </div>
      )}
      {asked && (
        <ActionDialog
          {...asked}
          onClose={() => setAsked(undefined)}
          onDone={(status) =>
            finished(`${asked.invoice.invoice_no} is now: ${STATUS[status].toLowerCase()}.`)
          }
        />
      )}
    </section>
  )
}
