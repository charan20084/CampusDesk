import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Inbox,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  ShieldAlert,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { PageHeader } from '../components/ui/PageHeader'
import { AlertBanner } from '../components/ui/AlertBanner'
import {
  TicketPriorityBadge,
  TicketStatusBadge,
  formatStatusText,
} from '../components/TicketBadges'
import { ticketService } from '../services/ticketService'
import { chatService } from '../services/chatService'
import { ApiError } from '../services/apiClient'
import type { CategorySummary, DepartmentSummary } from '../types/chat'
import type { Ticket, TicketStatus } from '../types/ticket'

const STATUS_FILTERS: Array<'ALL' | TicketStatus> = [
  'ALL',
  'OPEN',
  'ASSIGNED',
  'IN_PROGRESS',
  'WAITING_FOR_REQUESTER',
  'RESOLVED',
  'CLOSED',
]

export function MyTicketsPage() {
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [departments, setDepartments] = useState<DepartmentSummary[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [statusFilter, setStatusFilter] = useState<'ALL' | TicketStatus>('ALL')
  const [search, setSearch] = useState('')

  const loadData = useCallback(async (isRefresh = false) => {
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const [tList, dList, cList] = await Promise.all([
        ticketService.listTickets(),
        chatService.listDepartments().catch(() => [] as DepartmentSummary[]),
        chatService.listCategories().catch(() => [] as CategorySummary[]),
      ])
      setTickets(tList)
      setDepartments(dList)
      setCategories(cList)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load your tickets.')
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    void loadData(false)
  }, [loadData])

  const deptById = useMemo(
    () => new Map(departments.map((d) => [d.id, d.name])),
    [departments],
  )
  const catById = useMemo(
    () => new Map(categories.map((c) => [c.id, c.name])),
    [categories],
  )

  const filteredTickets = useMemo(() => {
    const q = search.trim().toLowerCase()
    return tickets.filter((t) => {
      if (statusFilter !== 'ALL' && t.status !== statusFilter) return false
      if (q) {
        const hay = [
          t.ticket_number,
          t.title,
          catById.get(t.category_id) ?? '',
          deptById.get(t.department_id) ?? '',
        ]
          .join(' ')
          .toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [tickets, statusFilter, search, catById, deptById])

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <PageHeader
          title="My Tickets"
          description="Track your submitted support requests and view public updates from campus staff."
          actions={
            <>
              <Link
                to="/assistant"
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-cd-accent px-3.5 text-sm font-medium text-white transition-colors hover:bg-cd-accent-hover"
              >
                <MessageSquare className="h-4 w-4" />
                Ask Assistant
              </Link>
              <button
                type="button"
                onClick={() => void loadData(true)}
                disabled={loading || refreshing}
                className="inline-flex h-9 items-center gap-2 rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted disabled:opacity-60"
              >
                <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
                Refresh
              </button>
            </>
          }
        />

        {error && <AlertBanner variant="error" message={error} />}

        <div className="cd-card overflow-hidden rounded-xl">
          <div className="flex flex-col gap-3 border-b border-cd-border bg-cd-surface-elevated/50 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="relative flex-1 sm:max-w-xs">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-cd-text-muted" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search reference or subject…"
                aria-label="Search my tickets"
                className="h-9 w-full rounded-lg border border-cd-border bg-cd-surface-elevated pl-9 pr-3 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25"
              />
            </div>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'ALL' | TicketStatus)}
              aria-label="Filter by status"
              className="h-9 rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-xs font-medium text-cd-text-secondary focus:border-cd-focus focus:outline-none"
            >
              {STATUS_FILTERS.map((s) => (
                <option key={s} value={s}>
                  {s === 'ALL' ? 'All statuses' : formatStatusText(s)}
                </option>
              ))}
            </select>
          </div>

          {loading ? (
            <div className="flex items-center justify-center py-16 text-cd-text-muted">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : filteredTickets.length === 0 ? (
            <div className="px-6 py-14 text-center">
              <Inbox className="mx-auto h-8 w-8 text-cd-border" />
              <p className="mt-3 text-sm font-medium text-cd-text-secondary">No tickets found</p>
              <p className="mt-1 text-xs text-cd-text-muted">
                {tickets.length === 0
                  ? 'Need help? Start a chat with the AI Assistant to get answers or create a ticket.'
                  : 'Try clearing your search or status filter.'}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] divide-y divide-cd-border text-left text-sm">
                <thead className="bg-cd-surface-elevated text-[11px] font-semibold uppercase tracking-wider text-cd-text-muted">
                  <tr>
                    <th className="px-5 py-3">Subject</th>
                    <th className="px-4 py-3">Category</th>
                    <th className="px-4 py-3">Priority</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Created</th>
                    <th className="px-4 py-3">Updated</th>
                    <th className="px-5 py-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-cd-border-subtle bg-cd-surface">
                  {filteredTickets.map((t) => (
                    <tr key={t.id} className="transition-colors hover:bg-cd-surface-muted/45">
                      <td className="px-5 py-3.5">
                        <Link
                          to={`/my-tickets/${t.id}`}
                          className="font-medium text-cd-text hover:text-cd-interactive"
                        >
                          {t.title}
                        </Link>
                        <div className="mt-0.5 flex items-center gap-2 text-xs text-cd-text-muted">
                          <span className="cd-tabular font-mono">{t.ticket_number}</span>
                          {t.is_sensitive && (
                            <span className="inline-flex items-center gap-1 rounded bg-cd-warning-bg px-1.5 py-0.5 text-[10px] font-medium text-cd-warning-text">
                              <ShieldAlert className="h-3 w-3" />
                              Confidential
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-xs">
                        <p className="font-medium text-cd-text-secondary">
                          {catById.get(t.category_id) ?? 'Category'}
                        </p>
                        <p className="text-cd-text-muted">
                          {deptById.get(t.department_id) ?? 'Department'}
                        </p>
                      </td>
                      <td className="px-4 py-3.5">
                        <TicketPriorityBadge priority={t.priority} />
                      </td>
                      <td className="px-4 py-3.5">
                        <TicketStatusBadge status={t.status} />
                      </td>
                      <td className="cd-tabular px-4 py-3.5 text-xs text-cd-text-muted whitespace-nowrap">
                        {new Date(t.created_at).toLocaleDateString()}
                      </td>
                      <td className="cd-tabular px-4 py-3.5 text-xs text-cd-text-muted whitespace-nowrap">
                        {new Date(t.updated_at).toLocaleDateString()}
                      </td>
                      <td className="px-5 py-3.5 text-right">
                        <Link
                          to={`/my-tickets/${t.id}`}
                          className="inline-flex h-8 items-center rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-xs font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted"
                        >
                          View
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </DashboardLayout>
  )
}
