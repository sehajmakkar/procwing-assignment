import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { ACTION } from '@/lib/actions'
import { decide, type Action, type Invoice, type Status } from '@/lib/api'
import { formatRupees } from '@/lib/format'

export type Asked = {
  /** As it was when the dialog opened. The agent refuses if something has happened since. */
  invoice: Invoice
  action: Action
  claimed?: number | null
  noteNeeded?: boolean
}

type Props = Asked & { onClose: () => void; onDone: (status: Status) => void }

export function ActionDialog({ invoice, action, claimed, noteNeeded, onClose, onDone }: Props) {
  const queries = useQueryClient()
  const owed = invoice.outstanding_inr
  const paying = action === 'record_payment'
  const [amount, setAmount] = useState(String(Math.min(claimed ?? owed, owed)))
  const [settles, setSettles] = useState<boolean>()
  const [note, setNote] = useState('')
  const [opener] = useState(() => document.activeElement)
  const done = useRef(false)

  const paid = Number(amount.replace(/[,\s]/g, ''))
  const smaller = paying && paid > 0 && paid < owed

  const send = useMutation({
    mutationFn: () =>
      decide(invoice.invoice_no, action, {
        seen: invoice.seen,
        note,
        ...(paying && { amount_inr: paid }),
        ...(smaller && { settles_in_full: settles }),
      }),
    onSuccess: ({ status }) => {
      done.current = true
      onDone(status)
    },
    onSettled: () => queries.invalidateQueries(),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!send.isPending) send.mutate()
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="sm:max-w-md"
        onCloseAutoFocus={(event) => {
          // Back to the button that opened this, unless the case is finished and its button gone.
          event.preventDefault()
          if (!done.current && opener instanceof HTMLElement) opener.focus()
        }}
      >
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>
              {ACTION[action].label}: {invoice.invoice_no}
            </DialogTitle>
            <DialogDescription>
              {invoice.customer}, {formatRupees(owed)} owed. {ACTION[action].effect}
            </DialogDescription>
          </DialogHeader>

          {paying && (
            <div className="grid gap-2">
              <Label htmlFor="amount">Amount received (Rs)</Label>
              <Input
                id="amount"
                inputMode="numeric"
                required
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
              />
            </div>
          )}
          {smaller && (
            <fieldset className="grid gap-2">
              <legend className="mb-2 font-medium">
                {formatRupees(owed - paid)} is missing. What about the rest?
              </legend>
              <Label className="font-normal">
                <input
                  type="radio"
                  name="rest"
                  required
                  checked={settles === false}
                  onChange={() => setSettles(false)}
                />
                It is still owed
              </Label>
              <Label className="font-normal">
                <input
                  type="radio"
                  name="rest"
                  checked={settles === true}
                  onChange={() => setSettles(true)}
                />
                Accept this as full payment, for example after tax
              </Label>
            </fieldset>
          )}
          <div className="grid gap-2">
            <Label htmlFor="note">Note{noteNeeded ? '' : ' (optional)'}</Label>
            <Textarea
              id="note"
              required={noteNeeded}
              maxLength={1000}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>

          {send.isError && (
            <p role="alert" className="text-destructive">
              {send.error.message}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={send.isPending}>
              {ACTION[action].label}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
