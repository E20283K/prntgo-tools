import { useRef, useState } from "react"

import type { VdpFieldSpec, VdpFieldType } from "@/lib/api"

interface VdpCanvasEditorProps {
  imageUrl: string
  widthMm: number
  heightMm: number
  fields: VdpFieldSpec[]
  selectedFieldId: string | null
  drawMode: boolean
  drawType: VdpFieldType
  activeRow: Record<string, string>
  activeRowIndex: number
  serverPreviewUrl: string | null
  onSelectField: (id: string | null) => void
  onCreateField: (rectMm: [number, number, number, number]) => void
  onUpdateFieldRect: (
    id: string,
    rectMm: [number, number, number, number]
  ) => void
}

function resolveClientPreviewValue(
  f: VdpFieldSpec,
  row: Record<string, string>,
  rowIndex: number
): string {
  if (f.field_type === "counter") {
    const n = f.counter_start + rowIndex * (f.counter_step || 1)
    return `${f.counter_prefix}${String(n).padStart(Math.max(1, f.counter_pad), "0")}${f.counter_suffix}`
  }
  const ci = new Map<string, string>()
  for (const [k, v] of Object.entries(row)) {
    ci.set(k.trim().toLowerCase(), (v ?? "").trim())
  }
  if (f.template_str && f.template_str.includes("{")) {
    return f.template_str.replace(/\{([A-Za-z0-9_-]+)\}/g, (_, key: string) => {
      return ci.get(key.trim().toLowerCase()) ?? ""
    })
  }
  const key = (f.column || f.name).trim().toLowerCase()
  return ci.get(key) || `{${f.column || f.name}}`
}

