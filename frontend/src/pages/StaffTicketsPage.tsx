import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Inbox,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  UserCheck,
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
import type { Ticket, TicketPriority, TicketStatus } from '../types/ticket'

type QueueTab = 'ALL' | 'UNASSIGNED' | 'MINE'

const STATUS_FILTERS: Array<'ALL' | TicketStatus> = [
  'ALL',
  'OPEN',
  'ASSIGNED',
  'IN_PROGRESS',
  'WAITING_FOR_REQUESTER',
  'RESOLVED',
  'CLOSED',
]

const PRIORITY_FILTERS: Array<'ALL' | TicketPriority> = ['ALL', 'LOW', 'MEDIUM', 'HIGH', 'URGENT']

export function StaffTicketsPage() {
  const { user } = useAuth()
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [departments, setDepartments] = useState<DepartmentSummary[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [claimingId, setClaimingId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [tab, setTab] = useState<QueueTab>('ALL')
  const [statusFilter, setStatusFilter] = useState<'ALL' | TicketStatus>('ALL')
  const [priorityFilter, setPriorityFilter] = useState<'ALL' | TicketPriority>('ALL')
  const [departmentFilter, setDepartmentFilter] = useState<string>('ALL')
  const [fromDate, setFromDate] = useState<string>('')
  const [search, setSearch] = useState('')

  const loadData = useCallback(async (isRefresh = false) => {
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const [list, depts, cats] = await Promise.all([
        ticketService.listTickets(),
        chatService.listDepartments().catch(() => [] as DepartmentSummary[]),
        chatService.listCategories().catch(() => [] as CategorySummary[]),
      ])
      setTickets(list)
      setDepartments(depts)
      setCategories(cats)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load ticket queue.')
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

  const counts = useMemo(() => {
    const unassigned = tickets.filter((t) => t.status === 'OPEN' && !t.assigned_staff_id).length
    const mine = tickets.filter((t) => t.assigned_staff_id === user?.id).length
    const inProgress = tickets.filter((t) => t.status === 'IN_PROGRESS').length
    return { total: tickets.length, unassigned, mine, inProgress }
  }, [tickets, user?.id])

  const filteredTickets = useMemo(() => {
    const q = search.trim().toLowerCase()
    return tickets.filter((t) => {
      if (tab === 'UNASSIGNED' && !(t.status === 'OPEN' && !t.assigned_staff_id)) return false
      if (tab === 'MINE' && t.assigned_staff_id !== user?.id) return false
      if (statusFilter !== 'ALL' && t.status !== statusFilter) return false
      if (priorityFilter !== 'ALL' && t.priority !== priorityFilter) return false
      if (departmentFilter !== 'ALL' && t.department_id !== departmentFilter) return false
      if (fromDate) {
        const createdDate = new Date(t.created_at)
        const minDate = new Date(`${fromDate}T00:00:00`)
        if (createdDate < minDate) return false
      }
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
  }, [tickets, tab, user?.id, statusFilter, priorityFilter, departmentFilter, fromDate, search, catById, deptById])

  const handleClaim = async (ticket: Ticket) => {
    setError(null)
    setNotice(null)
    setClaimingId(ticket.id)
    try {
      const updated = await ticketService.claimTicket(ticket.id)
      setNotice(`Claimed ticket ${updated.ticket_number}.`)
      await loadData(true)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(`Ticket ${ticket.ticket_number} was already claimed or modified. Refreshing queue.`)
        await loadData(true)
      } else {
        setError(err instanceof ApiError ? err.message : 'Unable to claim ticket.')
      }
    } finally {
      setClaimingId(null)
    }
  }

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-semibold text-slate-900">Department Ticket Queue</h2>
            <p className="mt-1 text-sm text-slate-600">
              Review, claim, and manage support tickets visible to your role and department.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadData(true)}
            disabled={refreshing || loading}
            className="inline-flex items-center gap-2 self-start rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 sm:self-auto"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>

        {/* Summary cards */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-sm text-slate-600">
              <span>Visible Tickets</span>
              <Inbox className="h-4 w-4 text-slate-400" />
            </div>
            <p className="mt-2 text-2xl font-semibold text-slate-900">{counts.total}</p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-sm text-slate-600">
              <span>Unassigned</span>
              <Clock className="h-4 w-4 text-sky-500" />
            </div>
            <p className="mt-2 text-2xl font-semibold text-slate-900">{counts.unassigned}</p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-sm text-slate-600">
              <span>Assigned to Me</span>
              <UserCheck className="h-4 w-4 text-indigo-600" />
            </div>
            <p className="mt-2 text-2xl font-semibold text-slate-900">{counts.mine}</p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-sm text-slate-600">
              <span>In Progress</span>
              <CheckCircle2 className="h-4 w-4 text-violet-600" />
            </div>
            <p className="mt-2 text-2xl font-semibold text-slate-900">{counts.inProgress}</p>
          </div>
        </div>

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

        {/* Filter bar */}
        <div className="rounded-xl border border-slate-200 bg-white">
          <div className="flex flex-col gap-3 border-b border-slate-200 p-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap gap-1.5">
              {(
                [
                  { id: 'ALL', label: `All (${counts.total})` },
                  { id: 'UNASSIGNED', label: `Available (${counts.unassigned})` },
                  { id: 'MINE', label: `My Tickets (${counts.mine})` },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                    tab === item.id
                      ? 'bg-indigo-600 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search number, title, category…"
                  aria-label="Search tickets"
                  className="w-full rounded-lg border border-slate-300 bg-white py-1.5 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20 sm:w-64"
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

              <select
                value={priorityFilter}
                onChange={(e) => setPriorityFilter(e.target.value as 'ALL' | TicketPriority)}
                aria-label="Filter by priority"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700"
              >
                {PRIORITY_FILTERS.map((p) => (
                  <option key={p} value={p}>
                    {p === 'ALL' ? 'All priorities' : p}
                  </option>
                ))}
              </select>

              {departments.length > 0 && (
                <select
                  value={departmentFilter}
                  onChange={(e) => setDepartmentFilter(e.target.value)}
                  aria-label="Filter by department"
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700"
                >
                  <option value="ALL">All departments</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              )}

              <input
                type="date"
                value={fromDate}
                onChange={(e) => setFromDate(e.target.value)}
                aria-label="Filter from date"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700"
              />
            </div>
          </div>

          {/* Queue table */}
          {loading ? (
            <div className="flex items-center justify-center py-16 text-slate-400">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : filteredTickets.length === 0 ? (
            <div className="px-6 py-14 text-center">
              <Inbox className="mx-auto h-8 w-8 text-slate-300" />
              <p className="mt-3 text-sm font-medium text-slate-700">No tickets match your view</p>
              <p className="mt-1 text-xs text-slate-500">
                Try adjusting your filters or refresh the queue.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Ticket</th>
                    <th className="px-4 py-3">Category</th>
                    <th className="px-4 py-3">Priority</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Created</th>
                    <th className="px-4 py-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {filteredTickets.map((t) => {
                    const canClaim =
                      user?.role === 'STAFF' && t.status === 'OPEN' && !t.assigned_staff_id
                    return (
                      <tr key={t.id} className="hover:bg-slate-50/70">
                        <td className="px-4 py-3.5">
                          <Link
                            to={`/tickets/${t.id}`}
                            className="font-medium text-slate-900 hover:text-indigo-700"
                          >
                            {t.title}
                          </Link>
                          <div className="mt-0.5 flex items-center gap-2 text-xs text-slate-500">
                            <span>{t.ticket_number}</span>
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
                          {new Date(t.created_at).toLocaleDateString(undefined, {
                            year: 'numeric',
                            month: 'short',
                            day: 'numeric',
                          })}
                        </td>
                        <td className="px-4 py-3.5 text-right whitespace-nowrap">
                          <div className="inline-flex items-center gap-2">
                            {canClaim && (
                              <button
                                type="button"
                                disabled={claimingId !== null}
                                onClick={() => void handleClaim(t)}
                                className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                              >
                                {claimingId === t.id && (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                )}
                                Claim
                              </button>
                            )}
                            <Link
                              to={`/tickets/${t.id}`}
                              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Open
                            </Link>
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </DashboardLayout>
  )
}
