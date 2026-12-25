import { useQuery } from '@tanstack/react-query'

import { ActivityView } from '@/components/activity'
import { AgentBar } from '@/components/agent-bar'
import { AttentionView } from '@/components/attention'
import { GmailStatus } from '@/components/gmail-status'
import { InvoicesView } from '@/components/invoices'
import { getAttention } from '@/lib/api'
import { useView } from '@/lib/view'

const VIEWS = {
  attention: 'Needs attention',
  invoices: 'All invoices',
  activity: 'Activity',
}

export default function App() {
  const view = useView()
  const attention = useQuery({ queryKey: ['attention'], queryFn: getAttention })
  const waiting = attention.data
    ? attention.data.invoices.length + attention.data.replies.length
    : 0

  return (
    <main className="mx-auto max-w-4xl space-y-6 px-4 py-8">
      <h1 className="text-2xl font-semibold">Follow-up agent</h1>
      <AgentBar />
      <GmailStatus />
      <nav aria-label="Views" className="flex gap-1 overflow-x-auto border-b text-sm">
        {Object.entries(VIEWS).map(([name, label]) => (
          <a
            key={name}
            href={`#${name}`}
            aria-current={view.name === name ? 'page' : undefined}
            className="-mb-px border-b-2 border-transparent px-3 py-2 whitespace-nowrap text-muted-foreground hover:text-foreground aria-[current=page]:border-foreground aria-[current=page]:font-medium aria-[current=page]:text-foreground"
          >
            {label}
            {name === 'attention' && waiting > 0 && ` (${waiting})`}
          </a>
        ))}
      </nav>
      {view.name === 'attention' && <AttentionView />}
      {view.name === 'invoices' && <InvoicesView />}
      {view.name === 'activity' && <ActivityView invoiceNo={view.invoiceNo} />}
    </main>
  )
}
