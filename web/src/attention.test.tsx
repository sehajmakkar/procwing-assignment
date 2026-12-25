import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'

import { NO_REPLY, openPage, SAYS_PAID, UNMATCHED } from './fake-agent'

const HTML = '<img src=x onerror="alert(1)"> <b>Paid</b>'
const refuse = (detail: string) => () => Response.json({ detail }, { status: 409 })

const card = (name: RegExp) => screen.findByRole('listitem', { name })
const buttons = (inside: HTMLElement) =>
  within(inside)
    .getAllByRole('button')
    .map((button) => button.textContent)

test('shows who, which invoice, how much, why, and what they said', async () => {
  openPage({ '/api/attention': { invoices: [SAYS_PAID], replies: [] } })

  const item = within(await card(/INV-104/))
  expect(item.getByText('Kaveri Foods')).toBeInTheDocument()
  expect(item.getByText('Rs 9,88,360')).toBeInTheDocument()
  expect(item.getByText('Says paid')).toBeInTheDocument()
  expect(item.getByText('Paid yesterday, ref HDFC123')).toBeInTheDocument()
  expect(item.getByText(/reference HDFC123/)).toBeInTheDocument()
  expect(item.getByText(/contact Asha/)).toBeInTheDocument()
  expect(item.getByText('Still promised: Rs 5,000 by 31 Dec 2026')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Needs attention (1)' })).toBeInTheDocument()
})

test('says which other invoices wait for the decision', async () => {
  const item = { ...NO_REPLY, also_on_hold: ['INV-116', 'INV-117'] }
  openPage({ '/api/attention': { invoices: [item, SAYS_PAID], replies: [] } })

  expect(
    within(await card(/INV-115/)).getByText(
      'No email goes out about INV-116, INV-117 until you decide.',
    ),
  ).toBeInTheDocument()
  expect(within(await card(/INV-104/)).queryByText(/No email goes out/)).not.toBeInTheDocument()
})

test('offers exactly the actions the agent allows', async () => {
  openPage({ '/api/attention': { invoices: [SAYS_PAID, NO_REPLY], replies: [] } })

  expect(buttons(await card(/INV-104/))).toEqual(['Payment received', 'Not received'])
  expect(buttons(await card(/INV-115/))).toEqual([
    'Resume chasing',
    'Close invoice',
    'Payment received',
  ])
})

test('shows a customer’s HTML as plain text', async () => {
  const item = { ...SAYS_PAID, customer_words: HTML, details: HTML, customer: HTML }
  openPage({
    '/api/attention': { invoices: [item], replies: [{ ...UNMATCHED, text: HTML, why: HTML }] },
  })

  expect((await screen.findAllByText(HTML)).length).toBeGreaterThanOrEqual(5)
  expect(document.querySelector('img, b')).toBeNull()
})

test('confirms a full payment, and removes the case', async () => {
  const user = userEvent.setup()
  const page = openPage({
    '/api/attention': { invoices: [SAYS_PAID], replies: [] },
    'POST /api/invoices/INV-104/record_payment': () => {
      page.answers['/api/attention'] = { invoices: [], replies: [] }
      return Response.json({ status: 'paid' })
    },
  })

  await user.click(await screen.findByRole('button', { name: 'Payment received' }))
  const dialog = within(screen.getByRole('dialog', { name: /Payment received: INV-104/ }))
  expect(dialog.getByLabelText('Amount received (Rs)')).toHaveValue('988360')
  expect(dialog.queryByRole('radio')).not.toBeInTheDocument()
  await user.click(dialog.getByRole('button', { name: 'Payment received' }))

  expect(await screen.findByText('INV-104 is now: paid.')).toBeInTheDocument()
  expect(await screen.findByText(/Nothing needs you/)).toBeInTheDocument()
  expect(page.sent).toEqual([
    {
      path: '/api/invoices/INV-104/record_payment',
      body: { seen: 41, note: '', amount_inr: 988360 },
    },
  ])
})

test('asks about the rest when less has arrived', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [{ ...SAYS_PAID, claimed_inr: 900000 }], replies: [] },
    'POST /api/invoices/INV-104/record_payment': { status: 'chasing' },
  })

  await user.click(await screen.findByRole('button', { name: 'Payment received' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByLabelText('Amount received (Rs)')).toHaveValue('900000')
  expect(dialog.getByText(/Rs 88,360 is missing/)).toBeInTheDocument()

  await user.click(dialog.getByRole('button', { name: 'Payment received' }))
  expect(sent).toEqual([]) // not before the person has chosen

  await user.click(dialog.getByRole('radio', { name: /Accept this as full payment/ }))
  await user.click(dialog.getByRole('button', { name: 'Payment received' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toMatchObject({ amount_inr: 900000, settles_in_full: true })
})

test('does not close an unanswered invoice without a note', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [NO_REPLY], replies: [] },
    'POST /api/invoices/INV-115/close': { status: 'closed' },
  })

  await user.click(await screen.findByRole('button', { name: 'Close invoice' }))
  const dialog = within(screen.getByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: 'Close invoice' }))
  expect(sent).toEqual([])

  await user.type(dialog.getByLabelText('Note'), 'Written off')
  await user.click(dialog.getByRole('button', { name: 'Close invoice' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toEqual({ seen: 57, note: 'Written off' })
})

test('a double click asks once', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [SAYS_PAID], replies: [] },
    'POST /api/invoices/INV-104/not_received': () => new Promise<Response>(() => {}),
  })

  await user.click(await screen.findByRole('button', { name: 'Not received' }))
  await user.dblClick(
    within(screen.getByRole('dialog')).getByRole('button', { name: 'Not received' }),
  )
  expect(sent).toHaveLength(1)
})

