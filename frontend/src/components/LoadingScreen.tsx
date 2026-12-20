import { Loader2 } from 'lucide-react'

interface LoadingScreenProps {
  label?: string
}

export function LoadingScreen({ label = 'Loading…' }: LoadingScreenProps) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <div className="flex flex-col items-center gap-3 text-slate-600">
        <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        <p className="text-sm font-medium">{label}</p>
      </div>
    </div>
  )
}
