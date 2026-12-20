import { apiClient } from './apiClient'
import type { User, UserRole } from '../types/auth'
import type { CategorySummary } from '../types/chat'
import type { DepartmentDetail, StaffProfile } from '../types/admin'

export const adminService = {
  listUsers(params?: { role?: UserRole; is_active?: boolean }): Promise<User[]> {
    const qs = new URLSearchParams()
    if (params?.role) qs.set('role', params.role)
    if (typeof params?.is_active === 'boolean') qs.set('is_active', String(params.is_active))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return apiClient.get<User[]>(`/users${suffix}`)
  },

  updateUserStatus(userId: string, isActive: boolean): Promise<User> {
    return apiClient.patch<User>(`/users/${userId}/status`, { is_active: isActive })
  },

  listDepartments(activeOnly = false): Promise<DepartmentDetail[]> {
    return apiClient.get<DepartmentDetail[]>(`/departments?active_only=${activeOnly}`)
  },

  listCategories(departmentId?: string): Promise<CategorySummary[]> {
    const suffix = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
    return apiClient.get<CategorySummary[]>(`/categories${suffix}`)
  },

  listDepartmentStaff(departmentId: string): Promise<StaffProfile[]> {
    return apiClient.get<StaffProfile[]>(`/departments/${departmentId}/staff`)
  },
}
