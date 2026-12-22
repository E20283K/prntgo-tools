import { useCallback, useEffect, useState, useRef } from "react"
import {
  AlertTriangle,
  Archive,
  ArrowDown,
  ArrowUp,
  Barcode,
  BookOpen,
  CheckCircle2,
  Copy,
  Crop,
  Cylinder,
  Download,
  Expand,
  FileCheck2,
  FileCog,
  FileUp,
  FlipHorizontal2,
  FlipVertical2,
  Layers,
  LayoutGrid,
  Loader2,
  Palette,
  RotateCcw,
  RotateCw,
  Scissors,
  ShieldCheck,
  Shuffle,
  Sparkles,
  Trash2,
  Upload,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
import { useTelegram } from "@/components/TelegramContext"
import { TelegramNotifyToggle } from "@/components/TelegramControls"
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  apiJson,
  jobCdrBundleUrl,
  jobFileUrl,
  type BleedDielineHandoff,
  type ColorStudioHandoff,
  type ExtractorHandoff,
  type FolderHandoff,
  type LabelHandoff,
  type PdfPrepFixResponse,
  type PdfPrepHandoff,
  type PdfPrepInspectPage,
  type PdfPrepInspectResponse,
  type PdfPrepOrganizeResponse,
  type PrintHandoff,
  type ProofHandoff,
  type ResizerHandoff,
  type VdpHandoff,
} from "@/lib/api"

