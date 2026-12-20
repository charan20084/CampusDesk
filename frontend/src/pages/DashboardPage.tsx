import { Link } from 'react-router-dom'
import { ArrowRight, CheckCircle2, MessageSquare, ShieldCheck, Ticket, User as UserIcon } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { PageHeader } from '../components/ui/PageHeader'

export function DashboardPage() {
  const { user } = useAuth()

  if (!user) return null

  const formattedDate = new Date(user.created_at).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <PageHeader
          title={`Welcome back, ${user.full_name}`}
          description="Your authenticated CampusDesk session is active and connected to the backend API."
          actions={
            <div className="inline-flex items-center gap-1.5 rounded-full border border-cd-success-border bg-cd-success-bg px-3 py-1 text-xs font-medium text-cd-success-text">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Session verified
            </div>
          }
        />

        {/* Existing 3 role/workspace cards */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {user.role === 'ADMIN' ? (
            <Link
              to="/admin"
              className="cd-card-interactive group flex flex-col justify-between rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
            >
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Admin Console
                  </span>
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-cd-border-subtle bg-cd-surface-elevated text-cd-interactive">
                    <ShieldCheck className="h-4 w-4" />
                  </span>
                </div>
                <p className="mt-3 flex items-center gap-1.5 text-lg font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  Platform Overview
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
              </div>
              <p className="mt-2 text-xs text-cd-text-muted">
                Metrics, departments &amp; user directory
              </p>
            </Link>
          ) : (
            <div className="flex flex-col justify-between rounded-xl border border-cd-border bg-cd-surface p-5">
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Account Role
                  </span>
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-cd-border-subtle bg-cd-surface-elevated text-cd-interactive">
                    <ShieldCheck className="h-4 w-4" />
                  </span>
                </div>
                <p className="mt-3 text-lg font-semibold tracking-tight text-cd-text">{user.role}</p>
              </div>
              <p className="mt-2 text-xs text-cd-text-muted">
                Status: {user.is_active ? 'Active' : 'Inactive'}
              </p>
            </div>
          )}

          <Link
            to="/assistant"
            className="cd-card-interactive group flex flex-col justify-between rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
          >
            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                  AI Assistant
                </span>
                <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-cd-border-subtle bg-cd-surface-elevated text-cd-interactive">
                  <MessageSquare className="h-4 w-4" />
                </span>
              </div>
              <p className="mt-3 flex items-center gap-1.5 text-lg font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                Open Chat
                <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
              </p>
            </div>
            <p className="mt-2 text-xs text-cd-text-muted">
              Ask campus policy questions &amp; confirm ticket drafts
            </p>
          </Link>

          {user.role === 'STAFF' || user.role === 'ADMIN' ? (
            <Link
              to="/tickets"
              className="cd-card-interactive group flex flex-col justify-between rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
            >
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    Support Tickets
                  </span>
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-cd-border-subtle bg-cd-surface-elevated text-cd-interactive">
                    <Ticket className="h-4 w-4" />
                  </span>
                </div>
                <p className="mt-3 flex items-center gap-1.5 text-lg font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  Open Queue
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
              </div>
              <p className="mt-2 text-xs text-cd-text-muted">
                Claim &amp; manage department tickets
              </p>
            </Link>
          ) : (
            <Link
              to="/my-tickets"
              className="cd-card-interactive group flex flex-col justify-between rounded-xl border border-cd-border bg-cd-surface p-5 hover:border-cd-interactive"
            >
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-cd-text-muted">
                    My Tickets
                  </span>
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-cd-border-subtle bg-cd-surface-elevated text-cd-interactive">
                    <Ticket className="h-4 w-4" />
                  </span>
                </div>
                <p className="mt-3 flex items-center gap-1.5 text-lg font-semibold tracking-tight text-cd-text group-hover:text-cd-interactive">
                  Track Requests
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </p>
              </div>
              <p className="mt-2 text-xs text-cd-text-muted">
                View status, replies &amp; updates
              </p>
            </Link>
          )}
        </div>

        {/* Authenticated user profile card */}
        <section className="cd-card overflow-hidden rounded-xl">
          <div className="flex items-center gap-2 border-b border-cd-border bg-cd-surface-elevated/60 px-5 py-3.5">
            <UserIcon className="h-4 w-4 text-cd-interactive" />
            <h3 className="text-sm font-semibold text-cd-text">Profile Details</h3>
          </div>
          <dl className="grid grid-cols-1 divide-y divide-cd-border-subtle sm:grid-cols-2 sm:divide-y-0">
            <div className="border-b border-cd-border-subtle px-5 py-4 sm:border-r">
              <dt className="text-xs font-medium text-cd-text-muted">Full Name</dt>
              <dd className="mt-1 text-sm font-medium text-cd-text">{user.full_name}</dd>
            </div>
            <div className="border-b border-cd-border-subtle px-5 py-4">
              <dt className="text-xs font-medium text-cd-text-muted">Email</dt>
              <dd className="mt-1 text-sm font-medium text-cd-text">{user.email}</dd>
            </div>
            <div className="px-5 py-4 sm:border-r sm:border-cd-border-subtle">
              <dt className="text-xs font-medium text-cd-text-muted">University ID</dt>
              <dd className="cd-tabular mt-1 font-mono text-sm text-cd-text">
                {user.university_id ?? 'Not provided'}
              </dd>
            </div>
            <div className="px-5 py-4">
              <dt className="text-xs font-medium text-cd-text-muted">Member Since</dt>
              <dd className="cd-tabular mt-1 text-sm text-cd-text">{formattedDate}</dd>
            </div>
          </dl>
        </section>
      </div>
    </DashboardLayout>
  )
}
