import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  Inbox,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  ShieldAlert,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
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
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-semibold text-slate-900">My Tickets</h2>
            <p className="mt-1 text-sm text-slate-600">
              Track your submitted support requests and view public updates from campus staff.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link
              to="/assistant"
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-indigo-700"
            >
              <MessageSquare className="h-4 w-4" />
              Ask Assistant
            </Link>
            <button
              type="button"
              onClick={() => void loadData(true)}
              disabled={loading || refreshing}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="rounded-xl border border-slate-200 bg-white">
          <div className="flex flex-col gap-3 border-b border-slate-200 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="relative flex-1 sm:max-w-xs">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search reference or subject…"
                aria-label="Search my tickets"
                className="w-full rounded-lg border border-slate-300 bg-white py-1.5 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20"
              />
            </div>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'ALL' | TicketStatus)}
              aria-label="Filter by status"
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700"
            >
              {STATUS_FILTERS.map((s) => (
                <option key={s} value={s}>
                  {s === 'ALL' ? 'All statuses' : formatStatusText(s)}
                </option>
              ))}
            </select>
          </div>

          {loading ? (
            <div className="flex items-center justify-center py-16 text-slate-400">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : filteredTickets.length === 0 ? (
            <div className="px-6 py-14 text-center">
              <Inbox className="mx-auto h-8 w-8 text-slate-300" />
              <p className="mt-3 text-sm font-medium text-slate-700">No tickets found</p>
              <p className="mt-1 text-xs text-slate-500">
                {tickets.length === 0
                  ? 'Need help? Start a chat with the AI Assistant to get answers or create a ticket.'
                  : 'Try clearing your search or status filter.'}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[740px] divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Subject</th>
                    <th className="px-4 py-3">Category</th>
                    <th className="px-4 py-3">Priority</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Created</th>
                    <th className="px-4 py-3">Updated</th>
                    <th className="px-4 py-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {filteredTickets.map((t) => (
                    <tr key={t.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3.5">
                        <Link
                          to={`/my-tickets/${t.id}`}
                          className="font-medium text-slate-900 hover:text-indigo-700"
                        >
                          {t.title}
                        </Link>
                        <div className="mt-0.5 flex items-center gap-2 text-xs text-slate-500">
                          <span className="font-mono">{t.ticket_number}</span>
                          {t.is_sensitive && (
                            <span className="inline-flex items-center gap-1 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                              <ShieldAlert className="h-3 w-3" />
                              Confidential
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-xs text-slate-600">
                        <p className="font-medium text-slate-700">
                          {catById.get(t.category_id) ?? 'Category'}
                        </p>
                        <p className="text-slate-400">
                          {deptById.get(t.department_id) ?? 'Department'}
                        </p>
                      </td>
                      <td className="px-4 py-3.5">
                        <TicketPriorityBadge priority={t.priority} />
                      </td>
                      <td className="px-4 py-3.5">
                        <TicketStatusBadge status={t.status} />
                      </td>
                      <td className="px-4 py-3.5 text-xs text-slate-500 whitespace-nowrap">
                        {new Date(t.created_at).toLocaleDateString()}
                      </td>
                      <td className="px-4 py-3.5 text-xs text-slate-500 whitespace-nowrap">
                        {new Date(t.updated_at).toLocaleDateString()}
                      </td>
                      <td className="px-4 py-3.5 text-right">
                        <Link
                          to={`/my-tickets/${t.id}`}
                          className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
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