test('explains why the agent refused, and keeps what was typed', async () => {
  const user = userEvent.setup()
  openPage({
    '/api/attention': { invoices: [NO_REPLY], replies: [] },
    'POST /api/invoices/INV-115/resume': refuse('Something new happened on INV-115'),
  })

  await user.click(await screen.findByRole('button', { name: 'Resume chasing' }))
  const dialog = within(screen.getByRole('dialog'))
  await user.type(dialog.getByLabelText('Note (optional)'), 'Called them')
  await user.click(dialog.getByRole('button', { name: 'Resume chasing' }))

  expect(await dialog.findByRole('alert')).toHaveTextContent('Something new happened on INV-115.')
  expect(dialog.getByLabelText('Note (optional)')).toHaveValue('Called them')
})

test('works with the keyboard alone', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [SAYS_PAID], replies: [] },
    'POST /api/invoices/INV-104/not_received': { status: 'chasing' },
  })
  const open = await screen.findByRole('button', { name: 'Not received' })

  for (let presses = 0; document.activeElement !== open && presses < 20; presses++) await user.tab()
  expect(open).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement)
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  await waitFor(() => expect(open).toHaveFocus())

  await user.keyboard('{Enter}')
  const confirm = within(screen.getByRole('dialog')).getByRole('button', { name: 'Not received' })
  for (let presses = 0; document.activeElement !== confirm && presses < 10; presses++)
    await user.tab()
  await user.keyboard('{Enter}')

  await waitFor(() => expect(sent).toHaveLength(1))
  await waitFor(() =>
    expect(screen.getByRole('heading', { name: 'Needs attention' })).toHaveFocus(),
  )
})

test('lets a person say which invoice a reply is about', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [], replies: [UNMATCHED] },
    'POST /api/replies/9/choose_invoice': () => new Response(null, { status: 204 }),
  })

  const item = within(await card(/Reply from Kaveri/))
  await user.click(item.getByRole('button', { name: 'Use this invoice' }))
  expect(sent).toEqual([])
  await user.selectOptions(item.getByLabelText('It is about'), 'INV-105')
  await user.click(item.getByRole('button', { name: 'Use this invoice' }))

  expect(await screen.findByText(/read this reply for INV-105/)).toBeInTheDocument()
  expect(sent).toEqual([
    { path: '/api/replies/9/choose_invoice', body: { invoice_no: 'INV-105' } },
  ])
})

test('lets a person dismiss a reply, with a note', async () => {
  const user = userEvent.setup()
  const { sent } = openPage({
    '/api/attention': { invoices: [], replies: [UNMATCHED] },
    'POST /api/replies/9/dismiss': () => new Response(null, { status: 204 }),
  })

  const item = within(await card(/Reply from Kaveri/))
  await user.click(item.getByRole('button', { name: 'Dismiss' }))
  expect(sent).toEqual([])
  await user.type(item.getByLabelText(/it needs nothing/), 'Only a greeting')
  await user.click(item.getByRole('button', { name: 'Dismiss' }))

  await waitFor(() =>
    expect(sent).toEqual([{ path: '/api/replies/9/dismiss', body: { note: 'Only a greeting' } }]),
  )
})

test('says so while loading, when empty, and when it fails', async () => {
  const page = openPage({ '/api/attention': () => new Promise<Response>(() => {}) })
  expect(await screen.findByText('Loading what needs attention…')).toBeInTheDocument()
  page.answers['/api/attention'] = { invoices: [], replies: [] }

  document.body.innerHTML = ''
  openPage({})
  expect(await screen.findByText(/Nothing needs you/)).toBeInTheDocument()

  document.body.innerHTML = ''
  openPage({ '/api/attention': () => new Response('broken', { status: 500 }) })
  expect(await screen.findByText(/Could not load what needs attention/)).toBeInTheDocument()
})
