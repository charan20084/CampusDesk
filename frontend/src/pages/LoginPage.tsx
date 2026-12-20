import { useState, type FormEvent } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { AlertCircle, GraduationCap, Loader2 } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { ApiError } from '../services/apiClient'
import { ThemeToggle } from '../components/ThemeToggle'
import { NetworkBackdrop } from '../components/ui/NetworkBackdrop'

interface LocationState {
  from?: { pathname?: string }
  registered?: boolean
}

export function LoginPage() {
  const { login, isAuthenticated } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const state = (location.state as LocationState | null) ?? null

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  if (isAuthenticated) {
    const dest = state?.from?.pathname && state.from.pathname !== '/login' ? state.from.pathname : '/dashboard'
    return <Navigate to={dest} replace />
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await login({ email: email.trim(), password })
      const dest = state?.from?.pathname && state.from.pathname !== '/login' ? state.from.pathname : '/dashboard'
      navigate(dest, { replace: true })
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message)
      } else {
        setError('Unable to reach the server. Please verify the backend is running.')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="relative grid min-h-screen bg-cd-bg text-cd-text transition-colors duration-200 lg:grid-cols-12">
      {/* Subtle top-right theme switcher */}
      <div className="fixed right-4 top-4 z-20 sm:right-6 sm:top-6">
        <ThemeToggle />
      </div>

      {/* Left institutional editorial panel */}
      <div className="relative hidden flex-col justify-between overflow-hidden border-r border-cd-border bg-cd-surface px-12 py-12 lg:col-span-6 lg:flex xl:px-16">
        <NetworkBackdrop />

        <div className="relative z-10 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#0F3D3E] text-[#EADCC8] ring-1 ring-cd-border">
            <GraduationCap className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-semibold tracking-tight text-cd-text">CampusDesk</p>
            <p className="text-xs text-cd-text-muted">University Support Portal</p>
          </div>
        </div>

        <div className="relative z-10 max-w-md space-y-4">
          <h1 className="text-3xl font-semibold leading-tight tracking-tight text-cd-text xl:text-4xl">
            One campus. One place for every support request.
          </h1>
          <p className="text-sm leading-relaxed text-cd-text-secondary">
            CampusDesk connects students, faculty, university staff, and administrators through one
            organized platform for policy guidance and department ticket resolution.
          </p>
        </div>

        <div className="relative z-10 border-t border-cd-border-subtle pt-5">
          <p className="text-xs text-cd-text-muted">
            Authenticated institutional access for students, faculty, staff, and administrators.
          </p>
        </div>
      </div>

      {/* Right sign-in panel */}
      <div className="flex items-center justify-center px-4 py-14 sm:px-8 lg:col-span-6">
        <div className="cd-page-enter w-full max-w-[400px]">
          <div className="mb-7 flex items-center gap-3 lg:hidden">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#0F3D3E] text-[#EADCC8] ring-1 ring-cd-border">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div>
              <p className="text-base font-semibold tracking-tight text-cd-text">CampusDesk</p>
              <p className="text-xs text-cd-text-muted">University Helpdesk</p>
            </div>
          </div>

          <div className="mb-6">
            <h2 className="text-2xl font-semibold tracking-tight text-cd-text">
              Sign in to CampusDesk
            </h2>
            <p className="mt-1.5 text-sm text-cd-text-secondary">
              Access university support, policy guidance, and ticket tracking.
            </p>
          </div>

          <div className="cd-card rounded-xl p-6 sm:p-7">
            {state?.registered && (
              <div className="mb-5 rounded-lg border border-cd-success-border bg-cd-success-bg px-3.5 py-2.5 text-sm text-cd-success-text">
                Account created successfully. Please sign in to continue.
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="mb-5 flex items-start gap-2.5 rounded-lg border border-cd-danger-border bg-cd-danger-bg px-3.5 py-2.5 text-sm text-cd-danger-text"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label htmlFor="email" className="mb-1.5 block text-xs font-semibold text-cd-text-secondary">
                  University email
                </label>
                <input
                  id="email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@university.edu"
                  className="block h-10 w-full rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm text-cd-text placeholder:text-cd-text-muted/70 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25"
                />
              </div>

              <div>
                <label htmlFor="password" className="mb-1.5 block text-xs font-semibold text-cd-text-secondary">
                  Password
                </label>
                <input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  className="block h-10 w-full rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-sm text-cd-text placeholder:text-cd-text-muted/70 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-cd-accent px-4 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                {submitting ? 'Signing in…' : 'Sign in'}
              </button>
            </form>

            <div className="mt-5 border-t border-cd-border-subtle pt-4 text-center text-sm text-cd-text-secondary">
              Need an account?{' '}
              <Link to="/register" className="font-semibold text-cd-interactive hover:underline">
                Create one
              </Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
