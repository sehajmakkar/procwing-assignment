import { useSyncExternalStore } from 'react'

export type View = { name: 'attention' | 'invoices' | 'activity'; invoiceNo: string | null }

/** The open view is kept in the address, so the back button and reloading work. */
export function readView(hash: string): View {
  const [name, query] = hash.replace(/^#/, '').split('?')
  return {
    name: name === 'invoices' || name === 'activity' ? name : 'attention',
    invoiceNo: new URLSearchParams(query).get('invoice'),
  }
}

export const historyOf = (invoiceNo: string) =>
  `#activity?invoice=${encodeURIComponent(invoiceNo)}`

function subscribe(changed: () => void) {
  window.addEventListener('hashchange', changed)
  return () => window.removeEventListener('hashchange', changed)
}

export const useView = () => readView(useSyncExternalStore(subscribe, () => window.location.hash))
