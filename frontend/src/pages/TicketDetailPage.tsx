import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  History,
  Loader2,
  Lock,
  MessageSquare,
  Send,
  ShieldAlert,
  UserCheck,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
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
          className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-indigo-700"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Ticket Queue
        </Link>

        {notice && (
          <div
            role="status"
            className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <div className="flex items-center justify-center rounded-xl border border-slate-200 bg-white py-20 text-slate-400">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : !ticket ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600">
            Ticket not found or you do not have permission to view it.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            {/* Main column: details + thread */}
            <div className="space-y-6 lg:col-span-2">
              <section className="rounded-xl border border-slate-200 bg-white p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-medium text-slate-500">
                        {ticket.ticket_number}
                      </span>
                      <TicketStatusBadge status={ticket.status} />
                      <TicketPriorityBadge priority={ticket.priority} />
                      {ticket.is_sensitive && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                          <ShieldAlert className="h-3 w-3" />
                          Confidential
                        </span>
                      )}
                    </div>
                    <h2 className="mt-2 text-lg font-semibold text-slate-900">{ticket.title}</h2>
                  </div>

                  {canClaim && (
                    <button
                      type="button"
                      disabled={claiming}
                      onClick={() => void handleClaim()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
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

                <p className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                  {ticket.description}
                </p>
              </section>

              {/* Communication thread */}
              <section className="rounded-xl border border-slate-200 bg-white">
                <div className="flex items-center gap-2 border-b border-slate-200 px-5 py-3.5">
                  <MessageSquare className="h-4 w-4 text-slate-500" />
                  <h3 className="text-sm font-semibold text-slate-900">
                    Communication &amp; Staff Notes
                  </h3>
                </div>

                <div className="space-y-3 p-5">
                  {messages.length === 0 ? (
                    <p className="py-6 text-center text-sm text-slate-500">
                      No messages or internal notes yet.
                    </p>
                  ) : (
                    messages.map((msg) => (
                      <div
                        key={msg.id}
                        className={`rounded-xl border p-4 text-sm ${
                          msg.is_internal_note
                            ? 'border-amber-200 bg-amber-50/70'
                            : 'border-slate-200 bg-slate-50'
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-slate-800">{msg.sender_role}</span>
                            {msg.is_internal_note ? (
                              <span className="inline-flex items-center gap-1 rounded bg-amber-200/70 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                                <Lock className="h-3 w-3" />
                                Internal Note (Staff Only)
                              </span>
                            ) : (
                              <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-medium text-indigo-800">
                                Public Reply
                              </span>
                            )}
                          </div>
                          <span className="text-slate-500">
                            {new Date(msg.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="mt-2 whitespace-pre-wrap text-slate-800">{msg.body}</p>
                      </div>
                    ))
                  )}
                </div>

                {/* Reply / Note composer */}
                <form onSubmit={handleSendMessage} className="border-t border-slate-200 p-5">
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setIsInternalNote(false)}
                      className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                        !isInternalNote
                          ? 'bg-indigo-600 text-white'
                          : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                      }`}
                    >
                      Public Reply
                    </button>
                    <button
                      type="button"
                      onClick={() => setIsInternalNote(true)}
                      className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                        isInternalNote
                          ? 'bg-amber-600 text-white'
                          : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                      }`}
                    >
                      <Lock className="h-3 w-3" />
                      Internal Note
                    </button>
                    <span className="text-xs text-slate-500">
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
                    className={`block w-full rounded-lg border px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 ${
                      isInternalNote
                        ? 'border-amber-300 bg-amber-50/40 focus:border-amber-600 focus:ring-amber-600/20'
                        : 'border-slate-300 bg-white focus:border-indigo-600 focus:ring-indigo-600/20'
                    }`}
                  />
                  <div className="mt-3 flex justify-end">
                    <button
                      type="submit"
                      disabled={sendingMessage || !replyBody.trim()}
                      className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-50 ${
                        isInternalNote
                          ? 'bg-amber-600 hover:bg-amber-700'
                          : 'bg-indigo-600 hover:bg-indigo-700'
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

            {/* Side column: metadata + status update + history */}
            <div className="space-y-6">
              <section className="rounded-xl border border-slate-200 bg-white p-5">
                <h3 className="text-sm font-semibold text-slate-900">Ticket Information</h3>
                <dl className="mt-3 space-y-2.5 text-xs">
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Department</dt>
                    <dd className="font-medium text-slate-800">{deptName}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Category</dt>
                    <dd className="font-medium text-slate-800">{catName}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Requester ID</dt>
                    <dd className="font-mono text-slate-700">
                      {ticket.requester_id.slice(0, 8)}…
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Assigned Staff</dt>
                    <dd className="font-medium text-slate-800">
                      {ticket.assigned_staff_id
                        ? ticket.assigned_staff_id === user?.id
                          ? 'You'
                          : `${ticket.assigned_staff_id.slice(0, 8)}…`
                        : 'Unassigned'}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Created</dt>
                    <dd className="text-slate-700">
                      {new Date(ticket.created_at).toLocaleString()}
                    </dd>
                  </div>
                </dl>
              </section>

              {allowedStatuses.length > 0 && (
                <section className="rounded-xl border border-slate-200 bg-white p-5">
                  <h3 className="text-sm font-semibold text-slate-900">Update Status</h3>
                  <form onSubmit={handleStatusUpdate} className="mt-3 space-y-3">
                    <select
                      value={nextStatus}
                      onChange={(e) => setNextStatus(e.target.value as TicketStatus)}
                      aria-label="Next ticket status"
                      className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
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
                      className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400"
                    />
                    <button
                      type="submit"
                      disabled={updatingStatus || !nextStatus}
                      className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      {updatingStatus && <Loader2 className="h-4 w-4 animate-spin" />}
                      Apply Status
                    </button>
                  </form>
                </section>
              )}

              <section className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center gap-2">
                  <History className="h-4 w-4 text-slate-500" />
                  <h3 className="text-sm font-semibold text-slate-900">Lifecycle History</h3>
                </div>
                {statusHistory.length === 0 && assignmentHistory.length === 0 ? (
                  <p className="mt-3 text-xs text-slate-500">No history events recorded.</p>
                ) : (
                  <ul className="mt-3 space-y-2.5 text-xs">
                    {statusHistory.map((h) => (
                      <li key={h.id} className="border-l-2 border-indigo-200 pl-3">
                        <p className="font-medium text-slate-800">
                          {h.from_status ? `${formatStatusText(h.from_status)} → ` : ''}
                          {formatStatusText(h.to_status)}
                        </p>
                        {h.reason && <p className="text-slate-600">{h.reason}</p>}
                        <p className="text-slate-400">{new Date(h.created_at).toLocaleString()}</p>
                      </li>
                    ))}
                    {assignmentHistory.map((a) => (
                      <li key={a.id} className="border-l-2 border-emerald-200 pl-3">
                        <p className="font-medium text-slate-800">Assignment: {a.action}</p>
                        <p className="text-slate-400">{new Date(a.created_at).toLocaleString()}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          </div>
        )}
      </div>
    </DashboardLayout>
  )
}
