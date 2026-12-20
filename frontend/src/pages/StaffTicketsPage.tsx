import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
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
import { PageHeader } from '../components/ui/PageHeader'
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
        <PageHeader
          title="Department Ticket Queue"
          description="Review, claim, and manage support tickets visible to your role and department."
          actions={
            <button
              type="button"
              onClick={() => void loadData(true)}
              disabled={refreshing || loading}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          }
        />

        {/* Existing 4 summary cards */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
            <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
              <span>Visible Tickets</span>
              <Inbox className="h-4 w-4 text-cd-text-muted" />
            </div>
            <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
              {counts.total}
            </p>
          </div>
          <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
            <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
              <span>Unassigned</span>
              <Clock className="h-4 w-4 text-cd-info-text" />
            </div>
            <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
              {counts.unassigned}
            </p>
          </div>
          <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
            <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
              <span>Assigned to Me</span>
              <UserCheck className="h-4 w-4 text-cd-interactive" />
            </div>
            <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
              {counts.mine}
            </p>
          </div>
          <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
            <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
              <span>In Progress</span>
              <CheckCircle2 className="h-4 w-4 text-cd-interactive" />
            </div>
            <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
              {counts.inProgress}
            </p>
          </div>
        </div>

        {notice && <AlertBanner variant="success" message={notice} />}
        {error && <AlertBanner variant="error" message={error} />}

        {/* Filter bar + Dense Queue Table */}
        <div className="cd-card overflow-hidden rounded-xl">
          <div className="flex flex-col gap-3 border-b border-cd-border bg-cd-surface-elevated/50 p-4 xl:flex-row xl:items-center xl:justify-between">
            <div className="inline-flex shrink-0 flex-nowrap gap-1 self-start rounded-lg border border-cd-border-subtle bg-cd-surface-muted/60 p-1">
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
                  className={`cd-tabular whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                    tab === item.id
                      ? 'bg-cd-accent text-white shadow-xs'
                      : 'text-cd-text-secondary hover:text-cd-text'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[200px] flex-1 sm:flex-initial">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-cd-text-muted" />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search number, title, category…"
                  aria-label="Search tickets"
                  className="h-9 w-full rounded-lg border border-cd-border bg-cd-surface-elevated pl-9 pr-3 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25 sm:w-52"
                />
              </div>

              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as 'ALL' | TicketStatus)}
                aria-label="Filter by status"
                className="h-9 rounded-lg border border-cd-border bg-cd-surface-elevated px-2.5 text-xs font-medium text-cd-text-secondary focus:border-cd-focus focus:outline-none"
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
                className="h-9 rounded-lg border border-cd-border bg-cd-surface-elevated px-2.5 text-xs font-medium text-cd-text-secondary focus:border-cd-focus focus:outline-none"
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
                  className="h-9 rounded-lg border border-cd-border bg-cd-surface-elevated px-2.5 text-xs font-medium text-cd-text-secondary focus:border-cd-focus focus:outline-none"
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
                className="h-9 rounded-lg border border-cd-border bg-cd-surface-elevated px-2.5 text-xs font-medium text-cd-text-secondary focus:border-cd-focus focus:outline-none"
              />
            </div>
          </div>

          {loading ? (
            <div className="flex items-center justify-center py-16 text-cd-text-muted">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : filteredTickets.length === 0 ? (
            <div className="px-6 py-14 text-center">
              <Inbox className="mx-auto h-8 w-8 text-cd-border" />
              <p className="mt-3 text-sm font-medium text-cd-text-secondary">
                No tickets match your view
              </p>
              <p className="mt-1 text-xs text-cd-text-muted">
                Try adjusting your filters or refresh the queue.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[780px] divide-y divide-cd-border text-left text-sm">
                <thead className="bg-cd-surface-elevated text-[11px] font-semibold uppercase tracking-wider text-cd-text-muted">
                  <tr>
                    <th className="px-5 py-3">Ticket</th>
                    <th className="px-4 py-3">Category</th>
                    <th className="px-4 py-3">Priority</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Created</th>
                    <th className="px-5 py-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-cd-border-subtle bg-cd-surface">
                  {filteredTickets.map((t) => {
                    const canClaim =
                      user?.role === 'STAFF' && t.status === 'OPEN' && !t.assigned_staff_id
                    return (
                      <tr key={t.id} className="transition-colors hover:bg-cd-surface-muted/45">
                        <td className="px-5 py-3.5">
                          <Link
                            to={`/tickets/${t.id}`}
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
                          {new Date(t.created_at).toLocaleDateString(undefined, {
                            year: 'numeric',
                            month: 'short',
                            day: 'numeric',
                          })}
                        </td>
                        <td className="px-5 py-3.5 text-right whitespace-nowrap">
                          <div className="inline-flex items-center gap-2">
                            {canClaim && (
                              <button
                                type="button"
                                disabled={claimingId !== null}
                                onClick={() => void handleClaim(t)}
                                className="inline-flex h-8 items-center gap-1 rounded-lg bg-cd-accent px-3 text-xs font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:opacity-60"
                              >
                                {claimingId === t.id && (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                )}
                                Claim
                              </button>
                            )}
                            <Link
                              to={`/tickets/${t.id}`}
                              className="inline-flex h-8 items-center rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-xs font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted"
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
