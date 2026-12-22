import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  Barcode,
  BookOpen,
  CheckCircle2,
  Crop,
  Cylinder,
  Download,
  Expand,
  FileCheck2,
  FileSearch,
  LayoutGrid,
  Link2,
  Loader2,
  Palette,
  RotateCcw,
  Ruler,
  Sparkles,
  UploadCloud,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Separator } from "@/components/ui/separator"
import { Switch } from "@/components/ui/switch"
import { AnchorGrid } from "@/components/AnchorGrid"
import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
import { ANCHOR_FACTORS_MAP, getAnchorLabel } from "@/lib/anchors"
import {
  apiFetch,
  jobCdrBundleUrl,
  jobFileUrl,
  type AnchorPoint,
  type BleedDielineHandoff,
  type ColorStudioHandoff,
  type FolderHandoff,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type ResizerBorderMode,
  type ResizerHandoff,
  type ResizerInspectItem,
  type ResizerInspectResponse,
  type ResizerMode,
  type ResizerRunResponse,
  type ResizerStitchStyle,
  type VdpHandoff,
} from "@/lib/api"

interface ResizerTabProps {
  handoff: ResizerHandoff | null
  onClearHandoff: () => void
  onSendToFolder: (handoff: FolderHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
  onSendToVdp: (handoff: VdpHandoff) => void
  onSendToColorStudio: (handoff: ColorStudioHandoff) => void
  onSendToBleed: (handoff: BleedDielineHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
}

interface ResizeSettings {
  mode: ResizerMode
  targetW: string
  targetH: string
  deltaW: string
  deltaH: string
  anchor: AnchorPoint
  borderMode: ResizerBorderMode
  borderWidthMm: string
  extendBackground: boolean
  stitchMarkEnabled: boolean
  stitchMarkStyle: ResizerStitchStyle
}

interface ComputedGeometry {
  origW: number
  origH: number
  newW: number
  newH: number
  dw: number
  dh: number
  padLeft: number
  padRight: number
  padTop: number
  padBottom: number
  valid: boolean
  hasOverflow: boolean
}

const DEFAULT_SETTINGS: ResizeSettings = {
  mode: "exact",
  targetW: "",
  targetH: "",
  deltaW: "0",
  deltaH: "10",
  anchor: "bottom-center",
  borderMode: "auto",
  borderWidthMm: "",
  extendBackground: true,
  stitchMarkEnabled: false,
  stitchMarkStyle: "dashed",
}

const BORDER_MODE_LABELS: Record<ResizerBorderMode, string> = {
  auto: "Avto (bor bo'lsa yangilash)",
  always: "Har doim ramka chizish",
  none: "Ramkasiz (faqat sahifa o'lchami)",
}

const STITCH_STYLE_LABELS: Record<ResizerStitchStyle, string> = {
  dashed: "Uzuk-uzuk chiziq (dashed)",
  ticks: "Chetki belgilar (2 mm tick)",
}

function round2(n: number): number {
  return Math.round(n * 100) / 100
}

function formatSignedMm(v: number): string {
  const r = round2(v)
  if (Math.abs(r) < 0.01) return "0 mm"
  return `${r > 0 ? "+" : ""}${r} mm`
}

function computeItemGeometry(
  item: ResizerInspectItem,
  settings: ResizeSettings
): ComputedGeometry {
  const origW = item.width_mm
  const origH = item.height_mm

  let newW = origW
  let newH = origH
  if (settings.mode === "delta") {
    const dwInput = parseFloat(settings.deltaW)
    const dhInput = parseFloat(settings.deltaH)
    newW = round2(origW + (Number.isFinite(dwInput) ? dwInput : 0))
    newH = round2(origH + (Number.isFinite(dhInput) ? dhInput : 0))
  } else {
    const tw = parseFloat(settings.targetW)
    const th = parseFloat(settings.targetH)
    newW = Number.isFinite(tw) && tw > 0 ? round2(tw) : origW
    newH = Number.isFinite(th) && th > 0 ? round2(th) : origH
  }

  const valid = newW >= 5 && newH >= 5 && newW <= 2000 && newH <= 2000
  const dw = round2(newW - origW)
  const dh = round2(newH - origH)
  const [fx, fy] = ANCHOR_FACTORS_MAP[settings.anchor] ?? [0.5, 1]

  const padLeft = round2(dw * fx)
  const padRight = round2(dw * (1 - fx))
  const padTop = round2(dh * fy)
  const padBottom = round2(dh * (1 - fy))

  let hasOverflow = false
  if (item.content_bbox_mm && (dw < -0.05 || dh < -0.05)) {
    const [cx0, cy0, cx1, cy1] = item.content_bbox_mm
    const nx0 = cx0 + padLeft
    const ny0 = cy0 + padTop
    const nx1 = cx1 + padLeft
    const ny1 = cy1 + padTop
    if (nx0 < -0.25 || ny0 < -0.25 || nx1 > newW + 0.25 || ny1 > newH + 0.25) {
      hasOverflow = true
    }
  }

  return {
    origW,
    origH,
    newW,
    newH,
    dw,
    dh,
    padLeft,
    padRight,
    padTop,
    padBottom,
    valid,
    hasOverflow,
  }
}

export function ResizerTab({
  handoff,
  onClearHandoff,
  onSendToFolder,
  onSendToPdfPrep,
  onSendToVdp,
  onSendToColorStudio,
  onSendToBleed,
  onSendToProof,
  onSendToLabelImp,
  onSendToPrintImp,
}: ResizerTabProps) {
  const corel = useCorelSettings()

  const [dragOver, setDragOver] = useState(false)
  const [inspecting, setInspecting] = useState(false)
  const [inspectData, setInspectData] =
    useState<ResizerInspectResponse | null>(null)
  const [sourceSummary, setSourceSummary] = useState<string>("")

  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({})
  const [focusedId, setFocusedId] = useState<string | null>(null)

  const [editScope, setEditScope] = useState<"global" | "item">("global")
  const [globalSettings, setGlobalSettings] =
    useState<ResizeSettings>(DEFAULT_SETTINGS)
  const [itemOverrides, setItemOverrides] = useState<
    Record<string, Partial<ResizeSettings>>
  >({})

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<ResizerRunResponse | null>(null)
  const [previewResultIdx, setPreviewResultIdx] = useState<number>(0)

  const pageTopRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const resultRef = useRef<HTMLDivElement>(null)
  const lastHandoffKeyRef = useRef<string | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const runAbortRef = useRef<AbortController | null>(null)
  const reqSeqRef = useRef(0)

  const hasModifiedGlobalSettings =
    globalSettings.mode !== DEFAULT_SETTINGS.mode ||
    globalSettings.targetW !== DEFAULT_SETTINGS.targetW ||
    globalSettings.targetH !== DEFAULT_SETTINGS.targetH ||
    globalSettings.deltaW !== DEFAULT_SETTINGS.deltaW ||
    globalSettings.deltaH !== DEFAULT_SETTINGS.deltaH ||
    globalSettings.anchor !== DEFAULT_SETTINGS.anchor ||
    globalSettings.borderMode !== DEFAULT_SETTINGS.borderMode ||
    globalSettings.borderWidthMm !== DEFAULT_SETTINGS.borderWidthMm ||
    globalSettings.extendBackground !== DEFAULT_SETTINGS.extendBackground ||
    globalSettings.stitchMarkEnabled !== DEFAULT_SETTINGS.stitchMarkEnabled ||
    globalSettings.stitchMarkStyle !== DEFAULT_SETTINGS.stitchMarkStyle

  const canReset = Boolean(
    handoff ||
      inspecting ||
      inspectData ||
      sourceSummary ||
      Object.keys(itemOverrides).length > 0 ||
      editScope !== "global" ||
      running ||
      result ||
      hasModifiedGlobalSettings
  )

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1
      inspectAbortRef.current?.abort()
      runAbortRef.current?.abort()
    }
  }, [])

  function handleResetAll(options?: { scrollToTop?: boolean }) {
    reqSeqRef.current += 1
    inspectAbortRef.current?.abort()
    inspectAbortRef.current = null
    runAbortRef.current?.abort()
    runAbortRef.current = null
    lastHandoffKeyRef.current = null

    if (handoff) {
      onClearHandoff()
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = ""
    }

    setDragOver(false)
    setInspecting(false)
    setInspectData(null)
    setSourceSummary("")
    setSelectedIds({})
    setFocusedId(null)
    setEditScope("global")
    setGlobalSettings({ ...DEFAULT_SETTINGS })
    setItemOverrides({})
    setRunning(false)
    setResult(null)
    setPreviewResultIdx(0)

    toast.success("Ramka o'lchami tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  const applyInspectPayload = useCallback(
    (data: ResizerInspectResponse, summaryLabel: string) => {
      setInspectData(data)
      setSourceSummary(summaryLabel)
      setResult(null)
      setItemOverrides({})
      setEditScope("global")

      const nextSelected: Record<string, boolean> = {}
      for (const item of data.items) {
        nextSelected[item.id] = true
      }
      setSelectedIds(nextSelected)
      setFocusedId(data.items[0]?.id ?? null)

      const first = data.items[0]
      if (first) {
        const hasMixedSizes = data.items.some(
          (it) =>
            Math.abs(it.width_mm - first.width_mm) > 0.5 ||
            Math.abs(it.height_mm - first.height_mm) > 0.5
        )
        setGlobalSettings((prev) => ({
          ...prev,
          mode: hasMixedSizes ? "delta" : "exact",
          targetW: String(first.width_mm),
          targetH: String(first.height_mm),
          deltaW: "0",
          deltaH: "0",
          anchor: "bottom-center",
        }))
      }
    },
    []
  )

  const runInspect = useCallback(
    async (
      filesToUpload: File[] | null,
      activeHandoff: ResizerHandoff | null
    ) => {
      const seq = ++reqSeqRef.current
      inspectAbortRef.current?.abort()
      const controller = new AbortController()
      inspectAbortRef.current = controller
      setInspecting(true)
      try {
        const fd = new FormData()
        if (activeHandoff) {
          fd.append("from_job_id", activeHandoff.job_id)
          fd.append(
            "from_filenames_json",
            JSON.stringify(activeHandoff.filenames)
          )
        }
        if (filesToUpload) {
          for (const f of filesToUpload) {
            fd.append("files", f)
          }
        }

        const res = await apiFetch("/api/resizer/inspect", {
          method: "POST",
          body: fd,
          signal: controller.signal,
        })
        const data: ResizerInspectResponse = await res.json()
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        const label = activeHandoff
          ? activeHandoff.source_label || `${activeHandoff.filenames.length} ta fayl`
          : filesToUpload && filesToUpload.length === 1
            ? filesToUpload[0].name
            : `${filesToUpload?.length ?? data.files_count} ta PDF fayl`

        applyInspectPayload(data, label)
        toast.success(
          `${data.total_pages} ta sahifa yuklandi (${data.files_count} ta fayl)`
        )
      } catch (err) {
        if (
          reqSeqRef.current !== seq ||
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return
        }
        toast.error(err instanceof Error ? err.message : "PDF tahlilida xatolik")
      } finally {
        if (reqSeqRef.current === seq) {
          setInspecting(false)
        }
      }
    },
    [applyInspectPayload]
  )

  // Auto-inspect whenever a new handoff arrives from Dizayn Ajratish
  useEffect(() => {
    if (!handoff) {
      lastHandoffKeyRef.current = null
      return
    }
    const key = `${handoff.job_id}:${handoff.filenames.join(",")}`
    if (lastHandoffKeyRef.current === key) return
    lastHandoffKeyRef.current = key
    void runInspect(null, handoff)
  }, [handoff, runInspect])

  async function handleFilesChosen(incomingList: FileList | File[]) {
    const pdfs = Array.from(incomingList).filter((f) =>
      f.name.toLowerCase().endsWith(".pdf")
    )
    if (pdfs.length === 0) {
      toast.error("Iltimos, faqat .pdf formatidagi fayl(lar)ni tanlang.")
      return
    }
    if (handoff) {
      onClearHandoff()
    }
    await runInspect(pdfs, null)
  }

  const items = useMemo(() => inspectData?.items ?? [], [inspectData])

  const selectedItems = useMemo(
    () => items.filter((it) => selectedIds[it.id] !== false),
    [items, selectedIds]
  )

  const focusedItem = useMemo(
    () => items.find((it) => it.id === focusedId) ?? items[0] ?? null,
    [items, focusedId]
  )

  const getEffectiveSettings = useCallback(
    (item: ResizerInspectItem): ResizeSettings => {
      const ov = itemOverrides[item.id]
      if (!ov) return globalSettings
      return { ...globalSettings, ...ov }
    },
    [globalSettings, itemOverrides]
  )

  const activeSettings: ResizeSettings = useMemo(() => {
    if (editScope === "item" && focusedItem) {
      return getEffectiveSettings(focusedItem)
    }
    return globalSettings
  }, [editScope, focusedItem, getEffectiveSettings, globalSettings])

  const focusedHasOverride = Boolean(
    focusedItem &&
      itemOverrides[focusedItem.id] &&
      Object.keys(itemOverrides[focusedItem.id]).length > 0
  )

  const focusedEffectiveSettings = useMemo(() => {
    if (!focusedItem) return globalSettings
    return getEffectiveSettings(focusedItem)
  }, [focusedItem, getEffectiveSettings, globalSettings])

  const focusedGeometry = useMemo(() => {
    if (!focusedItem) return null
    return computeItemGeometry(focusedItem, focusedEffectiveSettings)
  }, [focusedItem, focusedEffectiveSettings])

  function updateSettings(patch: Partial<ResizeSettings>) {
    if (editScope === "item" && focusedItem) {
      setItemOverrides((prev) => ({
        ...prev,
        [focusedItem.id]: {
          ...(prev[focusedItem.id] ?? {}),
          ...patch,
        },
      }))
    } else {
      setGlobalSettings((prev) => ({ ...prev, ...patch }))
    }
  }

  function clearFocusedOverride() {
    if (!focusedItem) return
    setItemOverrides((prev) => {
      const next = { ...prev }
      delete next[focusedItem.id]
      return next
    })
    setEditScope("global")
  }

  function handleModeSwitch(nextMode: ResizerMode) {
    if (nextMode === activeSettings.mode) return
    if (focusedItem && focusedGeometry) {
      if (nextMode === "delta") {
        updateSettings({
          mode: "delta",
          deltaW: String(round2(focusedGeometry.dw)),
          deltaH: String(round2(focusedGeometry.dh)),
        })
      } else {
        updateSettings({
          mode: "exact",
          targetW: String(round2(focusedGeometry.newW)),
          targetH: String(round2(focusedGeometry.newH)),
        })
      }
    } else {
      updateSettings({ mode: nextMode })
    }
  }

  function applySewingPreset(
    anchor: AnchorPoint,
    addW: number,
    addH: number
  ) {
    if (!focusedItem) return
    if (activeSettings.mode === "delta") {
      updateSettings({
        anchor,
        deltaW: String(round2(addW)),
        deltaH: String(round2(addH)),
      })
    } else {
      updateSettings({
        anchor,
        targetW: String(round2(focusedItem.width_mm + addW)),
        targetH: String(round2(focusedItem.height_mm + addH)),
      })
    }
  }

  function resetDimensionsToOriginal() {
    if (!focusedItem) return
    if (activeSettings.mode === "delta") {
      updateSettings({ deltaW: "0", deltaH: "0" })
    } else {
      updateSettings({
        targetW: String(focusedItem.width_mm),
        targetH: String(focusedItem.height_mm),
      })
    }
  }

  async function handleRunResize() {
    if (!inspectData) {
      toast.error("Avval PDF fayl yuklang.")
      return
    }
    if (selectedItems.length === 0) {
      toast.error("O'zgartirish uchun kamida bitta sahifani belgilang.")
      return
    }

    // Validate all selected items before sending
    const payloadItems = []
    for (const item of selectedItems) {
      const eff = getEffectiveSettings(item)
      const geom = computeItemGeometry(item, eff)
      if (!geom.valid) {
        toast.error(
          `${item.label}: yangi o'lcham (${geom.newW}×${geom.newH} mm) 5–2000 mm oralig'ida bo'lishi kerak.`
        )
        return
      }
      const ov = itemOverrides[item.id]
      const bwNum = parseFloat(eff.borderWidthMm)
      payloadItems.push({
        id: item.id,
        file_index: item.file_index,
        page_index: item.page_index,
        filename: item.filename,
        stored_filename: item.stored_filename,
        label: item.label,
        ...(ov
          ? {
              mode: eff.mode,
              target_w_mm:
                eff.mode === "exact" ? parseFloat(eff.targetW) || item.width_mm : null,
              target_h_mm:
                eff.mode === "exact" ? parseFloat(eff.targetH) || item.height_mm : null,
              delta_w_mm: eff.mode === "delta" ? parseFloat(eff.deltaW) || 0 : 0,
              delta_h_mm: eff.mode === "delta" ? parseFloat(eff.deltaH) || 0 : 0,
              anchor: eff.anchor,
              border_mode: eff.borderMode,
              border_width_mm: Number.isFinite(bwNum) && bwNum > 0 ? bwNum : null,
              extend_background: eff.extendBackground,
              stitch_mark_enabled: eff.stitchMarkEnabled,
              stitch_mark_style: eff.stitchMarkStyle,
            }
          : {}),
      })
    }

    const globalBwNum = parseFloat(globalSettings.borderWidthMm)

    const seq = ++reqSeqRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    try {
      const res = await apiFetch("/api/resizer/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: inspectData.source_job_id,
          items: payloadItems,
          mode: globalSettings.mode,
          target_w_mm:
            globalSettings.mode === "exact"
              ? parseFloat(globalSettings.targetW) || null
              : null,
          target_h_mm:
            globalSettings.mode === "exact"
              ? parseFloat(globalSettings.targetH) || null
              : null,
          delta_w_mm:
            globalSettings.mode === "delta"
              ? parseFloat(globalSettings.deltaW) || 0
              : 0,
          delta_h_mm:
            globalSettings.mode === "delta"
              ? parseFloat(globalSettings.deltaH) || 0
              : 0,
          anchor: globalSettings.anchor,
          border_mode: globalSettings.borderMode,
          border_width_mm:
            Number.isFinite(globalBwNum) && globalBwNum > 0
              ? globalBwNum
              : null,
          extend_background: globalSettings.extendBackground,
          stitch_mark_enabled: globalSettings.stitchMarkEnabled,
          stitch_mark_style: globalSettings.stitchMarkStyle,
        }),
      })
      const data: ResizerRunResponse = await res.json()
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setResult(data)
      setPreviewResultIdx(0)
      toast.success(
        `${data.items_count} ta etiketka ramka o'lchami vektor sifatda yangilandi!`
      )
      window.setTimeout(() => {
        resultRef.current?.scrollIntoView({ behavior: "smooth" })
      }, 120)
    } catch (err) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === "AbortError")
      ) {
        return
      }
      toast.error(
        err instanceof Error ? err.message : "Ramka o'lchamini o'zgartirishda xatolik"
      )
    } finally {
      if (reqSeqRef.current === seq) {
        setRunning(false)
      }
    }
  }

  // Live preview visual layout metrics
  const previewMetrics = useMemo(() => {
    if (!focusedItem || !focusedGeometry || !focusedGeometry.valid) return null
    const maxStageW = 390
    const maxStageH = 440
    const scale = Math.min(
      maxStageW / Math.max(1, focusedGeometry.newW),
      maxStageH / Math.max(1, focusedGeometry.newH)
    )
    const frameW = Math.max(24, focusedGeometry.newW * scale)
    const frameH = Math.max(24, focusedGeometry.newH * scale)
    const origW = focusedItem.width_mm * scale
    const origH = focusedItem.height_mm * scale
    const leftPx = focusedGeometry.padLeft * scale
    const topPx = focusedGeometry.padTop * scale

    const showBorder =
      focusedEffectiveSettings.borderMode === "always" ||
      (focusedEffectiveSettings.borderMode === "auto" &&
        focusedItem.has_outer_border)

    const borderColor =
      focusedItem.border_color_hex &&
      focusedEffectiveSettings.borderMode !== "none"
        ? focusedItem.border_color_hex
        : "#111827"

    const bgColor =
      focusedEffectiveSettings.extendBackground &&
      focusedItem.has_background_fill &&
      focusedItem.background_fill_hex
        ? focusedItem.background_fill_hex
        : "#ffffff"

    return {
      scale,
      frameW,
      frameH,
      origW,
      origH,
      leftPx,
      topPx,
      padTopPx: Math.max(0, focusedGeometry.padTop * scale),
      padBottomPx: Math.max(0, focusedGeometry.padBottom * scale),
      padLeftPx: Math.max(0, focusedGeometry.padLeft * scale),
      padRightPx: Math.max(0, focusedGeometry.padRight * scale),
      showBorder,
      borderColor,
      bgColor,
    }
  }, [focusedItem, focusedGeometry, focusedEffectiveSettings])

  return (
    <div ref={pageTopRef} className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
            <Expand className="size-5 text-muted-foreground" />
            Etiketka O'lchami va Tikish Joyi (Ramka O'lchami)
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Ajratilgan etiketka (masalan 30×120 mm) ning ichki kontentini 1:1
            o'zgartirmasdan, faqat tashqi ramka chizig'i va sahifa o'lchamini 9
            nuqtali anker bo'yicha kengaytirish (tikish joyi qo'shish) yoki
            kichraytirish.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => handleResetAll()}
            disabled={!canReset}
            title="Yuklangan fayllar, barcha o'lcham/ramka sozlamalari va natijalarni tozalab, hammasini qaytadan boshlash"
          >
            <RotateCcw />
            <span>Tozalash</span>
          </Button>
        </div>
      </div>

      {/* Active Handoff Banner */}
      {handoff && (
        <Alert className="border-emerald-500/40 bg-emerald-500/5">
          <Link2 className="size-4 text-emerald-600" />
          <AlertTitle className="flex items-center justify-between gap-2 text-sm">
            <span>
              Dizayn Ajratishdan qabul qilindi:{" "}
              <strong>{handoff.source_label || `${handoff.filenames.length} ta PDF`}</strong>
            </span>
            <Button
              variant="ghost"
              size="xs"
              onClick={() => {
                onClearHandoff()
              }}
            >
              <X className="size-3.5" />
              <span>Uzish</span>
            </Button>
          </AlertTitle>
          <AlertDescription className="text-xs text-muted-foreground">
            Fayllar avtomatik yuklandi. Pastdan tikish joyini sozlab, keyin
            to'g'ridan-to'g'ri Val Montaji yoki Varaq Montajiga yuborishingiz
            mumkin.
          </AlertDescription>
        </Alert>
      )}

      {/* Upload Bar */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-sm">
            <UploadCloud className="size-4 text-muted-foreground" />
            1. Etiketka PDF fayl(lar)ini yuklash
          </CardTitle>
          <CardDescription className="text-xs">
            Dizayn Ajratish natijasini yuboring yoki bir/bir nechta vektor PDF
            fayllarni shu yerga tashlang (ko'p betli PDF ham qo'llab-quvvatlanadi)
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div
            role="button"
            tabIndex={0}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                fileInputRef.current?.click()
              }
            }}
            onDragOver={(e) => {
              e.preventDefault()
              setDragOver(true)
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragOver(false)
              if (e.dataTransfer.files?.length) {
                void handleFilesChosen(e.dataTransfer.files)
              }
            }}
            className={`flex cursor-pointer items-center gap-3 rounded-lg border border-dashed p-4 transition-colors ${
              dragOver
                ? "border-primary bg-muted"
                : "border-border bg-muted/30 hover:border-foreground/40 hover:bg-muted/60"
            }`}
          >
            <div className="flex size-10 shrink-0 items-center justify-center rounded-lg border bg-background text-muted-foreground">
              {inspecting ? (
                <Loader2 className="size-5 animate-spin text-primary" />
              ) : (
                <FileSearch className="size-5" />
              )}
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">
                {inspecting
                  ? "PDF sahifalari va ramkalari tahlil qilinmoqda..."
                  : sourceSummary
                    ? sourceSummary
                    : "Etiketka PDF fayl(lar)ini tanlang yoki shu yerga tashlang"}
              </div>
              <div className="text-xs text-muted-foreground">
                {inspectData
                  ? `${inspectData.files_count} fayl | ${inspectData.total_pages} sahifa aniqlandi`
                  : "100% vektor saqlanadi — CorelDRAW va Val Montaji bilan to'liq mos"}
              </div>
            </div>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) {
                  void handleFilesChosen(e.target.files)
                  e.target.value = ""
                }
              }}
            />
          </div>
        </CardContent>
      </Card>

      {/* Main 3-Column Interactive Workspace */}
      {inspectData && focusedItem && focusedGeometry && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left Column: Pages / Labels List */}
          <Card className="xl:col-span-3">
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  Sahifalar ({selectedItems.length}/{items.length})
                </CardTitle>
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() => {
                      const next: Record<string, boolean> = {}
                      for (const it of items) next[it.id] = true
                      setSelectedIds(next)
                    }}
                  >
                    Barchasi
                  </Button>
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() => {
                      const next: Record<string, boolean> = {}
                      for (const it of items) next[it.id] = false
                      setSelectedIds(next)
                    }}
                  >
                    Bekor
                  </Button>
                </div>
              </div>
              <CardDescription className="text-xs">
                Ko'rish yoki alohida sozlash uchun sahifani tanlang
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="max-h-[580px] space-y-2 overflow-y-auto pr-1">
                {items.map((item) => {
                  const isSelected = selectedIds[item.id] !== false
                  const isFocused = item.id === focusedItem.id
                  const eff = getEffectiveSettings(item)
                  const geom = computeItemGeometry(item, eff)
                  const hasOverride = Boolean(
                    itemOverrides[item.id] &&
                      Object.keys(itemOverrides[item.id]).length > 0
                  )

                  return (
                    <div
                      key={item.id}
                      onClick={() => setFocusedId(item.id)}
                      className={`flex cursor-pointer items-center gap-2.5 rounded-lg border p-2 transition-all ${
                        isFocused
                          ? "border-primary bg-primary/5 ring-1 ring-primary"
                          : "hover:bg-muted/50"
                      } ${!isSelected ? "opacity-55" : ""}`}
                    >
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) =>
                          setSelectedIds((prev) => ({
                            ...prev,
                            [item.id]: e.target.checked,
                          }))
                        }
                        className="size-4 shrink-0 accent-emerald-600"
                      />

                      <div className="flex size-12 shrink-0 items-center justify-center overflow-hidden rounded border bg-white p-0.5">
                        <img
                          src={jobFileUrl(
                            inspectData.source_job_id,
                            item.preview_file,
                            true
                          )}
                          alt={item.label}
                          className="max-h-full max-w-full object-contain"
                        />
                      </div>

                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-xs font-medium">
                            {item.label}
                          </span>
                          {hasOverride && (
                            <Badge
                              variant="secondary"
                              className="shrink-0 px-1 py-0 text-[9px]"
                            >
                              Maxsus
                            </Badge>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-1 text-[11px] tabular-nums text-muted-foreground">
                          <span>
                            {item.width_mm}×{item.height_mm}
                          </span>
                          <span>→</span>
                          <span
                            className={`font-semibold ${
                              geom.hasOverflow || !geom.valid
                                ? "text-destructive"
                                : Math.abs(geom.dw) > 0.05 ||
                                    Math.abs(geom.dh) > 0.05
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-foreground"
                            }`}
                          >
                            {geom.newW}×{geom.newH} mm
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                          <span>
                            {item.has_outer_border ? "Ramkali" : "Ramkasiz"}
                          </span>
                          {item.has_background_fill &&
                            item.background_fill_hex && (
                              <span className="inline-flex items-center gap-1">
                                •
                                <span
                                  style={{
                                    backgroundColor: item.background_fill_hex,
                                  }}
                                  className="inline-block size-2.5 rounded-full border"
                                />
                                Fon
                              </span>
                            )}
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
            </CardContent>
          </Card>

          {/* Center Column: Live Visual Preview */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <Ruler className="size-4 text-primary" />
                    <span>Jonli Ramka Ko'rinishi — {focusedItem.label}</span>
                  </CardTitle>
                  <CardDescription className="text-xs tabular-nums">
                    Asl: {focusedGeometry.origW} × {focusedGeometry.origH} mm →
                    Yangi:{" "}
                    <strong className="text-foreground">
                      {focusedGeometry.newW} × {focusedGeometry.newH} mm
                    </strong>{" "}
                    ({getAnchorLabel(focusedEffectiveSettings.anchor)})
                  </CardDescription>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                  {Math.abs(focusedGeometry.padTop) > 0.01 && (
                    <Badge
                      variant={
                        focusedGeometry.padTop > 0 ? "default" : "destructive"
                      }
                      className="px-1.5 py-0 text-[10px]"
                    >
                      ↑ {formatSignedMm(focusedGeometry.padTop)}
                    </Badge>
                  )}
                  {Math.abs(focusedGeometry.padBottom) > 0.01 && (
                    <Badge
                      variant={
                        focusedGeometry.padBottom > 0
                          ? "default"
                          : "destructive"
                      }
                      className="px-1.5 py-0 text-[10px]"
                    >
                      ↓ {formatSignedMm(focusedGeometry.padBottom)}
                    </Badge>
                  )}
                  {Math.abs(focusedGeometry.padLeft) > 0.01 && (
                    <Badge
                      variant={
                        focusedGeometry.padLeft > 0 ? "default" : "destructive"
                      }
                      className="px-1.5 py-0 text-[10px]"
                    >
                      ← {formatSignedMm(focusedGeometry.padLeft)}
                    </Badge>
                  )}
                  {Math.abs(focusedGeometry.padRight) > 0.01 && (
                    <Badge
                      variant={
                        focusedGeometry.padRight > 0 ? "default" : "destructive"
                      }
                      className="px-1.5 py-0 text-[10px]"
                    >
                      → {formatSignedMm(focusedGeometry.padRight)}
                    </Badge>
                  )}
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-3">
              {focusedGeometry.hasOverflow && (
                <Alert variant="destructive" className="py-2.5">
                  <AlertTriangle className="size-4" />
                  <AlertTitle className="text-xs">
                    Diqqat: ichki kontent kesilishi mumkin!
                  </AlertTitle>
                  <AlertDescription className="text-xs">
                    Yangi ramka o'lchami etiketka ichidagi matn yoki grafikadan
                    kichik. O'lchamni kattalashtiring yoki anker nuqtasini
                    o'zgartiring.
                  </AlertDescription>
                </Alert>
              )}

              {!focusedGeometry.valid && (
                <Alert variant="destructive" className="py-2.5">
                  <AlertTriangle className="size-4" />
                  <AlertTitle className="text-xs">
                    O'lcham noto'g'ri ({focusedGeometry.newW}×
                    {focusedGeometry.newH} mm)
                  </AlertTitle>
                  <AlertDescription className="text-xs">
                    Eni va bo'yi 5 mm dan 2000 mm gacha bo'lishi kerak.
                  </AlertDescription>
                </Alert>
              )}

              {/* Visual Stage */}
              <div className="flex min-h-[480px] flex-col items-center justify-center rounded-xl border bg-neutral-900/90 p-6 select-none">
                {previewMetrics ? (
                  <div className="flex flex-col items-center gap-2">
                    {/* Top width dimension ruler */}
                    <div
                      style={{ width: `${previewMetrics.frameW}px` }}
                      className="flex items-center justify-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
                    >
                      <span className="h-px flex-1 bg-neutral-600" />
                      <span>{focusedGeometry.newW} mm</span>
                      <span className="h-px flex-1 bg-neutral-600" />
                    </div>

                    <div className="flex items-center gap-2.5">
                      {/* New Resized Label Frame */}
                      <div
                        style={{
                          width: `${previewMetrics.frameW}px`,
                          height: `${previewMetrics.frameH}px`,
                          backgroundColor: previewMetrics.bgColor,
                          boxShadow: previewMetrics.showBorder
                            ? `inset 0 0 0 2px ${previewMetrics.borderColor}, 0 12px 30px rgba(0,0,0,0.45)`
                            : "0 12px 30px rgba(0,0,0,0.45)",
                        }}
                        className="relative overflow-hidden transition-all duration-150"
                      >
                        {/* Original Artwork Positioned 1:1 by Anchor */}
                        <img
                          src={jobFileUrl(
                            inspectData.source_job_id,
                            focusedItem.preview_file,
                            true
                          )}
                          alt={focusedItem.label}
                          draggable={false}
                          style={{
                            position: "absolute",
                            left: `${previewMetrics.leftPx}px`,
                            top: `${previewMetrics.topPx}px`,
                            width: `${previewMetrics.origW}px`,
                            height: `${previewMetrics.origH}px`,
                            maxWidth: "none",
                          }}
                          className="pointer-events-none select-none"
                        />

                        {/* Original bounds subtle dashed reference */}
                        {(Math.abs(focusedGeometry.dw) > 0.05 ||
                          Math.abs(focusedGeometry.dh) > 0.05) && (
                          <div
                            style={{
                              left: `${previewMetrics.leftPx}px`,
                              top: `${previewMetrics.topPx}px`,
                              width: `${previewMetrics.origW}px`,
                              height: `${previewMetrics.origH}px`,
                            }}
                            className="pointer-events-none absolute border border-dashed border-sky-500/80"
                          />
                        )}

                        {/* Added Top Sewing Allowance Highlight */}
                        {previewMetrics.padTopPx > 1 && (
                          <div
                            style={{
                              top: 0,
                              left: 0,
                              right: 0,
                              height: `${previewMetrics.padTopPx}px`,
                            }}
                            className="pointer-events-none absolute flex items-center justify-center bg-emerald-500/18"
                          >
                            {previewMetrics.padTopPx >= 14 && (
                              <span className="rounded bg-emerald-600/90 px-1.5 py-0.5 text-[10px] font-semibold text-white tabular-nums shadow-xs">
                                +{round2(focusedGeometry.padTop)} mm
                              </span>
                            )}
                          </div>
                        )}

                        {/* Added Bottom Sewing Allowance Highlight */}
                        {previewMetrics.padBottomPx > 1 && (
                          <div
                            style={{
                              bottom: 0,
                              left: 0,
                              right: 0,
                              height: `${previewMetrics.padBottomPx}px`,
                            }}
                            className="pointer-events-none absolute flex items-center justify-center bg-emerald-500/18"
                          >
                            {previewMetrics.padBottomPx >= 14 && (
                              <span className="rounded bg-emerald-600/90 px-1.5 py-0.5 text-[10px] font-semibold text-white tabular-nums shadow-xs">
                                +{round2(focusedGeometry.padBottom)} mm
                              </span>
                            )}
                          </div>
                        )}

                        {/* Added Left Allowance Highlight */}
                        {previewMetrics.padLeftPx > 1 && (
                          <div
                            style={{
                              top: `${previewMetrics.padTopPx}px`,
                              bottom: `${previewMetrics.padBottomPx}px`,
                              left: 0,
                              width: `${previewMetrics.padLeftPx}px`,
                            }}
                            className="pointer-events-none absolute flex items-center justify-center bg-emerald-500/18"
                          >
                            {previewMetrics.padLeftPx >= 26 && (
                              <span className="rounded bg-emerald-600/90 px-1 py-0.5 text-[9px] font-semibold text-white tabular-nums">
                                +{round2(focusedGeometry.padLeft)}
                              </span>
                            )}
                          </div>
                        )}

                        {/* Added Right Allowance Highlight */}
                        {previewMetrics.padRightPx > 1 && (
                          <div
                            style={{
                              top: `${previewMetrics.padTopPx}px`,
                              bottom: `${previewMetrics.padBottomPx}px`,
                              right: 0,
                              width: `${previewMetrics.padRightPx}px`,
                            }}
                            className="pointer-events-none absolute flex items-center justify-center bg-emerald-500/18"
                          >
                            {previewMetrics.padRightPx >= 26 && (
                              <span className="rounded bg-emerald-600/90 px-1 py-0.5 text-[9px] font-semibold text-white tabular-nums">
                                +{round2(focusedGeometry.padRight)}
                              </span>
                            )}
                          </div>
                        )}

                        {/* Live Preview of Optional Stitch / Fold Guide Marks */}
                        {focusedEffectiveSettings.stitchMarkEnabled && (
                          <svg
                            width={previewMetrics.frameW}
                            height={previewMetrics.frameH}
                            className="pointer-events-none absolute inset-0"
                          >
                            {(() => {
                              const st =
                                focusedEffectiveSettings.stitchMarkStyle
                              const tickH = Math.min(
                                2 * previewMetrics.scale,
                                previewMetrics.frameW * 0.25
                              )
                              const tickV = Math.min(
                                2 * previewMetrics.scale,
                                previewMetrics.frameH * 0.25
                              )
                              const dash = st === "dashed" ? "5 4" : undefined
                              const strokeCol = "#111827"
                              const lines: Array<[number, number, number, number]> =
                                []
                              if (focusedGeometry.padTop > 0.2) {
                                const y = previewMetrics.padTopPx
                                if (st === "ticks") {
                                  lines.push([0, y, tickH, y])
                                  lines.push([
                                    previewMetrics.frameW - tickH,
                                    y,
                                    previewMetrics.frameW,
                                    y,
                                  ])
                                } else {
                                  lines.push([0, y, previewMetrics.frameW, y])
                                }
                              }
                              if (focusedGeometry.padBottom > 0.2) {
                                const y =
                                  previewMetrics.frameH -
                                  previewMetrics.padBottomPx
                                if (st === "ticks") {
                                  lines.push([0, y, tickH, y])
                                  lines.push([
                                    previewMetrics.frameW - tickH,
                                    y,
                                    previewMetrics.frameW,
                                    y,
                                  ])
                                } else {
                                  lines.push([0, y, previewMetrics.frameW, y])
                                }
                              }
                              if (focusedGeometry.padLeft > 0.2) {
                                const x = previewMetrics.padLeftPx
                                if (st === "ticks") {
                                  lines.push([x, 0, x, tickV])
                                  lines.push([
                                    x,
                                    previewMetrics.frameH - tickV,
                                    x,
                                    previewMetrics.frameH,
                                  ])
                                } else {
                                  lines.push([x, 0, x, previewMetrics.frameH])
                                }
                              }
                              if (focusedGeometry.padRight > 0.2) {
                                const x =
                                  previewMetrics.frameW -
                                  previewMetrics.padRightPx
                                if (st === "ticks") {
                                  lines.push([x, 0, x, tickV])
                                  lines.push([
                                    x,
                                    previewMetrics.frameH - tickV,
                                    x,
                                    previewMetrics.frameH,
                                  ])
                                } else {
                                  lines.push([x, 0, x, previewMetrics.frameH])
                                }
                              }
                              return lines.map(([x1, y1, x2, y2], idx) => (
                                <line
                                  key={idx}
                                  x1={x1}
                                  y1={y1}
                                  x2={x2}
                                  y2={y2}
                                  stroke={strokeCol}
                                  strokeWidth={1.5}
                                  strokeDasharray={dash}
                                />
                              ))
                            })()}
                          </svg>
                        )}
                      </div>

                      {/* Right height dimension ruler */}
                      <div
                        style={{ height: `${previewMetrics.frameH}px` }}
                        className="flex flex-col items-center justify-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
                      >
                        <span className="w-px flex-1 bg-neutral-600" />
                        <span className="whitespace-nowrap">
                          {focusedGeometry.newH} mm
                        </span>
                        <span className="w-px flex-1 bg-neutral-600" />
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="text-xs text-neutral-400">
                    Ko'rinish uchun to'g'ri o'lcham kiriting (5–2000 mm).
                  </div>
                )}
              </div>

              {/* Legend */}
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
                <div className="flex items-center gap-3">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="inline-block size-2.5 rounded-xs border border-dashed border-sky-500" />
                    Asl chegara ({focusedGeometry.origW}×{focusedGeometry.origH} mm)
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="inline-block size-2.5 rounded-xs bg-emerald-500/35 border border-emerald-500" />
                    Qo'shilgan tikish joyi
                  </span>
                </div>
                <span className="tabular-nums">
                  Kontent masshtabi: <strong>100% (1:1)</strong>
                </span>
              </div>
            </CardContent>
          </Card>

          {/* Right Column: Dimensions, 3x3 Anchor & Vector Options */}
          <Card className="xl:col-span-4">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  2. O'lcham va Anker Sozlamalari
                </CardTitle>
                {items.length > 1 && (
                  <div className="inline-flex rounded-md border bg-muted/40 p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setEditScope("global")}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${
                        editScope === "global"
                          ? "bg-background text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      Barchasi
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditScope("item")}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${
                        editScope === "item"
                          ? "bg-background text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      Shu sahifa
                    </button>
                  </div>
                )}
              </div>
              <CardDescription className="text-xs">
                {editScope === "item" ? (
                  <span className="flex items-center justify-between gap-2">
                    <span>
                      Faqat <strong>{focusedItem.label}</strong> uchun alohida
                      sozlama
                    </span>
                    {focusedHasOverride && (
                      <button
                        type="button"
                        onClick={clearFocusedOverride}
                        className="text-primary underline hover:no-underline"
                      >
                        Umumiyga qaytarish
                      </button>
                    )}
                  </span>
                ) : (
                  "O'zgartirish barcha belgilangan sahifalarga qo'llanadi"
                )}
              </CardDescription>
            </CardHeader>

            <CardContent className="space-y-4">
              {/* Mode Selector: Exact vs Delta */}
              <div className="grid grid-cols-2 gap-1.5 rounded-lg border bg-muted/40 p-1">
                <button
                  type="button"
                  onClick={() => handleModeSwitch("exact")}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                    activeSettings.mode === "exact"
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Aniq o'lcham (mm)
                </button>
                <button
                  type="button"
                  onClick={() => handleModeSwitch("delta")}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                    activeSettings.mode === "delta"
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Qo'shimcha (+/- mm)
                </button>
              </div>

              {/* Width & Height Inputs */}
              {activeSettings.mode === "exact" ? (
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="resizerTargetW" className="text-xs">
                      Yangi eni (mm)
                    </Label>
                    <Input
                      id="resizerTargetW"
                      type="number"
                      step="0.5"
                      min="5"
                      max="2000"
                      className="h-9 tabular-nums"
                      value={activeSettings.targetW}
                      onChange={(e) =>
                        updateSettings({ targetW: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="resizerTargetH" className="text-xs">
                      Yangi bo'yi (mm)
                    </Label>
                    <Input
                      id="resizerTargetH"
                      type="number"
                      step="0.5"
                      min="5"
                      max="2000"
                      className="h-9 tabular-nums"
                      value={activeSettings.targetH}
                      onChange={(e) =>
                        updateSettings({ targetH: e.target.value })
                      }
                    />
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="resizerDeltaW" className="text-xs">
                      Eniga qo'shish (+/- mm)
                    </Label>
                    <Input
                      id="resizerDeltaW"
                      type="number"
                      step="0.5"
                      className="h-9 tabular-nums"
                      value={activeSettings.deltaW}
                      onChange={(e) =>
                        updateSettings({ deltaW: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="resizerDeltaH" className="text-xs">
                      Bo'yiga qo'shish (+/- mm)
                    </Label>
                    <Input
                      id="resizerDeltaH"
                      type="number"
                      step="0.5"
                      className="h-9 tabular-nums"
                      value={activeSettings.deltaH}
                      onChange={(e) =>
                        updateSettings({ deltaH: e.target.value })
                      }
                    />
                  </div>
                </div>
              )}

              {/* 3x3 Anchor Selector + Quick Sewing Presets */}
              <div className="rounded-lg border bg-muted/20 p-3 space-y-3">
                <div className="flex items-center justify-between">
                  <Label className="text-xs font-semibold">
                    Anker nuqtasi (kontent tayanchi)
                  </Label>
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={resetDimensionsToOriginal}
                    title="Asl o'lchamga qaytarish"
                  >
                    <RotateCcw className="size-3" />
                    <span>Asl holat</span>
                  </Button>
                </div>

                <div className="flex justify-center">
                  <AnchorGrid
                    value={activeSettings.anchor}
                    onChange={(anchor) => updateSettings({ anchor })}
                    dwMm={focusedGeometry.dw}
                    dhMm={focusedGeometry.dh}
                  />
                </div>

                {/* 1-Click Sewing Allowance Presets */}
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                    <Sparkles className="size-3 text-amber-500" />
                    <span>Tezkor tikish joyi:</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <Button
                      variant="outline"
                      size="xs"
                      className="justify-start text-[11px]"
                      onClick={() => applySewingPreset("bottom-center", 0, 10)}
                    >
                      ↑ Yuqoridan +10 mm
                    </Button>
                    <Button
                      variant="outline"
                      size="xs"
                      className="justify-start text-[11px]"
                      onClick={() => applySewingPreset("bottom-center", 0, 15)}
                    >
                      ↑ Yuqoridan +15 mm
                    </Button>
                    <Button
                      variant="outline"
                      size="xs"
                      className="justify-start text-[11px]"
                      onClick={() => applySewingPreset("top-center", 0, 10)}
                    >
                      ↓ Pastdan +10 mm
                    </Button>
                    <Button
                      variant="outline"
                      size="xs"
                      className="justify-start text-[11px]"
                      onClick={() => applySewingPreset("center", 0, 10)}
                    >
                      ↕ Ikki tomondan +10 mm
                    </Button>
                  </div>
                </div>
              </div>

              <Separator />

              {/* Vector Border, Background & Stitch Mark Controls */}
              <div className="space-y-3">
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  <div className="space-y-1.5 sm:col-span-2">
                    <Label htmlFor="resizerBorderMode" className="text-xs">
                      Tashqi ramka chizig'i
                    </Label>
                    <Select
                      value={activeSettings.borderMode}
                      onValueChange={(v) =>
                        v &&
                        updateSettings({
                          borderMode: v as ResizerBorderMode,
                        })
                      }
                    >
                      <SelectTrigger
                        id="resizerBorderMode"
                        className="h-9 w-full text-xs"
                      >
                        <SelectValue>
                          {BORDER_MODE_LABELS[activeSettings.borderMode]}
                        </SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">
                          {BORDER_MODE_LABELS.auto}
                        </SelectItem>
                        <SelectItem value="always">
                          {BORDER_MODE_LABELS.always}
                        </SelectItem>
                        <SelectItem value="none">
                          {BORDER_MODE_LABELS.none}
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="resizerBorderW" className="text-xs">
                      Qalinlik (mm)
                    </Label>
                    <Input
                      id="resizerBorderW"
                      type="number"
                      step="0.05"
                      min="0.05"
                      max="5"
                      disabled={activeSettings.borderMode === "none"}
                      placeholder={String(focusedItem.border_width_mm || 0.2)}
                      className="h-9 text-xs tabular-nums"
                      value={activeSettings.borderWidthMm}
                      onChange={(e) =>
                        updateSettings({ borderWidthMm: e.target.value })
                      }
                    />
                  </div>
                </div>

                <div className="divide-y rounded-lg border px-3">
                  <div className="flex items-center justify-between gap-3 py-2.5">
                    <div className="space-y-0.5">
                      <Label htmlFor="resizerExtendBg" className="text-xs">
                        Rangli fonni ham yangi o'lchamga cho'zish
                      </Label>
                      <p className="text-[11px] text-muted-foreground">
                        To'liq rangli fonli etiketkada qo'shilgan joy fon rangi
                        bilan to'ldiriladi
                      </p>
                    </div>
                    <Switch
                      id="resizerExtendBg"
                      checked={activeSettings.extendBackground}
                      onCheckedChange={(checked) =>
                        updateSettings({ extendBackground: checked })
                      }
                    />
                  </div>

                  <div className="space-y-2.5 py-2.5">
                    <div className="flex items-center justify-between gap-3">
                      <div className="space-y-0.5">
                        <Label htmlFor="resizerStitchMark" className="text-xs">
                          Tikish / buklash chizig'i qo'shish
                        </Label>
                        <p className="text-[11px] text-muted-foreground">
                          Asl etiketka va qo'shilgan tikish joyi chegarasida
                          belgi chizish
                        </p>
                      </div>
                      <Switch
                        id="resizerStitchMark"
                        checked={activeSettings.stitchMarkEnabled}
                        onCheckedChange={(checked) =>
                          updateSettings({ stitchMarkEnabled: checked })
                        }
                      />
                    </div>

                    {activeSettings.stitchMarkEnabled && (
                      <Select
                        value={activeSettings.stitchMarkStyle}
                        onValueChange={(v) =>
                          v &&
                          updateSettings({
                            stitchMarkStyle: v as ResizerStitchStyle,
                          })
                        }
                      >
                        <SelectTrigger className="h-8 w-full text-xs">
                          <SelectValue>
                            {STITCH_STYLE_LABELS[activeSettings.stitchMarkStyle]}
                          </SelectValue>
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="dashed">
                            {STITCH_STYLE_LABELS.dashed}
                          </SelectItem>
                          <SelectItem value="ticks">
                            {STITCH_STYLE_LABELS.ticks}
                          </SelectItem>
                        </SelectContent>
                      </Select>
                    )}
                  </div>
                </div>
              </div>

              <Button
                size="lg"
                className="w-full"
                disabled={running || selectedItems.length === 0}
                onClick={() => void handleRunResize()}
              >
                {running ? <Loader2 className="animate-spin" /> : <Expand />}
                <span>
                  {running
                    ? "Vektor ramka yangilanmoqda..."
                    : `Ramka O'lchamini O'zgartirish (${selectedItems.length} ta)`}
                </span>
              </Button>
            </CardContent>
          </Card>
        </div>
      )}

      {/* Result Card & 1-Click Handoff */}
      {result && (
        <Card ref={resultRef}>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <CheckCircle2 className="size-5 text-emerald-600" />
              Yangi O'lchamdagi Vektor Etiketkalar Tayyor ({result.items_count}{" "}
              ta)
            </CardTitle>
            <CardDescription>
              Ichki kontent 1:1 saqlandi, faqat tashqi ramka va sahifa o'lchami
              yangi koordinatalar bo'yicha yangilandi.
            </CardDescription>
            <CardAction className="flex flex-wrap items-center gap-2">
              <Button
                variant="default"
                size="sm"
                onClick={() => {
                  onSendToLabelImp({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    total_labels: result.items_count,
                    source_label: `Ramka O'lchami (${result.items_count} ta etiketka)`,
                  })
                }}
              >
                <Cylinder />
                <span>Val Montajiga Yuborish →</span>
              </Button>

              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  const first = result.items[0]
                  onSendToPrintImp({
                    job_id: result.job_id,
                    front_filenames:
                      result.resized_files.length > 0
                        ? result.resized_files
                        : [result.primary_file],
                    dieline_filename: null,
                    trim_w_mm: first ? first.width_mm : null,
                    trim_h_mm: first ? first.height_mm : null,
                    source_label: `Ramka O'lchami (${result.items_count} ta etiketka)`,
                  })
                }}
              >
                <LayoutGrid />
                <span>Varaq Montajiga Yuborish →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onSendToFolder({
                    job_id: result.job_id,
                    filenames:
                      result.resized_files.length > 0
                        ? result.resized_files
                        : [result.primary_file],
                    source_label: `Ramka O'lchami (${result.items_count} ta)`,
                  })
                }}
              >
                <BookOpen />
                <span>Buklamaga →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onSendToPdfPrep({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `Ramka O'lchami (${result.items_count} ta)`,
                    initial_mode: "fix",
                  })
                }}
              >
                <Wrench />
                <span>PDF Ustasiga →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onSendToVdp({
                    job_id: result.job_id,
                    filename: result.resized_files[0] || result.primary_file,
                    source_label: `Ramka O'lchami`,
                  })
                }}
              >
                <Barcode />
                <span>VDP →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onSendToColorStudio({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    source_label: `Ramka O'lchami`,
                  })
                }}
              >
                <Palette />
                <span>Rang →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onSendToBleed({
                    job_id: result.job_id,
                    filenames:
                      result.resized_files.length > 0
                        ? result.resized_files
                        : [result.primary_file],
                    source_label: `Ramka O'lchami (${result.items_count} ta)`,
                  })
                }}
              >
                <Crop />
                <span>Bleed →</span>
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const first = result.items[0]
                  onSendToProof({
                    job_id: result.job_id,
                    filenames:
                      result.resized_files.length > 0
                        ? result.resized_files
                        : [result.primary_file],
                    source_label: `Ramka O'lchami (${result.items_count} ta)`,
                    sew_top_mm: first && first.pad_top_mm > 0 ? first.pad_top_mm : 0,
                    sew_bottom_mm:
                      first && first.pad_bottom_mm > 0 ? first.pad_bottom_mm : 0,
                    sew_left_mm:
                      first && first.pad_left_mm > 0 ? first.pad_left_mm : 0,
                    sew_right_mm:
                      first && first.pad_right_mm > 0 ? first.pad_right_mm : 0,
                    fold_axis: "none",
                  })
                }}
              >
                <FileCheck2 />
                <span>Tasdiqlash →</span>
              </Button>

              {result.zip_file && (
                <Button
                  variant="outline"
                  size="sm"
                  nativeButton={false}
                  render={
                    <a
                      href={jobFileUrl(result.job_id, result.zip_file)}
                      download={result.zip_file}
                    />
                  }
                >
                  <Archive />
                  <span>ZIP yuklab olish</span>
                </Button>
              )}

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => handleResetAll({ scrollToTop: true })}
                title="Yuklangan fayllar, sozlamalar va natijalarni tozalab, qaytadan boshlash"
              >
                <RotateCcw />
                <span>Qaytadan boshlash</span>
              </Button>
            </CardAction>
          </CardHeader>

          <CardContent className="space-y-5">
            <CorelExportBar
              jobId={result.job_id}
              version={corel.version}
              onVersionChange={corel.setVersion}
              askOnRun={corel.askOnRun}
              onAskOnRunChange={corel.setAskOnRun}
            />

            {/* Individual & Combined Downloads */}
            <div className="flex flex-wrap gap-2">
              {result.output_files.map((f) => (
                <div
                  key={f.filename}
                  className="inline-flex items-center gap-1"
                >
                  <Button
                    variant={f.role === "combined" ? "default" : "outline"}
                    size="sm"
                    nativeButton={false}
                    render={
                      <a
                        href={jobFileUrl(result.job_id, f.filename)}
                        download={f.filename}
                      />
                    }
                  >
                    <Download />
                    <span>
                      {f.filename} ({f.size_kb} KB)
                    </span>
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    title={`${f.filename} faylini CorelDRAW (.cdr v${corel.version}) qilib ochish`}
                    nativeButton={false}
                    render={
                      <a
                        href={jobCdrBundleUrl(result.job_id, {
                          filename: f.filename,
                          version: corel.version,
                          ask: corel.askOnRun,
                        })}
                        download
                      />
                    }
                  >
                    <span>.CDR (v{corel.version})</span>
                  </Button>
                </div>
              ))}
            </div>

            {/* Result Thumbnails & Real Vector PDF Preview */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:col-span-5">
                {result.items.map((item, idx) => {
                  const isSelected = idx === previewResultIdx
                  return (
                    <div
                      key={item.filename}
                      onClick={() => setPreviewResultIdx(idx)}
                      className={`flex cursor-pointer flex-col justify-between rounded-lg border p-2.5 transition-all ${
                        isSelected
                          ? "border-primary bg-primary/5 ring-2 ring-primary"
                          : "hover:bg-muted/40"
                      }`}
                    >
                      <div className="mb-2 flex items-center justify-between gap-1">
                        <Badge variant="outline" className="text-[10px]">
                          #{item.index}
                        </Badge>
                        <span className="text-[10px] font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
                          {item.width_mm}×{item.height_mm} mm
                        </span>
                      </div>

                      <div className="flex aspect-[3/4] items-center justify-center overflow-hidden rounded border bg-neutral-100 p-2 dark:bg-neutral-900">
                        <img
                          src={jobFileUrl(
                            result.job_id,
                            item.thumb_file,
                            true
                          )}
                          alt={item.label}
                          className="max-h-full max-w-full object-contain shadow-xs"
                        />
                      </div>

                      <div className="mt-2 space-y-0.5">
                        <div className="truncate text-[11px] font-medium">
                          {item.filename}
                        </div>
                        <div className="text-[10px] tabular-nums text-muted-foreground">
                          {item.orig_width_mm}×{item.orig_height_mm} →{" "}
                          {item.width_mm}×{item.height_mm} mm
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>

              <div className="lg:col-span-7">
                {result.items[previewResultIdx] && (
                  <PdfPreview
                    src={jobFileUrl(
                      result.job_id,
                      result.items[previewResultIdx].filename,
                      true
                    )}
                    downloadUrl={jobFileUrl(
                      result.job_id,
                      result.items[previewResultIdx].filename
                    )}
                    downloadFilename={result.items[previewResultIdx].filename}
                    title={`Yangilangan Vektor PDF: ${result.items[previewResultIdx].filename} (${result.items[previewResultIdx].width_mm} × ${result.items[previewResultIdx].height_mm} mm)`}
                  />
                )}
              </div>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
