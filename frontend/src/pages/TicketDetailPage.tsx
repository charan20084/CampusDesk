import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  History,
  Loader2,
  Lock,
  MessageSquare,
  Send,
  ShieldAlert,
  UserCheck,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { AlertBanner } from '../components/ui/AlertBanner'
import {
  ALLOWED_NEXT_STATUSES,
  TicketPriorityBadge,
  TicketStatusBadge,
  formatStatusText,
} from '../components/TicketBadges'
import { useAuth } from '../auth/AuthContext'
import { ticketService } from '../services/ticketService'
import { chatService } from '../services/chatService'
import { ApiError } from '../services/apiClient'
import type { CategorySummary, DepartmentSummary } from '../types/chat'
import type {
  Ticket,
  TicketAssignmentHistoryItem,
  TicketMessage,
  TicketStatus,
  TicketStatusHistoryItem,
} from '../types/ticket'

export function TicketDetailPage() {
  const { ticketId } = useParams<{ ticketId: string }>()
  const { user } = useAuth()

  const [ticket, setTicket] = useState<Ticket | null>(null)
  const [messages, setMessages] = useState<TicketMessage[]>([])
  const [statusHistory, setStatusHistory] = useState<TicketStatusHistoryItem[]>([])
  const [assignmentHistory, setAssignmentHistory] = useState<TicketAssignmentHistoryItem[]>([])
  const [departments, setDepartments] = useState<DepartmentSummary[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [claiming, setClaiming] = useState(false)
  const [updatingStatus, setUpdatingStatus] = useState(false)
  const [nextStatus, setNextStatus] = useState<TicketStatus | ''>('')
  const [statusReason, setStatusReason] = useState('')

  const [replyBody, setReplyBody] = useState('')
  const [isInternalNote, setIsInternalNote] = useState(false)
  const [sendingMessage, setSendingMessage] = useState(false)

  const loadAll = useCallback(async () => {
    if (!ticketId) return
    setLoading(true)
    setError(null)
    try {
      const [t, msgs, sHist, aHist, depts, cats] = await Promise.all([
        ticketService.getTicket(ticketId),
        ticketService.listMessages(ticketId),
        ticketService.getStatusHistory(ticketId),
        ticketService.getAssignmentHistory(ticketId),
        chatService.listDepartments().catch(() => [] as DepartmentSummary[]),
        chatService.listCategories().catch(() => [] as CategorySummary[]),
      ])
      setTicket(t)
      setMessages(msgs)
      setStatusHistory(sHist)
      setAssignmentHistory(aHist)
      setDepartments(depts)
      setCategories(cats)
      const allowed = ALLOWED_NEXT_STATUSES[t.status]
      setNextStatus(allowed[0] ?? '')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load ticket details.')
    } finally {
      setLoading(false)
    }
  }, [ticketId])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const deptName = useMemo(
    () => departments.find((d) => d.id === ticket?.department_id)?.name ?? 'Department',
    [departments, ticket?.department_id],
  )
  const catName = useMemo(
    () => categories.find((c) => c.id === ticket?.category_id)?.name ?? 'Category',
    [categories, ticket?.category_id],
  )

  const handleClaim = async () => {
    if (!ticket) return
    setError(null)
    setNotice(null)
    setClaiming(true)
    try {
      await ticketService.claimTicket(ticket.id)
      setNotice(`Ticket ${ticket.ticket_number} claimed successfully.`)
      await loadAll()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to claim ticket.')
      await loadAll()
    } finally {
      setClaiming(false)
    }
  }

  const handleStatusUpdate = async (e: FormEvent) => {
    e.preventDefault()
    if (!ticket || !nextStatus) return
    setError(null)
    setNotice(null)
    setUpdatingStatus(true)
    try {
      await ticketService.updateStatus(ticket.id, nextStatus, statusReason)
      setStatusReason('')
      setNotice(`Status updated to ${formatStatusText(nextStatus)}.`)
      await loadAll()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update ticket status.')
    } finally {
      setUpdatingStatus(false)
    }
  }

  const handleSendMessage = async (e: FormEvent) => {
    e.preventDefault()
    const body = replyBody.trim()
    if (!ticket || !body) return
    setError(null)
    setNotice(null)
    setSendingMessage(true)
    try {
      const msg = await ticketService.addMessage(ticket.id, body, isInternalNote)
      setMessages((prev) => [...prev, msg])
      setReplyBody('')
      setNotice(isInternalNote ? 'Internal note added.' : 'Public reply sent.')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to send message.')
    } finally {
      setSendingMessage(false)
    }
  }

  const canClaim =
    ticket && user?.role === 'STAFF' && ticket.status === 'OPEN' && !ticket.assigned_staff_id
  const allowedStatuses = ticket ? ALLOWED_NEXT_STATUSES[ticket.status] : []

  return (
    <DashboardLayout>
      <div className="space-y-5">
        <Link
          to="/tickets"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-cd-text-secondary transition-colors hover:text-cd-interactive"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Ticket Queue
        </Link>

        {notice && <AlertBanner variant="success" message={notice} />}
        {error && <AlertBanner variant="error" message={error} />}

        {loading ? (
          <div className="cd-card flex items-center justify-center rounded-xl py-20 text-cd-text-muted">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : !ticket ? (
          <div className="cd-card rounded-xl p-8 text-center text-sm text-cd-text-secondary">
            Ticket not found or you do not have permission to view it.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            {/* Main column: ticket brief + communication thread */}
            <div className="space-y-6 lg:col-span-2">
              <section className="cd-card rounded-xl p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-cd-border-subtle pb-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="cd-tabular rounded-md border border-cd-border bg-cd-surface-elevated px-2 py-0.5 font-mono text-xs font-semibold text-cd-text-secondary">
                        {ticket.ticket_number}
                      </span>
                      <TicketStatusBadge status={ticket.status} />
                      <TicketPriorityBadge priority={ticket.priority} />
                      {ticket.is_sensitive && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-cd-warning-border bg-cd-warning-bg px-2 py-0.5 text-[11px] font-medium text-cd-warning-text">
                          <ShieldAlert className="h-3 w-3" />
                          Confidential
                        </span>
                      )}
                    </div>
                    <h2 className="mt-3 text-lg font-semibold tracking-tight text-cd-text">
                      {ticket.title}
                    </h2>
                  </div>

                  {canClaim && (
                    <button
                      type="button"
                      disabled={claiming}
                      onClick={() => void handleClaim()}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-cd-accent px-4 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:opacity-60"
                    >
                      {claiming ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <UserCheck className="h-4 w-4" />
                      )}
                      Claim Ticket
                    </button>
                  )}
                </div>

                <p className="mt-4 max-w-prose whitespace-pre-wrap text-sm leading-relaxed text-cd-text-secondary">
                  {ticket.description}
                </p>
              </section>

              {/* Communication thread */}
              <section className="cd-card overflow-hidden rounded-xl">
                <div className="flex items-center gap-2 border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <MessageSquare className="h-4 w-4 text-cd-interactive" />
                  <h3 className="text-sm font-semibold text-cd-text">
                    Communication &amp; Staff Notes
                  </h3>
                </div>

                <div className="space-y-3 p-5">
                  {messages.length === 0 ? (
                    <p className="py-6 text-center text-sm text-cd-text-muted">
                      No messages or internal notes yet.
                    </p>
                  ) : (
                    messages.map((msg) => (
                      <div
                        key={msg.id}
                        className={`rounded-xl border p-4 text-sm ${
                          msg.is_internal_note
                            ? 'border-cd-warning-border border-l-4 border-l-cd-accent bg-cd-warning-bg'
                            : 'border-cd-border bg-cd-surface-elevated'
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-cd-text">{msg.sender_role}</span>
                            {msg.is_internal_note ? (
                              <span className="inline-flex items-center gap-1 rounded border border-cd-warning-border bg-cd-surface px-1.5 py-0.5 text-[10px] font-semibold text-cd-warning-text">
                                <Lock className="h-3 w-3" />
                                Internal Note (Staff Only)
                              </span>
                            ) : (
                              <span className="rounded border border-cd-border-subtle bg-cd-brand-soft px-1.5 py-0.5 text-[10px] font-medium text-cd-text">
                                Public Reply
                              </span>
                            )}
                          </div>
                          <span className="cd-tabular text-cd-text-muted">
                            {new Date(msg.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="mt-2 whitespace-pre-wrap leading-relaxed text-cd-text">
                          {msg.body}
                        </p>
                      </div>
                    ))
                  )}
                </div>

                {/* Reply / Note composer */}
                <form
                  onSubmit={handleSendMessage}
                  className="border-t border-cd-border bg-cd-surface-elevated/40 p-5"
                >
                  <div className="mb-3 flex flex-wrap items-center gap-2.5">
                    <div className="inline-flex gap-1 rounded-lg border border-cd-border-subtle bg-cd-surface-muted/60 p-1">
                      <button
                        type="button"
                        onClick={() => setIsInternalNote(false)}
                        className={`rounded-md px-3 py-1 text-xs font-semibold transition-colors ${
                          !isInternalNote
                            ? 'bg-cd-accent text-white'
                            : 'text-cd-text-secondary hover:text-cd-text'
                        }`}
                      >
                        Public Reply
                      </button>
                      <button
                        type="button"
                        onClick={() => setIsInternalNote(true)}
                        className={`inline-flex items-center gap-1 rounded-md px-3 py-1 text-xs font-semibold transition-colors ${
                          isInternalNote
                            ? 'bg-cd-accent text-white'
                            : 'text-cd-text-secondary hover:text-cd-text'
                        }`}
                      >
                        <Lock className="h-3 w-3" />
                        Internal Note
                      </button>
                    </div>
                    <span className="text-xs text-cd-text-muted">
                      {isInternalNote
                        ? 'Visible only to authorized staff and admins.'
                        : 'Visible to the requester.'}
                    </span>
                  </div>

                  <textarea
                    rows={3}
                    value={replyBody}
                    onChange={(e) => setReplyBody(e.target.value)}
                    disabled={sendingMessage}
                    placeholder={
                      isInternalNote
                        ? 'Add an internal staff note…'
                        : 'Write a reply visible to the student…'
                    }
                    className={`block w-full rounded-lg border px-3.5 py-2.5 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:outline-none focus:ring-2 ${
                      isInternalNote
                        ? 'border-cd-warning-border bg-cd-warning-bg focus:border-cd-accent focus:ring-cd-accent/25'
                        : 'border-cd-border bg-cd-surface-elevated focus:border-cd-focus focus:ring-cd-focus/25'
                    }`}
                  />
                  <div className="mt-3 flex justify-end">
                    <button
                      type="submit"
                      disabled={sendingMessage || !replyBody.trim()}
                      className={`inline-flex h-9 items-center gap-1.5 rounded-lg px-4 text-sm font-semibold text-white transition-colors disabled:opacity-50 ${
                        isInternalNote
                          ? 'bg-cd-accent hover:bg-cd-accent-hover'
                          : 'bg-cd-interactive hover:bg-cd-interactive-hover'
                      }`}
                    >
                      {sendingMessage ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Send className="h-4 w-4" />
                      )}
                      {isInternalNote ? 'Save Internal Note' : 'Send Public Reply'}
                    </button>
                  </div>
                </form>
              </section>
            </div>

            {/* Side column: metadata + status update + visual timeline */}
            <div className="space-y-6">
              <section className="cd-card overflow-hidden rounded-xl">
                <div className="border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <h3 className="text-sm font-semibold text-cd-text">Ticket Information</h3>
                </div>
                <dl className="divide-y divide-cd-border-subtle px-5 text-xs">
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Department</dt>
                    <dd className="font-medium text-cd-text">{deptName}</dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Category</dt>
                    <dd className="font-medium text-cd-text">{catName}</dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Requester ID</dt>
                    <dd className="cd-tabular font-mono text-cd-text-secondary">
                      {ticket.requester_id.slice(0, 8)}…
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Assigned Staff</dt>
                    <dd className="font-medium text-cd-text">
                      {ticket.assigned_staff_id
                        ? ticket.assigned_staff_id === user?.id
                          ? 'You'
                          : `${ticket.assigned_staff_id.slice(0, 8)}…`
                        : 'Unassigned'}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Created</dt>
                    <dd className="cd-tabular text-cd-text-secondary">
                      {new Date(ticket.created_at).toLocaleString()}
                    </dd>
                  </div>
                </dl>
              </section>

              {allowedStatuses.length > 0 && (
                <section className="cd-card overflow-hidden rounded-xl">
                  <div className="border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                    <h3 className="text-sm font-semibold text-cd-text">Update Status</h3>
                  </div>
                  <form onSubmit={handleStatusUpdate} className="space-y-3 p-5">
                    <select
                      value={nextStatus}
                      onChange={(e) => setNextStatus(e.target.value as TicketStatus)}
                      aria-label="Next ticket status"
                      className="block h-9 w-full rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-sm text-cd-text focus:border-cd-focus focus:outline-none"
                    >
                      {allowedStatuses.map((s) => (
                        <option key={s} value={s}>
                          {formatStatusText(s)}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      value={statusReason}
                      onChange={(e) => setStatusReason(e.target.value)}
                      placeholder="Optional reason or note"
                      className="block h-9 w-full rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={updatingStatus || !nextStatus}
                      className="flex h-9 w-full items-center justify-center gap-1.5 rounded-lg bg-cd-interactive px-3 text-sm font-semibold text-cd-text-inverse transition-colors hover:bg-cd-interactive-hover disabled:opacity-50"
                    >
                      {updatingStatus && <Loader2 className="h-4 w-4 animate-spin" />}
                      Apply Status
                    </button>
                  </form>
                </section>
              )}

              <section className="cd-card overflow-hidden rounded-xl">
                <div className="flex items-center gap-2 border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <History className="h-4 w-4 text-cd-interactive" />
                  <h3 className="text-sm font-semibold text-cd-text">Lifecycle History</h3>
                </div>
                <div className="p-5">
                  {statusHistory.length === 0 && assignmentHistory.length === 0 ? (
                    <p className="text-xs text-cd-text-muted">No history events recorded.</p>
                  ) : (
                    <ul className="relative space-y-4 before:absolute before:bottom-1 before:left-[5px] before:top-1.5 before:w-px before:bg-cd-border">
                      {statusHistory.map((h) => (
                        <li key={h.id} className="relative pl-5 text-xs">
                          <span className="absolute left-0 top-1 h-2.5 w-2.5 rounded-full border-2 border-cd-interactive bg-cd-surface" />
                          <p className="font-medium text-cd-text">
                            {h.from_status ? `${formatStatusText(h.from_status)} → ` : ''}
                            {formatStatusText(h.to_status)}
                          </p>
                          {h.reason && <p className="mt-0.5 text-cd-text-secondary">{h.reason}</p>}
                          <p className="cd-tabular mt-0.5 text-cd-text-muted">
                            {new Date(h.created_at).toLocaleString()}
                          </p>
                        </li>
                      ))}
                      {assignmentHistory.map((a) => (
                        <li key={a.id} className="relative pl-5 text-xs">
                          <span className="absolute left-0 top-1 h-2.5 w-2.5 rounded-full border-2 border-cd-success-text bg-cd-surface" />
                          <p className="font-medium text-cd-text">Assignment: {a.action}</p>
                          <p className="cd-tabular mt-0.5 text-cd-text-muted">
                            {new Date(a.created_at).toLocaleString()}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
            </div>
          </div>
        )}
      </div>
    </DashboardLayout>
  )
}
