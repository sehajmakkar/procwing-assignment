export type Health = {
  status: string
  mailbox: 'local' | 'gmail'
  reader: 'saved' | 'gemini'
}

export type Agent = {
  time: string
  speed: number
  paused: boolean
  sending: boolean
  sent_today: number
  daily_limit: number
  problem: string | null
  reading_problem: string | null
}

export type GmailConnection = {
  in_use: boolean
  connected: boolean
  email: string | null
  problem: string | null
}

export type Status =
  | 'chasing'
  | 'promised'
  | 'disputed'
  | 'awaiting_confirmation'
  | 'needs_review'
  | 'paid'
  | 'closed'

export type Action = 'record_payment' | 'not_received' | 'resolve' | 'resume' | 'close'

export type Invoice = {
  invoice_no: string
  customer: string
  contact_name: string
  amount_inr: number
  outstanding_inr: number
  due_date: string
  status: Status
  next: string
  actions: Action[]
  seen: number
}

export type AttentionItem = Invoice & {
  reason: string
  why: string
  details: string
  customer_words: string | null
  waiting_since: string
  claimed_inr: number | null
  reference: string | null
  promises: { due_on: string; amount_inr: number }[]
  close_needs_note: boolean
  also_on_hold: string[]
}

export type UnmatchedReply = {
  message_id: string
  customer: string | null
  text: string
  why: string
  received_at: string
  invoices: string[]
}

export type Attention = { invoices: AttentionItem[]; replies: UnmatchedReply[] }

export type ActivityEntry = {
  id: number
  at: string
  actor: 'agent' | 'person'
  action: string
  invoice_no: string | null
  customer: string | null
  from_status: Status | null
  to_status: Status | null
  reason: string
  customer_words: string | null
}

export type ActivityPage = { entries: ActivityEntry[]; older: number | null }

export type Decision = {
  seen: number
  note?: string
  amount_inr?: number
  settles_in_full?: boolean
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await (body === undefined
    ? fetch(path)
    : fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }))
  if (!response.ok) {
    // When the agent refuses something, it says why in a sentence.
    const answer = await response.json().catch(() => null)
    const reason = typeof answer?.detail === 'string' ? `${answer.detail}.` : null
    throw new Error(reason ?? `The agent answered with status ${response.status}`)
  }
  return response.status === 204 ? (undefined as T) : response.json()
}

export const getHealth = () => call<Health>('/api/health')
export const getAgent = () => call<Agent>('/api/agent')
export const getGmailConnection = () => call<GmailConnection>('/api/gmail')
export const getAttention = () => call<Attention>('/api/attention')
export const getInvoices = () => call<Invoice[]>('/api/invoices')

export function getActivity(invoiceNo: string | null, before: number | null) {
  const query = new URLSearchParams()
  if (invoiceNo) query.set('invoice_no', invoiceNo)
  if (before) query.set('before', String(before))
  return call<ActivityPage>(`/api/activity?${query}`)
}

export const changeAgent = (change: { paused?: boolean; speed?: number }) =>
  call<Agent>('/api/agent', change)

export const decide = (invoiceNo: string, action: Action, decision: Decision) =>
  call<{ status: Status }>(`/api/invoices/${encodeURIComponent(invoiceNo)}/${action}`, decision)

const reply = (id: string) => `/api/replies/${encodeURIComponent(id)}`

export const chooseInvoice = (id: string, invoiceNo: string) =>
  call<void>(`${reply(id)}/choose_invoice`, { invoice_no: invoiceNo })

export const dismissReply = (id: string, note: string) =>
  call<void>(`${reply(id)}/dismiss`, { note })
