import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  Clock,
  Inbox,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Ticket as TicketIcon,
  Users,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { PageHeader } from '../components/ui/PageHeader'
import { AlertBanner } from '../components/ui/AlertBanner'
import { TicketPriorityBadge, TicketStatusBadge } from '../components/TicketBadges'
import { ticketService } from '../services/ticketService'
import { adminService } from '../services/adminService'
import { ApiError } from '../services/apiClient'
import type { Ticket } from '../types/ticket'
import type { DepartmentDetail } from '../types/admin'
import type { User } from '../types/auth'

export function AdminDashboardPage() {
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [departments, setDepartments] = useState<DepartmentDetail[]>([])
  const [users, setUsers] = useState<User[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadData = useCallback(async (isRefresh = false) => {
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const [tList, dList, uList] = await Promise.all([
        ticketService.listTickets(),
        adminService.listDepartments(false),
        adminService.listUsers(),
      ])
      setTickets(tList)
      setDepartments(dList)
      setUsers(uList)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load platform overview.')
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    void loadData(false)
  }, [loadData])

  const stats = useMemo(() => {
    const total = tickets.length
    const open = tickets.filter((t) => t.status === 'OPEN').length
    const inProgress = tickets.filter(
      (t) =>
        t.status === 'ASSIGNED' ||
        t.status === 'IN_PROGRESS' ||
        t.status === 'WAITING_FOR_REQUESTER',
    ).length
    const resolvedClosed = tickets.filter(
      (t) => t.status === 'RESOLVED' || t.status === 'CLOSED',
    ).length
    return { total, open, inProgress, resolvedClosed }
  }, [tickets])

  const deptById = useMemo(
    () => new Map(departments.map((d) => [d.id, d.name])),
    [departments],
  )

  const departmentDistribution = useMemo(() => {
    const counts = new Map<string, number>()
    for (const d of departments) counts.set(d.id, 0)
    for (const t of tickets) {
      counts.set(t.department_id, (counts.get(t.department_id) ?? 0) + 1)
    }
    return Array.from(counts.entries())
      .map(([id, count]) => ({ id, name: deptById.get(id) ?? 'Unknown', count }))
      .sort((a, b) => b.count - a.count)
  }, [departments, tickets, deptById])

  const maxDeptCount = Math.max(1, ...departmentDistribution.map((d) => d.count))

  const recentTickets = useMemo(
    () =>
      [...tickets]
        .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
        .slice(0, 8),
    [tickets],
  )

  const roleCounts = useMemo(() => {
    const map = { STUDENT: 0, FACULTY: 0, STAFF: 0, ADMIN: 0 }
    for (const u of users) map[u.role] += 1
    return map
  }, [users])

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <PageHeader
          title="Admin Platform Overview"
          description="Live operational summary across tickets, departments, and user accounts."
          actions={
            <button
              type="button"
              onClick={() => void loadData(true)}
              disabled={loading || refreshing}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          }
        />

        {error && <AlertBanner variant="error" message={error} />}

        {loading ? (
          <div className="cd-card flex items-center justify-center rounded-xl py-20 text-cd-text-muted">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : (
          <>
            {/* Existing 4 Ticket KPI cards */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
                <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
                  <span>Total Tickets</span>
                  <TicketIcon className="h-4 w-4 text-cd-text-muted" />
                </div>
                <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
                  {stats.total}
                </p>
              </div>
              <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
                <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
                  <span>Open</span>
                  <Inbox className="h-4 w-4 text-cd-info-text" />
                </div>
                <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
                  {stats.open}
                </p>
              </div>
              <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
                <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
                  <span>In Progress</span>
                  <Clock className="h-4 w-4 text-cd-interactive" />
                </div>
                <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
                  {stats.inProgress}
                </p>
              </div>
              <div className="cd-card-interactive rounded-xl border border-cd-border bg-cd-surface p-5">
                <div className="flex items-center justify-between text-xs font-medium text-cd-text-muted">
                  <span>Resolved / Closed</span>
                  <CheckCircle2 className="h-4 w-4 text-cd-success-text" />
                </div>
                <p className="cd-tabular mt-2 text-2xl font-semibold tracking-tight text-cd-text">
                  {stats.resolvedClosed}
                </p>
              </div>
            </div>

            {/* Existing 3 Shortcuts */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <Link
                to="/tickets"
                className="cd-card-interactive group rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Global Ticket Queue
                  </span>
                  <TicketIcon className="h-4 w-4 text-cd-interactive" />
                </div>
                <p className="mt-2.5 flex items-center gap-1.5 text-base font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  Manage Tickets
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
                <p className="mt-1 text-xs text-cd-text-muted">Filter across departments &amp; statuses</p>
              </Link>

              <Link
                to="/admin/departments"
                className="cd-card-interactive group rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Departments
                  </span>
                  <Building2 className="h-4 w-4 text-cd-interactive" />
                </div>
                <p className="cd-tabular mt-2.5 flex items-center gap-1.5 text-base font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  {departments.length} Configured
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
                <p className="mt-1 text-xs text-cd-text-muted">Read-only department &amp; category view</p>
              </Link>

              <Link
                to="/admin/users"
                className="cd-card-interactive group rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Users &amp; Staff
                  </span>
                  <Users className="h-4 w-4 text-cd-interactive" />
                </div>
                <p className="cd-tabular mt-2.5 flex items-center gap-1.5 text-base font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  {users.length} Accounts
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
                <p className="cd-tabular mt-1 text-xs text-cd-text-muted">
                  {roleCounts.STAFF} staff · {roleCounts.STUDENT} students · {roleCounts.FACULTY} faculty
                </p>
              </Link>
            </div>

            {/* Department distribution + Recent activity */}
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
              <section className="cd-card overflow-hidden rounded-xl">
                <div className="border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <h3 className="text-sm font-semibold text-cd-text">Tickets by Department</h3>
                </div>
                <div className="p-5">
                  {departmentDistribution.length === 0 ? (
                    <p className="text-xs text-cd-text-muted">No departments found.</p>
                  ) : (
                    <ul className="space-y-3.5">
                      {departmentDistribution.map((dept) => {
                        const pct = Math.round((dept.count / maxDeptCount) * 100)
                        return (
                          <li key={dept.id}>
                            <div className="flex items-center justify-between text-xs">
                              <span className="truncate font-medium text-cd-text-secondary">
                                {dept.name}
                              </span>
                              <span className="cd-tabular font-semibold text-cd-text">
                                {dept.count}
                              </span>
                            </div>
                            <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-cd-surface-muted">
                              <div
                                className="h-full rounded-full bg-cd-interactive transition-[width] duration-300"
                                style={{ width: `${dept.count > 0 ? Math.max(pct, 6) : 0}%` }}
                              />
                            </div>
                          </li>
                        )
                      })}
                    </ul>
                  )}
                </div>
              </section>

              <section className="cd-card overflow-hidden rounded-xl lg:col-span-2">
                <div className="flex items-center justify-between border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
                  <h3 className="text-sm font-semibold text-cd-text">Recent Ticket Activity</h3>
                  <Link
                    to="/tickets"
                    className="text-xs font-semibold text-cd-interactive hover:underline"
                  >
                    View all
                  </Link>
                </div>

                {recentTickets.length === 0 ? (
                  <p className="px-5 py-10 text-center text-sm text-cd-text-muted">
                    No tickets have been created yet.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[540px] divide-y divide-cd-border-subtle text-left text-sm">
                      <thead className="bg-cd-surface-elevated text-[11px] font-semibold uppercase tracking-wider text-cd-text-muted">
                        <tr>
                          <th className="px-5 py-2.5">Ticket</th>
                          <th className="px-4 py-2.5">Department</th>
                          <th className="px-4 py-2.5">Priority</th>
                          <th className="px-4 py-2.5">Status</th>
                          <th className="px-5 py-2.5 text-right">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-cd-border-subtle">
                        {recentTickets.map((t) => (
                          <tr key={t.id} className="transition-colors hover:bg-cd-surface-muted/45">
                            <td className="px-5 py-3">
                              <Link
                                to={`/tickets/${t.id}`}
                                className="font-medium text-cd-text hover:text-cd-interactive"
                              >
                                {t.is_sensitive ? 'Confidential Grievance' : t.title}
                              </Link>
                              <div className="mt-0.5 flex items-center gap-1.5 text-xs text-cd-text-muted">
                                <span className="cd-tabular font-mono">{t.ticket_number}</span>
                                {t.is_sensitive && (
                                  <ShieldAlert className="h-3 w-3 text-cd-warning-text" />
                                )}
                              </div>
                            </td>
                            <td className="px-4 py-3 text-xs text-cd-text-secondary">
                              {deptById.get(t.department_id) ?? 'Department'}
                            </td>
                            <td className="px-4 py-3">
                              <TicketPriorityBadge priority={t.priority} />
                            </td>
                            <td className="px-4 py-3">
                              <TicketStatusBadge status={t.status} />
                            </td>
                            <td className="cd-tabular px-5 py-3 text-right text-xs text-cd-text-muted whitespace-nowrap">
                              {new Date(t.created_at).toLocaleDateString()}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          </>
        )}
      </div>
    </DashboardLayout>
  )
}
