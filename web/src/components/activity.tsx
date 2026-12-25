import { useInfiniteQuery } from '@tanstack/react-query'

import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ViewState, Words } from '@/components/view-state'
import { getActivity, type ActivityEntry } from '@/lib/api'
import { formatTime } from '@/lib/format'
import { historyOf } from '@/lib/view'

function Entry({ entry }: { entry: ActivityEntry }) {
  const { invoice_no, from_status, to_status } = entry
  return (
    <li className="space-y-1.5 border-b py-3 text-sm last:border-0">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Badge variant={entry.actor === 'person' ? 'default' : 'secondary'}>
          {entry.actor === 'person' ? 'Person' : 'Agent'}
        </Badge>
        <span className="font-medium">{entry.action}</span>
        {invoice_no && (
          <span>
            <a className="underline underline-offset-4" href={historyOf(invoice_no)}>
              {invoice_no}
            </a>{' '}
            {entry.customer}
          </span>
        )}
        <time dateTime={entry.at} className="text-muted-foreground sm:ml-auto">
          {formatTime(entry.at)}
        </time>
      </p>
      <p className="break-words">{entry.reason}</p>
      {to_status && from_status !== to_status && (
        <p className="flex flex-wrap items-center gap-2">
          {from_status && (
            <>
              <StatusBadge status={from_status} />
              <span aria-label="became">→</span>
            </>
          )}
          <StatusBadge status={to_status} />
        </p>
      )}
      {entry.customer_words && <Words>{entry.customer_words}</Words>}
    </li>
  )
}

export function ActivityView({ invoiceNo }: { invoiceNo: string | null }) {
  const activity = useInfiniteQuery({
    queryKey: ['activity', invoiceNo],
    queryFn: ({ pageParam }) => getActivity(invoiceNo, pageParam),
    initialPageParam: null as number | null,
    getNextPageParam: (page) => page.older,
    refetchInterval: 3000,
  })
  const entries = activity.data?.pages.flatMap((page) => page.entries) ?? []

  return (
    <section className="space-y-4">
      <h2 className="text-lg font-medium">Activity{invoiceNo && ` for ${invoiceNo}`}</h2>
      {invoiceNo && (
        <p className="text-sm">
          <a className="underline underline-offset-4" href="#activity">
            Show activity for all invoices
          </a>
        </p>
      )}
      {!activity.data ? (
        <ViewState failed={activity.isError} what="the activity" />
      ) : entries.length === 0 ? (
        <p className="py-8 text-center text-muted-foreground">Nothing has happened yet.</p>
      ) : (
        <ol aria-label="Activity, newest first">
          {entries.map((entry) => (
            <Entry key={entry.id} entry={entry} />
          ))}
        </ol>
      )}
      {activity.hasNextPage && (
        <Button
          variant="outline"
          disabled={activity.isFetchingNextPage}
          onClick={() => activity.fetchNextPage()}
        >
          Show older
        </Button>
      )}
    </section>
  )
}
