import { useCallback, useEffect, useState } from 'react'
import { AlertCircle, Building2, Loader2, RefreshCw, ShieldAlert } from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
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
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-semibold text-slate-900">Departments &amp; Categories</h2>
            <p className="mt-1 text-sm text-slate-600">
              Read-only overview of configured departments, categories, and routing defaults.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="inline-flex items-center gap-2 self-start rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 sm:self-auto"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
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
        ) : departments.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-12 text-center">
            <Building2 className="mx-auto h-8 w-8 text-slate-300" />
            <p className="mt-3 text-sm font-medium text-slate-700">No departments configured</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {departments.map((dept) => {
              const deptCats = categories.filter((c) => c.department_id === dept.id)
              return (
                <section key={dept.id} className="rounded-xl border border-slate-200 bg-white p-5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-base font-semibold text-slate-900">{dept.name}</h3>
                        <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                          {dept.code}
                        </span>
                      </div>
                      {dept.description && (
                        <p className="mt-1 text-xs text-slate-500">{dept.description}</p>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {dept.is_confidential_handler && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                          <ShieldAlert className="h-3 w-3" />
                          Confidential
                        </span>
                      )}
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          dept.is_active
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {dept.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </div>
                  </div>

                  <div className="mt-4 border-t border-slate-100 pt-3">
                    <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                      Categories ({deptCats.length})
                    </p>
                    {deptCats.length === 0 ? (
                      <p className="mt-2 text-xs text-slate-400">No categories linked.</p>
                    ) : (
                      <ul className="mt-2 space-y-2">
                        {deptCats.map((cat) => (
                          <li
                            key={cat.id}
                            className="flex items-center justify-between rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs"
                          >
                            <div>
                              <span className="font-medium text-slate-800">{cat.name}</span>
                              <span className="ml-2 font-mono text-[11px] text-slate-500">
                                {cat.code}
                              </span>
                            </div>
                            <div className="flex items-center gap-1.5">
                              {cat.requires_confidential_handling && (
                                <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
                              )}
                              <span className="rounded bg-white px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 ring-1 ring-inset ring-slate-200">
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
