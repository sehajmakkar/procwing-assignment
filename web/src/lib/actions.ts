import type { Action } from './api'

export const ACTION: Record<Action, { label: string; effect: string }> = {
  record_payment: {
    label: 'Payment received',
    effect: 'Enter what arrived in the bank. This cannot be undone.',
  },
  not_received: {
    label: 'Not received',
    effect: 'Chasing starts again from the first email.',
  },
  resolve: {
    label: 'Resolved',
    effect: 'Chasing starts again from the first email, unless a promised date is still to come.',
  },
  resume: {
    label: 'Resume chasing',
    effect: 'Chasing starts again from the first email, unless a promised date is still to come.',
  },
  close: {
    label: 'Close invoice',
    effect: 'The customer gets no more emails about this invoice. This cannot be undone.',
  },
}
