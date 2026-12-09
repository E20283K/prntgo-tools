import {
  ArrowDown,
  ArrowDownLeft,
  ArrowDownRight,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  ArrowUpLeft,
  ArrowUpRight,
} from "lucide-react"

import { ANCHOR_CELLS } from "@/lib/anchors"
import type { AnchorPoint } from "@/lib/api"
import { cn } from "@/lib/utils"

interface AnchorGridProps {
  value: AnchorPoint
  onChange: (anchor: AnchorPoint) => void
  dwMm?: number
  dhMm?: number
  className?: string
}

function renderDirectionArrow(dx: number, dy: number, isShrink: boolean) {
  const cls = cn(
    "size-3.5 stroke-[2.5]",
    isShrink
      ? "text-amber-600 dark:text-amber-400"
      : "text-emerald-600 dark:text-emerald-400"
  )
  if (dx === 0 && dy < 0) return <ArrowUp className={cls} />
  if (dx === 0 && dy > 0) return <ArrowDown className={cls} />
  if (dx < 0 && dy === 0) return <ArrowLeft className={cls} />
  if (dx > 0 && dy === 0) return <ArrowRight className={cls} />
  if (dx < 0 && dy < 0) return <ArrowUpLeft className={cls} />
  if (dx > 0 && dy < 0) return <ArrowUpRight className={cls} />
  if (dx < 0 && dy > 0) return <ArrowDownLeft className={cls} />
  if (dx > 0 && dy > 0) return <ArrowDownRight className={cls} />
  return null
}

export function AnchorGrid({
  value,
  onChange,
  dwMm = 0,
  dhMm = 0,
  className,
}: AnchorGridProps) {
  const activeCell =
    ANCHOR_CELLS.find((c) => c.key === value) ?? ANCHOR_CELLS[7]

  const hasDw = Math.abs(dwMm) > 0.05
  const hasDh = Math.abs(dhMm) > 0.05

  return (
    <div className={cn("inline-flex flex-col items-center gap-2", className)}>
      <div
        role="radiogroup"
        aria-label="Anker nuqtasi"
        className="relative grid grid-cols-3 gap-2 rounded-xl border bg-muted/40 p-2.5"
      >
        {/* Outer connecting frame wire (matches CorelDRAW / Illustrator 9-point box) */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-[22px] rounded-xs border-2 border-border"
        />

        {ANCHOR_CELLS.map((cell) => {
          const isActive = cell.key === value
          const relX = cell.col - activeCell.col
          const relY = cell.row - activeCell.row
          const isImmediateNeighbor =
            !isActive && Math.abs(relX) <= 1 && Math.abs(relY) <= 1

          let arrowNode = null
          if (isImmediateNeighbor) {
            if (relY === 0 && relX !== 0 && hasDw) {
              const dirX = dwMm > 0 ? relX : -relX
              arrowNode = renderDirectionArrow(dirX, 0, dwMm < 0)
            } else if (relX === 0 && relY !== 0 && hasDh) {
              const dirY = dhMm > 0 ? relY : -relY
              arrowNode = renderDirectionArrow(0, dirY, dhMm < 0)
            } else if (relX !== 0 && relY !== 0 && hasDw && hasDh) {
              const dirX = dwMm > 0 ? relX : -relX
              const dirY = dhMm > 0 ? relY : -relY
              arrowNode = renderDirectionArrow(dirX, dirY, dwMm < 0 || dhMm < 0)
            }
          }

          return (
            <button
              key={cell.key}
              type="button"
              role="radio"
              aria-checked={isActive}
              aria-label={cell.label}
              title={`${cell.label} — ${cell.hint}`}
              onClick={() => onChange(cell.key)}
              className={cn(
                "relative z-10 flex size-8 cursor-pointer items-center justify-center rounded-md border-2 transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                isActive
                  ? "border-primary bg-primary text-primary-foreground shadow-sm ring-2 ring-primary/25 scale-105"
                  : "border-border bg-background hover:border-foreground/50 hover:bg-muted"
              )}
            >
              {isActive ? (
                <span className="size-2.5 rounded-xs bg-primary-foreground" />
              ) : arrowNode ? (
                arrowNode
              ) : (
                <span className="size-1.5 rounded-xs bg-muted-foreground/45" />
              )}
            </button>
          )
        })}
      </div>

      <div className="text-center">
        <div className="text-xs font-medium">{activeCell.label}</div>
        <div className="text-[11px] text-muted-foreground max-w-[220px] leading-snug">
          {activeCell.hint}
        </div>
      </div>
    </div>
  )
}
