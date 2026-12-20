import { Link } from 'react-router-dom'
import { ArrowRight, CheckCircle2, MessageSquare, ShieldCheck, Ticket, User as UserIcon } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { DashboardLayout } from '../layouts/DashboardLayout'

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
        <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-semibold text-slate-900">
              Welcome back, {user.full_name}
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              Your authenticated CampusDesk session is active and connected to the backend API.
            </p>
          </div>
          <div className="inline-flex items-center gap-1.5 self-start rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700 sm:self-auto">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Session verified
          </div>
        </div>

        {/* Summary cards */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {user.role === 'ADMIN' ? (
            <Link
              to="/admin"
              className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-slate-600">Admin Console</span>
                <ShieldCheck className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 flex items-center gap-1.5 text-lg font-semibold text-slate-900 group-hover:text-indigo-700">
                Platform Overview
                <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Metrics, departments &amp; user directory
              </p>
            </Link>
          ) : (
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-slate-600">Account Role</span>
                <ShieldCheck className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 text-lg font-semibold text-slate-900">{user.role}</p>
              <p className="mt-1 text-xs text-slate-500">
                Status: {user.is_active ? 'Active' : 'Inactive'}
              </p>
            </div>
          )}

          <Link
            to="/assistant"
            className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-slate-600">AI Assistant</span>
              <MessageSquare className="h-4 w-4 text-indigo-600" />
            </div>
            <p className="mt-2 flex items-center gap-1.5 text-lg font-semibold text-slate-900 group-hover:text-indigo-700">
              Open Chat
              <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Ask campus policy questions &amp; confirm ticket drafts
            </p>
          </Link>

          {user.role === 'STAFF' || user.role === 'ADMIN' ? (
            <Link
              to="/tickets"
              className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-slate-600">Support Tickets</span>
                <Ticket className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 flex items-center gap-1.5 text-lg font-semibold text-slate-900 group-hover:text-indigo-700">
                Open Queue
                <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Claim &amp; manage department tickets
              </p>
            </Link>
          ) : (
            <Link
              to="/my-tickets"
              className="group rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-indigo-300 hover:bg-indigo-50/30"
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-slate-600">My Tickets</span>
                <Ticket className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 flex items-center gap-1.5 text-lg font-semibold text-slate-900 group-hover:text-indigo-700">
                Track Requests
                <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
              </p>
              <p className="mt-1 text-xs text-slate-500">
                View status, replies &amp; updates
              </p>
            </Link>
          )}
        </div>

        {/* Authenticated user profile card */}
        <section className="rounded-xl border border-slate-200 bg-white">
          <div className="flex items-center gap-2 border-b border-slate-200 px-5 py-3.5">
            <UserIcon className="h-4 w-4 text-slate-500" />
            <h3 className="text-sm font-semibold text-slate-900">Profile Details</h3>
          </div>
          <dl className="grid grid-cols-1 gap-x-6 gap-y-4 px-5 py-4 sm:grid-cols-2">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Full Name
              </dt>
              <dd className="mt-1 text-sm text-slate-900">{user.full_name}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Email
              </dt>
              <dd className="mt-1 text-sm text-slate-900">{user.email}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
                University ID
              </dt>
              <dd className="mt-1 text-sm text-slate-900">{user.university_id ?? 'Not provided'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Member Since
              </dt>
              <dd className="mt-1 text-sm text-slate-900">{formattedDate}</dd>
            </div>
          </dl>
        </section>
      </div>
    </DashboardLayout>
  )
}
