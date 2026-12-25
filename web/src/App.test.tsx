import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'

import App from './App'

function renderApp(answer: () => Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn(answer))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

test('shows what the agent is using', async () => {
  renderApp(async () => Response.json({ status: 'ok', mailbox: 'gmail', reader: 'saved' }))

  expect(await screen.findByText('Running')).toBeInTheDocument()
  expect(screen.getByText('Gmail')).toBeInTheDocument()
  expect(screen.getByText('Saved answers')).toBeInTheDocument()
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
