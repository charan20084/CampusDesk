import { Link } from 'react-router-dom'
import { ArrowRight, GraduationCap } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { ThemeToggle } from '../components/ThemeToggle'
import { NetworkBackdrop } from '../components/ui/NetworkBackdrop'

const ROLE_SUMMARIES = [
  {
    role: 'Students',
    summary:
      'Ask campus policy questions, confirm AI-prepared support drafts, and track ticket updates in one place.',
  },
  {
    role: 'Faculty',
    summary:
      'Report classroom, lab, or IT issues and follow departmental resolution without losing email threads.',
  },
  {
    role: 'Department Staff',
    summary:
      'Claim queued tickets atomically, update lifecycle status, reply publicly, and record internal staff notes.',
  },
  {
    role: 'Administrators',
    summary:
      'Monitor institution-wide ticket volume, department workloads, categories, and active user accounts.',
  },
] as const

const WORKFLOW_STEPS = [
  {
    step: '01',
    title: 'Grounded policy answers',
    detail:
      'CampusDesk searches approved university policy documents and returns answers with source citations.',
  },
  {
    step: '02',
    title: 'Confirmed ticket escalation',
    detail:
      'When human assistance is required, the assistant prepares a structured draft that becomes a ticket only after your confirmation.',
  },
  {
    step: '03',
    title: 'Transparent departmental tracking',
    detail:
      'Department staff claim and resolve tickets while requesters follow status history and public replies.',
  },
] as const

