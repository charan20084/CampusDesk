import { Moon, Sun } from 'lucide-react'
import { useTheme } from '../theme/ThemeContext'

interface ThemeToggleProps {
  compact?: boolean
}

export function ThemeToggle({ compact = false }: ThemeToggleProps) {
  const { isDark, toggleTheme } = useTheme()

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
      aria-pressed={isDark}
      title={isDark ? 'Current theme: Dark — switch to Light' : 'Current theme: Light — switch to Dark'}
      className={`inline-flex items-center justify-center gap-2 rounded-lg border border-cd-border bg-cd-surface-elevated text-cd-text transition-colors hover:border-cd-interactive hover:bg-cd-interactive-soft ${
        compact ? 'h-9 w-9 p-0' : 'px-3 py-1.5 text-xs font-medium'
      }`}
    >
      {isDark ? (
        <Sun className="h-4 w-4 text-cd-highlight" aria-hidden="true" />
      ) : (
        <Moon className="h-4 w-4 text-cd-brand-text" aria-hidden="true" />
      )}
      {!compact && <span>{isDark ? 'Dark' : 'Light'}</span>}
    </button>
  )
}
