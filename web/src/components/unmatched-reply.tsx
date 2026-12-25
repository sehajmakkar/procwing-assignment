import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'

import { Words } from '@/components/view-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { chooseInvoice, dismissReply, type UnmatchedReply } from '@/lib/api'
import { formatTime } from '@/lib/format'

type Props = { reply: UnmatchedReply; onDone: (message: string) => void }

/** A reply that the agent could not connect to one invoice. */
export function UnmatchedReplyCard({ reply, onDone }: Props) {
  const queries = useQueryClient()
  const id = useId()
  const [invoiceNo, setInvoiceNo] = useState('')
  const [note, setNote] = useState('')

  const send = useMutation({
    mutationFn: (choice: 'choose' | 'dismiss') =>
      choice === 'choose'
        ? chooseInvoice(reply.message_id, invoiceNo)
        : dismissReply(reply.message_id, note),
    onSuccess: (_, choice) =>
      onDone(
        choice === 'choose'
          ? `The agent will now read this reply for ${invoiceNo}.`
          : 'The reply was dismissed.',
      ),
    onSettled: () => queries.invalidateQueries(),
  })

  return (
    <Card role="listitem" aria-label={`Reply from ${reply.customer ?? 'an unknown customer'}`}>
      <CardContent className="space-y-3">
        <h3 className="text-base font-medium">{reply.customer ?? 'Unknown customer'}</h3>
        <p className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">Which invoice?</Badge>
          <span className="text-muted-foreground">Received {formatTime(reply.received_at)}</span>
        </p>
        <Words>{reply.text}</Words>
        <p className="text-muted-foreground">{reply.why}</p>
        <div className="grid gap-4 pt-1 sm:grid-cols-2">
          <form
            className="grid content-start gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              send.mutate('choose')
            }}
          >
            <Label htmlFor={`${id}-invoice`}>It is about</Label>
            <div className="flex gap-2">
              <NativeSelect
                id={`${id}-invoice`}
                required
                value={invoiceNo}
                onChange={(event) => setInvoiceNo(event.target.value)}
              >
                <NativeSelectOption value="">Choose an invoice</NativeSelectOption>
                {reply.invoices.map((number) => (
                  <NativeSelectOption key={number}>{number}</NativeSelectOption>
                ))}
              </NativeSelect>
              <Button type="submit" disabled={send.isPending}>
                Use this invoice
              </Button>
            </div>
          </form>
          <form
            className="grid content-start gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              send.mutate('dismiss')
            }}
          >
            <Label htmlFor={`${id}-note`}>Or it needs nothing, because</Label>
            <div className="flex gap-2">
              <Input
                id={`${id}-note`}
                required
                maxLength={1000}
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
              <Button type="submit" variant="outline" disabled={send.isPending}>
                Dismiss
              </Button>
            </div>
          </form>
        </div>
        {send.isError && (
          <p role="alert" className="text-destructive">
            {send.error.message}
          </p>
        )}
      </CardContent>
    </Card>
  )
}
