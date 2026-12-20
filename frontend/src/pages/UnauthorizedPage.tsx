import { Link } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { ThemeToggle } from '../components/ThemeToggle'

export function UnauthorizedPage() {
  const { isAuthenticated } = useAuth()

  return (
    <div className="relative flex min-h-screen items-center justify-center bg-cd-bg px-4 text-cd-text">
      <div className="fixed right-4 top-4 sm:right-6 sm:top-6">
        <ThemeToggle />
      </div>
      <div className="cd-card cd-page-enter w-full max-w-md rounded-xl p-8 text-center">
        <div className="mx-auto mb-4 flex h-11 w-11 items-center justify-center rounded-lg border border-cd-warning-border bg-cd-warning-bg text-cd-warning-text">
          <ShieldAlert className="h-5 w-5" />
        </div>
        <h1 className="text-xl font-semibold tracking-tight text-cd-text">Access restricted</h1>
        <p className="mt-2 text-sm leading-relaxed text-cd-text-secondary">
          Your account role does not have permission to view this page.
        </p>
        <div className="mt-6 flex justify-center">
          <Link
            to={isAuthenticated ? '/dashboard' : '/login'}
            className="inline-flex h-10 items-center rounded-lg bg-cd-accent px-5 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover"
          >
            {isAuthenticated ? 'Back to Dashboard' : 'Go to Sign in'}
          </Link>
        </div>
      </div>
    </div>
  )
}
