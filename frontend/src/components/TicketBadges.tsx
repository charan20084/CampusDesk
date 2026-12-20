import type { TicketPriority, TicketStatus } from '../types/ticket'

export const ALLOWED_NEXT_STATUSES: Record<TicketStatus, TicketStatus[]> = {
  OPEN: ['ASSIGNED'],
  ASSIGNED: ['IN_PROGRESS', 'WAITING_FOR_REQUESTER', 'RESOLVED', 'OPEN'],
  IN_PROGRESS: ['WAITING_FOR_REQUESTER', 'RESOLVED'],
  WAITING_FOR_REQUESTER: ['IN_PROGRESS', 'RESOLVED'],
  RESOLVED: ['CLOSED', 'OPEN', 'ASSIGNED'],
  CLOSED: ['OPEN'],
}

const STATUS_STYLES: Record<TicketStatus, string> = {
  OPEN: 'bg-cd-info-bg text-cd-info-text border-cd-info-border',
  ASSIGNED: 'bg-cd-brand-soft text-cd-brand-text border-cd-border',
  IN_PROGRESS: 'bg-cd-interactive-soft text-cd-interactive border-cd-interactive/40',
  WAITING_FOR_REQUESTER: 'bg-cd-warning-bg text-cd-warning-text border-cd-warning-border',
  RESOLVED: 'bg-cd-success-bg text-cd-success-text border-cd-success-border',
  CLOSED: 'bg-cd-surface-muted text-cd-text-muted border-cd-border',
}

const PRIORITY_STYLES: Record<TicketPriority, string> = {
  LOW: 'bg-cd-surface-muted text-cd-text-secondary border border-cd-border-subtle',
  MEDIUM: 'bg-cd-info-bg text-cd-info-text border border-cd-info-border',
  HIGH: 'bg-cd-warning-bg text-cd-warning-text border border-cd-warning-border',
  URGENT: 'bg-cd-danger-bg text-cd-danger-text border border-cd-danger-border',
}

export function formatStatusText(status: TicketStatus | string): string {
  return status.replace(/_/g, ' ')
}

export function TicketStatusBadge({ status }: { status: TicketStatus }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap ${STATUS_STYLES[status]}`}
    >
      {formatStatusText(status)}
    </span>
  )
}

export function TicketPriorityBadge({ priority }: { priority: TicketPriority }) {
  return (
    <span
      className={`inline-flex items-center rounded px-2 py-0.5 text-[11px] font-semibold ${PRIORITY_STYLES[priority]}`}
    >
      {priority}
    </span>
  )
}
