import { useCallback, useEffect, useState } from 'react'
import { Building2, Loader2, RefreshCw, ShieldAlert } from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { PageHeader } from '../components/ui/PageHeader'
import { AlertBanner } from '../components/ui/AlertBanner'
import { adminService } from '../services/adminService'
import { ApiError } from '../services/apiClient'
import type { DepartmentDetail } from '../types/admin'
import type { CategorySummary } from '../types/chat'

export function AdminDepartmentsPage() {
  const [departments, setDepartments] = useState<DepartmentDetail[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [dList, cList] = await Promise.all([
        adminService.listDepartments(false),
        adminService.listCategories(),
      ])
      setDepartments(dList)
      setCategories(cList)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load departments.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadData()
  }, [loadData])

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <PageHeader
          title="Departments & Categories"
          description="Read-only overview of configured departments, categories, and routing defaults."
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

        {error && <AlertBanner variant="error" message={error} />}

        {loading ? (
          <div className="cd-card flex items-center justify-center rounded-xl py-20 text-cd-text-muted">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : departments.length === 0 ? (
          <div className="cd-card rounded-xl p-12 text-center">
            <Building2 className="mx-auto h-8 w-8 text-cd-border" />
            <p className="mt-3 text-sm font-medium text-cd-text-secondary">
              No departments configured
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {departments.map((dept) => {
              const deptCats = categories.filter((c) => c.department_id === dept.id)
              return (
                <section key={dept.id} className="cd-card overflow-hidden rounded-xl">
                  <div className="flex flex-wrap items-start justify-between gap-2 border-b border-cd-border bg-cd-surface-elevated/60 p-5">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-base font-semibold tracking-tight text-cd-text">
                          {dept.name}
                        </h3>
                        <span className="rounded border border-cd-border-subtle bg-cd-surface px-2 py-0.5 font-mono text-[11px] text-cd-text-secondary">
                          {dept.code}
                        </span>
                      </div>
                      {dept.description && (
                        <p className="mt-1.5 text-xs leading-relaxed text-cd-text-muted">
                          {dept.description}
                        </p>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {dept.is_confidential_handler && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-cd-warning-border bg-cd-warning-bg px-2 py-0.5 text-[11px] font-medium text-cd-warning-text">
                          <ShieldAlert className="h-3 w-3" />
                          Confidential
                        </span>
                      )}
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                          dept.is_active
                            ? 'border border-cd-success-border bg-cd-success-bg text-cd-success-text'
                            : 'border border-cd-border bg-cd-surface-muted text-cd-text-secondary'
                        }`}
                      >
                        {dept.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </div>
                  </div>

                  <div className="p-5">
                    <p className="cd-tabular text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                      Categories ({deptCats.length})
                    </p>
                    {deptCats.length === 0 ? (
                      <p className="mt-2.5 text-xs text-cd-text-muted">No categories linked.</p>
                    ) : (
                      <ul className="mt-2.5 divide-y divide-cd-border-subtle rounded-lg border border-cd-border-subtle bg-cd-surface-elevated">
                        {deptCats.map((cat) => (
                          <li
                            key={cat.id}
                            className="flex items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <span className="font-medium text-cd-text">{cat.name}</span>
                              <span className="ml-2 font-mono text-[11px] text-cd-text-muted">
                                {cat.code}
                              </span>
                            </div>
                            <div className="flex shrink-0 items-center gap-1.5">
                              {cat.requires_confidential_handling && (
                                <ShieldAlert className="h-3.5 w-3.5 text-cd-warning-text" />
                              )}
                              <span className="rounded border border-cd-border bg-cd-surface px-1.5 py-0.5 text-[10px] font-semibold text-cd-text-secondary">
                                {cat.default_priority}
                              </span>
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </section>
              )
            })}
          </div>
        )}
      </div>
    </DashboardLayout>
  )
}
