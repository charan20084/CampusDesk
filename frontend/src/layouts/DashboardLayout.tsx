import { useEffect, useRef, useState, type FocusEvent, type ReactNode } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import {
  BookOpen,
  Building2,
  GraduationCap,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquare,
  Shield,
  ShieldCheck,
  Ticket,
  Users,
  X,
} from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { ThemeToggle } from '../components/ThemeToggle'
import type { UserRole } from '../types/auth'

interface NavItem {
  label: string
  to: string
  icon: typeof LayoutDashboard
  roles?: UserRole[]
  disabled?: boolean
}

const NAV_ITEMS: NavItem[] = [
  { label: 'Overview', to: '/dashboard', icon: LayoutDashboard },
  { label: 'Admin Overview', to: '/admin', icon: ShieldCheck, roles: ['ADMIN'] },
  { label: 'AI Assistant', to: '/assistant', icon: MessageSquare },
  { label: 'My Tickets', to: '/my-tickets', icon: Ticket, roles: ['STUDENT', 'FACULTY'] },
  { label: 'Tickets', to: '/tickets', icon: Ticket, roles: ['STAFF', 'ADMIN'] },
  { label: 'Departments', to: '/admin/departments', icon: Building2, roles: ['ADMIN'] },
  { label: 'Users & Roles', to: '/admin/users', icon: Users, roles: ['ADMIN'] },
  { label: 'Knowledge Base', to: '/knowledge', icon: BookOpen, roles: ['ADMIN', 'STAFF'], disabled: true },
]

