import type { ReactNode } from 'react'

interface PageHeaderProps {
  title: string
  description: string
  actions?: ReactNode
}

export function PageHeader({ title, description, actions }: PageHeaderProps) {
  return (
    <div className="flex flex-col justify-between gap-3 border-b border-cd-border-subtle pb-5 sm:flex-row sm:items-end">
      <div className="min-w-0">
        <h2 className="text-xl font-semibold tracking-tight text-cd-text sm:text-2xl">
          {title}
        </h2>
        <p className="mt-1 text-sm text-cd-text-secondary">{description}</p>
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}
