import { Badge } from '@/components/ui/badge'
import type { Status } from '@/lib/api'
import { STATUS } from '@/lib/format'

const COLOUR: Record<Status, string> = {
  chasing: 'bg-blue-50 text-blue-800',
  promised: 'bg-violet-50 text-violet-800',
  disputed: 'bg-red-50 text-red-800',
  awaiting_confirmation: 'bg-amber-50 text-amber-900',
  needs_review: 'bg-amber-50 text-amber-900',
  paid: 'bg-green-50 text-green-800',
  closed: 'bg-muted text-muted-foreground',
}

export const StatusBadge = ({ status }: { status: Status }) => (
  <Badge className={COLOUR[status]}>{STATUS[status]}</Badge>
)
