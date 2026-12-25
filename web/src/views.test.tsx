import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'

import { openPage, SAYS_PAID } from './fake-agent'
import type { ActivityEntry, Invoice } from './lib/api'

const CHASING: Invoice = {
  invoice_no: 'INV-105',
  customer: 'Kaveri Foods',
  contact_name: 'Asha',
  amount_inr: 50000,
  outstanding_inr: 30000,
  due_date: '2026-12-01',
  status: 'chasing',
  next: 'Follow-up, due 24 December 2026',
  actions: ['record_payment'],
  seen: 12,
}
const PAID: Invoice = {
  ...CHASING,
  invoice_no: 'INV-101',
  outstanding_inr: 0,
  status: 'paid',
  next: '',
  actions: [],
}
const ENTRY: ActivityEntry = {
  id: 90,
  at: '2026-12-22T04:00:00+00:00',
  actor: 'agent',
  action: 'Read reply',
  invoice_no: 'INV-104',
  customer: 'Kaveri Foods',
  from_status: 'chasing',
  to_status: 'awaiting_confirmation',
  reason: 'The customer says they paid the invoice',
  customer_words: '<b>Paid</b> yesterday',
}

const row = (name: RegExp) => screen.findByRole('row', { name })

test('lists every invoice with its status and what comes next', async () => {
  openPage({ '/api/invoices': [CHASING, SAYS_PAID, PAID] }, '#invoices')

  const chasing = within(await row(/INV-105/))
  expect(chasing.getByText('Chasing')).toBeInTheDocument()
  expect(chasing.getByText('Rs 30,000')).toBeInTheDocument()
  expect(chasing.getByText('of Rs 50,000')).toBeInTheDocument()
  expect(chasing.getByText('Follow-up, due 24 December 2026')).toBeInTheDocument()
  expect(within(await row(/INV-104/)).getByText('Waiting for confirmation')).toBeInTheDocument()
  expect(within(await row(/INV-101/)).queryByRole('button')).not.toBeInTheDocument()
})

test('filters by status', async () => {
  const user = userEvent.setup()
  openPage({ '/api/invoices': [CHASING, SAYS_PAID, PAID] }, '#invoices')

  await user.click(await screen.findByRole('button', { name: 'Paid (1)' }))
  expect(screen.getAllByRole('row')).toHaveLength(2) // the headings and one invoice
  expect(await row(/INV-101/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Closed (0)' }))
  expect(screen.getByText('No invoice is closed right now.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'All (3)' }))
  expect(screen.getAllByRole('row')).toHaveLength(4)
})

test('records money that arrived without a reply', async () => {
  const user = userEvent.setup()
  const { sent } = openPage(
    {
      '/api/invoices': [CHASING],
      'POST /api/invoices/INV-105/record_payment': { status: 'paid' },
    },
    '#invoices',
  )

  await user.click(await screen.findByRole('button', { name: 'Record payment for INV-105' }))
  const dialog = within(screen.getByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: 'Payment received' }))

  expect(await screen.findByText('INV-105 is now: paid.')).toBeInTheDocument()
  expect(sent[0]?.body).toEqual({ seen: 12, note: '', amount_inr: 30000 })
})

test('shows what happened, who did it, and why', async () => {
  const byPerson = { ...ENTRY, id: 91, actor: 'person', action: 'Status changed' }
  openPage({ '/api/activity?': { entries: [byPerson, ENTRY], older: null } }, '#activity')

  const entries = within(await screen.findByRole('list', { name: /Activity/ }))
  expect(entries.getByText('Person')).toBeInTheDocument()
  expect(entries.getByText('Agent')).toBeInTheDocument()
  expect(entries.getAllByText('The customer says they paid the invoice')).toHaveLength(2)
  expect(entries.getAllByText('<b>Paid</b> yesterday')).toHaveLength(2)
  expect(entries.getAllByText('Waiting for confirmation')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument()
})

test('shows older activity on request', async () => {
  const user = userEvent.setup()
  openPage(
    {
      '/api/activity?': { entries: [ENTRY], older: 90 },
      '/api/activity?before=90': {
        entries: [{ ...ENTRY, id: 1, action: 'Started chasing' }],
        older: null,
      },
    },
    '#activity',
  )

  await user.click(await screen.findByRole('button', { name: 'Show older' }))
  expect(await screen.findByText('Started chasing')).toBeInTheDocument()
  expect(screen.getByText('Read reply')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument()
})

test('an invoice number leads to its own history', async () => {
  const user = userEvent.setup()
  openPage(
    {
      '/api/invoices': [CHASING],
      '/api/activity?invoice_no=INV-105': {
        entries: [{ ...ENTRY, invoice_no: 'INV-105' }],
        older: null,
      },
    },
    '#invoices',
  )

  await user.click(await screen.findByRole('link', { name: 'INV-105' }))
  expect(
    await screen.findByRole('heading', { name: 'Activity for INV-105' }),
  ).toBeInTheDocument()
  expect(await screen.findByText('Read reply')).toBeInTheDocument()
})

test('each view says when it is empty or cannot load', async () => {
  openPage({ '/api/activity?': { entries: [], older: null } }, '#activity')
  expect(await screen.findByText('Nothing has happened yet.')).toBeInTheDocument()

  for (const [hash, text] of [
    ['#activity', /Could not load the activity/],
    ['#invoices', /Could not load the invoices/],
  ] as const) {
    document.body.innerHTML = ''
    const broken = () => new Response('broken', { status: 500 })
    openPage({ '/api/activity?': broken, '/api/invoices': broken }, hash)
    expect(await screen.findByText(text)).toBeInTheDocument()
  }
})

test('pauses the agent and changes its speed', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({ 'POST /api/agent': {} })

  await user.click(await screen.findByRole('button', { name: 'Pause' }))
  await waitFor(() => expect(screen.getByLabelText('Speed')).toBeEnabled())
  await user.selectOptions(screen.getByLabelText('Speed'), 'A day a minute')
  await waitFor(() =>
    expect(sent).toEqual([
      { path: '/api/agent', body: { paused: true } },
      { path: '/api/agent', body: { speed: 1440 } },
    ]),
  )
})
