import { useEffect, useRef } from 'react'

interface NodePoint {
  x: number
  y: number
  vx: number
  vy: number
  r: number
}

/**
 * Restrained institutional network backdrop for public entry screens.
 * Lightweight canvas rendering respecting prefers-reduced-motion.
 */
export function NetworkBackdrop() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const reducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let rafId = 0
    let width = 0
    let height = 0

    const points: NodePoint[] = Array.from({ length: 24 }, (_, i) => ({
      x: ((i * 137) % 100) / 100,
      y: ((i * 251) % 100) / 100,
      vx: (((i % 5) - 2) * 0.00018) || 0.00012,
      vy: ((((i + 2) % 5) - 2) * 0.00016) || -0.00012,
      r: (i % 3) + 1.5,
    }))

    const resize = () => {
      const rect = canvas.getBoundingClientRect()
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      width = rect.width
      height = rect.height
      canvas.width = Math.max(1, Math.floor(width * dpr))
      canvas.height = Math.max(1, Math.floor(height * dpr))
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    }

    const drawFrame = () => {
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark'
      const lineRgb = isDark ? '127, 179, 184' : '15, 61, 62'
      const nodeRgb = isDark ? '234, 220, 200' : '46, 111, 115'

      ctx.clearRect(0, 0, width, height)

      for (let i = 0; i < points.length; i++) {
        const p = points[i]
        if (!reducedMotion) {
          p.x += p.vx
          p.y += p.vy
          if (p.x < 0.04 || p.x > 0.96) p.vx *= -1
          if (p.y < 0.04 || p.y > 0.96) p.vy *= -1
        }
      }

      const maxDist = Math.min(width, height) * 0.34
      for (let i = 0; i < points.length; i++) {
        const ax = points[i].x * width
        const ay = points[i].y * height
        for (let j = i + 1; j < points.length; j++) {
          const bx = points[j].x * width
          const by = points[j].y * height
          const dist = Math.hypot(ax - bx, ay - by)
          if (dist < maxDist) {
            const alpha = (1 - dist / maxDist) * (isDark ? 0.18 : 0.14)
            ctx.strokeStyle = `rgba(${lineRgb}, ${alpha.toFixed(3)})`
            ctx.lineWidth = 1
            ctx.beginPath()
            ctx.moveTo(ax, ay)
            ctx.lineTo(bx, by)
            ctx.stroke()
          }
        }
      }

      for (let i = 0; i < points.length; i++) {
        const px = points[i].x * width
        const py = points[i].y * height
        ctx.fillStyle = `rgba(${nodeRgb}, ${isDark ? 0.34 : 0.28})`
        ctx.beginPath()
        ctx.arc(px, py, points[i].r, 0, Math.PI * 2)
        ctx.fill()
      }

      if (!reducedMotion) {
        rafId = window.requestAnimationFrame(drawFrame)
      }
    }

    resize()
    drawFrame()
    window.addEventListener('resize', resize)
    return () => {
      window.removeEventListener('resize', resize)
      if (rafId) window.cancelAnimationFrame(rafId)
    }
  }, [])

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 h-full w-full"
    />
  )
}
