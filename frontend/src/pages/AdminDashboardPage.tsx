import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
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
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-semibold text-slate-900">Admin Platform Overview</h2>
            <p className="mt-1 text-sm text-slate-600">
              Live operational summary across tickets, departments, and user accounts.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadData(true)}
            disabled={loading || refreshing}
            className="inline-flex items-center gap-2 self-start rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 sm:self-auto"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </button>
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

        {loading ? (
          <div className="flex items-center justify-center rounded-xl border border-slate-200 bg-white py-20 text-slate-400">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : (
          <>
            {/* Ticket KPI cards */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center justify-between text-sm text-slate-600">
                  <span>Total Tickets</span>
                  <TicketIcon className="h-4 w-4 text-slate-400" />
                </div>
                <p className="mt-2 text-2xl font-semibold text-slate-900">{stats.total}</p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center justify-between text-sm text-slate-600">
                  <span>Open</span>
                  <Inbox className="h-4 w-4 text-sky-500" />
                </div>
                <p className="mt-2 text-2xl font-semibold text-slate-900">{stats.open}</p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center justify-between text-sm text-slate-600">
                  <span>In Progress</span>
                  <Clock className="h-4 w-4 text-violet-600" />
                </div>
                <p className="mt-2 text-2xl font-semibold text-slate-900">{stats.inProgress}</p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <div className="flex items-center justify-between text-sm text-slate-600">
                  <span>Resolved / Closed</span>
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                </div>
                <p className="mt-2 text-2xl font-semibold text-slate-900">{stats.resolvedClosed}</p>
              </div>
            </div>

            {/* Shortcuts */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <Link
                to="/tickets"
                className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-600">Global Ticket Queue</span>
                  <TicketIcon className="h-4 w-4 text-indigo-600" />
                </div>
                <p className="mt-2 flex items-center gap-1.5 text-base font-semibold text-slate-900 group-hover:text-indigo-700">
                  Manage Tickets
                  <ArrowRight className="h-4 w-4" />
                </p>
                <p className="mt-1 text-xs text-slate-500">Filter across departments &amp; statuses</p>
              </Link>

              <Link
                to="/admin/departments"
                className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-600">Departments</span>
                  <Building2 className="h-4 w-4 text-indigo-600" />
                </div>
                <p className="mt-2 flex items-center gap-1.5 text-base font-semibold text-slate-900 group-hover:text-indigo-700">
                  {departments.length} Configured
                  <ArrowRight className="h-4 w-4" />
                </p>
                <p className="mt-1 text-xs text-slate-500">Read-only department &amp; category view</p>
              </Link>

              <Link
                to="/admin/users"
                className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-600">Users &amp; Staff</span>
                  <Users className="h-4 w-4 text-indigo-600" />
                </div>
                <p className="mt-2 flex items-center gap-1.5 text-base font-semibold text-slate-900 group-hover:text-indigo-700">
                  {users.length} Accounts
                  <ArrowRight className="h-4 w-4" />
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {roleCounts.STAFF} staff · {roleCounts.STUDENT} students · {roleCounts.FACULTY} faculty
                </p>
              </Link>
            </div>

            {/* Department distribution + Recent activity */}
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
              <section className="rounded-xl border border-slate-200 bg-white p-5">
                <h3 className="text-sm font-semibold text-slate-900">Tickets by Department</h3>
                {departmentDistribution.length === 0 ? (
                  <p className="mt-4 text-xs text-slate-500">No departments found.</p>
                ) : (
                  <ul className="mt-4 space-y-3">
                    {departmentDistribution.map((dept) => {
                      const pct = Math.round((dept.count / maxDeptCount) * 100)
                      return (
                        <li key={dept.id}>
                          <div className="flex items-center justify-between text-xs">
                            <span className="truncate font-medium text-slate-700">{dept.name}</span>
                            <span className="font-semibold text-slate-900">{dept.count}</span>
                          </div>
                          <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                            <div
                              className="h-full rounded-full bg-indigo-600"
                              style={{ width: `${dept.count > 0 ? Math.max(pct, 6) : 0}%` }}
                            />
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </section>

              <section className="rounded-xl border border-slate-200 bg-white lg:col-span-2">
                <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
                  <h3 className="text-sm font-semibold text-slate-900">Recent Ticket Activity</h3>
                  <Link
                    to="/tickets"
                    className="text-xs font-medium text-indigo-600 hover:text-indigo-700"
                  >
                    View all
                  </Link>
                </div>

                {recentTickets.length === 0 ? (
                  <p className="px-5 py-10 text-center text-sm text-slate-500">
                    No tickets have been created yet.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[540px] divide-y divide-slate-100 text-left text-sm">
                      <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                        <tr>
                          <th className="px-5 py-2.5">Ticket</th>
                          <th className="px-4 py-2.5">Department</th>
                          <th className="px-4 py-2.5">Priority</th>
                          <th className="px-4 py-2.5">Status</th>
                          <th className="px-5 py-2.5 text-right">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {recentTickets.map((t) => (
                          <tr key={t.id} className="hover:bg-slate-50/70">
                            <td className="px-5 py-3">
                              <Link
                                to={`/tickets/${t.id}`}
                                className="font-medium text-slate-900 hover:text-indigo-700"
                              >
                                {t.is_sensitive ? 'Confidential Grievance' : t.title}
                              </Link>
                              <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                                <span>{t.ticket_number}</span>
                                {t.is_sensitive && (
                                  <ShieldAlert className="h-3 w-3 text-amber-600" />
                                )}
                              </div>
                            </td>
                            <td className="px-4 py-3 text-xs text-slate-600">
                              {deptById.get(t.department_id) ?? 'Department'}
                            </td>
                            <td className="px-4 py-3">
                              <TicketPriorityBadge priority={t.priority} />
                            </td>
                            <td className="px-4 py-3">
                              <TicketStatusBadge status={t.status} />
                            </td>
                            <td className="px-5 py-3 text-right text-xs text-slate-500 whitespace-nowrap">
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
