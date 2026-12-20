import { useCallback, useEffect, useMemo, useState } from 'react'
import { Loader2, RefreshCw, Search, Users } from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { PageHeader } from '../components/ui/PageHeader'
import { AlertBanner } from '../components/ui/AlertBanner'
import { adminService } from '../services/adminService'
import { ApiError } from '../services/apiClient'
import { useAuth } from '../auth/AuthContext'
import type { User, UserRole } from '../types/auth'

const ROLE_FILTERS: Array<'ALL' | UserRole> = ['ALL', 'STUDENT', 'FACULTY', 'STAFF', 'ADMIN']

export function AdminUsersPage() {
  const { user: currentUser } = useAuth()
  const [users, setUsers] = useState<User[]>([])
  const [staffDeptByUserId, setStaffDeptByUserId] = useState<Map<string, string>>(new Map())
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busyUserId, setBusyUserId] = useState<string | null>(null)

  const [roleFilter, setRoleFilter] = useState<'ALL' | UserRole>('ALL')
  const [search, setSearch] = useState('')

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [uList, depts] = await Promise.all([
        adminService.listUsers(),
        adminService.listDepartments(false),
      ])
      setUsers(uList)

      const deptMap = new Map<string, string>()
      await Promise.all(
        depts.map(async (d) => {
          try {
            const staff = await adminService.listDepartmentStaff(d.id)
            for (const s of staff) {
              deptMap.set(s.user_id, d.name)
            }
          } catch {
            // Skip departments if staff lookup fails
          }
        }),
      )
      setStaffDeptByUserId(deptMap)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load users.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const filteredUsers = useMemo(() => {
    const q = search.trim().toLowerCase()
    return users.filter((u) => {
      if (roleFilter !== 'ALL' && u.role !== roleFilter) return false
      if (q) {
        const hay = `${u.full_name} ${u.email} ${u.university_id ?? ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [users, roleFilter, search])

  const handleToggleStatus = async (target: User) => {
    setError(null)
    setNotice(null)
    setBusyUserId(target.id)
    try {
      const updated = await adminService.updateUserStatus(target.id, !target.is_active)
      setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)))
      setNotice(`${updated.full_name} is now ${updated.is_active ? 'active' : 'inactive'}.`)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update user status.')
    } finally {
      setBusyUserId(null)
    }
  }

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <PageHeader
          title="Users & Staff Directory"
          description="View accounts, roles, staff department assignments, and active status."
          actions={
            <button
              type="button"
              onClick={() => void loadData()}
              disabled={loading}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          }
        />

        {notice && <AlertBanner variant="success" message={notice} />}
        {error && <AlertBanner variant="error" message={error} />}

        <div className="cd-card overflow-hidden rounded-xl">
          <div className="flex flex-col gap-3 border-b border-cd-border bg-cd-surface-elevated/50 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="inline-flex flex-wrap gap-1 rounded-lg border border-cd-border-subtle bg-cd-surface-muted/60 p-1">
              {ROLE_FILTERS.map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRoleFilter(r)}
                  className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                    roleFilter === r
                      ? 'bg-cd-accent text-white'
                      : 'text-cd-text-secondary hover:text-cd-text'
                  }`}
                >
                  {r}
                </button>
              ))}
            </div>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-cd-text-muted" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search name or email…"
                aria-label="Search users"
                className="h-9 w-full rounded-lg border border-cd-border bg-cd-surface-elevated pl-9 pr-3 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25 sm:w-64"
              />
            </div>
          </div>

          {loading ? (
            <div className="flex items-center justify-center py-16 text-cd-text-muted">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : filteredUsers.length === 0 ? (
            <div className="px-6 py-14 text-center">
              <Users className="mx-auto h-8 w-8 text-cd-border" />
              <p className="mt-3 text-sm font-medium text-cd-text-secondary">No matching users</p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[680px] divide-y divide-cd-border-subtle text-left text-sm">
                <thead className="bg-cd-surface-elevated text-[11px] font-semibold uppercase tracking-wider text-cd-text-muted">
                  <tr>
                    <th className="px-5 py-3">User</th>
                    <th className="px-4 py-3">Role</th>
                    <th className="px-4 py-3">Department</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-5 py-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-cd-border-subtle">
                  {filteredUsers.map((u) => {
                    const isSelf = u.id === currentUser?.id
                    const dept = staffDeptByUserId.get(u.id)
                    return (
                      <tr key={u.id} className="transition-colors hover:bg-cd-surface-muted/45">
                        <td className="px-5 py-3.5">
                          <p className="font-medium text-cd-text">{u.full_name}</p>
                          <p className="text-xs text-cd-text-muted">{u.email}</p>
                        </td>
                        <td className="px-4 py-3.5">
                          <span className="rounded-md border border-cd-border-subtle bg-cd-brand-soft px-2 py-0.5 text-xs font-medium text-cd-text-secondary">
                            {u.role}
                          </span>
                        </td>
                        <td className="px-4 py-3.5 text-xs text-cd-text-secondary">
                          {u.role === 'STAFF' ? (dept ?? 'Unassigned') : '—'}
                        </td>
                        <td className="px-4 py-3.5">
                          <span
                            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${
                              u.is_active
                                ? 'border border-cd-success-border bg-cd-success-bg text-cd-success-text'
                                : 'border border-cd-border bg-cd-surface-muted text-cd-text-secondary'
                            }`}
                          >
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                u.is_active ? 'bg-cd-success-text' : 'bg-cd-text-muted'
                              }`}
                            />
                            {u.is_active ? 'Active' : 'Inactive'}
                          </span>
                        </td>
                        <td className="px-5 py-3.5 text-right">
                          {isSelf ? (
                            <span className="text-xs text-cd-text-muted">Current user</span>
                          ) : (
                            <button
                              type="button"
                              disabled={busyUserId !== null}
                              onClick={() => void handleToggleStatus(u)}
                              className="inline-flex h-8 items-center gap-1 rounded-lg border border-cd-border bg-cd-surface-elevated px-3 text-xs font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted disabled:opacity-50"
                            >
                              {busyUserId === u.id && (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              )}
                              {u.is_active ? 'Deactivate' : 'Activate'}
                            </button>
                          )}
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
