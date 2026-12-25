import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { vi } from 'vitest'

import App from './App'
import type { AttentionItem, UnmatchedReply } from './lib/api'

type Answer = unknown | ((body: unknown) => Response | Promise<Response>)

/** Shows the whole page, with the agent's answers replaced by these. */
export function openPage(answers: Record<string, Answer>, hash = '') {
  window.location.hash = hash
  const all: Record<string, Answer> = {
    '/api/health': { status: 'ok', mailbox: 'local', reader: 'saved' },
    '/api/agent': {
      time: '2026-12-22T04:00:00+00:00',
      speed: 1,
      paused: false,
      sending: true,
      sent_today: 0,
      daily_limit: 200,
      problem: null,
      reading_problem: null,
    },
    '/api/gmail': { in_use: false, connected: false, email: null, problem: null },
    '/api/attention': { invoices: [], replies: [] },
    '/api/invoices': [],
    ...answers,
  }
  const sent: { path: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, options?: RequestInit) => {
      const body = options?.body ? JSON.parse(String(options.body)) : undefined
      if (options?.method === 'POST') sent.push({ path, body })
      const answer = all[options?.method === 'POST' ? `POST ${path}` : path]
      if (typeof answer === 'function') return answer(body)
      if (answer === undefined) return new Response('not found', { status: 404 })
      return Response.json(answer)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
  return { sent, answers: all }
}

export const SAYS_PAID: AttentionItem = {
  invoice_no: 'INV-104',
  customer: 'Kaveri Foods',
  contact_name: 'Asha',
  amount_inr: 988360,
  outstanding_inr: 988360,
  due_date: '2026-12-05',
  status: 'awaiting_confirmation',
  next: 'Waiting for a person: Says paid',
  actions: ['record_payment', 'not_received'],
  seen: 41,
  reason: 'says_paid',
  why: 'Says paid',
  details: 'The customer says they paid the invoice (reference HDFC123)',
  customer_words: 'Paid yesterday, ref HDFC123',
  waiting_since: '2026-12-22T04:00:00+00:00',
  claimed_inr: null,
  promises: [{ due_on: '2026-12-31', amount_inr: 5000 }],
  close_needs_note: false,
  also_on_hold: [],
}

export const NO_REPLY: AttentionItem = {
  ...SAYS_PAID,
  invoice_no: 'INV-115',
  customer: 'Deccan Tools',
  status: 'needs_review',
  actions: ['resume', 'close', 'record_payment'],
  seen: 57,
  reason: 'no_reply',
  why: 'No reply',
  details: 'The playbook ended and the customer never replied',
  customer_words: null,
  promises: [],
  close_needs_note: true,
}

export const UNMATCHED: UnmatchedReply = {
  message_id: '9',
  customer: 'Kaveri Foods',
  text: 'Paid',
  why: 'This customer has more than one open invoice',
  received_at: '2026-12-22T04:00:00+00:00',
  invoices: ['INV-104', 'INV-105'],
}