export function DashboardLayout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [railExpanded, setRailExpanded] = useState(false)
  const collapseTimerRef = useRef<number | null>(null)

  const clearCollapseTimer = () => {
    if (collapseTimerRef.current !== null) {
      window.clearTimeout(collapseTimerRef.current)
      collapseTimerRef.current = null
    }
  }

  useEffect(() => clearCollapseTimer, [])

  const handleRailEnter = () => {
    clearCollapseTimer()
    setRailExpanded(true)
  }

  const handleRailLeave = () => {
    clearCollapseTimer()
    collapseTimerRef.current = window.setTimeout(() => {
      setRailExpanded(false)
    }, 180)
  }

  const handleRailFocus = () => {
    clearCollapseTimer()
    setRailExpanded(true)
  }

  const handleRailBlur = (e: FocusEvent<HTMLElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      handleRailLeave()
    }
  }

  const handleLogout = async () => {
    await logout()
    navigate('/login', { replace: true })
  }

  const visibleNav = NAV_ITEMS.filter(
    (item) => !item.roles || (user && item.roles.includes(user.role)),
  )

  return (
    <div className="min-h-screen bg-cd-bg text-cd-text transition-colors duration-200">
      {/* Mobile backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/50 lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Intelligent collapsible sidebar rail (collapsed by default on desktop, drawer on mobile) */}
      <aside
        aria-label="Primary navigation"
        onMouseEnter={handleRailEnter}
        onMouseLeave={handleRailLeave}
        onFocus={handleRailFocus}
        onBlur={handleRailBlur}
        className={`fixed inset-y-0 left-0 z-40 flex flex-col overflow-hidden border-r border-cd-border bg-cd-surface transition-[width,transform] duration-200 ease-out lg:translate-x-0 ${
          sidebarOpen ? 'w-64 translate-x-0' : '-translate-x-full'
        } ${railExpanded ? 'lg:w-[248px]' : 'lg:w-[68px]'}`}
      >
        <div className="flex h-16 shrink-0 items-center justify-between border-b border-cd-border px-4">
          <button
            type="button"
            onClick={() => setRailExpanded((prev) => !prev)}
            aria-label={railExpanded ? 'Collapse navigation sidebar' : 'Expand navigation sidebar'}
            aria-expanded={railExpanded}
            className="flex min-w-0 items-center gap-3 rounded-lg text-left focus-visible:outline-offset-4"
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#0F3D3E] text-[#EADCC8] ring-1 ring-cd-border">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div
              className={`min-w-0 overflow-hidden whitespace-nowrap transition-opacity duration-150 ${
                railExpanded || sidebarOpen ? 'opacity-100' : 'lg:w-0 lg:opacity-0'
              }`}
            >
              <p className="text-sm font-semibold leading-none tracking-tight text-cd-text">
                CampusDesk
              </p>
              <p className="mt-1 text-[11px] text-cd-text-muted">University Helpdesk</p>
            </div>
          </button>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            className="rounded-md p-1.5 text-cd-text-muted hover:bg-cd-interactive-soft lg:hidden"
            aria-label="Close sidebar"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
          {visibleNav.map((item) => {
            const Icon = item.icon
            const showLabel = railExpanded || sidebarOpen
            if (item.disabled) {
              return (
                <div
                  key={item.label}
                  title={`${item.label} (Coming soon)`}
                  aria-label={`${item.label} (Coming soon)`}
                  className="flex h-10 items-center gap-3 overflow-hidden rounded-lg px-2.5 text-sm font-medium text-cd-text-muted/60"
                >
                  <Icon className="h-[18px] w-[18px] shrink-0" />
                  <span
                    className={`flex flex-1 items-center justify-between gap-2 whitespace-nowrap transition-opacity duration-150 ${
                      showLabel ? 'opacity-100' : 'lg:w-0 lg:opacity-0'
                    }`}
                  >
                    <span>{item.label}</span>
                    <span className="rounded border border-cd-border-subtle bg-cd-surface-muted px-1.5 py-0.5 text-[10px] font-medium text-cd-text-muted">
                      Soon
                    </span>
                  </span>
                </div>
              )
            }
            return (
              <NavLink
                key={item.to}
                to={item.to}
                title={!showLabel ? item.label : undefined}
                aria-label={item.label}
                onClick={() => setSidebarOpen(false)}
                className={({ isActive }) =>
                  `flex h-10 items-center gap-3 overflow-hidden rounded-lg border px-2.5 text-sm font-medium whitespace-nowrap transition-colors ${
                    isActive
                      ? 'border-cd-interactive/35 bg-cd-interactive-soft text-cd-text'
                      : 'border-transparent text-cd-text-secondary hover:bg-cd-surface-muted hover:text-cd-text'
                  }`
                }
              >
                <Icon className="h-[18px] w-[18px] shrink-0 text-cd-interactive" />
                <span
                  className={`transition-opacity duration-150 ${
                    showLabel ? 'opacity-100' : 'lg:w-0 lg:opacity-0'
                  }`}
                >
                  {item.label}
                </span>
              </NavLink>
            )
          })}
        </nav>

        <div className="shrink-0 border-t border-cd-border p-3">
          {user && (
            <div
              className={`mb-2 overflow-hidden rounded-lg border border-cd-border-subtle bg-cd-surface-elevated transition-all duration-150 ${
                railExpanded || sidebarOpen ? 'px-3 py-2.5 opacity-100' : 'lg:mb-0 lg:h-0 lg:border-0 lg:p-0 lg:opacity-0'
              }`}
            >
              <p className="truncate text-sm font-medium text-cd-text">{user.full_name}</p>
              <p className="truncate text-xs text-cd-text-muted">{user.email}</p>
              <div className="mt-1.5 inline-flex items-center gap-1 rounded-md border border-cd-border bg-cd-brand-soft px-1.5 py-0.5 text-[11px] font-medium text-cd-brand-text">
                <Shield className="h-3 w-3 text-cd-accent" />
                {user.role}
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={handleLogout}
            title={!railExpanded && !sidebarOpen ? 'Sign out' : undefined}
            aria-label="Sign out"
            className="flex h-10 w-full items-center gap-3 overflow-hidden rounded-lg px-2.5 text-sm font-medium whitespace-nowrap text-cd-text-secondary transition-colors hover:bg-cd-danger-bg hover:text-cd-danger-text"
          >
            <LogOut className="h-[18px] w-[18px] shrink-0" />
            <span
              className={`transition-opacity duration-150 ${
                railExpanded || sidebarOpen ? 'opacity-100' : 'lg:w-0 lg:opacity-0'
              }`}
            >
              Sign out
            </span>
          </button>
        </div>
      </aside>

      {/* Main area smoothly resizes alongside the sidebar rail (never overlaid) */}
      <div
        className={`flex min-h-screen flex-col transition-[padding-left] duration-200 ease-out ${
          railExpanded ? 'lg:pl-[248px]' : 'lg:pl-[68px]'
        }`}
      >
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-cd-border bg-cd-surface/95 px-4 backdrop-blur-sm sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              className="rounded-md p-2 text-cd-text-secondary hover:bg-cd-surface-muted lg:hidden"
              aria-label="Open sidebar"
            >
              <Menu className="h-5 w-5" />
            </button>
            <h1 className="text-base font-semibold tracking-tight text-cd-text">
              CampusDesk Portal
            </h1>
          </div>
          <div className="flex items-center gap-2.5">
            <span className="hidden text-xs text-cd-text-muted sm:inline">{user?.email}</span>
            <span className="hidden rounded-full border border-cd-border bg-cd-brand-soft px-2.5 py-1 text-xs font-medium text-cd-brand-text sm:inline-flex">
              {user?.role}
            </span>
            <ThemeToggle />
          </div>
        </header>

        <main
          key={location.pathname}
          className="cd-page-enter mx-auto w-full max-w-6xl flex-1 p-4 sm:p-6 lg:p-8"
        >
          {children}
        </main>
      </div>
    </div>
  )
}
