import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  ArrowLeftRight,
  Barcode,
  BookOpen,
  CheckCircle2,
  Cylinder,
  Download,
  Eye,
  FileCheck2,
  FileUp,
  FoldVertical,
  Layers,
  LayoutGrid,
  Loader2,
  Palette,
  Plus,
  RotateCcw,
  RotateCw,
  Trash2,
  Upload,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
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
import {
  apiJson,
  jobCdrBundleUrl,
  jobFileUrl,
  type ColorStudioHandoff,
  type FolderHandoff,
  type FolderInspectPage,
  type FolderInspectResponse,
  type FolderRunResponse,
  type FoldMarkStyle,
  type FoldPreset,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type ResizerBorderMode,
  type VdpHandoff,
} from "@/lib/api"

interface FolderTabProps {
  handoff: FolderHandoff | null
  onClearHandoff: () => void
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
  onSendToVdp: (handoff: VdpHandoff) => void
  onSendToColorStudio: (handoff: ColorStudioHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
}

interface FoldPairItem {
  uid: string
  frontId: string
  backId: string | null
  name: string
}

const PRESET_META: Array<{
  id: FoldPreset
  title: string
  desc: string
  defaultFrontRot: number
  defaultBackRot: number
  axis: "vertical" | "horizontal"
}> = [
  {
    id: "vertical-bottom-fold",
    title: "Loop-Fold (Pastdan bukiladi)",
    desc: "Tepadan tikiladi: Old (0°) + Orqa (180°)",
    defaultFrontRot: 0,
    defaultBackRot: 180,
    axis: "vertical",
  },
  {
    id: "vertical-top-fold",
    title: "Bo'yin / Tepadan bukish",
    desc: "Pastdan tikiladi: Orqa (180°) + Old (0°)",
    defaultFrontRot: 0,
    defaultBackRot: 180,
    axis: "vertical",
  },
  {
    id: "horizontal-book",
    title: "Yon bukish (Kitobcha)",
    desc: "Chapda Orqa + O'ngda Old (o'rtadan bukiladi)",
    defaultFrontRot: 0,
    defaultBackRot: 0,
    axis: "horizontal",
  },
  {
    id: "end-fold",
    title: "End-Fold (2 chet bukish)",
    desc: "Bitta dizayn + chap/o'ng (yoki tepa/past) qanotlar",
    defaultFrontRot: 0,
    defaultBackRot: 0,
    axis: "horizontal",
  },
]

function buildSequentialPairs(pages: FolderInspectPage[]): FoldPairItem[] {
  if (pages.length === 0) return []
  if (pages.length === 1) {
    return [
      {
        uid: `pair_1_${pages[0].id}`,
        frontId: pages[0].id,
        backId: null,
        name: pages[0].label,
      },
    ]
  }
  const pairs: FoldPairItem[] = []
  for (let i = 0; i < pages.length; i += 2) {
    const f = pages[i]
    const b = pages[i + 1] ?? null
    pairs.push({
      uid: `pair_${i}_${f.id}`,
      frontId: f.id,
      backId: b ? b.id : null,
      name: b ? `${f.label} + ${b.label}` : f.label,
    })
  }
  return pairs
}

const DEFAULT_FOLDER_SETTINGS = {
  preset: "vertical-bottom-fold" as FoldPreset,
  sewStartMm: "10",
  sewEndMm: "10",
  foldGapMm: "0",
  endFoldAxis: "horizontal" as "horizontal" | "vertical",
  frontRot: 0,
  backRot: 180,
  stripInnerBorders: true,
  borderMode: "auto" as ResizerBorderMode,
  borderWidthMm: "",
  extendBackground: true,
  foldMarkStyle: "dashed" as FoldMarkStyle,
  sewMarkStyle: "none" as FoldMarkStyle,
  previewMode: "unfolded" as "unfolded" | "folded-front" | "folded-back",
}

export function FolderTab({
  handoff,
  onClearHandoff,
  onSendToLabelImp,
  onSendToPrintImp,
  onSendToPdfPrep,
  onSendToVdp,
  onSendToColorStudio,
  onSendToProof,
}: FolderTabProps) {
  const pageTopRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const runAbortRef = useRef<AbortController | null>(null)
  const reqSeqRef = useRef(0)
  const corel = useCorelSettings()

  const [inspectData, setInspectData] = useState<FolderInspectResponse | null>(
    null
  )
  const [inspectLoading, setInspectLoading] = useState(false)
  const [pairs, setPairs] = useState<FoldPairItem[]>([])
  const [activePairUid, setActivePairUid] = useState<string | null>(null)

  // Fold settings
  const [preset, setPreset] = useState<FoldPreset>(
    DEFAULT_FOLDER_SETTINGS.preset
  )
  const [sewStartMm, setSewStartMm] = useState<string>(
    DEFAULT_FOLDER_SETTINGS.sewStartMm
  )
  const [sewEndMm, setSewEndMm] = useState<string>(
    DEFAULT_FOLDER_SETTINGS.sewEndMm
  )
  const [foldGapMm, setFoldGapMm] = useState<string>(
    DEFAULT_FOLDER_SETTINGS.foldGapMm
  )
  const [endFoldAxis, setEndFoldAxis] = useState<"horizontal" | "vertical">(
    DEFAULT_FOLDER_SETTINGS.endFoldAxis
  )
  const [frontRot, setFrontRot] = useState<number>(
    DEFAULT_FOLDER_SETTINGS.frontRot
  )
  const [backRot, setBackRot] = useState<number>(
    DEFAULT_FOLDER_SETTINGS.backRot
  )
  const [stripInnerBorders, setStripInnerBorders] = useState<boolean>(
    DEFAULT_FOLDER_SETTINGS.stripInnerBorders
  )
  const [borderMode, setBorderMode] = useState<ResizerBorderMode>(
    DEFAULT_FOLDER_SETTINGS.borderMode
  )
  const [borderWidthMm, setBorderWidthMm] = useState<string>(
    DEFAULT_FOLDER_SETTINGS.borderWidthMm
  )
  const [extendBackground, setExtendBackground] = useState<boolean>(
    DEFAULT_FOLDER_SETTINGS.extendBackground
  )
  const [foldMarkStyle, setFoldMarkStyle] = useState<FoldMarkStyle>(
    DEFAULT_FOLDER_SETTINGS.foldMarkStyle
  )
  const [sewMarkStyle, setSewMarkStyle] = useState<FoldMarkStyle>(
    DEFAULT_FOLDER_SETTINGS.sewMarkStyle
  )

  // Interactive preview toggle: unfolded strip vs simulated folded front/back view
  const [previewMode, setPreviewMode] = useState<
    "unfolded" | "folded-front" | "folded-back"
  >(DEFAULT_FOLDER_SETTINGS.previewMode)

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<FolderRunResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const canReset = Boolean(
    handoff ||
      inspectData ||
      inspectLoading ||
      pairs.length > 0 ||
      running ||
      result ||
      error ||
      preset !== DEFAULT_FOLDER_SETTINGS.preset ||
      sewStartMm !== DEFAULT_FOLDER_SETTINGS.sewStartMm ||
      sewEndMm !== DEFAULT_FOLDER_SETTINGS.sewEndMm ||
      foldGapMm !== DEFAULT_FOLDER_SETTINGS.foldGapMm ||
      endFoldAxis !== DEFAULT_FOLDER_SETTINGS.endFoldAxis ||
      frontRot !== DEFAULT_FOLDER_SETTINGS.frontRot ||
      backRot !== DEFAULT_FOLDER_SETTINGS.backRot ||
      stripInnerBorders !== DEFAULT_FOLDER_SETTINGS.stripInnerBorders ||
      borderMode !== DEFAULT_FOLDER_SETTINGS.borderMode ||
      borderWidthMm !== DEFAULT_FOLDER_SETTINGS.borderWidthMm ||
      extendBackground !== DEFAULT_FOLDER_SETTINGS.extendBackground ||
      foldMarkStyle !== DEFAULT_FOLDER_SETTINGS.foldMarkStyle ||
      sewMarkStyle !== DEFAULT_FOLDER_SETTINGS.sewMarkStyle ||
      previewMode !== DEFAULT_FOLDER_SETTINGS.previewMode
  )

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1
      inspectAbortRef.current?.abort()
      runAbortRef.current?.abort()
    }
  }, [])

  const handleResetAll = (options?: { scrollToTop?: boolean }) => {
    reqSeqRef.current += 1
    inspectAbortRef.current?.abort()
    inspectAbortRef.current = null
    runAbortRef.current?.abort()
    runAbortRef.current = null

    if (handoff) {
      onClearHandoff()
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = ""
    }

    setInspectData(null)
    setInspectLoading(false)
    setPairs([])
    setActivePairUid(null)
    setPreset(DEFAULT_FOLDER_SETTINGS.preset)
    setSewStartMm(DEFAULT_FOLDER_SETTINGS.sewStartMm)
    setSewEndMm(DEFAULT_FOLDER_SETTINGS.sewEndMm)
    setFoldGapMm(DEFAULT_FOLDER_SETTINGS.foldGapMm)
    setEndFoldAxis(DEFAULT_FOLDER_SETTINGS.endFoldAxis)
    setFrontRot(DEFAULT_FOLDER_SETTINGS.frontRot)
    setBackRot(DEFAULT_FOLDER_SETTINGS.backRot)
    setStripInnerBorders(DEFAULT_FOLDER_SETTINGS.stripInnerBorders)
    setBorderMode(DEFAULT_FOLDER_SETTINGS.borderMode)
    setBorderWidthMm(DEFAULT_FOLDER_SETTINGS.borderWidthMm)
    setExtendBackground(DEFAULT_FOLDER_SETTINGS.extendBackground)
    setFoldMarkStyle(DEFAULT_FOLDER_SETTINGS.foldMarkStyle)
    setSewMarkStyle(DEFAULT_FOLDER_SETTINGS.sewMarkStyle)
    setPreviewMode(DEFAULT_FOLDER_SETTINGS.previewMode)
    setRunning(false)
    setResult(null)
    setError(null)

    toast.success("Buklama etiketka tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  const handlePresetChange = (next: FoldPreset) => {
    setPreset(next)
    const meta = PRESET_META.find((p) => p.id === next)
    if (meta) {
      setFrontRot(meta.defaultFrontRot)
      setBackRot(meta.defaultBackRot)
    }
    if (next === "horizontal-book") {
      setSewStartMm("0")
      setSewEndMm("0")
    } else if (next === "end-fold") {
      setSewStartMm("8")
      setSewEndMm("8")
    } else {
      setSewStartMm("10")
      setSewEndMm("10")
    }
  }

  const runInspect = useCallback(
    async (opts: { files?: File[]; handoffData?: FolderHandoff }) => {
      const seq = ++reqSeqRef.current
      inspectAbortRef.current?.abort()
      const controller = new AbortController()
      inspectAbortRef.current = controller

      setInspectLoading(true)
      setError(null)
      setResult(null)
      try {
        const fd = new FormData()
        if (opts.handoffData) {
          fd.append("from_job_id", opts.handoffData.job_id)
          fd.append(
            "from_filenames_json",
            JSON.stringify(opts.handoffData.filenames)
          )
        }
        if (opts.files) {
          for (const f of opts.files) fd.append("files", f)
        }
        const data = await apiJson<FolderInspectResponse>(
          "/api/folder/inspect",
          {
            method: "POST",
            body: fd,
            signal: controller.signal,
          }
        )
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        setInspectData(data)
        const initialPairs = buildSequentialPairs(data.pages)
        setPairs(initialPairs)
        setActivePairUid(initialPairs[0]?.uid ?? null)
        toast.success(
          `${data.total_pages} ta sahifa yuklandi (${initialPairs.length} ta juft tuzildi)`
        )
      } catch (e) {
        if (
          reqSeqRef.current !== seq ||
          controller.signal.aborted ||
          (e instanceof DOMException && e.name === "AbortError")
        ) {
          return
        }
        const msg = e instanceof Error ? e.message : "Faylni tekshirishda xato"
        setError(msg)
        toast.error(msg)
      } finally {
        if (reqSeqRef.current === seq) {
          setInspectLoading(false)
        }
      }
    },
    []
  )

  useEffect(() => {
    if (!handoff || handoff.filenames.length === 0) return
    const timer = window.setTimeout(() => {
      void runInspect({ handoffData: handoff })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [handoff, runInspect])

  const pageById = useMemo(() => {
    const map = new Map<string, FolderInspectPage>()
    for (const p of inspectData?.pages ?? []) map.set(p.id, p)
    return map
  }, [inspectData])

  const activePair = useMemo(
    () => pairs.find((p) => p.uid === activePairUid) ?? pairs[0] ?? null,
    [pairs, activePairUid]
  )

  const activeFront = activePair ? pageById.get(activePair.frontId) ?? null : null
  const activeBack =
    activePair && activePair.backId
      ? pageById.get(activePair.backId) ?? null
      : null

  // Live geometric preview calculation mirroring backend `compute_fold_geometry`
  const liveGeom = useMemo(() => {
    if (!activeFront) return null
    const sStart = Math.max(0, parseFloat(sewStartMm) || 0)
    const sEnd = Math.max(0, parseFloat(sewEndMm) || 0)
    const gap = Math.max(0, parseFloat(foldGapMm) || 0)
    const rotSize = (w: number, h: number, r: number) =>
      r === 90 || r === 270 ? [h, w] : [w, h]
    const [fw, fh] = rotSize(
      activeFront.width_mm,
      activeFront.height_mm,
      frontRot
    )
    const [bw, bh] = activeBack
      ? rotSize(activeBack.width_mm, activeBack.height_mm, backRot)
      : [fw, fh]

    const axis =
      preset === "end-fold"
        ? endFoldAxis
        : preset === "horizontal-book"
          ? "horizontal"
          : "vertical"

    if (preset === "end-fold") {
      const totalW = axis === "horizontal" ? sStart + fw + sEnd : fw
      const totalH = axis === "vertical" ? sStart + fh + sEnd : fh
      return {
        axis,
        totalW: Number(totalW.toFixed(2)),
        totalH: Number(totalH.toFixed(2)),
        frontRect:
          axis === "horizontal"
            ? { x: sStart, y: 0, w: fw, h: fh }
            : { x: 0, y: sStart, w: fw, h: fh },
        backRect: null as { x: number; y: number; w: number; h: number } | null,
        foldLines: [
          ...(sStart > 0.2 ? [sStart] : []),
          ...(sEnd > 0.2 ? [sStart + (axis === "horizontal" ? fw : fh)] : []),
        ],
        sewLines: [] as number[],
        mismatch: false,
      }
    }

    const slotAIsFront = preset === "vertical-bottom-fold"
    if (axis === "vertical") {
      const totalW = Math.max(fw, bw)
      const aW = slotAIsFront ? fw : bw
      const aH = slotAIsFront ? fh : bh
      const bW = slotAIsFront ? bw : fw
      const bH = slotAIsFront ? bh : fh
      const totalH = sStart + aH + gap + bH + sEnd
      const aRect = { x: (totalW - aW) / 2, y: sStart, w: aW, h: aH }
      const bRect = {
        x: (totalW - bW) / 2,
        y: sStart + aH + gap,
        w: bW,
        h: bH,
      }
      return {
        axis,
        totalW: Number(totalW.toFixed(2)),
        totalH: Number(totalH.toFixed(2)),
        frontRect: slotAIsFront ? aRect : bRect,
        backRect: slotAIsFront ? bRect : aRect,
        foldLines: [sStart + aH + gap / 2],
        sewLines: [
          ...(sStart > 0.2 ? [sStart] : []),
          ...(sEnd > 0.2 ? [totalH - sEnd] : []),
        ],
        mismatch: Math.abs(fw - bw) > 0.8,
      }
    } else {
      const totalH = Math.max(fh, bh)
      const aW = slotAIsFront ? fw : bw
      const aH = slotAIsFront ? fh : bh
      const bW = slotAIsFront ? bw : fw
      const bH = slotAIsFront ? bh : fh
      const totalW = sStart + aW + gap + bW + sEnd
      const aRect = { x: sStart, y: (totalH - aH) / 2, w: aW, h: aH }
      const bRect = {
        x: sStart + aW + gap,
        y: (totalH - bH) / 2,
        w: bW,
        h: bH,
      }
      return {
        axis,
        totalW: Number(totalW.toFixed(2)),
        totalH: Number(totalH.toFixed(2)),
        frontRect: slotAIsFront ? aRect : bRect,
        backRect: slotAIsFront ? bRect : aRect,
        foldLines: [sStart + aW + gap / 2],
        sewLines: [
          ...(sStart > 0.2 ? [sStart] : []),
          ...(sEnd > 0.2 ? [totalW - sEnd] : []),
        ],
        mismatch: Math.abs(fh - bh) > 0.8,
      }
    }
  }, [
    activeFront,
    activeBack,
    preset,
    sewStartMm,
    sewEndMm,
    foldGapMm,
    endFoldAxis,
    frontRot,
    backRot,
  ])

  // Auto-pairing helpers
  const applyAutoPair = (mode: "seq" | "halves" | "common-back" | "blank") => {
    const pages = inspectData?.pages ?? []
    if (pages.length === 0) return
    let next: FoldPairItem[] = []
    if (mode === "seq") {
      next = buildSequentialPairs(pages)
    } else if (mode === "halves") {
      const half = Math.ceil(pages.length / 2)
      for (let i = 0; i < half; i++) {
        const f = pages[i]
        const b = pages[i + half] ?? null
        next.push({
          uid: `half_${i}_${f.id}`,
          frontId: f.id,
          backId: b ? b.id : null,
          name: b ? `${f.label} + ${b.label}` : f.label,
        })
      }
    } else if (mode === "common-back") {
      const commonBack = pages[pages.length - 1]
      const fronts = pages.length > 1 ? pages.slice(0, -1) : pages
      next = fronts.map((f, i) => ({
        uid: `cb_${i}_${f.id}`,
        frontId: f.id,
        backId: commonBack.id,
        name: `${f.label} + ${commonBack.label}`,
      }))
    } else {
      next = pages.map((f, i) => ({
        uid: `blank_${i}_${f.id}`,
        frontId: f.id,
        backId: null,
        name: f.label,
      }))
    }
    setPairs(next)
    setActivePairUid(next[0]?.uid ?? null)
  }

  const handleRunFold = async () => {
    if (!inspectData || pairs.length === 0) return
    const seq = ++reqSeqRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    setError(null)
    try {
      const bw = parseFloat(borderWidthMm)
      const res = await apiJson<FolderRunResponse>("/api/folder/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: inspectData.source_job_id,
          pairs: pairs.map((p) => ({
            front_id: p.frontId,
            back_id: preset === "end-fold" ? null : p.backId,
            name: p.name,
          })),
          preset,
          sew_start_mm: Math.max(0, parseFloat(sewStartMm) || 0),
          sew_end_mm: Math.max(0, parseFloat(sewEndMm) || 0),
          fold_gap_mm: Math.max(0, parseFloat(foldGapMm) || 0),
          front_rotation: frontRot,
          back_rotation: backRot,
          end_fold_axis: endFoldAxis,
          strip_inner_borders: stripInnerBorders,
          border_mode: borderMode,
          border_width_mm: Number.isFinite(bw) && bw > 0 ? bw : null,
          extend_background: extendBackground,
          fold_mark_style: foldMarkStyle,
          sew_mark_style: sewMarkStyle,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setResult(res)
      toast.success(
        `${res.items_count} ta buklama etiketka 100% vektor PDF qilib tayyorlandi!`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg = e instanceof Error ? e.message : "Buklama yaratishda xatolik"
      setError(msg)
      toast.error(msg)
    } finally {
      if (reqSeqRef.current === seq) {
        setRunning(false)
      }
    }
  }

  // Scale helper for live preview box
  const previewStage = useMemo(() => {
    if (!liveGeom) return null
    const maxW = 360
    const maxH = 440
    const scale = Math.min(
      maxW / Math.max(liveGeom.totalW, 1),
      maxH / Math.max(liveGeom.totalH, 1)
    )
    return {
      scale,
      wPx: Math.max(40, liveGeom.totalW * scale),
      hPx: Math.max(40, liveGeom.totalH * scale),
    }
  }, [liveGeom])

  const unifiedBgColor = useMemo(() => {
    if (!extendBackground) return "#ffffff"
    if (activeFront?.has_background_fill && activeFront.background_fill_hex) {
      return activeFront.background_fill_hex
    }
    if (activeBack?.has_background_fill && activeBack.background_fill_hex) {
      return activeBack.background_fill_hex
    }
    return "#ffffff"
  }, [extendBackground, activeFront, activeBack])

  return (
    <div ref={pageTopRef} className="space-y-5">
      {/* Header & Upload Bar */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <BookOpen className="size-4 text-primary" />
                <span>Buklama Etiketka Yig'uvchi (Center-Fold / Loop-Fold)</span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                Alohida Old va Orqa dizaynlarni 180° bukiladigan yoki kitobcha
                ko'rinishida yagona 100% vektor etiketkaga biriktiradi, ichki
                ramkalarni olib tashlab tikish joyi va bukish chizig'ini
                qo'shadi.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf"
                multiple
                className="hidden"
                onChange={(e) => {
                  const files = Array.from(e.target.files ?? [])
                  if (files.length > 0) {
                    onClearHandoff()
                    void runInspect({ files })
                  }
                  e.target.value = ""
                }}
              />
              <Button
                variant="outline"
                size="sm"
                disabled={inspectLoading}
                onClick={() => fileInputRef.current?.click()}
              >
                {inspectLoading ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <Upload />
                )}
                <span>PDF fayl(lar) yuklash</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canReset}
                onClick={() => handleResetAll()}
                title="Yuklangan fayllar, juftliklar, bukish sozlamalari va natijani tozalab, hammasini qaytadan boshlash"
              >
                <RotateCcw />
                <span>Tozalash</span>
              </Button>
            </div>
          </div>

          {handoff && (
            <div className="mt-2 flex items-center justify-between rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <Layers className="size-3.5 text-primary" />
                <span>
                  Uzatilgan fayllar:{" "}
                  <strong>
                    {handoff.source_label || `${handoff.filenames.length} ta PDF`}
                  </strong>
                </span>
              </div>
              <Button
                variant="ghost"
                size="sm"
                className="h-6 px-2 text-xs"
                onClick={onClearHandoff}
              >
                <X className="size-3.5" />
              </Button>
            </div>
          )}
        </CardHeader>

        {!inspectData && !inspectLoading && (
          <CardContent>
            <div
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                const files = Array.from(e.dataTransfer.files).filter((f) =>
                  f.name.toLowerCase().endsWith(".pdf")
                )
                if (files.length > 0) {
                  onClearHandoff()
                  void runInspect({ files })
                }
              }}
              className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-muted-foreground/25 bg-muted/20 px-6 py-12 text-center transition-colors hover:border-primary/50 hover:bg-muted/40"
            >
              <FileUp className="size-9 text-muted-foreground" />
              <div className="text-sm font-medium">
                Old va Orqa etiketka PDF fayllarini shu yerga tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                Ko'p sahifali bitta PDF yoki bir nechta alohida PDF fayllar
                qo'llab-quvvatlanadi. Yoki{" "}
                <strong>Dizayn Ajratish</strong>dan 1 tugma bilan yuboring.
              </div>
            </div>
          </CardContent>
        )}
      </Card>

      {error && (
        <Alert variant="destructive">
          <AlertTriangle className="size-4" />
          <AlertTitle>Xatolik</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {/* 3-Column Interactive Workspace */}
      {inspectData && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left Column: Pairs & Auto-Pairing */}
          <Card className="xl:col-span-3">
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  Juftlar ({pairs.length})
                </CardTitle>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  onClick={() => {
                    const first = inspectData.pages[0]
                    if (!first) return
                    const second = inspectData.pages[1] ?? null
                    const uid = `pair_${Date.now()}`
                    setPairs((prev) => [
                      ...prev,
                      {
                        uid,
                        frontId: first.id,
                        backId: second ? second.id : null,
                        name: second
                          ? `${first.label} + ${second.label}`
                          : first.label,
                      },
                    ])
                    setActivePairUid(uid)
                  }}
                >
                  <Plus className="size-3.5" />
                  <span>Juft</span>
                </Button>
              </div>
              <div className="mt-2 flex flex-wrap gap-1">
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyAutoPair("seq")}
                >
                  1+2, 3+4
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyAutoPair("halves")}
                >
                  Yarmi+Yarmi
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyAutoPair("common-back")}
                >
                  Umumiy Orqa
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyAutoPair("blank")}
                >
                  Bo'sh Orqa
                </Button>
              </div>
            </CardHeader>

            <CardContent className="max-h-[560px] space-y-2.5 overflow-y-auto pr-2">
              {pairs.map((pair, idx) => {
                const isSelected = pair.uid === activePair?.uid
                const fPage = pageById.get(pair.frontId)
                const bPage = pair.backId ? pageById.get(pair.backId) : null
                return (
                  <div
                    key={pair.uid}
                    onClick={() => setActivePairUid(pair.uid)}
                    className={`cursor-pointer rounded-lg border p-2.5 transition-colors ${
                      isSelected
                        ? "border-primary bg-primary/5 ring-1 ring-primary/30"
                        : "hover:bg-muted/40"
                    }`}
                  >
                    <div className="mb-2 flex items-center justify-between gap-1">
                      <Badge variant="outline" className="text-[10px]">
                        #{idx + 1}
                      </Badge>
                      <div className="flex items-center gap-1">
                        {preset !== "end-fold" && pair.backId && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-6 w-6 p-0"
                            title="Old va Orqani almashtirish"
                            onClick={(e) => {
                              e.stopPropagation()
                              setPairs((prev) =>
                                prev.map((p) =>
                                  p.uid === pair.uid && p.backId
                                    ? {
                                        ...p,
                                        frontId: p.backId,
                                        backId: p.frontId,
                                      }
                                    : p
                                )
                              )
                            }}
                          >
                            <ArrowLeftRight className="size-3" />
                          </Button>
                        )}
                        {pairs.length > 1 && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-6 w-6 p-0 text-destructive"
                            onClick={(e) => {
                              e.stopPropagation()
                              setPairs((prev) =>
                                prev.filter((p) => p.uid !== pair.uid)
                              )
                            }}
                          >
                            <Trash2 className="size-3" />
                          </Button>
                        )}
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <div>
                        <Label className="text-[10px] text-muted-foreground">
                          Old tomon (Front)
                        </Label>
                        <Select
                          value={pair.frontId}
                          onValueChange={(v) => {
                            if (!v) return
                            setPairs((prev) =>
                              prev.map((p) =>
                                p.uid === pair.uid ? { ...p, frontId: v } : p
                              )
                            )
                          }}
                        >
                          <SelectTrigger className="mt-0.5 h-7 text-xs">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {inspectData.pages.map((pg) => (
                              <SelectItem key={pg.id} value={pg.id}>
                                {pg.label} ({pg.width_mm}×{pg.height_mm})
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>

                      {preset !== "end-fold" && (
                        <div>
                          <Label className="text-[10px] text-muted-foreground">
                            Orqa tomon (Back)
                          </Label>
                          <Select
                            value={pair.backId ?? "__BLANK__"}
                            onValueChange={(v) => {
                              if (!v) return
                              setPairs((prev) =>
                                prev.map((p) =>
                                  p.uid === pair.uid
                                    ? {
                                        ...p,
                                        backId: v === "__BLANK__" ? null : v,
                                      }
                                    : p
                                )
                              )
                            }}
                          >
                            <SelectTrigger className="mt-0.5 h-7 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="__BLANK__">
                                — Bo'sh / Faqat fon —
                              </SelectItem>
                              {inspectData.pages.map((pg) => (
                                <SelectItem key={pg.id} value={pg.id}>
                                  {pg.label} ({pg.width_mm}×{pg.height_mm})
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>
                      )}

                      <div className="flex items-center justify-between pt-0.5 text-[10px] text-muted-foreground tabular-nums">
                        <span>
                          {fPage
                            ? `${fPage.width_mm}×${fPage.height_mm} mm`
                            : ""}
                        </span>
                        {preset !== "end-fold" && (
                          <span>
                            {bPage
                              ? `+ ${bPage.width_mm}×${bPage.height_mm}`
                              : "+ bo'sh"}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                )
              })}
            </CardContent>
          </Card>

          {/* Center Column: Live Unfolded & Folded Preview */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <FoldVertical className="size-4 text-primary" />
                    <span>Jonli Buklama Ko'rinishi</span>
                  </CardTitle>
                  {liveGeom && (
                    <CardDescription className="text-xs tabular-nums">
                      Ochilgan lenta:{" "}
                      <strong className="text-foreground">
                        {liveGeom.totalW} × {liveGeom.totalH} mm
                      </strong>{" "}
                      ({liveGeom.axis === "vertical" ? "Vertikal" : "Gorizontal"})
                    </CardDescription>
                  )}
                </div>

                {/* Unfolded vs Folded 3D Verification Toggle */}
                <div className="flex items-center gap-1 rounded-md border bg-muted/40 p-0.5">
                  <Button
                    variant={previewMode === "unfolded" ? "default" : "ghost"}
                    size="sm"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => setPreviewMode("unfolded")}
                  >
                    Ochilgan lenta
                  </Button>
                  <Button
                    variant={
                      previewMode === "folded-front" ? "default" : "ghost"
                    }
                    size="sm"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => setPreviewMode("folded-front")}
                  >
                    <Eye className="size-3" />
                    <span>Bukilgan: Old</span>
                  </Button>
                  {preset !== "end-fold" && (
                    <Button
                      variant={
                        previewMode === "folded-back" ? "default" : "ghost"
                      }
                      size="sm"
                      className="h-6 px-2 text-[11px]"
                      onClick={() => setPreviewMode("folded-back")}
                    >
                      <span>Bukilgan: Orqa</span>
                    </Button>
                  )}
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-3">
              {liveGeom?.mismatch && (
                <Alert className="border-amber-500/40 bg-amber-500/5 py-2">
                  <AlertTriangle className="size-4 text-amber-600" />
                  <AlertDescription className="text-xs">
                    Old va Orqa panellarning o'lchami biroz farq qiladi —
                    kichikroq panel markazlashtiriladi.
                  </AlertDescription>
                </Alert>
              )}

              <div className="flex min-h-[470px] flex-col items-center justify-center rounded-xl border bg-neutral-900/90 p-6 select-none">
                {previewMode === "unfolded" && liveGeom && previewStage ? (
                  <div className="flex flex-col items-center gap-2">
                    {/* Top width ruler */}
                    <div
                      style={{ width: `${previewStage.wPx}px` }}
                      className="flex items-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
                    >
                      <span className="h-px flex-1 bg-neutral-600" />
                      <span>{liveGeom.totalW} mm</span>
                      <span className="h-px flex-1 bg-neutral-600" />
                    </div>

                    <div className="flex items-center gap-2">
                      {/* Main unfolded strip */}
                      <div
                        style={{
                          width: `${previewStage.wPx}px`,
                          height: `${previewStage.hPx}px`,
                          backgroundColor: unifiedBgColor,
                        }}
                        className={`relative overflow-hidden shadow-2xl ${
                          borderMode === "none"
                            ? "border border-dashed border-neutral-500/50"
                            : "border-2 border-emerald-500"
                        }`}
                      >
                        {/* Sewing allowance highlight bands */}
                        {liveGeom.axis === "vertical" &&
                          parseFloat(sewStartMm) > 0.2 && (
                            <div
                              style={{
                                top: 0,
                                left: 0,
                                right: 0,
                                height: `${(parseFloat(sewStartMm) / liveGeom.totalH) * 100}%`,
                              }}
                              className="pointer-events-none absolute flex items-center justify-center bg-amber-400/20 text-[10px] font-semibold text-amber-800"
                            >
                              Tikish +{sewStartMm} mm
                            </div>
                          )}
                        {liveGeom.axis === "vertical" &&
                          parseFloat(sewEndMm) > 0.2 && (
                            <div
                              style={{
                                bottom: 0,
                                left: 0,
                                right: 0,
                                height: `${(parseFloat(sewEndMm) / liveGeom.totalH) * 100}%`,
                              }}
                              className="pointer-events-none absolute flex items-center justify-center bg-amber-400/20 text-[10px] font-semibold text-amber-800"
                            >
                              Tikish +{sewEndMm} mm
                            </div>
                          )}
                        {liveGeom.axis === "horizontal" &&
                          parseFloat(sewStartMm) > 0.2 && (
                            <div
                              style={{
                                left: 0,
                                top: 0,
                                bottom: 0,
                                width: `${(parseFloat(sewStartMm) / liveGeom.totalW) * 100}%`,
                              }}
                              className="pointer-events-none absolute flex items-center justify-center bg-amber-400/20 text-[9px] font-semibold text-amber-800"
                            >
                              +{sewStartMm}
                            </div>
                          )}
                        {liveGeom.axis === "horizontal" &&
                          parseFloat(sewEndMm) > 0.2 && (
                            <div
                              style={{
                                right: 0,
                                top: 0,
                                bottom: 0,
                                width: `${(parseFloat(sewEndMm) / liveGeom.totalW) * 100}%`,
                              }}
                              className="pointer-events-none absolute flex items-center justify-center bg-amber-400/20 text-[9px] font-semibold text-amber-800"
                            >
                              +{sewEndMm}
                            </div>
                          )}

                        {/* Front panel image */}
                        {activeFront && (
                          <div
                            style={{
                              left: `${(liveGeom.frontRect.x / liveGeom.totalW) * 100}%`,
                              top: `${(liveGeom.frontRect.y / liveGeom.totalH) * 100}%`,
                              width: `${(liveGeom.frontRect.w / liveGeom.totalW) * 100}%`,
                              height: `${(liveGeom.frontRect.h / liveGeom.totalH) * 100}%`,
                            }}
                            className="absolute flex items-center justify-center overflow-hidden"
                          >
                            <img
                              src={jobFileUrl(
                                inspectData.source_job_id,
                                activeFront.preview_file,
                                true
                              )}
                              alt="Old tomon"
                              style={{
                                transform: `rotate(${frontRot}deg)`,
                              }}
                              className="h-full w-full object-contain"
                            />
                            <span className="pointer-events-none absolute top-1 left-1 rounded bg-emerald-600/85 px-1 py-0.5 text-[9px] font-bold text-white">
                              OLD ({frontRot}°)
                            </span>
                          </div>
                        )}

                        {/* Back panel image */}
                        {liveGeom.backRect && (
                          <div
                            style={{
                              left: `${(liveGeom.backRect.x / liveGeom.totalW) * 100}%`,
                              top: `${(liveGeom.backRect.y / liveGeom.totalH) * 100}%`,
                              width: `${(liveGeom.backRect.w / liveGeom.totalW) * 100}%`,
                              height: `${(liveGeom.backRect.h / liveGeom.totalH) * 100}%`,
                            }}
                            className="absolute flex items-center justify-center overflow-hidden"
                          >
                            {activeBack ? (
                              <img
                                src={jobFileUrl(
                                  inspectData.source_job_id,
                                  activeBack.preview_file,
                                  true
                                )}
                                alt="Orqa tomon"
                                style={{
                                  transform: `rotate(${backRot}deg)`,
                                }}
                                className="h-full w-full object-contain"
                              />
                            ) : (
                              <span className="text-[10px] font-medium text-neutral-400">
                                Bo'sh Orqa
                              </span>
                            )}
                            <span className="pointer-events-none absolute top-1 left-1 rounded bg-sky-600/85 px-1 py-0.5 text-[9px] font-bold text-white">
                              ORQA ({backRot}°)
                            </span>
                          </div>
                        )}

                        {/* Fold & Sew SVG Guides */}
                        <svg
                          viewBox={`0 0 ${liveGeom.totalW} ${liveGeom.totalH}`}
                          className="pointer-events-none absolute inset-0 h-full w-full"
                        >
                          {foldMarkStyle !== "none" &&
                            liveGeom.foldLines.map((pos, i) =>
                              liveGeom.axis === "vertical" ? (
                                <line
                                  key={`f_${i}`}
                                  x1={0}
                                  y1={pos}
                                  x2={liveGeom.totalW}
                                  y2={pos}
                                  stroke="#ef4444"
                                  strokeWidth={Math.max(
                                    liveGeom.totalW,
                                    liveGeom.totalH
                                  ) * 0.006}
                                  strokeDasharray={
                                    foldMarkStyle === "dashed" ? "2 1.5" : "2 999"
                                  }
                                />
                              ) : (
                                <line
                                  key={`f_${i}`}
                                  x1={pos}
                                  y1={0}
                                  x2={pos}
                                  y2={liveGeom.totalH}
                                  stroke="#ef4444"
                                  strokeWidth={Math.max(
                                    liveGeom.totalW,
                                    liveGeom.totalH
                                  ) * 0.006}
                                  strokeDasharray={
                                    foldMarkStyle === "dashed" ? "2 1.5" : "2 999"
                                  }
                                />
                              )
                            )}
                          {sewMarkStyle !== "none" &&
                            liveGeom.sewLines.map((pos, i) =>
                              liveGeom.axis === "vertical" ? (
                                <line
                                  key={`s_${i}`}
                                  x1={0}
                                  y1={pos}
                                  x2={liveGeom.totalW}
                                  y2={pos}
                                  stroke="#f59e0b"
                                  strokeWidth={Math.max(
                                    liveGeom.totalW,
                                    liveGeom.totalH
                                  ) * 0.005}
                                  strokeDasharray="1.5 1.5"
                                />
                              ) : (
                                <line
                                  key={`s_${i}`}
                                  x1={pos}
                                  y1={0}
                                  x2={pos}
                                  y2={liveGeom.totalH}
                                  stroke="#f59e0b"
                                  strokeWidth={Math.max(
                                    liveGeom.totalW,
                                    liveGeom.totalH
                                  ) * 0.005}
                                  strokeDasharray="1.5 1.5"
                                />
                              )
                            )}
                        </svg>
                      </div>

                      {/* Right height ruler */}
                      <div
                        style={{ height: `${previewStage.hPx}px` }}
                        className="flex flex-col items-center justify-center gap-1.5 text-[11px] font-medium text-neutral-300 tabular-nums"
                      >
                        <span className="w-px flex-1 bg-neutral-600" />
                        <span className="[writing-mode:vertical-rl]">
                          {liveGeom.totalH} mm
                        </span>
                        <span className="w-px flex-1 bg-neutral-600" />
                      </div>
                    </div>
                  </div>
                ) : (
                  /* Simulated Folded Result Verification */
                  <div className="flex flex-col items-center gap-3 text-center">
                    <Badge variant="secondary" className="text-xs">
                      {previewMode === "folded-front"
                        ? "Bukilgandan keyin: OLD tomoni ko'rinishi"
                        : "Bukilgandan keyin: ORQA tomoni ko'rinishi (180° ag'darib qaraganda)"}
                    </Badge>
                    <div
                      style={{ backgroundColor: unifiedBgColor }}
                      className="relative flex h-[340px] w-[220px] items-center justify-center overflow-hidden rounded border-2 border-emerald-500 p-2 shadow-2xl"
                    >
                      {previewMode === "folded-front" && activeFront ? (
                        <img
                          src={jobFileUrl(
                            inspectData.source_job_id,
                            activeFront.preview_file,
                            true
                          )}
                          alt="Bukilgan Old"
                          style={{ transform: `rotate(${frontRot}deg)` }}
                          className="max-h-full max-w-full object-contain"
                        />
                      ) : activeBack ? (
                        <img
                          src={jobFileUrl(
                            inspectData.source_job_id,
                            activeBack.preview_file,
                            true
                          )}
                          alt="Bukilgan Orqa"
                          style={{
                            transform: `rotate(${
                              liveGeom?.axis === "vertical"
                                ? (backRot + 180) % 360
                                : backRot
                            }deg)`,
                          }}
                          className="max-h-full max-w-full object-contain"
                        />
                      ) : (
                        <span className="text-xs text-neutral-400">
                          Bo'sh Orqa
                        </span>
                      )}
                    </div>
                    <p className="max-w-xs text-[11px] text-neutral-400">
                      Agar orqa tomoni bu yerda to'g'ri (tik) o'qilayotgan
                      bo'lsa, bukilgandan keyin kiyimda ham aniq to'g'ri chiqadi.
                    </p>
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Right Column: Fold Controls */}
          <Card className="xl:col-span-4">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Buklama Sozlamalari</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Preset cards */}
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {PRESET_META.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handlePresetChange(p.id)}
                    className={`rounded-lg border p-2.5 text-left transition-colors ${
                      preset === p.id
                        ? "border-primary bg-primary/10"
                        : "hover:bg-muted/50"
                    }`}
                  >
                    <div className="text-xs font-semibold">{p.title}</div>
                    <div className="mt-0.5 text-[10px] text-muted-foreground">
                      {p.desc}
                    </div>
                  </button>
                ))}
              </div>

              {preset === "end-fold" && (
                <div className="space-y-1">
                  <Label className="text-xs">End-Fold yo'nalishi</Label>
                  <Select
                    value={endFoldAxis}
                    onValueChange={(v) =>
                      v && setEndFoldAxis(v as "horizontal" | "vertical")
                    }
                  >
                    <SelectTrigger className="h-8 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="horizontal">
                        Chap va O'ng qanot (Bo'yin etiketka)
                      </SelectItem>
                      <SelectItem value="vertical">
                        Tepa va Past qanot
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              )}

              {/* Sewing allowance & Fold Gap */}
              <div className="grid grid-cols-3 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">
                    {liveGeom?.axis === "horizontal"
                      ? "Chap tikish (mm)"
                      : "Tepa tikish (mm)"}
                  </Label>
                  <Input
                    type="number"
                    step="0.5"
                    min="0"
                    value={sewStartMm}
                    onChange={(e) => setSewStartMm(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <Label className="text-xs">
                    {liveGeom?.axis === "horizontal"
                      ? "O'ng tikish (mm)"
                      : "Past tikish (mm)"}
                  </Label>
                  <Input
                    type="number"
                    step="0.5"
                    min="0"
                    value={sewEndMm}
                    onChange={(e) => setSewEndMm(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                {preset !== "end-fold" && (
                  <div className="space-y-1">
                    <Label className="text-xs">Bukish orasi (mm)</Label>
                    <Input
                      type="number"
                      step="0.5"
                      min="0"
                      value={foldGapMm}
                      onChange={(e) => setFoldGapMm(e.target.value)}
                      className="h-8 text-xs"
                    />
                  </div>
                )}
              </div>

              {/* Panel rotation fine-tuning */}
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">Old panel burish</Label>
                  <Button
                    variant="outline"
                    size="sm"
                    className="w-full justify-between text-xs"
                    onClick={() => setFrontRot((r) => (r + 90) % 360)}
                  >
                    <span className="flex items-center gap-1.5">
                      <RotateCw className="size-3.5" />
                      <span>{frontRot}°</span>
                    </span>
                    <span className="text-[10px] text-muted-foreground">
                      +90°
                    </span>
                  </Button>
                </div>
                {preset !== "end-fold" && (
                  <div className="space-y-1">
                    <Label className="text-xs">Orqa panel burish</Label>
                    <Button
                      variant="outline"
                      size="sm"
                      className="w-full justify-between text-xs"
                      onClick={() => setBackRot((r) => (r + 90) % 360)}
                    >
                      <span className="flex items-center gap-1.5">
                        <RotateCw className="size-3.5" />
                        <span>{backRot}°</span>
                      </span>
                      <span className="text-[10px] text-muted-foreground">
                        +90°
                      </span>
                    </Button>
                  </div>
                )}
              </div>

              <Separator />

              {/* Borders, Background & Marks */}
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <Label className="text-xs">
                    Ichki panel ramkalarini olib tashlash
                  </Label>
                  <Switch
                    checked={stripInnerBorders}
                    onCheckedChange={setStripInnerBorders}
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <Label className="text-xs">
                    Rangli fonni tikish joyigacha cho'zish
                  </Label>
                  <Switch
                    checked={extendBackground}
                    onCheckedChange={setExtendBackground}
                  />
                </div>

                <div className="grid grid-cols-2 gap-2 pt-1">
                  <div className="space-y-1">
                    <Label className="text-xs">Tashqi ramka</Label>
                    <Select
                      value={borderMode}
                      onValueChange={(v) =>
                        v && setBorderMode(v as ResizerBorderMode)
                      }
                    >
                      <SelectTrigger className="h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">Avto (asliga ko'ra)</SelectItem>
                        <SelectItem value="always">Doim chizish</SelectItem>
                        <SelectItem value="none">Ramkasiz</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">Ramka qalinligi (mm)</Label>
                    <Input
                      type="number"
                      step="0.05"
                      min="0.05"
                      placeholder="Avto"
                      value={borderWidthMm}
                      onChange={(e) => setBorderWidthMm(e.target.value)}
                      className="h-8 text-xs"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1">
                    <Label className="text-xs">Bukish belgisi</Label>
                    <Select
                      value={foldMarkStyle}
                      onValueChange={(v) =>
                        v && setFoldMarkStyle(v as FoldMarkStyle)
                      }
                    >
                      <SelectTrigger className="h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="dashed">Uzuk-uzuk chiziq</SelectItem>
                        <SelectItem value="ticks">2 mm chetki belgi</SelectItem>
                        <SelectItem value="none">Yo'q</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">Tikish belgisi</Label>
                    <Select
                      value={sewMarkStyle}
                      onValueChange={(v) =>
                        v && setSewMarkStyle(v as FoldMarkStyle)
                      }
                    >
                      <SelectTrigger className="h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="none">Yo'q</SelectItem>
                        <SelectItem value="dashed">Uzuk-uzuk chiziq</SelectItem>
                        <SelectItem value="ticks">2 mm chetki belgi</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              </div>

              <Button
                className="w-full"
                disabled={running || pairs.length === 0}
                onClick={() => void handleRunFold()}
              >
                {running ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <BookOpen />
                )}
                <span>
                  {pairs.length} ta Buklama Etiketka Yaratish
                </span>
              </Button>
            </CardContent>
          </Card>
        </div>
      )}

      {/* Result Card */}
      {result && (
        <Card className="border-emerald-500/40">
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-base text-emerald-700 dark:text-emerald-400">
              <CheckCircle2 className="size-5" />
              <span>
                Tayyor! {result.items_count} ta buklama etiketka (100% vektor)
              </span>
            </CardTitle>
            <CardAction className="flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={() =>
                  onSendToLabelImp({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    total_labels: result.items_count,
                    source_label: `Buklama Etiketka (${result.items_count} ta)`,
                  })
                }
              >
                <Cylinder />
                <span>Val Montajiga →</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  const first = result.items[0]
                  onSendToPrintImp({
                    job_id: result.job_id,
                    front_filenames:
                      result.folded_files.length > 0
                        ? result.folded_files
                        : [result.primary_file],
                    dieline_filename: null,
                    trim_w_mm: first ? first.width_mm : null,
                    trim_h_mm: first ? first.height_mm : null,
                    source_label: `Buklama Etiketka (${result.items_count} ta)`,
                  })
                }}
              >
                <LayoutGrid />
                <span>Varaq Montajiga →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToPdfPrep({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `Buklama Etiketka (${result.items_count} ta)`,
                    initial_mode: "fix",
                  })
                }
              >
                <Wrench />
                <span>PDF Ustasiga →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToVdp({
                    job_id: result.job_id,
                    filename: result.folded_files[0] || result.primary_file,
                    source_label: `Buklama Etiketka`,
                  })
                }
              >
                <Barcode />
                <span>VDP →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToColorStudio({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    source_label: `Buklama Etiketka`,
                  })
                }
              >
                <Palette />
                <span>Rang →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const sStart = Math.max(0, parseFloat(sewStartMm) || 0)
                  const sEnd = Math.max(0, parseFloat(sewEndMm) || 0)
                  const isHoriz =
                    preset === "horizontal-book" ||
                    (preset === "end-fold" && endFoldAxis === "horizontal")
                  const foldAxisVal: "none" | "horizontal" | "vertical" =
                    preset === "end-fold"
                      ? "none"
                      : preset === "horizontal-book"
                        ? "vertical"
                        : "horizontal"
                  onSendToProof({
                    job_id: result.job_id,
                    filenames:
                      result.folded_files.length > 0
                        ? result.folded_files
                        : [result.primary_file],
                    source_label: `Buklama Etiketka (${result.items_count} ta)`,
                    sew_top_mm: isHoriz ? 0 : sStart,
                    sew_bottom_mm: isHoriz ? 0 : sEnd,
                    sew_left_mm: isHoriz ? sStart : 0,
                    sew_right_mm: isHoriz ? sEnd : 0,
                    fold_axis: foldAxisVal,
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
                  <span>ZIP</span>
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => handleResetAll({ scrollToTop: true })}
                title="Barcha fayllar, juftliklar va natijani tozalab, qaytadan boshlash"
              >
                <RotateCcw />
                <span>Qaytadan boshlash</span>
              </Button>
            </CardAction>
          </CardHeader>

          <CardContent className="space-y-4">
            <CorelExportBar
              jobId={result.job_id}
              version={corel.version}
              onVersionChange={corel.setVersion}
              askOnRun={corel.askOnRun}
              onAskOnRunChange={corel.setAskOnRun}
            />

            <div className="flex flex-wrap gap-2">
              {result.output_files.map((f) => (
                <div key={f.filename} className="inline-flex items-center gap-1">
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
                    .CDR
                  </Button>
                </div>
              ))}
            </div>

            <PdfPreview
              src={jobFileUrl(result.job_id, result.primary_file, true)}
              title={result.primary_file}
              downloadUrl={jobFileUrl(result.job_id, result.primary_file)}
              downloadFilename={result.primary_file}
            />
          </CardContent>
        </Card>
      )}
    </div>
  )
}
