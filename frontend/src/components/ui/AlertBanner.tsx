import { AlertCircle, CheckCircle2 } from 'lucide-react'

interface AlertBannerProps {
  variant: 'success' | 'error'
  message: string
}

export function AlertBanner({ variant, message }: AlertBannerProps) {
  const isSuccess = variant === 'success'
  return (
    <div
      role={isSuccess ? 'status' : 'alert'}
      className={`flex items-start gap-2.5 rounded-lg border px-4 py-2.5 text-sm ${
        isSuccess
          ? 'border-cd-success-border bg-cd-success-bg text-cd-success-text'
          : 'border-cd-danger-border bg-cd-danger-bg text-cd-danger-text'
      }`}
    >
      {isSuccess ? (
        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
      ) : (
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
      )}
      <span>{message}</span>
    </div>
  )
}
