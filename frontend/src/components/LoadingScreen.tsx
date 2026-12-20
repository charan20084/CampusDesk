import { Loader2 } from 'lucide-react'

interface LoadingScreenProps {
  label?: string
}

export function LoadingScreen({ label = 'Loading…' }: LoadingScreenProps) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-cd-bg px-4">
      <div className="flex flex-col items-center gap-3 text-cd-text-secondary">
        <Loader2 className="h-6 w-6 animate-spin text-cd-interactive" />
        <p className="text-sm font-medium">{label}</p>
      </div>
    </div>
  )
}
