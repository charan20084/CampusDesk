import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  History,
  Loader2,
  MessageSquare,
  Send,
  ShieldAlert,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { AlertBanner } from '../components/ui/AlertBanner'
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
          className="inline-flex items-center gap-1.5 text-sm font-medium text-cd-text-secondary transition-colors hover:text-cd-interactive"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to My Tickets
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
            {/* Main column: ticket brief + public conversation */}
            <div className="space-y-6 lg:col-span-2">
              <section className="cd-card rounded-xl p-6">
                <div className="flex flex-wrap items-center gap-2 border-b border-cd-border-subtle pb-4">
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
                <h2 className="mt-4 text-lg font-semibold tracking-tight text-cd-text">
                  {ticket.title}
                </h2>
                <p className="mt-2.5 max-w-prose whitespace-pre-wrap text-sm leading-relaxed text-cd-text-secondary">
                  {ticket.description}
                </p>
              </section>

              <section className="cd-card overflow-hidden rounded-xl">
                <div className="flex items-center gap-2 border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <MessageSquare className="h-4 w-4 text-cd-interactive" />
                  <h3 className="text-sm font-semibold text-cd-text">Conversation</h3>
                </div>

                <div className="space-y-3 p-5">
                  {messages.length === 0 ? (
                    <p className="py-6 text-center text-sm text-cd-text-muted">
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
                              ? 'border-cd-interactive/40 bg-cd-interactive-soft'
                              : 'border-cd-border bg-cd-surface-elevated'
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                            <span className="font-semibold text-cd-text">
                              {isMine ? 'You' : `${msg.sender_role} Support`}
                            </span>
                            <span className="cd-tabular text-cd-text-muted">
                              {new Date(msg.created_at).toLocaleString()}
                            </span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap leading-relaxed text-cd-text">
                            {msg.body}
                          </p>
                        </div>
                      )
                    })
                  )}
                </div>

                <form
                  onSubmit={handleSendReply}
                  className="border-t border-cd-border bg-cd-surface-elevated/40 p-5"
                >
                  <label
                    htmlFor="my-ticket-reply"
                    className="mb-1.5 block text-xs font-semibold text-cd-text-secondary"
                  >
                    Add a reply
                  </label>
                  <textarea
                    id="my-ticket-reply"
                    rows={3}
                    value={replyBody}
                    onChange={(e) => setReplyBody(e.target.value)}
                    disabled={sending}
                    placeholder="Write a message for the support team…"
                    className="block w-full rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 py-2.5 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25 disabled:bg-cd-surface-muted"
                  />
                  <div className="mt-3 flex justify-end">
                    <button
                      type="submit"
                      disabled={sending || !replyBody.trim()}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-cd-accent px-4 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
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

            {/* Side column: metadata + timeline */}
            <div className="space-y-6">
              <section className="cd-card overflow-hidden rounded-xl">
                <div className="border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <h3 className="text-sm font-semibold text-cd-text">Ticket Details</h3>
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
                    <dt className="text-cd-text-muted">Assignment</dt>
                    <dd className="font-medium text-cd-text">
                      {ticket.assigned_staff_id ? 'Assigned to staff' : 'Awaiting assignment'}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Submitted</dt>
                    <dd className="cd-tabular text-cd-text-secondary">
                      {new Date(ticket.created_at).toLocaleString()}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2 py-3">
                    <dt className="text-cd-text-muted">Last Updated</dt>
                    <dd className="cd-tabular text-cd-text-secondary">
                      {new Date(ticket.updated_at).toLocaleString()}
                    </dd>
                  </div>
                </dl>
              </section>

              <section className="cd-card overflow-hidden rounded-xl">
                <div className="flex items-center gap-2 border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <History className="h-4 w-4 text-cd-interactive" />
                  <h3 className="text-sm font-semibold text-cd-text">Status History</h3>
                </div>
                <div className="p-5">
                  {statusHistory.length === 0 ? (
                    <p className="text-xs text-cd-text-muted">No status updates yet.</p>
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