export function VdpCanvasEditor({
  imageUrl,
  widthMm,
  heightMm,
  fields,
  selectedFieldId,
  drawMode,
  drawType,
  activeRow,
  activeRowIndex,
  serverPreviewUrl,
  onSelectField,
  onCreateField,
  onUpdateFieldRect,
}: VdpCanvasEditorProps) {
  const boxRef = useRef<HTMLDivElement | null>(null)
  const [drawStart, setDrawStart] = useState<[number, number] | null>(null)
  const [drawCurr, setDrawCurr] = useState<[number, number] | null>(null)
  const [dragState, setDragState] = useState<{
    id: string
    kind: "move" | "resize"
    startX: number
    startY: number
    origRect: [number, number, number, number]
  } | null>(null)

  const clientToMm = (clientX: number, clientY: number): [number, number] => {
    const el = boxRef.current
    if (!el) return [0, 0]
    const r = el.getBoundingClientRect()
    const xMm = Math.max(
      0,
      Math.min(widthMm, ((clientX - r.left) / Math.max(1, r.width)) * widthMm)
    )
    const yMm = Math.max(
      0,
      Math.min(heightMm, ((clientY - r.top) / Math.max(1, r.height)) * heightMm)
    )
    return [Number(xMm.toFixed(2)), Number(yMm.toFixed(2))]
  }

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (drawMode && drawStart) {
      setDrawCurr(clientToMm(e.clientX, e.clientY))
      return
    }
    if (!dragState || !boxRef.current) return
    const r = boxRef.current.getBoundingClientRect()
    const dxMm = ((e.clientX - dragState.startX) / Math.max(1, r.width)) * widthMm
    const dyMm =
      ((e.clientY - dragState.startY) / Math.max(1, r.height)) * heightMm
    const [ox0, oy0, ox1, oy1] = dragState.origRect

    if (dragState.kind === "move") {
      const w = ox1 - ox0
      const h = oy1 - oy0
      const nx0 = Math.max(0, Math.min(widthMm - w, ox0 + dxMm))
      const ny0 = Math.max(0, Math.min(heightMm - h, oy0 + dyMm))
      onUpdateFieldRect(dragState.id, [
        Number(nx0.toFixed(2)),
        Number(ny0.toFixed(2)),
        Number((nx0 + w).toFixed(2)),
        Number((ny0 + h).toFixed(2)),
      ])
    } else {
      const nx1 = Math.max(ox0 + 2, Math.min(widthMm, ox1 + dxMm))
      const ny1 = Math.max(oy0 + 2, Math.min(heightMm, oy1 + dyMm))
      onUpdateFieldRect(dragState.id, [
        ox0,
        oy0,
        Number(nx1.toFixed(2)),
        Number(ny1.toFixed(2)),
      ])
    }
  }

  const handleMouseUp = () => {
    if (drawMode && drawStart && drawCurr) {
      const x0 = Math.min(drawStart[0], drawCurr[0])
      const y0 = Math.min(drawStart[1], drawCurr[1])
      const x1 = Math.max(drawStart[0], drawCurr[0])
      const y1 = Math.max(drawStart[1], drawCurr[1])
      if (x1 - x0 >= 2 && y1 - y0 >= 2) {
        onCreateField([
          Number(x0.toFixed(2)),
          Number(y0.toFixed(2)),
          Number(x1.toFixed(2)),
          Number(y1.toFixed(2)),
        ])
      }
    }
    setDrawStart(null)
    setDrawCurr(null)
    setDragState(null)
  }

  // Fit template inside preview container cleanly while keeping true aspect ratio
  const maxStageW = 420
  const maxStageH = 480
  const scale = Math.min(
    maxStageW / Math.max(widthMm, 1),
    maxStageH / Math.max(heightMm, 1)
  )
  const stageW = Math.max(90, widthMm * scale)
  const stageH = Math.max(90, heightMm * scale)

  return (
    <div
      className="flex min-h-[500px] flex-col items-center justify-center rounded-xl border bg-neutral-900/90 p-5 select-none"
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
    >
      {/* Top width ruler */}
      <div
        style={{ width: `${stageW}px` }}
        className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
      >
        <span className="h-px flex-1 bg-neutral-600" />
        <span>{widthMm} mm</span>
        <span className="h-px flex-1 bg-neutral-600" />
      </div>

      <div className="flex items-center gap-2">
        <div
          ref={boxRef}
          style={{ width: `${stageW}px`, height: `${stageH}px` }}
          onMouseDown={(e) => {
            if (!drawMode) {
              onSelectField(null)
              return
            }
            const pt = clientToMm(e.clientX, e.clientY)
            setDrawStart(pt)
            setDrawCurr(pt)
          }}
          className={`relative overflow-hidden bg-white shadow-2xl ${
            drawMode ? "cursor-crosshair" : "cursor-default"
          }`}
        >
          <img
            src={serverPreviewUrl || imageUrl}
            alt="VDP Shablon"
            draggable={false}
            className="pointer-events-none h-full w-full object-fill"
          />

          {/* Interactive Field Overlays (hidden when viewing raw server preview cleanly, or subtle outline) */}
          {fields.map((f) => {
            const [x0, y0, x1, y1] = f.rect_mm
            const isSelected = f.id === selectedFieldId
            const isBarcode = f.field_type !== "text" && f.field_type !== "counter"
            const previewVal = resolveClientPreviewValue(
              f,
              activeRow,
              activeRowIndex
            )
            return (
              <div
                key={f.id}
                style={{
                  left: `${(x0 / Math.max(1, widthMm)) * 100}%`,
                  top: `${(y0 / Math.max(1, heightMm)) * 100}%`,
                  width: `${((x1 - x0) / Math.max(1, widthMm)) * 100}%`,
                  height: `${((y1 - y0) / Math.max(1, heightMm)) * 100}%`,
                }}
                onMouseDown={(e) => {
                  if (drawMode) return
                  e.stopPropagation()
                  onSelectField(f.id)
                  setDragState({
                    id: f.id,
                    kind: "move",
                    startX: e.clientX,
                    startY: e.clientY,
                    origRect: [...f.rect_mm] as [number, number, number, number],
                  })
                }}
                className={`absolute flex items-center justify-center border transition-shadow ${
                  drawMode ? "pointer-events-none" : "cursor-move"
                } ${
                  isSelected
                    ? "z-20 border-2 border-amber-400 bg-amber-400/15 ring-2 ring-amber-400/40"
                    : isBarcode
                      ? "z-10 border-sky-500/80 bg-sky-500/10"
                      : "z-10 border-emerald-500/80 bg-emerald-500/10"
                }`}
              >
                {!serverPreviewUrl && (
                  <span
                    className={`pointer-events-none truncate px-1 text-[10px] font-semibold ${
                      isBarcode
                        ? "text-sky-900 dark:text-sky-200"
                        : "text-emerald-950 dark:text-emerald-100"
                    }`}
                    style={{
                      backgroundColor:
                        f.cover_existing && f.cover_mode !== "transparent"
                          ? f.cover_mode === "white"
                            ? "rgba(255,255,255,0.88)"
                            : "rgba(255,255,255,0.75)"
                          : "transparent",
                    }}
                  >
                    {isBarcode ? `[${f.field_type.toUpperCase()}] ` : ""}
                    {previewVal}
                  </span>
                )}

                {/* Tag badge */}
                <span
                  className={`pointer-events-none absolute -top-4 left-0 rounded px-1 py-0 text-[9px] font-bold text-white shadow ${
                    isSelected
                      ? "bg-amber-600"
                      : isBarcode
                        ? "bg-sky-600"
                        : "bg-emerald-600"
                  }`}
                >
                  {f.name}
                </span>

                {/* Bottom-right resize handle */}
                {!drawMode && isSelected && (
                  <div
                    onMouseDown={(e) => {
                      e.stopPropagation()
                      setDragState({
                        id: f.id,
                        kind: "resize",
                        startX: e.clientX,
                        startY: e.clientY,
                        origRect: [...f.rect_mm] as [
                          number,
                          number,
                          number,
                          number,
                        ],
                      })
                    }}
                    className="absolute -right-1.5 -bottom-1.5 size-3 cursor-nwse-resize rounded-xs border border-white bg-amber-500 shadow"
                  />
                )}
              </div>
            )
          })}

          {/* Active Rubberband Draw Box */}
          {drawMode && drawStart && drawCurr && (
            <div
              style={{
                left: `${(Math.min(drawStart[0], drawCurr[0]) / Math.max(1, widthMm)) * 100}%`,
                top: `${(Math.min(drawStart[1], drawCurr[1]) / Math.max(1, heightMm)) * 100}%`,
                width: `${(Math.abs(drawCurr[0] - drawStart[0]) / Math.max(1, widthMm)) * 100}%`,
                height: `${(Math.abs(drawCurr[1] - drawStart[1]) / Math.max(1, heightMm)) * 100}%`,
              }}
              className="pointer-events-none absolute z-30 border-2 border-dashed border-amber-400 bg-amber-400/20"
            >
              <span className="absolute -top-4 left-0 rounded bg-amber-600 px-1 text-[9px] font-bold text-white">
                + {drawType.toUpperCase()}
              </span>
            </div>
          )}
        </div>

        {/* Right height ruler */}
        <div
          style={{ height: `${stageH}px` }}
          className="flex flex-col items-center justify-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
        >
          <span className="w-px flex-1 bg-neutral-600" />
          <span className="[writing-mode:vertical-rl]">{heightMm} mm</span>
          <span className="w-px flex-1 bg-neutral-600" />
        </div>
      </div>
    </div>
  )
}
