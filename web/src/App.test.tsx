import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'

import App from './App'
import type { Agent, GmailConnection } from './lib/api'

const HEALTH = { status: 'ok', mailbox: 'gmail', reader: 'saved' }
const AGENT: Agent = {
  time: '2026-12-21T03:30:00+00:00',
  speed: 1440,
  paused: false,
  sending: true,
  sent_today: 12,
  daily_limit: 200,
  problem: null,
  reading_problem: null,
}
const NOT_CONNECTED: GmailConnection = {
  in_use: true,
  connected: false,
  email: null,
  problem: null,
}

function renderApp(answer: (path: string) => Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn(answer))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

function renderWithGmail(gmail: GmailConnection, agent: Partial<Agent> = {}) {
  const answers: Record<string, unknown> = {
    '/api/gmail': gmail,
    '/api/agent': { ...AGENT, ...agent },
    '/api/health': HEALTH,
    '/api/attention': { invoices: [], replies: [] },
  }
  renderApp(async (path) => Response.json(answers[path]))
}

test('shows what the agent is using', async () => {
  renderWithGmail({ ...NOT_CONNECTED, in_use: false })

  expect(await screen.findByText('Running')).toBeInTheDocument()
  expect(screen.getByText('Saved answers')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /Gmail/ })).not.toBeInTheDocument()
})

test('shows the time in India, the speed and how much was sent', async () => {
  renderWithGmail(NOT_CONNECTED)

  expect(await screen.findByText(/21 Dec 2026, 9:00.am \(1440× speed\)/i)).toBeInTheDocument()
  expect(screen.getByText('On, 12 of 200 emails in the last 24 hours')).toBeInTheDocument()
})

test('says when nothing is being sent, and why', async () => {
  renderWithGmail(NOT_CONNECTED, { sending: false, problem: 'Gmail could not be reached' })

  expect(await screen.findByRole('alert')).toHaveTextContent('Gmail could not be reached')
  expect(screen.queryByText('Running')).not.toBeInTheDocument()
  expect(screen.getByText(/^Off/)).toBeInTheDocument()
})

test('says when replies cannot be read', async () => {
  renderWithGmail(NOT_CONNECTED, { reading_problem: 'Google refused the Gemini key' })

  expect(await screen.findByRole('alert')).toHaveTextContent('Google refused the Gemini key')
  expect(screen.getByText('Running')).toBeInTheDocument()
})

test('says so when the agent cannot be reached', async () => {
  renderApp(async () => {
    throw new TypeError('Failed to fetch')
  })

  expect(await screen.findByRole('alert')).toHaveTextContent('Can’t reach the agent')
})

test('treats an error answer as a failure', async () => {
  renderApp(async () => new Response('broken', { status: 500 }))

  expect(await screen.findByRole('alert')).toBeInTheDocument()
})

test('offers to connect Gmail', async () => {
  renderWithGmail(NOT_CONNECTED)

  const link = await screen.findByRole('link', { name: 'Connect Gmail' })
  expect(link).toHaveAttribute('href', '/api/gmail/connect')
})

test('shows which mailbox is connected', async () => {
  renderWithGmail({ ...NOT_CONNECTED, connected: true, email: 'agent@gmail.com' })

  expect(await screen.findByText('Connected')).toBeInTheDocument()
  expect(screen.getByText('agent@gmail.com')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /Gmail/ })).not.toBeInTheDocument()
})

test('explains a lost connection and offers to reconnect', async () => {
  renderWithGmail({
    ...NOT_CONNECTED,
    email: 'agent@gmail.com',
    problem: 'Google no longer accepts the login.',
  })

  expect(await screen.findByRole('link', { name: 'Reconnect Gmail' })).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('no longer accepts the login')
})
