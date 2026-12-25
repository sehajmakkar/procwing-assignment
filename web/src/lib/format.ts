import type { Status } from './api'

export const STATUS: Record<Status, string> = {
  chasing: 'Chasing',
  promised: 'Promised',
  disputed: 'Disputed',
  awaiting_confirmation: 'Waiting for confirmation',
  needs_review: 'Needs review',
  paid: 'Paid',
  closed: 'Closed',
}

export const formatRupees = (amount: number) => `Rs ${amount.toLocaleString('en-IN')}`

export const formatDate = (day: string) =>
  new Date(day).toLocaleDateString('en-IN', { dateStyle: 'medium', timeZone: 'Asia/Kolkata' })

export const formatTime = (time: string) =>
  new Date(time).toLocaleString('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  })
