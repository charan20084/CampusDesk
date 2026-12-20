import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, CheckCircle2, Loader2, ShieldAlert, Ticket, XCircle } from 'lucide-react'
import type { CategorySummary, DepartmentSummary, TicketDraft } from '../types/chat'

interface TicketDraftCardProps {
  draft: TicketDraft
  departments: DepartmentSummary[]
  categories: CategorySummary[]
  onConfirm: (draftId: string) => Promise<void>
  onDismiss: (draftId: string) => Promise<void>
}

export function TicketDraftCard({
  draft,
  departments,
  categories,
  onConfirm,
  onDismiss,
}: TicketDraftCardProps) {
  const [busyAction, setBusyAction] = useState<'confirm' | 'dismiss' | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const dept = draft.recommended_department_id
    ? departments.find((d) => d.id === draft.recommended_department_id)
    : undefined
  const cat = draft.recommended_category_id
    ? categories.find((c) => c.id === draft.recommended_category_id)
    : undefined

  const handleConfirm = async () => {
    setActionError(null)
    setBusyAction('confirm')
    try {
      await onConfirm(draft.id)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to confirm ticket draft.')
    } finally {
      setBusyAction(null)
    }
  }

  const handleDismiss = async () => {
    setActionError(null)
    setBusyAction('dismiss')
    try {
      await onDismiss(draft.id)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to decline ticket draft.')
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <div className="cd-card rounded-xl border-l-4 border-l-cd-accent p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-cd-border-subtle pb-3">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-cd-text-secondary">
          <Ticket className="h-4 w-4 text-cd-accent" />
          Proposed Support Ticket
        </div>
        {draft.is_sensitive && (
          <span className="inline-flex items-center gap-1 rounded-md border border-cd-warning-border bg-cd-warning-bg px-2 py-0.5 text-[11px] font-medium text-cd-warning-text">
            <ShieldAlert className="h-3 w-3" />
            Confidential handling
          </span>
        )}
      </div>

      <h4 className="mt-3 text-sm font-semibold text-cd-text">{draft.proposed_title}</h4>
      <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-cd-text-secondary">
        {draft.proposed_description}
      </p>

      {(dept || cat) && (
        <div className="mt-3.5 flex flex-wrap gap-2 text-xs text-cd-text-secondary">
          {dept && (
            <span className="rounded-md border border-cd-border bg-cd-surface-elevated px-2.5 py-1">
              Department: <strong className="font-semibold text-cd-text">{dept.name}</strong>
            </span>
          )}
          {cat && (
            <span className="rounded-md border border-cd-border bg-cd-surface-elevated px-2.5 py-1">
              Category: <strong className="font-semibold text-cd-text">{cat.name}</strong>
            </span>
          )}
        </div>
      )}

      {actionError && (
        <p role="alert" className="mt-3 text-xs font-medium text-cd-danger-text">
          {actionError}
        </p>
      )}

      {draft.status === 'PENDING_CONFIRMATION' && (
        <div className="mt-4 flex flex-wrap items-center gap-2.5 border-t border-cd-border-subtle pt-3.5">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleConfirm}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-cd-accent px-4 text-xs font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busyAction === 'confirm' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Confirm &amp; Create Ticket
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleDismiss}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-xs font-semibold text-cd-text transition-colors hover:bg-cd-surface-muted disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busyAction === 'dismiss' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Decline
          </button>
        </div>
      )}

      {draft.status === 'CONFIRMED' && (
        <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-cd-border-subtle pt-3.5">
          <div className="inline-flex items-center gap-1.5 rounded-md border border-cd-success-border bg-cd-success-bg px-2.5 py-1 text-xs font-medium text-cd-success-text">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Ticket created
          </div>
          {draft.confirmed_ticket_id && (
            <Link
              to={`/my-tickets/${draft.confirmed_ticket_id}`}
              className="inline-flex items-center gap-1 text-xs font-semibold text-cd-interactive hover:underline"
            >
              View Ticket
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          )}
        </div>
      )}

      {draft.status === 'DISMISSED' && (
        <div className="mt-4 border-t border-cd-border-subtle pt-3.5">
          <span className="inline-flex items-center gap-1.5 rounded-md border border-cd-border bg-cd-surface-muted px-2.5 py-1 text-xs font-medium text-cd-text-muted">
            <XCircle className="h-3.5 w-3.5" />
            Draft declined
          </span>
        </div>
      )}
    </div>
  )
}
