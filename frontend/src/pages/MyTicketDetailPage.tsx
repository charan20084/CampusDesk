import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  History,
  Loader2,
  MessageSquare,
  Send,
  ShieldAlert,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import {
  TicketPriorityBadge,
  TicketStatusBadge,
  formatStatusText,
} from '../components/TicketBadges'
import { useAuth } from '../auth/AuthContext'
import { ticketService } from '../services/ticketService'
import { chatService } from '../services/chatService'
import { ApiError } from '../services/apiClient'
import type { CategorySummary, DepartmentSummary } from '../types/chat'
import type { Ticket, TicketMessage, TicketStatusHistoryItem } from '../types/ticket'

export function MyTicketDetailPage() {
  const { ticketId } = useParams<{ ticketId: string }>()
  const { user } = useAuth()

  const [ticket, setTicket] = useState<Ticket | null>(null)
  const [messages, setMessages] = useState<TicketMessage[]>([])
  const [statusHistory, setStatusHistory] = useState<TicketStatusHistoryItem[]>([])
  const [departments, setDepartments] = useState<DepartmentSummary[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [replyBody, setReplyBody] = useState('')
  const [sending, setSending] = useState(false)
  const submittingRef = useRef(false)

  const loadAll = useCallback(async () => {
    if (!ticketId) return
    setLoading(true)
    setError(null)
    try {
      const [t, msgs, sHist, dList, cList] = await Promise.all([
        ticketService.getTicket(ticketId),
        ticketService.listMessages(ticketId),
        ticketService.getStatusHistory(ticketId),
        chatService.listDepartments().catch(() => [] as DepartmentSummary[]),
        chatService.listCategories().catch(() => [] as CategorySummary[]),
      ])
      setTicket(t)
      // Backend already strips internal notes for non-staff; enforce defensively as well
      setMessages(msgs.filter((m) => !m.is_internal_note))
      setStatusHistory(sHist)
      setDepartments(dList)
      setCategories(cList)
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

  const handleSendReply = async (e: FormEvent) => {
    e.preventDefault()
    const body = replyBody.trim()
    if (!ticket || !body || submittingRef.current) return

    submittingRef.current = true
    setSending(true)
    setError(null)
    setNotice(null)
    try {
      const msg = await ticketService.addMessage(ticket.id, body, false)
      setMessages((prev) => [...prev, msg])
      setReplyBody('')
      setNotice('Your reply has been sent.')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to send your reply.')
    } finally {
      setSending(false)
      submittingRef.current = false
    }
  }

  return (
    <DashboardLayout>
      <div className="space-y-5">
        <Link
          to="/my-tickets"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-indigo-700"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to My Tickets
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
            {/* Main column: ticket details + public replies */}
            <div className="space-y-6 lg:col-span-2">
              <section className="rounded-xl border border-slate-200 bg-white p-6">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs font-medium text-slate-500">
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
                <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                  {ticket.description}
                </p>
              </section>

              <section className="rounded-xl border border-slate-200 bg-white">
                <div className="flex items-center gap-2 border-b border-slate-200 px-5 py-3.5">
                  <MessageSquare className="h-4 w-4 text-slate-500" />
                  <h3 className="text-sm font-semibold text-slate-900">Conversation</h3>
                </div>

                <div className="space-y-3 p-5">
                  {messages.length === 0 ? (
                    <p className="py-6 text-center text-sm text-slate-500">
                      No replies yet. Add a message below if you have extra details to share.
                    </p>
                  ) : (
                    messages.map((msg) => {
                      const isMine = msg.sender_id === user?.id
                      return (
                        <div
                          key={msg.id}
                          className={`rounded-xl border p-4 text-sm ${
                            isMine
                              ? 'border-indigo-200 bg-indigo-50/50'
                              : 'border-slate-200 bg-slate-50'
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                            <span className="font-semibold text-slate-800">
                              {isMine ? 'You' : `${msg.sender_role} Support`}
                            </span>
                            <span className="text-slate-500">
                              {new Date(msg.created_at).toLocaleString()}
                            </span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap text-slate-800">{msg.body}</p>
                        </div>
                      )
                    })
                  )}
                </div>

                <form onSubmit={handleSendReply} className="border-t border-slate-200 p-5">
                  <label htmlFor="my-ticket-reply" className="mb-1.5 block text-xs font-medium text-slate-600">
                    Add a reply
                  </label>
                  <textarea
                    id="my-ticket-reply"
                    rows={3}
                    value={replyBody}
                    onChange={(e) => setReplyBody(e.target.value)}
                    disabled={sending}
                    placeholder="Write a message for the support team…"
                    className="block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20 disabled:bg-slate-100"
                  />
                  <div className="mt-3 flex justify-end">
                    <button
                      type="submit"
                      disabled={sending || !replyBody.trim()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {sending ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Send className="h-4 w-4" />
                      )}
                      Send Reply
                    </button>
                  </div>
                </form>
              </section>
            </div>

            {/* Side column: metadata + status timeline */}
            <div className="space-y-6">
              <section className="rounded-xl border border-slate-200 bg-white p-5">
                <h3 className="text-sm font-semibold text-slate-900">Ticket Details</h3>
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
                    <dt className="text-slate-500">Assignment</dt>
                    <dd className="font-medium text-slate-800">
                      {ticket.assigned_staff_id ? 'Assigned to staff' : 'Awaiting assignment'}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Submitted</dt>
                    <dd className="text-slate-700">
                      {new Date(ticket.created_at).toLocaleString()}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Last Updated</dt>
                    <dd className="text-slate-700">
                      {new Date(ticket.updated_at).toLocaleString()}
                    </dd>
                  </div>
                </dl>
              </section>

              <section className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center gap-2">
                  <History className="h-4 w-4 text-slate-500" />
                  <h3 className="text-sm font-semibold text-slate-900">Status History</h3>
                </div>
                {statusHistory.length === 0 ? (
                  <p className="mt-3 text-xs text-slate-500">No status updates yet.</p>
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