export function LandingPage() {
  const { isAuthenticated } = useAuth()

  return (
    <div className="min-h-screen bg-cd-bg text-cd-text transition-colors duration-200">
      {/* Top institutional navigation */}
      <header className="sticky top-0 z-30 border-b border-cd-border bg-cd-surface/95 backdrop-blur-sm">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          <Link to="/" className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#0F3D3E] text-[#EADCC8] ring-1 ring-cd-border">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div>
              <p className="text-sm font-semibold leading-none tracking-tight text-cd-text">
                CampusDesk
              </p>
              <p className="mt-0.5 hidden text-[11px] text-cd-text-muted sm:block">
                University Support Portal
              </p>
            </div>
          </Link>

          <nav aria-label="Public navigation" className="flex shrink-0 items-center gap-2">
            <ThemeToggle />
            {isAuthenticated ? (
              <Link
                to="/dashboard"
                className="inline-flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-cd-accent px-4 text-xs font-semibold text-white transition-colors hover:bg-cd-accent-hover sm:text-sm"
              >
                Dashboard
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            ) : (
              <>
                <Link
                  to="/register"
                  className="hidden h-9 shrink-0 items-center whitespace-nowrap rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 text-xs font-medium text-cd-text-secondary transition-colors hover:bg-cd-surface-muted sm:inline-flex"
                >
                  Create account
                </Link>
                <Link
                  to="/login"
                  className="inline-flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-cd-accent px-3.5 text-xs font-semibold text-white transition-colors hover:bg-cd-accent-hover sm:px-4 sm:text-sm"
                >
                  Sign in
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </>
            )}
          </nav>
        </div>
      </header>

      {/* Hero with restrained animated network backdrop */}
      <section className="relative overflow-hidden border-b border-cd-border bg-cd-surface">
        <NetworkBackdrop />

        <div className="cd-page-enter relative z-10 mx-auto flex max-w-4xl flex-col items-center px-4 py-20 text-center sm:px-6 sm:py-28 lg:py-32">
          <p className="rounded-full border border-cd-border bg-cd-surface-elevated/90 px-3 py-1 text-xs font-medium text-cd-text-secondary">
            University Helpdesk &amp; Policy Guidance
          </p>

          <h1 className="mt-6 max-w-3xl text-3xl font-semibold leading-tight tracking-tight text-cd-text sm:text-5xl">
            One campus. One place for every support request.
          </h1>

          <p className="mt-5 max-w-2xl text-base leading-relaxed text-cd-text-secondary sm:text-lg">
            CampusDesk brings students, faculty, university staff, and administrators together
            through one organized platform for campus information and departmental ticket
            resolution.
          </p>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            {isAuthenticated ? (
              <Link
                to="/dashboard"
                className="inline-flex h-11 items-center gap-2 rounded-lg bg-cd-accent px-6 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover"
              >
                Open CampusDesk Portal
                <ArrowRight className="h-4 w-4" />
              </Link>
            ) : (
              <>
                <Link
                  to="/login"
                  className="inline-flex h-11 items-center gap-2 rounded-lg bg-cd-accent px-6 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover"
                >
                  Sign in to CampusDesk
                  <ArrowRight className="h-4 w-4" />
                </Link>
                <Link
                  to="/register"
                  className="inline-flex h-11 items-center rounded-lg border border-cd-border bg-cd-surface-elevated px-5 text-sm font-medium text-cd-text transition-colors hover:bg-cd-surface-muted"
                >
                  Create student account
                </Link>
              </>
            )}
          </div>
        </div>
      </section>

      {/* Main overview sections */}
      <main className="mx-auto max-w-6xl space-y-16 px-4 py-16 sm:px-6 lg:px-8">
        {/* Role overview */}
        <section aria-labelledby="roles-heading">
          <div className="max-w-2xl">
            <h2
              id="roles-heading"
              className="text-xl font-semibold tracking-tight text-cd-text sm:text-2xl"
            >
              Built for every campus role
            </h2>
            <p className="mt-2 text-sm leading-relaxed text-cd-text-secondary">
              Each account accesses the workspace and permissions appropriate for its institutional
              responsibility.
            </p>
          </div>

          <div className="mt-8 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {ROLE_SUMMARIES.map((item) => (
              <div
                key={item.role}
                className="cd-card rounded-xl p-5"
              >
                <h3 className="text-sm font-semibold text-cd-text">{item.role}</h3>
                <p className="mt-2 text-sm leading-relaxed text-cd-text-secondary">
                  {item.summary}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* How requests move */}
        <section
          aria-labelledby="workflow-heading"
          className="cd-card overflow-hidden rounded-xl"
        >
          <div className="border-b border-cd-border bg-cd-surface-elevated/60 px-6 py-5">
            <h2
              id="workflow-heading"
              className="text-lg font-semibold tracking-tight text-cd-text sm:text-xl"
            >
              How support requests work
            </h2>
            <p className="mt-1 text-sm text-cd-text-secondary">
              From initial question to departmental resolution, with human confirmation before any
              ticket is created.
            </p>
          </div>

          <div className="grid grid-cols-1 divide-y divide-cd-border-subtle md:grid-cols-3 md:divide-x md:divide-y-0">
            {WORKFLOW_STEPS.map((item) => (
              <div key={item.step} className="p-6">
                <span className="cd-tabular font-mono text-xs font-semibold text-cd-interactive">
                  {item.step}
                </span>
                <h3 className="mt-2 text-sm font-semibold text-cd-text">{item.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-cd-text-secondary">
                  {item.detail}
                </p>
              </div>
            ))}
          </div>
        </section>
      </main>

      {/* Minimal institutional footer */}
      <footer className="border-t border-cd-border bg-cd-surface">
        <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-4 px-4 py-8 text-xs text-cd-text-muted sm:flex-row sm:items-center sm:px-6 lg:px-8">
          <div className="flex items-center gap-2">
            <GraduationCap className="h-4 w-4 text-cd-interactive" />
            <span className="font-medium text-cd-text-secondary">CampusDesk</span>
            <span>· University Support &amp; Ticket Platform</span>
          </div>
          <div className="flex items-center gap-4">
            <Link to="/login" className="hover:text-cd-text">
              Sign in
            </Link>
            <Link to="/register" className="hover:text-cd-text">
              Create account
            </Link>
          </div>
        </div>
      </footer>
    </div>
  )
}
