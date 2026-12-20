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
    <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-semibold text-indigo-900">
          <Ticket className="h-4 w-4 text-indigo-600" />
          Proposed Support Ticket
        </div>
        {draft.is_sensitive && (
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
            <ShieldAlert className="h-3 w-3" />
            Confidential handling
          </span>
        )}
      </div>

      <h4 className="mt-2.5 text-sm font-semibold text-slate-900">{draft.proposed_title}</h4>
      <p className="mt-1 whitespace-pre-wrap text-sm text-slate-700">
        {draft.proposed_description}
      </p>

      {(dept || cat) && (
        <div className="mt-3 flex flex-wrap gap-2 text-xs text-slate-600">
          {dept && (
            <span className="rounded-md border border-slate-200 bg-white px-2 py-1">
              Department: <strong className="font-medium text-slate-800">{dept.name}</strong>
            </span>
          )}
          {cat && (
            <span className="rounded-md border border-slate-200 bg-white px-2 py-1">
              Category: <strong className="font-medium text-slate-800">{cat.name}</strong>
            </span>
          )}
        </div>
      )}

      {actionError && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-700">
          {actionError}
        </p>
      )}

      {draft.status === 'PENDING_CONFIRMATION' && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleConfirm}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busyAction === 'confirm' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Confirm &amp; Create Ticket
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleDismiss}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busyAction === 'dismiss' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Decline
          </button>
        </div>
      )}

      {draft.status === 'CONFIRMED' && (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <div className="inline-flex items-center gap-1.5 rounded-md bg-emerald-100 px-2.5 py-1 text-xs font-medium text-emerald-800">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Ticket created
          </div>
          {draft.confirmed_ticket_id && (
            <Link
              to={`/my-tickets/${draft.confirmed_ticket_id}`}
              className="inline-flex items-center gap-1 text-xs font-semibold text-indigo-700 hover:text-indigo-800"
            >
              View Ticket
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          )}
        </div>
      )}

      {draft.status === 'DISMISSED' && (
        <div className="mt-3 inline-flex items-center gap-1.5 rounded-md bg-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700">
          <XCircle className="h-3.5 w-3.5" />
          Draft declined
        </div>
      )}
    </div>
  )
}