interface PdfPrepTabProps {
  handoff: PdfPrepHandoff | null
  onClearHandoff: () => void
  onSendToExtractor: (handoff: ExtractorHandoff) => void
  onSendToResizer: (handoff: ResizerHandoff) => void
  onSendToFolder: (handoff: FolderHandoff) => void
  onSendToVdp: (handoff: VdpHandoff) => void
  onSendToColorStudio: (handoff: ColorStudioHandoff) => void
  onSendToBleed: (handoff: BleedDielineHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
}

interface EditablePageCard {
  uid: string
  page: PdfPrepInspectPage
  rotation: number // 0 | 90 | 180 | 270
  flipH: boolean
  flipV: boolean
  copies: number
}

const DEFAULT_PDF_PREP_SETTINGS = {
  outputMode: "merged" as "merged" | "split" | "both",
  convertToCurves: true,
  colorMode: "keep" as "keep" | "cmyk" | "grayscale",
  preserveSpotColors: true,
  forcePureBlackK100: true,
  blackOverprint: false,
  fixHairlines: true,
  minLineMm: "0.15",
  stripRedundantClips: true,
}

export function PdfPrepTab({
  handoff,
  onClearHandoff,
  onSendToExtractor,
  onSendToResizer,
  onSendToFolder,
  onSendToVdp,
  onSendToColorStudio,
  onSendToBleed,
  onSendToProof,
  onSendToLabelImp,
  onSendToPrintImp,
}: PdfPrepTabProps) {
  const pageTopRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const orgAbortRef = useRef<AbortController | null>(null)
  const fixAbortRef = useRef<AbortController | null>(null)
  const reqSeqRef = useRef(0)
  const corel = useCorelSettings()
  const telegram = useTelegram()
  const [notifyTelegram, setNotifyTelegram] = useState(false)

  const [mode, setMode] = useState<"organize" | "fix">("organize")
  const [inspectData, setInspectData] = useState<PdfPrepInspectResponse | null>(
    null
  )
  const [inspectLoading, setInspectLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 1B: Organize state
  const [cards, setCards] = useState<EditablePageCard[]>([])
  const [outputMode, setOutputMode] = useState<"merged" | "split" | "both">(
    DEFAULT_PDF_PREP_SETTINGS.outputMode
  )
  const [orgRunning, setOrgRunning] = useState(false)
  const [orgResult, setOrgResult] = useState<PdfPrepOrganizeResponse | null>(
    null
  )

  // 1C: Fix state
  const [convertToCurves, setConvertToCurves] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.convertToCurves
  )
  const [colorMode, setColorMode] = useState<"keep" | "cmyk" | "grayscale">(
    DEFAULT_PDF_PREP_SETTINGS.colorMode
  )
  const [preserveSpotColors, setPreserveSpotColors] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.preserveSpotColors
  )
  const [forcePureBlackK100, setForcePureBlackK100] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.forcePureBlackK100
  )
  const [blackOverprint, setBlackOverprint] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.blackOverprint
  )
  const [fixHairlines, setFixHairlines] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.fixHairlines
  )
  const [minLineMm, setMinLineMm] = useState<string>(
    DEFAULT_PDF_PREP_SETTINGS.minLineMm
  )
  const [stripRedundantClips, setStripRedundantClips] = useState<boolean>(
    DEFAULT_PDF_PREP_SETTINGS.stripRedundantClips
  )
  const [fixRunning, setFixRunning] = useState(false)
  const [fixResult, setFixResult] = useState<PdfPrepFixResponse | null>(null)

  const canReset = Boolean(
    handoff ||
      inspectData ||
      inspectLoading ||
      error ||
      cards.length > 0 ||
      orgRunning ||
      orgResult ||
      fixRunning ||
      fixResult ||
      outputMode !== DEFAULT_PDF_PREP_SETTINGS.outputMode ||
      convertToCurves !== DEFAULT_PDF_PREP_SETTINGS.convertToCurves ||
      colorMode !== DEFAULT_PDF_PREP_SETTINGS.colorMode ||
      preserveSpotColors !== DEFAULT_PDF_PREP_SETTINGS.preserveSpotColors ||
      forcePureBlackK100 !== DEFAULT_PDF_PREP_SETTINGS.forcePureBlackK100 ||
      blackOverprint !== DEFAULT_PDF_PREP_SETTINGS.blackOverprint ||
      fixHairlines !== DEFAULT_PDF_PREP_SETTINGS.fixHairlines ||
      minLineMm !== DEFAULT_PDF_PREP_SETTINGS.minLineMm ||
      stripRedundantClips !== DEFAULT_PDF_PREP_SETTINGS.stripRedundantClips
  )

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1
      inspectAbortRef.current?.abort()
      orgAbortRef.current?.abort()
      fixAbortRef.current?.abort()
    }
  }, [])

  const handleResetAll = (options?: { scrollToTop?: boolean }) => {
    reqSeqRef.current += 1
    inspectAbortRef.current?.abort()
    inspectAbortRef.current = null
    orgAbortRef.current?.abort()
    orgAbortRef.current = null
    fixAbortRef.current?.abort()
    fixAbortRef.current = null

    if (handoff) {
      onClearHandoff()
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = ""
    }

    setInspectData(null)
    setInspectLoading(false)
    setError(null)
    setCards([])
    setOutputMode(DEFAULT_PDF_PREP_SETTINGS.outputMode)
    setOrgRunning(false)
    setOrgResult(null)
    setConvertToCurves(DEFAULT_PDF_PREP_SETTINGS.convertToCurves)
    setColorMode(DEFAULT_PDF_PREP_SETTINGS.colorMode)
    setPreserveSpotColors(DEFAULT_PDF_PREP_SETTINGS.preserveSpotColors)
    setForcePureBlackK100(DEFAULT_PDF_PREP_SETTINGS.forcePureBlackK100)
    setBlackOverprint(DEFAULT_PDF_PREP_SETTINGS.blackOverprint)
    setFixHairlines(DEFAULT_PDF_PREP_SETTINGS.fixHairlines)
    setMinLineMm(DEFAULT_PDF_PREP_SETTINGS.minLineMm)
    setStripRedundantClips(DEFAULT_PDF_PREP_SETTINGS.stripRedundantClips)
    setFixRunning(false)
    setFixResult(null)

    toast.success("PDF ustasi tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  const runInspect = useCallback(
    async (opts: { files?: File[]; handoffData?: PdfPrepHandoff }) => {
      const seq = ++reqSeqRef.current
      inspectAbortRef.current?.abort()
      const controller = new AbortController()
      inspectAbortRef.current = controller

      setInspectLoading(true)
      setError(null)
      setOrgResult(null)
      setFixResult(null)
      try {
        const fd = new FormData()
        if (opts.handoffData) {
          fd.append("from_job_id", opts.handoffData.job_id)
          fd.append(
            "from_filenames_json",
            JSON.stringify(opts.handoffData.filenames)
          )
          if (opts.handoffData.initial_mode) {
            setMode(opts.handoffData.initial_mode)
          }
        }
        if (opts.files) {
          for (const f of opts.files) fd.append("files", f)
        }
        const data = await apiJson<PdfPrepInspectResponse>(
          "/api/pdf-prep/inspect",
          { method: "POST", body: fd, signal: controller.signal }
        )
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        setInspectData(data)
        setCards(
          data.pages.map((pg, idx) => ({
            uid: `pg_${idx}_${pg.id}`,
            page: pg,
            rotation: 0,
            flipH: false,
            flipV: false,
            copies: 1,
          }))
        )
        if (!data.ghostscript.available) {
          setConvertToCurves(false)
        }
        toast.success(
          `${data.files_count} ta fayl (${data.total_pages} bet) tahlil qilindi`
        )
      } catch (e) {
        if (
          reqSeqRef.current !== seq ||
          controller.signal.aborted ||
          (e instanceof DOMException && e.name === "AbortError")
        ) {
          return
        }
        const msg = e instanceof Error ? e.message : "PDF tahlilida xatolik"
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

  // 1B bulk operations
  const rotateAll = (deg: number) =>
    setCards((prev) =>
      prev.map((c) => ({ ...c, rotation: (c.rotation + deg) % 360 }))
    )
  const toggleMirrorAll = () =>
    setCards((prev) => prev.map((c) => ({ ...c, flipH: !c.flipH })))
  const reverseOrder = () => setCards((prev) => [...prev].reverse())
  const keepOddOrEven = (odd: boolean) =>
    setCards((prev) => prev.filter((_, idx) => (idx % 2 === 0) === odd))

  const interleaveFrontBack = (reverseBacks = false) => {
    if (!inspectData) return
    if (inspectData.files_count >= 2) {
      const f0 = cards.filter((c) => c.page.file_index === 0)
      const f1 = cards.filter((c) => c.page.file_index === 1)
      const others = cards.filter((c) => c.page.file_index > 1)
      const backs = reverseBacks ? [...f1].reverse() : f1
      const merged: EditablePageCard[] = []
      const len = Math.max(f0.length, backs.length)
      for (let i = 0; i < len; i++) {
        if (f0[i]) merged.push(f0[i])
        if (backs[i]) merged.push(backs[i])
      }
      setCards([...merged, ...others])
      toast.success("1-fayl va 2-fayl sahifalari Old+Orqa qilib juftlandi")
    } else {
      const half = Math.ceil(cards.length / 2)
      const fronts = cards.slice(0, half)
      const backsRaw = cards.slice(half)
      const backs = reverseBacks ? [...backsRaw].reverse() : backsRaw
      const merged: EditablePageCard[] = []
      for (let i = 0; i < Math.max(fronts.length, backs.length); i++) {
        if (fronts[i]) merged.push(fronts[i])
        if (backs[i]) merged.push(backs[i])
      }
      setCards(merged)
      toast.success("1-yarmi va 2-yarmi Old+Orqa qilib juftlandi")
    }
  }

  const moveCard = (index: number, delta: -1 | 1) => {
    const target = index + delta
    if (target < 0 || target >= cards.length) return
    setCards((prev) => {
      const copy = [...prev]
      const [moved] = copy.splice(index, 1)
      copy.splice(target, 0, moved)
      return copy
    })
  }

  const handleRunOrganize = async () => {
    if (!inspectData || cards.length === 0) return
    const seq = ++reqSeqRef.current
    orgAbortRef.current?.abort()
    const controller = new AbortController()
    orgAbortRef.current = controller
    setOrgRunning(true)
    setError(null)
    try {
      const res = await apiJson<PdfPrepOrganizeResponse>(
        "/api/pdf-prep/organize",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: controller.signal,
          body: JSON.stringify({
            source_job_id: inspectData.source_job_id,
            output_mode: outputMode,
            items: cards.map((c) => ({
              id: c.page.id,
              rotation: c.rotation,
              flip_h: c.flipH,
              flip_v: c.flipV,
              copies: c.copies,
              label: c.page.label,
            })),
          }),
        }
      )
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setOrgResult(res)
      toast.success(
        `Sahifalar tayyorlandi (${res.total_output_pages} bet, 100% vektor)!`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg =
        e instanceof Error ? e.message : "Sahifalarni qayta ishlashda xato"
      setError(msg)
      toast.error(msg)
    } finally {
      if (reqSeqRef.current === seq) {
        setOrgRunning(false)
      }
    }
  }

  // 1C presets
  const applyFixPreset = (presetKey: "corel" | "offset" | "satin") => {
    const gsOk = inspectData?.ghostscript.available ?? true
    if (presetKey === "corel") {
      setConvertToCurves(gsOk)
      setColorMode("keep")
      setPreserveSpotColors(true)
      setForcePureBlackK100(true)
      setBlackOverprint(false)
      setFixHairlines(true)
      setMinLineMm("0.15")
      setStripRedundantClips(true)
    } else if (presetKey === "offset") {
      setConvertToCurves(gsOk)
      setColorMode(gsOk ? "cmyk" : "keep")
      setPreserveSpotColors(true)
      setForcePureBlackK100(true)
      setBlackOverprint(true)
      setFixHairlines(true)
      setMinLineMm("0.15")
      setStripRedundantClips(true)
    } else {
      setConvertToCurves(gsOk)
      setColorMode(gsOk ? "grayscale" : "keep")
      setPreserveSpotColors(false)
      setForcePureBlackK100(true)
      setBlackOverprint(false)
      setFixHairlines(true)
      setMinLineMm("0.15")
      setStripRedundantClips(true)
    }
  }

  const handleRunFix = async () => {
    if (!inspectData) return
    const seq = ++reqSeqRef.current
    fixAbortRef.current?.abort()
    const controller = new AbortController()
    fixAbortRef.current = controller
    setFixRunning(true)
    setError(null)
    try {
      const res = await apiJson<PdfPrepFixResponse>("/api/pdf-prep/fix", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: inspectData.source_job_id,
          convert_to_curves: convertToCurves,
          color_mode: colorMode,
          preserve_spot_colors: preserveSpotColors,
          force_pure_black_k100: forcePureBlackK100,
          black_overprint: blackOverprint,
          fix_hairlines: fixHairlines,
          min_line_mm: Math.max(0.05, parseFloat(minLineMm) || 0.15),
          strip_redundant_clips: stripRedundantClips,
          notify_telegram_chat_id:
            notifyTelegram && telegram.selectedChatId
              ? telegram.selectedChatId
              : null,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setFixResult(res)
      toast.success(
        notifyTelegram && telegram.selectedRecipient
          ? `${res.files_count} ta PDF tozalandi va ${telegram.selectedRecipient.name} Telegram'iga yuborildi!`
          : `${res.files_count} ta PDF fayl prepress standartiga tozalandi!`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg = e instanceof Error ? e.message : "PDF tozalashda xatolik"
      setError(msg)
      toast.error(msg)
    } finally {
      if (reqSeqRef.current === seq) {
        setFixRunning(false)
      }
    }
  }

  const audit = inspectData?.aggregate_audit

  const renderHandoffBar = (
    jobId: string,
    primaryFile: string,
    allFiles: string[],
    zipFile: string | null | undefined,
    sourceLabel: string
  ) => {
    const targetFiles = allFiles.length > 0 ? allFiles : [primaryFile]
    return (
    <CardAction className="flex flex-wrap gap-2">
      <Button
        size="sm"
        onClick={() =>
          onSendToLabelImp({
            job_id: jobId,
            filename: primaryFile,
            filenames: targetFiles,
            total_labels: targetFiles.length,
            source_label: sourceLabel,
          })
        }
      >
        <Cylinder />
        <span>Val Montajiga →</span>
      </Button>
      <Button
        variant="secondary"
        size="sm"
        onClick={() =>
          onSendToPrintImp({
            job_id: jobId,
            front_filenames: targetFiles,
            dieline_filename: null,
            source_label: sourceLabel,
          })
        }
      >
        <LayoutGrid />
        <span>Varaq Montajiga →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToExtractor({
            job_id: jobId,
            filename: primaryFile,
            source_label: sourceLabel,
          })
        }
      >
        <Scissors />
        <span>Dizayn Ajratish →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToResizer({
            job_id: jobId,
            filenames: targetFiles,
            source_label: sourceLabel,
          })
        }
      >
        <Expand />
        <span>Ramka O'lchamiga →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToFolder({
            job_id: jobId,
            filenames: targetFiles,
            source_label: sourceLabel,
          })
        }
      >
        <BookOpen />
        <span>Buklamaga →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToVdp({
            job_id: jobId,
            filename: targetFiles[0] || primaryFile,
            source_label: sourceLabel,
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
            job_id: jobId,
            filename: primaryFile,
            source_label: sourceLabel,
          })
        }
      >
        <Palette />
        <span>Rang →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToBleed({
            job_id: jobId,
            filenames: targetFiles,
            source_label: sourceLabel,
          })
        }
      >
        <Crop />
        <span>Bleed →</span>
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          onSendToProof({
            job_id: jobId,
            filenames: targetFiles,
            source_label: sourceLabel,
          })
        }
      >
        <FileCheck2 />
        <span>Tasdiqlash →</span>
      </Button>
      {zipFile && (
        <Button
          variant="outline"
          size="sm"
          nativeButton={false}
          render={
            <a href={jobFileUrl(jobId, zipFile)} download={zipFile} />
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
        title="Barcha fayllar, sozlamalar va natijalarni tozalab, qaytadan boshlash"
      >
        <RotateCcw />
        <span>Qaytadan boshlash</span>
      </Button>
    </CardAction>
    )
  }

  return (
    <div ref={pageTopRef} className="space-y-5">
      {/* Top Card: Upload & Mode Switcher */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Wrench className="size-4 text-primary" />
                <span>PDF Ustasi — Sahifa Boshqaruvi va Tozalash / Krivoy</span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                100% vektor PDF sahifalarini burish, ko'zgu (Mirror), birlashtirish,
                Old+Orqa juftlash hamda shriftlarni egri chiziqqa (Curves), CMYK,
                sof K=100% va hairline tuzatish.
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center rounded-lg border bg-muted/40 p-0.5">
                <Button
                  variant={mode === "organize" ? "default" : "ghost"}
                  size="sm"
                  className="h-7 px-3 text-xs"
                  onClick={() => setMode("organize")}
                >
                  <FileCog className="size-3.5" />
                  <span>Sahifa Boshqaruvi</span>
                </Button>
                <Button
                  variant={mode === "fix" ? "default" : "ghost"}
                  size="sm"
                  className="h-7 px-3 text-xs"
                  onClick={() => setMode("fix")}
                >
                  <Sparkles className="size-3.5" />
                  <span>Tozalash & Krivoy</span>
                </Button>
              </div>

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
                <span>PDF yuklash</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canReset}
                onClick={() => handleResetAll()}
                title="Yuklangan PDF fayllar, sahifalar, sozlamalar va natijalarni tozalab, hammasini qaytadan boshlash"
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
                  Uzatilgan:{" "}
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
                1 yoki bir nechta PDF faylni shu yerga tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                Yuklangach avtomatik Prepress Audit (shrift, RGB, Rich Black,
                hairline, clipping) ham bajariladi.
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

      {/* MODE 1B: PAGE ORGANIZER */}
      {inspectData && mode === "organize" && (
        <div className="space-y-4">
          <Card>
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  Sahifalar ({cards.length} ta karta → jami{" "}
                  {cards.reduce((s, c) => s + c.copies, 0)} bet)
                </CardTitle>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => rotateAll(90)}
                  >
                    <RotateCw className="size-3.5" />
                    <span>Barchasi +90°</span>
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={toggleMirrorAll}
                  >
                    <FlipHorizontal2 className="size-3.5" />
                    <span>Barchasi Mirror X</span>
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => interleaveFrontBack(false)}
                  >
                    <Shuffle className="size-3.5" />
                    <span>Old+Orqa Juftlash</span>
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={reverseOrder}
                  >
                    Teskari tartib
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => keepOddOrEven(true)}
                  >
                    Faqat Toq
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => keepOddOrEven(false)}
                  >
                    Faqat Juft
                  </Button>
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
                {cards.map((card, idx) => (
                  <div
                    key={card.uid}
                    className="flex flex-col justify-between rounded-lg border bg-card p-2 shadow-xs"
                  >
                    <div className="mb-1.5 flex items-center justify-between gap-1">
                      <Badge variant="outline" className="text-[10px]">
                        #{idx + 1}
                      </Badge>
                      <div className="flex items-center gap-0.5">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-5 w-5 p-0"
                          disabled={idx === 0}
                          onClick={() => moveCard(idx, -1)}
                        >
                          <ArrowUp className="size-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-5 w-5 p-0"
                          disabled={idx === cards.length - 1}
                          onClick={() => moveCard(idx, 1)}
                        >
                          <ArrowDown className="size-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-5 w-5 p-0"
                          title="Kartani duplikat qilish"
                          onClick={() =>
                            setCards((prev) => [
                              ...prev.slice(0, idx + 1),
                              { ...card, uid: `dup_${Date.now()}_${idx}` },
                              ...prev.slice(idx + 1),
                            ])
                          }
                        >
                          <Copy className="size-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-5 w-5 p-0 text-destructive"
                          disabled={cards.length <= 1}
                          onClick={() =>
                            setCards((prev) =>
                              prev.filter((c) => c.uid !== card.uid)
                            )
                          }
                        >
                          <Trash2 className="size-3" />
                        </Button>
                      </div>
                    </div>

                    <div className="relative flex h-32 items-center justify-center overflow-hidden rounded border bg-neutral-900/90 p-1.5">
                      <img
                        src={jobFileUrl(
                          inspectData.source_job_id,
                          card.page.preview_file,
                          true
                        )}
                        alt={card.page.label}
                        style={{
                          transform: `rotate(${card.rotation}deg) scaleX(${card.flipH ? -1 : 1}) scaleY(${card.flipV ? -1 : 1})`,
                        }}
                        className="max-h-full max-w-full object-contain transition-transform"
                      />
                      {(card.rotation !== 0 || card.flipH || card.flipV) && (
                        <div className="absolute right-1 bottom-1 flex gap-0.5">
                          {card.rotation !== 0 && (
                            <span className="rounded bg-primary/90 px-1 text-[9px] font-bold text-primary-foreground">
                              {card.rotation}°
                            </span>
                          )}
                          {card.flipH && (
                            <span className="rounded bg-amber-600/90 px-1 text-[9px] font-bold text-white">
                              MX
                            </span>
                          )}
                          {card.flipV && (
                            <span className="rounded bg-sky-600/90 px-1 text-[9px] font-bold text-white">
                              MY
                            </span>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="mt-1.5 truncate text-[11px] font-medium">
                      {card.page.label}
                    </div>
                    <div className="text-[10px] text-muted-foreground tabular-nums">
                      {card.rotation === 90 || card.rotation === 270
                        ? `${card.page.height_mm}×${card.page.width_mm}`
                        : `${card.page.width_mm}×${card.page.height_mm}`}{" "}
                      mm
                    </div>

                    <div className="mt-2 flex items-center justify-between gap-1">
                      <div className="flex gap-1">
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-6 w-6 p-0"
                          title="+90° burish"
                          onClick={() =>
                            setCards((prev) =>
                              prev.map((c) =>
                                c.uid === card.uid
                                  ? { ...c, rotation: (c.rotation + 90) % 360 }
                                  : c
                              )
                            )
                          }
                        >
                          <RotateCw className="size-3" />
                        </Button>
                        <Button
                          variant={card.flipH ? "default" : "outline"}
                          size="sm"
                          className="h-6 w-6 p-0"
                          title="Mirror X (Gorizontal ko'zgu)"
                          onClick={() =>
                            setCards((prev) =>
                              prev.map((c) =>
                                c.uid === card.uid
                                  ? { ...c, flipH: !c.flipH }
                                  : c
                              )
                            )
                          }
                        >
                          <FlipHorizontal2 className="size-3" />
                        </Button>
                        <Button
                          variant={card.flipV ? "default" : "outline"}
                          size="sm"
                          className="h-6 w-6 p-0"
                          title="Mirror Y (Vertikal ko'zgu)"
                          onClick={() =>
                            setCards((prev) =>
                              prev.map((c) =>
                                c.uid === card.uid
                                  ? { ...c, flipV: !c.flipV }
                                  : c
                              )
                            )
                          }
                        >
                          <FlipVertical2 className="size-3" />
                        </Button>
                      </div>

                      <div className="flex items-center gap-1">
                        <span className="text-[10px] text-muted-foreground">
                          ×
                        </span>
                        <Input
                          type="number"
                          min={1}
                          max={200}
                          value={card.copies}
                          onChange={(e) => {
                            const n = Math.max(
                              1,
                              Math.min(200, parseInt(e.target.value, 10) || 1)
                            )
                            setCards((prev) =>
                              prev.map((c) =>
                                c.uid === card.uid ? { ...c, copies: n } : c
                              )
                            )
                          }}
                          className="h-6 w-12 px-1 text-center text-[11px]"
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <Separator />

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Label className="text-xs">Chiqish formati:</Label>
                  <Select
                    value={outputMode}
                    onValueChange={(v) =>
                      v && setOutputMode(v as "merged" | "split" | "both")
                    }
                  >
                    <SelectTrigger className="h-8 w-52 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="merged">
                        Bitta umumiy PDF (Merged)
                      </SelectItem>
                      <SelectItem value="split">
                        Alohida 1-betli PDF'lar + ZIP
                      </SelectItem>
                      <SelectItem value="both">
                        Ikkalasi ham (Umumiy + Alohida)
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <Button
                  disabled={orgRunning || cards.length === 0}
                  onClick={() => void handleRunOrganize()}
                >
                  {orgRunning ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <FileCog />
                  )}
                  <span>Sahifalarni Yaratish (100% Vektor)</span>
                </Button>
              </div>
            </CardContent>
          </Card>

          {orgResult && (
            <Card className="border-emerald-500/40">
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base text-emerald-700 dark:text-emerald-400">
                  <CheckCircle2 className="size-5" />
                  <span>
                    Tayyor! Jami {orgResult.total_output_pages} bet (100% vektor)
                  </span>
                </CardTitle>
                {renderHandoffBar(
                  orgResult.job_id,
                  orgResult.primary_file,
                  orgResult.split_files.length > 0
                    ? orgResult.split_files
                    : [orgResult.primary_file],
                  orgResult.zip_file,
                  `PDF Ustasi (${orgResult.total_output_pages} bet)`
                )}
              </CardHeader>
              <CardContent className="space-y-4">
                <CorelExportBar
                  jobId={orgResult.job_id}
                  version={corel.version}
                  onVersionChange={corel.setVersion}
                  askOnRun={corel.askOnRun}
                  onAskOnRunChange={corel.setAskOnRun}
                />
                <div className="flex flex-wrap gap-2">
                  {orgResult.output_files.map((f) => (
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
                            href={jobFileUrl(orgResult.job_id, f.filename)}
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
                            href={jobCdrBundleUrl(orgResult.job_id, {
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
                  src={jobFileUrl(
                    orgResult.job_id,
                    orgResult.primary_file,
                    true
                  )}
                  title={orgResult.primary_file}
                  downloadUrl={jobFileUrl(
                    orgResult.job_id,
                    orgResult.primary_file
                  )}
                  downloadFilename={orgResult.primary_file}
                />
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {/* MODE 1C: PREPRESS FIXER (CURVES, CMYK, K100, HAIRLINE, CLIPS) */}
      {inspectData && mode === "fix" && audit && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left: Live Prepress Audit Report */}
            <Card className="lg:col-span-5">
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <ShieldCheck className="size-4 text-primary" />
                  <span>Prepress Audit Hisoboti (Hozirgi holat)</span>
                </CardTitle>
                <CardDescription className="text-xs">
                  {inspectData.files_count} ta fayl, {audit.page_count} bet
                  tekshirildi
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {!inspectData.ghostscript.available && (
                  <Alert variant="destructive" className="py-2">
                    <AlertTriangle className="size-4" />
                    <AlertDescription className="text-xs">
                      Ghostscript topilmadi — Shrift→Curves va CMYK konvertatsiya
                      o'chirilgan.
                    </AlertDescription>
                  </Alert>
                )}

                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">Jonli shriftlar</div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.fonts_count}
                      </span>
                      <Badge
                        variant={
                          audit.fonts_count > 0 ? "destructive" : "secondary"
                        }
                        className="text-[10px]"
                      >
                        {audit.fonts_count > 0 ? "Krivoy emas" : "Toza ✓"}
                      </Badge>
                    </div>
                  </div>

                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">RGB obyektlar</div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.rgb_objects_count}
                      </span>
                      <Badge
                        variant={
                          audit.rgb_objects_count > 0
                            ? "destructive"
                            : "secondary"
                        }
                        className="text-[10px]"
                      >
                        {audit.rgb_objects_count > 0 ? "RGB bor" : "Toza ✓"}
                      </Badge>
                    </div>
                  </div>

                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">
                      Rich Black (4-rang qora)
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.rich_black_count}
                      </span>
                      <Badge
                        variant={
                          audit.rich_black_count > 0
                            ? "destructive"
                            : "secondary"
                        }
                        className="text-[10px]"
                      >
                        {audit.rich_black_count > 0 ? "Tuzatish kerak" : "OK ✓"}
                      </Badge>
                    </div>
                  </div>

                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">
                      Yupqa chiziq (&lt; 0.15 mm)
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.hairline_count}
                      </span>
                      <Badge
                        variant={
                          audit.hairline_count > 0 ? "destructive" : "secondary"
                        }
                        className="text-[10px]"
                      >
                        {audit.hairline_count > 0 ? "Hairline" : "OK ✓"}
                      </Badge>
                    </div>
                  </div>

                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">
                      To'liq sahifa Clipping
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.fullpage_clip_count}
                      </span>
                      <Badge
                        variant={
                          audit.fullpage_clip_count > 0
                            ? "outline"
                            : "secondary"
                        }
                        className="text-[10px]"
                      >
                        {audit.fullpage_clip_count > 0
                          ? "Corel ramkasi"
                          : "Toza ✓"}
                      </Badge>
                    </div>
                  </div>

                  <div className="rounded-lg border p-2.5">
                    <div className="text-muted-foreground">
                      Past DPI rasm (&lt; 250)
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-lg font-bold tabular-nums">
                        {audit.low_dpi_images.length}
                      </span>
                      <Badge variant="secondary" className="text-[10px]">
                        {audit.low_dpi_images.length > 0 ? "Diqqat" : "OK ✓"}
                      </Badge>
                    </div>
                  </div>
                </div>

                {audit.font_names.length > 0 && (
                  <div className="rounded-md bg-muted/40 p-2 text-[11px]">
                    <span className="font-semibold">Topilgan shriftlar: </span>
                    <span className="text-muted-foreground">
                      {audit.font_names.slice(0, 8).join(", ")}
                      {audit.font_names.length > 8
                        ? ` (+${audit.font_names.length - 8})`
                        : ""}
                    </span>
                  </div>
                )}

                {audit.spot_color_names.length > 0 && (
                  <div className="rounded-md bg-emerald-500/10 p-2 text-[11px]">
                    <span className="font-semibold">Spot / Pantone: </span>
                    <span>{audit.spot_color_names.join(", ")}</span>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Right: Fix Controls & One-Click Presets */}
            <Card className="lg:col-span-7">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">
                  Tozalash va Krivoy Sozlamalari
                </CardTitle>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => applyFixPreset("corel")}
                  >
                    CorelDRAW / Val Montaji Standart
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => applyFixPreset("offset")}
                  >
                    Ofset CMYK Standart
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => applyFixPreset("satin")}
                  >
                    1-Rang Satin / Neylon (Grayscale)
                  </Button>
                </div>
              </CardHeader>

              <CardContent className="space-y-3.5">
                <div className="flex items-center justify-between rounded-lg border p-3">
                  <div>
                    <Label className="text-xs font-semibold">
                      Shriftlarni Egri Chiziqqa O'girish (Convert to Curves)
                    </Label>
                    <p className="text-[11px] text-muted-foreground">
                      Barcha matnlarni 100% vektor konturga o'tkazadi — CorelDRAW
                      da shrift uchib ketmaydi.
                    </p>
                  </div>
                  <Switch
                    checked={convertToCurves}
                    disabled={!inspectData.ghostscript.available}
                    onCheckedChange={setConvertToCurves}
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <Label className="text-xs">Rang fazosi (Color Space)</Label>
                    <Select
                      value={colorMode}
                      disabled={!inspectData.ghostscript.available}
                      onValueChange={(v) =>
                        v && setColorMode(v as "keep" | "cmyk" | "grayscale")
                      }
                    >
                      <SelectTrigger className="h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="keep">
                          Asl ranglarni saqlash
                        </SelectItem>
                        <SelectItem value="cmyk">
                          RGB → CMYK konvertatsiya
                        </SelectItem>
                        <SelectItem value="grayscale">
                          Grayscale (1-rang qora-oq)
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="flex items-center justify-between rounded-lg border px-3 py-2">
                    <Label className="text-xs">Spot / Pantone ni saqlash</Label>
                    <Switch
                      checked={preserveSpotColors}
                      disabled={colorMode !== "cmyk"}
                      onCheckedChange={setPreserveSpotColors}
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <div className="flex items-center justify-between rounded-lg border px-3 py-2.5">
                    <div>
                      <Label className="text-xs font-medium">
                        Qorani sof K=100% qilish
                      </Label>
                      <p className="text-[10px] text-muted-foreground">
                        Rich Black va RGB qorani 0/0/0/100 K ga o'tkazadi
                      </p>
                    </div>
                    <Switch
                      checked={forcePureBlackK100}
                      onCheckedChange={setForcePureBlackK100}
                    />
                  </div>

                  <div className="flex items-center justify-between rounded-lg border px-3 py-2.5">
                    <div>
                      <Label className="text-xs font-medium">
                        Qora Overprint yoqish
                      </Label>
                      <p className="text-[10px] text-muted-foreground">
                        Qora matn rangli fondan kesib o'tmaydi
                      </p>
                    </div>
                    <Switch
                      checked={blackOverprint}
                      onCheckedChange={setBlackOverprint}
                    />
                  </div>

                  <div className="flex items-center justify-between gap-2 rounded-lg border px-3 py-2.5">
                    <div className="flex items-center gap-2">
                      <Switch
                        checked={fixHairlines}
                        onCheckedChange={setFixHairlines}
                      />
                      <Label className="text-xs font-medium">
                        Hairline ≥ (mm)
                      </Label>
                    </div>
                    <Input
                      type="number"
                      step="0.05"
                      min="0.05"
                      disabled={!fixHairlines}
                      value={minLineMm}
                      onChange={(e) => setMinLineMm(e.target.value)}
                      className="h-7 w-20 text-xs"
                    />
                  </div>

                  <div className="flex items-center justify-between rounded-lg border px-3 py-2.5">
                    <div>
                      <Label className="text-xs font-medium">
                        Clipping maskalarni tozalash
                      </Label>
                      <p className="text-[10px] text-muted-foreground">
                        CorelDRAW dagi ortiqcha ramkalarni olib tashlaydi
                      </p>
                    </div>
                    <Switch
                      checked={stripRedundantClips}
                      onCheckedChange={setStripRedundantClips}
                    />
                  </div>
                </div>

                <TelegramNotifyToggle
                  id="pdf-prep-notify-tg"
                  checked={notifyTelegram}
                  onCheckedChange={setNotifyTelegram}
                />

                <Button
                  className="w-full"
                  disabled={fixRunning}
                  onClick={() => void handleRunFix()}
                >
                  {fixRunning ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <Sparkles />
                  )}
                  <span>PDF ni Tozalash va Krivoyga O'girish</span>
                </Button>
              </CardContent>
            </Card>
          </div>

          {/* 1C Fix Result + Before/After Audit Table */}
          {fixResult && (
            <Card className="border-emerald-500/40">
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base text-emerald-700 dark:text-emerald-400">
                  <CheckCircle2 className="size-5" />
                  <span>Prepress Tozalash Yakunlandi!</span>
                </CardTitle>
                {renderHandoffBar(
                  fixResult.job_id,
                  fixResult.primary_file,
                  fixResult.fixed_files,
                  fixResult.zip_file,
                  `PDF Tozalangan (${fixResult.files_count} ta fayl)`
                )}
              </CardHeader>

              <CardContent className="space-y-4">
                {/* Before -> After Audit Comparison */}
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Ko'rsatkich</TableHead>
                      <TableHead className="text-right">Oldin</TableHead>
                      <TableHead className="text-right">Keyin</TableHead>
                      <TableHead className="text-right">Holat</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {[
                      {
                        label: "Jonli shriftlar (Fonts)",
                        b: fixResult.summary_before.fonts_count,
                        a: fixResult.summary_after.fonts_count,
                      },
                      {
                        label: "RGB obyektlar",
                        b: fixResult.summary_before.rgb_objects_count,
                        a: fixResult.summary_after.rgb_objects_count,
                      },
                      {
                        label: "Rich Black (4-rang qora)",
                        b: fixResult.summary_before.rich_black_count,
                        a: fixResult.summary_after.rich_black_count,
                      },
                      {
                        label: "Yupqa chiziqlar (Hairline)",
                        b: fixResult.summary_before.hairline_count,
                        a: fixResult.summary_after.hairline_count,
                      },
                      {
                        label: "To'liq sahifa Clipping",
                        b: fixResult.summary_before.fullpage_clip_count,
                        a: fixResult.summary_after.fullpage_clip_count,
                      },
                    ].map((row) => (
                      <TableRow key={row.label}>
                        <TableCell className="text-xs font-medium">
                          {row.label}
                        </TableCell>
                        <TableCell className="text-right text-xs tabular-nums">
                          {row.b}
                        </TableCell>
                        <TableCell className="text-right text-xs font-bold tabular-nums">
                          {row.a}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge
                            variant={row.a === 0 ? "secondary" : "outline"}
                            className="text-[10px]"
                          >
                            {row.a === 0
                              ? "Toza ✓"
                              : row.a < row.b
                                ? "Yaxshilandi"
                                : "O'zgarishsiz"}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>

                <CorelExportBar
                  jobId={fixResult.job_id}
                  version={corel.version}
                  onVersionChange={corel.setVersion}
                  askOnRun={corel.askOnRun}
                  onAskOnRunChange={corel.setAskOnRun}
                />

                <div className="flex flex-wrap gap-2">
                  {fixResult.output_files.map((f) => (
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
                            href={jobFileUrl(fixResult.job_id, f.filename)}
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
                            href={jobCdrBundleUrl(fixResult.job_id, {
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
                  src={jobFileUrl(
                    fixResult.job_id,
                    fixResult.primary_file,
                    true
                  )}
                  title={fixResult.primary_file}
                  downloadUrl={jobFileUrl(
                    fixResult.job_id,
                    fixResult.primary_file
                  )}
                  downloadFilename={fixResult.primary_file}
                />
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
