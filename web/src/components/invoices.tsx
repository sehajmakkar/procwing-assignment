import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { ActionDialog, type Asked } from '@/components/action-dialog'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { ViewState } from '@/components/view-state'
import { getInvoices, type Status } from '@/lib/api'
import { formatDate, formatRupees, STATUS } from '@/lib/format'
import { historyOf } from '@/lib/view'

export function InvoicesView() {
  const invoices = useQuery({ queryKey: ['invoices'], queryFn: getInvoices, refetchInterval: 2000 })
  const [only, setOnly] = useState<Status>()
  const [asked, setAsked] = useState<Asked>()
  const [done, setDone] = useState('')

  const all = invoices.data ?? []
  const shown = only ? all.filter((invoice) => invoice.status === only) : all
  const filters: { status?: Status; label: string; count: number }[] = [
    { label: 'All', count: all.length },
    ...(Object.keys(STATUS) as Status[]).map((status) => ({
      status,
      label: STATUS[status],
      count: all.filter((invoice) => invoice.status === status).length,
    })),
  ]

  return (
    <section className="space-y-4">
      <h2 className="text-lg font-medium">All invoices</h2>
      <p role="status" className="text-sm empty:hidden">
        {done}
      </p>
      {!invoices.data ? (
        <ViewState failed={invoices.isError} what="the invoices" />
      ) : (
        <>
          <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-2">
            {filters.map(({ status, label, count }) => (
              <Button
                key={label}
                size="sm"
                variant={only === status ? 'default' : 'outline'}
                aria-pressed={only === status}
                onClick={() => setOnly(status)}
              >
                {label} ({count})
              </Button>
            ))}
          </div>
          {shown.length === 0 ? (
            <p className="py-8 text-center text-muted-foreground">
              No invoice is {only ? STATUS[only].toLowerCase() : 'here'} right now.
            </p>
          ) : (
            <Table className="max-sm:[&_td]:px-1 max-sm:[&_th]:px-1">
              <TableHeader>
                <TableRow>
                  <TableHead>Invoice</TableHead>
                  <TableHead className="text-right">Owed</TableHead>
                  <TableHead className="whitespace-normal">Status and what comes next</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((invoice) => (
                  <TableRow key={invoice.invoice_no}>
                    <TableCell className="align-top whitespace-normal">
                      <a
                        className="font-medium underline underline-offset-4"
                        href={historyOf(invoice.invoice_no)}
                      >
                        {invoice.invoice_no}
                      </a>
                      <div>{invoice.customer}</div>
                      <div className="text-muted-foreground">
                        Due {formatDate(invoice.due_date)}
                      </div>
                    </TableCell>
                    <TableCell className="text-right align-top tabular-nums">
                      {formatRupees(invoice.outstanding_inr)}
                      {invoice.outstanding_inr < invoice.amount_inr && (
                        <div className="text-muted-foreground">
                          of {formatRupees(invoice.amount_inr)}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="align-top whitespace-normal">
                      <div className="flex flex-col items-start justify-between gap-2 sm:flex-row">
                        <div className="space-y-1">
                          <StatusBadge status={invoice.status} />
                          <div className="text-muted-foreground">{invoice.next}</div>
                        </div>
                        {invoice.actions.includes('record_payment') && (
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`Record payment for ${invoice.invoice_no}`}
                            onClick={() => setAsked({ invoice, action: 'record_payment' })}
                          >
                            Record payment
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
      {asked && (
        <ActionDialog
          {...asked}
          onClose={() => setAsked(undefined)}
          onDone={(status) => {
            setAsked(undefined)
            setDone(`${asked.invoice.invoice_no} is now: ${STATUS[status].toLowerCase()}.`)
          }}
        />
      )}
    </section>
  )
}
