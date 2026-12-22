import { useCallback, useEffect, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Download,
  FolderUp,
  LayoutGrid,
  Link2,
  Loader2,
  Play,
  RotateCcw,
  ScanSearch,
  SlidersHorizontal,
  Sparkles,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion"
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
import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
import { PrintImpSvgPreview } from "@/components/PrintImpSvgPreview"
import {
  apiFetch,
  jobCdrBundleUrl,
  jobFileUrl,
  type PrintHandoff,
  type PrintPreflightResponse,
  type PrintPreset,
  type PrintPresetsResponse,
  type PrintRunResponse,
} from "@/lib/api"

interface PrintImpTabProps {
  ready: boolean
  handoff?: PrintHandoff | null
  onClearHandoff?: () => void
}

const PRINT_MODE_LABELS: Record<string, string> = {
  single: "Bir tomonlama (Oldi)",
  sheetwise: "Oldi-Orqa alohida (Sheetwise)",
  turn: "Svoj (Work & Turn)",
  tumble: "Bosh-oyoq (Work & Tumble)",
}

const PRINT_STYLE_LABELS: Record<string, string> = {
  offset_standard: "Gilotin Ofset (CMYK + Krest)",
  packaging: "Qadoqlash / Pichoqli",
  digital_compact: "Raqamli ixcham",
  standard: "Standart rang shkalasi",
  compact: "Ixcham yon pasport",
}

const PRINT_STRATEGY_LABELS: Record<string, string> = {
  smart: "Smart (1 tur 1 formada)",
  split: "Maksimal tejamkor (Bo'lish)",
  single: "1 ta formaga majburlash",
}

const DEFAULT_SETTINGS = {
  sheetW: "500",
  sheetH: "350",
  trimW: "",
  trimH: "",
  mode: "single",
  qty: "1000",
  orderNo: "№1001",
  jobName: "",
  innerBleed: "1.5",
  outerBleed: "3.0",
  gutter: "3.0",
  gripper: "15.0",
  style: "offset_standard",
  strategy: "smart",
  quantitiesCsv: "",
  waste: "0",
  separateFiles: false,
  prepressClean: false,
  convertToCurves: true,
  forcePureBlackK100: true,
  fixHairlines: true,
  minLineMm: "0.15",
  stripRedundantClips: true,
} as const

export function PrintImpTab({
  ready,
  handoff,
  onClearHandoff,
}: PrintImpTabProps) {
  const corel = useCorelSettings()
  const [presets, setPresets] = useState<Record<string, PrintPreset>>({})
  const [selectedPresetKey, setSelectedPresetKey] = useState<string>("")

  const [frontFiles, setFrontFiles] = useState<File[]>([])
  const [backFile, setBackFile] = useState<File | null>(null)
  const [dielineFile, setDielineFile] = useState<File | null>(null)

  const [sheetW, setSheetW] = useState<string>(DEFAULT_SETTINGS.sheetW)
  const [sheetH, setSheetH] = useState<string>(DEFAULT_SETTINGS.sheetH)
  const [trimW, setTrimW] = useState<string>(DEFAULT_SETTINGS.trimW)
  const [trimH, setTrimH] = useState<string>(DEFAULT_SETTINGS.trimH)

  const [mode, setMode] = useState<string>(DEFAULT_SETTINGS.mode)
  const [qty, setQty] = useState<string>(DEFAULT_SETTINGS.qty)
  const [orderNo, setOrderNo] = useState<string>(DEFAULT_SETTINGS.orderNo)
  const [jobName, setJobName] = useState<string>(DEFAULT_SETTINGS.jobName)

  const [innerBleed, setInnerBleed] = useState<string>(DEFAULT_SETTINGS.innerBleed)
  const [outerBleed, setOuterBleed] = useState<string>(DEFAULT_SETTINGS.outerBleed)
  const [gutter, setGutter] = useState<string>(DEFAULT_SETTINGS.gutter)
  const [gripper, setGripper] = useState<string>(DEFAULT_SETTINGS.gripper)
  const [style, setStyle] = useState<string>(DEFAULT_SETTINGS.style)
  const [strategy, setStrategy] = useState<string>(DEFAULT_SETTINGS.strategy)
  const [quantitiesCsv, setQuantitiesCsv] = useState<string>(
    DEFAULT_SETTINGS.quantitiesCsv
  )
  const [waste, setWaste] = useState<string>(DEFAULT_SETTINGS.waste)
  const [separateFiles, setSeparateFiles] = useState<boolean>(
    DEFAULT_SETTINGS.separateFiles
  )

  const [prepressClean, setPrepressClean] = useState<boolean>(
    DEFAULT_SETTINGS.prepressClean
  )
  const [convertToCurves, setConvertToCurves] = useState<boolean>(
    DEFAULT_SETTINGS.convertToCurves
  )
  const [forcePureBlackK100, setForcePureBlackK100] = useState<boolean>(
    DEFAULT_SETTINGS.forcePureBlackK100
  )
  const [fixHairlines, setFixHairlines] = useState<boolean>(
    DEFAULT_SETTINGS.fixHairlines
  )
  const [minLineMm, setMinLineMm] = useState<string>(DEFAULT_SETTINGS.minLineMm)
  const [stripRedundantClips, setStripRedundantClips] = useState<boolean>(
    DEFAULT_SETTINGS.stripRedundantClips
  )
  const [gsAvailable, setGsAvailable] = useState<boolean | null>(null)

  const [preflightLoading, setPreflightLoading] = useState(false)
  const [preflight, setPreflight] = useState<PrintPreflightResponse | null>(
    null
  )

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<PrintRunResponse | null>(null)
  const pageTopRef = useRef<HTMLDivElement>(null)
  const frontInputRef = useRef<HTMLInputElement>(null)
  const backInputRef = useRef<HTMLInputElement>(null)
  const dielineInputRef = useRef<HTMLInputElement>(null)
  const resultCardRef = useRef<HTMLDivElement>(null)
  const preflightReqIdRef = useRef(0)
  const preflightAbortRef = useRef<AbortController | null>(null)
  const runReqIdRef = useRef(0)
  const runAbortRef = useRef<AbortController | null>(null)

  const defaultPresetKey = Object.keys(presets)[0] ?? ""
  const hasModifiedSettings =
    (defaultPresetKey !== "" && selectedPresetKey !== defaultPresetKey) ||
    sheetW !== DEFAULT_SETTINGS.sheetW ||
    sheetH !== DEFAULT_SETTINGS.sheetH ||
    trimW !== DEFAULT_SETTINGS.trimW ||
    trimH !== DEFAULT_SETTINGS.trimH ||
    mode !== DEFAULT_SETTINGS.mode ||
    qty !== DEFAULT_SETTINGS.qty ||
    orderNo !== DEFAULT_SETTINGS.orderNo ||
    jobName !== DEFAULT_SETTINGS.jobName ||
    innerBleed !== DEFAULT_SETTINGS.innerBleed ||
    outerBleed !== DEFAULT_SETTINGS.outerBleed ||
    gutter !== DEFAULT_SETTINGS.gutter ||
    gripper !== DEFAULT_SETTINGS.gripper ||
    style !== DEFAULT_SETTINGS.style ||
    strategy !== DEFAULT_SETTINGS.strategy ||
    quantitiesCsv !== DEFAULT_SETTINGS.quantitiesCsv ||
    waste !== DEFAULT_SETTINGS.waste ||
    separateFiles !== DEFAULT_SETTINGS.separateFiles ||
    prepressClean !== DEFAULT_SETTINGS.prepressClean ||
    convertToCurves !== DEFAULT_SETTINGS.convertToCurves ||
    forcePureBlackK100 !== DEFAULT_SETTINGS.forcePureBlackK100 ||
    fixHairlines !== DEFAULT_SETTINGS.fixHairlines ||
    minLineMm !== DEFAULT_SETTINGS.minLineMm ||
    stripRedundantClips !== DEFAULT_SETTINGS.stripRedundantClips

  const canReset = Boolean(
    handoff ||
      frontFiles.length > 0 ||
      backFile ||
      dielineFile ||
      preflight ||
      preflightLoading ||
      running ||
      result ||
      hasModifiedSettings
  )

  const loadPresets = useCallback(async () => {
    try {
      const res = await apiFetch("/api/print-imp/presets")
      const data: PrintPresetsResponse = await res.json()
      setPresets(data.presets)
      if (data.ghostscript) {
        setGsAvailable(Boolean(data.ghostscript.available))
      }
      const firstKey = Object.keys(data.presets)[0]
      if (firstKey) {
        setSelectedPresetKey(firstKey)
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Shablonlar yuklanmadi")
    }
  }, [])

  useEffect(() => {
    if (ready) {
      void loadPresets()
    }
  }, [ready, loadPresets])

  useEffect(() => {
    return () => {
      preflightReqIdRef.current += 1
      preflightAbortRef.current?.abort()
      runReqIdRef.current += 1
      runAbortRef.current?.abort()
    }
  }, [])

  function handleResetAll(options?: { scrollToTop?: boolean }) {
    preflightReqIdRef.current += 1
    preflightAbortRef.current?.abort()
    preflightAbortRef.current = null
    runReqIdRef.current += 1
    runAbortRef.current?.abort()
    runAbortRef.current = null

    if (handoff) {
      onClearHandoff?.()
    }
    if (frontInputRef.current) frontInputRef.current.value = ""
    if (backInputRef.current) backInputRef.current.value = ""
    if (dielineInputRef.current) dielineInputRef.current.value = ""

    setSelectedPresetKey(Object.keys(presets)[0] ?? "")
    setFrontFiles([])
    setBackFile(null)
    setDielineFile(null)

    setSheetW(DEFAULT_SETTINGS.sheetW)
    setSheetH(DEFAULT_SETTINGS.sheetH)
    setTrimW(DEFAULT_SETTINGS.trimW)
    setTrimH(DEFAULT_SETTINGS.trimH)
    setMode(DEFAULT_SETTINGS.mode)
    setQty(DEFAULT_SETTINGS.qty)
    setOrderNo(DEFAULT_SETTINGS.orderNo)
    setJobName(DEFAULT_SETTINGS.jobName)
    setInnerBleed(DEFAULT_SETTINGS.innerBleed)
    setOuterBleed(DEFAULT_SETTINGS.outerBleed)
    setGutter(DEFAULT_SETTINGS.gutter)
    setGripper(DEFAULT_SETTINGS.gripper)
    setStyle(DEFAULT_SETTINGS.style)
    setStrategy(DEFAULT_SETTINGS.strategy)
    setQuantitiesCsv(DEFAULT_SETTINGS.quantitiesCsv)
    setWaste(DEFAULT_SETTINGS.waste)
    setSeparateFiles(DEFAULT_SETTINGS.separateFiles)
    setPrepressClean(DEFAULT_SETTINGS.prepressClean)
    setConvertToCurves(DEFAULT_SETTINGS.convertToCurves)
    setForcePureBlackK100(DEFAULT_SETTINGS.forcePureBlackK100)
    setFixHairlines(DEFAULT_SETTINGS.fixHairlines)
    setMinLineMm(DEFAULT_SETTINGS.minLineMm)
    setStripRedundantClips(DEFAULT_SETTINGS.stripRedundantClips)

    setPreflightLoading(false)
    setPreflight(null)
    setRunning(false)
    setResult(null)

    toast.success("Varaq montaji tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  function applyPreset(key: string, p: PrintPreset) {
    setSelectedPresetKey(key)
    setSheetW(String(p.sheet_w))
    setSheetH(String(p.sheet_h))
    setGripper(String(p.gripper))
    setInnerBleed(String(p.inner_bleed))
    setOuterBleed(String(p.outer_bleed))
    setGutter(String(p.gutter))
    setStyle(p.style)
  }

  async function executePreflight(
    files: File[],
    dieline: File | null,
    options?: { silent?: boolean; forceTrim?: boolean; activeHandoff?: PrintHandoff | null }
  ) {
    const h = options?.activeHandoff !== undefined ? options.activeHandoff : handoff
    if (!files.length && !h) {
      if (!options?.silent) {
        toast.error("Avval Oldi PDF faylni tanlang.")
      }
      return
    }
    const reqId = ++preflightReqIdRef.current
    preflightAbortRef.current?.abort()
    const controller = new AbortController()
    preflightAbortRef.current = controller
    setPreflightLoading(true)
    try {
      const fd = new FormData()
      if (h && files.length === 0) {
        fd.append("from_job_id", h.job_id)
        fd.append(
          "from_front_filenames_json",
          JSON.stringify(h.front_filenames)
        )
        if (h.dieline_filename && !dieline) {
          fd.append("from_dieline_filename", h.dieline_filename)
        }
      }
      files.forEach((f) => fd.append("front_files", f))
      if (dieline) fd.append("dieline_file", dieline)

      const res = await apiFetch("/api/print-imp/preflight", {
        method: "POST",
        body: fd,
        signal: controller.signal,
      })
      const data: PrintPreflightResponse = await res.json()
      if (reqId !== preflightReqIdRef.current || controller.signal.aborted) return
      setPreflight(data)

      const shouldFillTrim =
        options?.forceTrim || (!trimW.trim() && !trimH.trim())
      if (shouldFillTrim) {
        if (data.dieline_trim) {
          setTrimW(String(data.dieline_trim.trim_w_mm))
          setTrimH(String(data.dieline_trim.trim_h_mm))
        } else if (data.trim_box_mm[0] > 0) {
          setTrimW(String(data.trim_box_mm[0]))
          setTrimH(String(data.trim_box_mm[1]))
        }
      }
      if (!options?.silent) {
        toast.success("Preflight tahlili yakunlandi")
      }
    } catch (err) {
      if (
        reqId !== preflightReqIdRef.current ||
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === "AbortError")
      ) {
        return
      }
      if (!options?.silent) {
        toast.error(err instanceof Error ? err.message : "Preflight xatosi")
      }
    } finally {
      if (reqId === preflightReqIdRef.current) {
        setPreflightLoading(false)
      }
    }
  }

  useEffect(() => {
    if (handoff) {
      if (frontInputRef.current) frontInputRef.current.value = ""
      if (dielineInputRef.current) dielineInputRef.current.value = ""
      setFrontFiles([])
      setDielineFile(null)
      if (handoff.trim_w_mm && handoff.trim_h_mm) {
        setTrimW(String(handoff.trim_w_mm))
        setTrimH(String(handoff.trim_h_mm))
      }
      if (handoff.dieline_filename && presets["packaging_50x35"]) {
        applyPreset("packaging_50x35", presets["packaging_50x35"])
      } else if (
        !handoff.dieline_filename &&
        selectedPresetKey === "packaging_50x35" &&
        presets["guillotine_50x35"]
      ) {
        applyPreset("guillotine_50x35", presets["guillotine_50x35"])
      }
      void executePreflight([], null, {
        silent: true,
        forceTrim: true,
        activeHandoff: handoff,
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handoff])

  async function handlePreflight() {
    await executePreflight(frontFiles, dielineFile, {
      silent: false,
      forceTrim: true,
    })
  }

  async function handleRun() {
    if (!frontFiles.length && !handoff) {
      toast.error("Avval Oldi PDF faylni tanlang.")
      return
    }
    const seq = ++runReqIdRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    try {
      const selectedPreset = presets[selectedPresetKey]
      const fd = new FormData()
      if (handoff && frontFiles.length === 0) {
        fd.append("from_job_id", handoff.job_id)
        fd.append(
          "from_front_filenames_json",
          JSON.stringify(handoff.front_filenames)
        )
        if (handoff.dieline_filename && !dielineFile) {
          fd.append("from_dieline_filename", handoff.dieline_filename)
        }
      }
      frontFiles.forEach((f) => fd.append("front_files", f))
      if (backFile) fd.append("back_file", backFile)
      if (dielineFile) fd.append("dieline_file", dielineFile)

      fd.append("sheet_w_mm", sheetW)
      fd.append("sheet_h_mm", sheetH)
      if (trimW.trim()) fd.append("trim_w_mm", trimW.trim())
      if (trimH.trim()) fd.append("trim_h_mm", trimH.trim())
      fd.append("inner_bleed_mm", innerBleed)
      fd.append("outer_bleed_mm", outerBleed)
      fd.append("gutter_mm", gutter)
      fd.append("gripper_mm", gripper)
      fd.append("mode", mode)
      fd.append("style", style)
      fd.append("category", selectedPreset?.category || "guillotine")
      fd.append("cut_style", selectedPreset?.cut_style || "double")
      fd.append("order_number", orderNo)
      if (jobName.trim()) fd.append("job_name", jobName.trim())
      fd.append("order_quantity", qty)
      fd.append("waste_sheets", waste)
      fd.append("separate_files", String(separateFiles))
      fd.append("strategy", strategy)
      if (quantitiesCsv.trim()) {
        fd.append("quantities_csv", quantitiesCsv.trim())
      }
      fd.append(
        "convert_to_curves",
        String(prepressClean && convertToCurves && gsAvailable !== false)
      )
      fd.append(
        "force_pure_black_k100",
        String(prepressClean && forcePureBlackK100)
      )
      fd.append("fix_hairlines", String(prepressClean && fixHairlines))
      fd.append("min_line_mm", minLineMm)
      fd.append(
        "strip_redundant_clips",
        String(prepressClean && stripRedundantClips)
      )

      const res = await apiFetch("/api/print-imp/run", {
        method: "POST",
        body: fd,
        signal: controller.signal,
      })
      const data: PrintRunResponse = await res.json()
      if (runReqIdRef.current !== seq || controller.signal.aborted) return
      setResult(data)
      toast.success("Varaq montaji muvaffaqiyatli yakunlandi")
      window.setTimeout(() => {
        resultCardRef.current?.scrollIntoView({ behavior: "smooth" })
      }, 100)
    } catch (err) {
      if (
        runReqIdRef.current === seq &&
        !controller.signal.aborted &&
        !(err instanceof DOMException && err.name === "AbortError")
      ) {
        toast.error(err instanceof Error ? err.message : "Montaj xatosi")
      }
    } finally {
      if (runReqIdRef.current === seq) {
        setRunning(false)
      }
    }
  }

  return (
    <div ref={pageTopRef} className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
            <LayoutGrid className="size-5 text-muted-foreground" />
            Varaq Montaji va Preflight
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Vizitka, flayer, qadoqlash (pichoqli) va ko'p dizaynli to'plamlar uchun 100% vektorli varaq montaji.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => handleResetAll()}
            disabled={!canReset}
            title="Yuklangan fayllar, sozlamalar, preflight va natijalarni tozalab, hammasini qaytadan boshlash"
          >
            <RotateCcw />
            <span>Tozalash</span>
          </Button>
        </div>
      </div>

      {handoff && (
        <Alert>
          <Link2 />
          <AlertTitle>
            {handoff.source_label
              ? `${handoff.source_label} natijasi ulandi`
              : "Boshqa utilit natijasi ulandi"}
          </AlertTitle>
          <AlertDescription className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <span>
              Oldi dizaynlar: {handoff.front_filenames.join(", ")}
              {handoff.dieline_filename
                ? ` | Pichoq (Dieline): ${handoff.dieline_filename}`
                : ""}
            </span>
            {onClearHandoff && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  onClearHandoff()
                  setPreflight(null)
                }}
              >
                <X />
                <span>Bekor qilish</span>
              </Button>
            )}
          </AlertDescription>
        </Alert>
      )}

      {/* Step 1: Files & Preflight */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <FolderUp className="size-4 text-muted-foreground" />
            1. Dizayn fayllarini yuklash
          </CardTitle>
          <CardDescription>
            Oldi, ixtiyoriy Orqa va Pichoq (Dieline) PDF fayllari
          </CardDescription>
          <CardAction>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handlePreflight()}
              disabled={preflightLoading}
            >
              {preflightLoading ? (
                <Loader2 className="animate-spin" />
              ) : (
                <ScanSearch />
              )}
              <span>Preflight tekshirish</span>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <Label htmlFor="printFrontFiles">Oldi (Front) PDF(lar) *</Label>
                {frontFiles.length > 0 && (
                  <button
                    type="button"
                    title="Oldi PDF(lar)ni olib tashlash"
                    onClick={() => {
                      setFrontFiles([])
                      if (frontInputRef.current) frontInputRef.current.value = ""
                      if (!handoff) setPreflight(null)
                    }}
                    className="inline-flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-destructive"
                  >
                    <X className="size-3" />
                    <span>Olib tashlash</span>
                  </button>
                )}
              </div>
              <Input
                ref={frontInputRef}
                id="printFrontFiles"
                type="file"
                accept=".pdf"
                multiple
                onChange={(e) => {
                  const files = Array.from(e.target.files ?? [])
                  setFrontFiles(files)
                  if (files.length > 0) {
                    if (handoff) onClearHandoff?.()
                    void executePreflight(files, dielineFile, {
                      silent: true,
                      forceTrim: false,
                      activeHandoff: null,
                    })
                  } else {
                    setPreflight(null)
                  }
                }}
              />
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <Label htmlFor="printBackFile">
                  Orqa (Back) PDF (ixtiyoriy)
                </Label>
                {backFile && (
                  <button
                    type="button"
                    title="Orqa PDF ni olib tashlash"
                    onClick={() => {
                      setBackFile(null)
                      if (backInputRef.current) backInputRef.current.value = ""
                    }}
                    className="inline-flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-destructive"
                  >
                    <X className="size-3" />
                    <span>Olib tashlash</span>
                  </button>
                )}
              </div>
              <Input
                ref={backInputRef}
                id="printBackFile"
                type="file"
                accept=".pdf"
                onChange={(e) => setBackFile(e.target.files?.[0] ?? null)}
              />
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <Label htmlFor="printDielineFile">
                  Pichoq (Dieline) PDF (ixtiyoriy)
                </Label>
                {dielineFile && (
                  <button
                    type="button"
                    title="Pichoq PDF ni olib tashlash"
                    onClick={() => {
                      setDielineFile(null)
                      if (dielineInputRef.current)
                        dielineInputRef.current.value = ""
                      if (frontFiles.length > 0 || handoff) {
                        void executePreflight(frontFiles, null, {
                          silent: true,
                          forceTrim: false,
                        })
                      }
                    }}
                    className="inline-flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-destructive"
                  >
                    <X className="size-3" />
                    <span>Olib tashlash</span>
                  </button>
                )}
              </div>
              <Input
                ref={dielineInputRef}
                id="printDielineFile"
                type="file"
                accept=".pdf"
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null
                  setDielineFile(file)
                  if (file && frontFiles.length > 0) {
                    void executePreflight(frontFiles, file, {
                      silent: true,
                      forceTrim: true,
                    })
                  }
                }}
              />
            </div>
          </div>

          {preflight && (
            <Alert>
              <ScanSearch />
              <AlertTitle className="tabular-nums">
                Preflight: {preflight.page_count} sahifa | O'lcham:{" "}
                {preflight.trim_box_mm[0]}×{preflight.trim_box_mm[1]} mm |
                Bleed: {preflight.detected_bleed_mm} mm | Ranglar:{" "}
                {preflight.colors.map((c) => c.name).join(", ") || "-"}
              </AlertTitle>
              <AlertDescription className="mt-2 space-y-1.5">
                {preflight.issues.length === 0 ? (
                  <Badge variant="secondary">Xatoliklar topilmadi</Badge>
                ) : (
                  preflight.issues.map((issue, idx) => (
                    <div key={idx} className="flex items-center gap-2">
                      <Badge
                        variant={
                          issue.severity === "ERROR"
                            ? "destructive"
                            : issue.severity === "WARNING"
                              ? "outline"
                              : "secondary"
                        }
                      >
                        {issue.severity}
                      </Badge>
                      <span>{issue.message}</span>
                    </div>
                  ))
                )}
              </AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* Step 2: Presets & Parameters */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <SlidersHorizontal className="size-4 text-muted-foreground" />
            2. Shablon va parametrlar
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-5">
          {/* Presets */}
          {Object.keys(presets).length > 0 && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {Object.entries(presets).map(([key, p]) => {
                const isSelected = key === selectedPresetKey
                return (
                  <Card
                    key={key}
                    size="sm"
                    role="button"
                    tabIndex={0}
                    onClick={() => applyPreset(key, p)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault()
                        applyPreset(key, p)
                      }
                    }}
                    className={`cursor-pointer transition-all outline-none focus-visible:ring-3 focus-visible:ring-ring/50 ${
                      isSelected
                        ? "bg-muted/60 ring-2 ring-primary"
                        : "hover:bg-muted/30"
                    }`}
                  >
                    <CardHeader>
                      <CardTitle className="flex items-center justify-between gap-2 text-sm">
                        <span>{p.name}</span>
                        {isSelected && (
                          <Badge variant="default">Tanlangan</Badge>
                        )}
                      </CardTitle>
                      <CardDescription className="text-xs">
                        {p.description}
                      </CardDescription>
                    </CardHeader>
                  </Card>
                )
              })}
            </div>
          )}

          {/* Dimensions */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-2">
              <Label htmlFor="printSheetW">Qog'oz eni (mm)</Label>
              <Input
                id="printSheetW"
                type="number"
                className="tabular-nums"
                value={sheetW}
                onChange={(e) => setSheetW(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printSheetH">Qog'oz bo'yi (mm)</Label>
              <Input
                id="printSheetH"
                type="number"
                className="tabular-nums"
                value={sheetH}
                onChange={(e) => setSheetH(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printTrimW">Kesim eni (mm, Avto)</Label>
              <Input
                id="printTrimW"
                type="number"
                step="0.1"
                placeholder="Avto"
                className="tabular-nums"
                value={trimW}
                onChange={(e) => setTrimW(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printTrimH">Kesim bo'yi (mm, Avto)</Label>
              <Input
                id="printTrimH"
                type="number"
                step="0.1"
                placeholder="Avto"
                className="tabular-nums"
                value={trimH}
                onChange={(e) => setTrimH(e.target.value)}
              />
            </div>
          </div>

          {/* Order info */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-2">
              <Label>Bosma rejimi</Label>
              <Select value={mode} onValueChange={(v) => v && setMode(v)}>
                <SelectTrigger className="w-full">
                  <SelectValue>{PRINT_MODE_LABELS[mode]}</SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {Object.entries(PRINT_MODE_LABELS).map(([k, label]) => (
                    <SelectItem key={k} value={k}>
                      {label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="printQty">Buyurtma soni (dona)</Label>
              <Input
                id="printQty"
                type="number"
                min={1}
                className="tabular-nums"
                value={qty}
                onChange={(e) => setQty(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printOrderNo">Buyurtma raqami</Label>
              <Input
                id="printOrderNo"
                value={orderNo}
                onChange={(e) => setOrderNo(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printJobName">Ish nomi (ixtiyoriy)</Label>
              <Input
                id="printJobName"
                placeholder="Avto fayl nomidan"
                value={jobName}
                onChange={(e) => setJobName(e.target.value)}
              />
            </div>
          </div>

          {/* Advanced Accordion */}
          <Accordion className="rounded-lg border px-3">
            <AccordionItem value="advanced" className="border-none">
              <AccordionTrigger className="hover:no-underline">
                <span className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                  <Wrench className="size-3.5" />
                  Kengaytirilgan sozlamalar (Bleed, Gutter, Klapan, Ko'p dizayn)
                </span>
              </AccordionTrigger>
              <AccordionContent className="space-y-4 pt-2">
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="space-y-1.5">
                    <Label htmlFor="printInnerBleed">Ichki bleed (mm)</Label>
                    <Input
                      id="printInnerBleed"
                      type="number"
                      step="0.5"
                      value={innerBleed}
                      onChange={(e) => setInnerBleed(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="printOuterBleed">Tashqi bleed (mm)</Label>
                    <Input
                      id="printOuterBleed"
                      type="number"
                      step="0.5"
                      value={outerBleed}
                      onChange={(e) => setOuterBleed(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="printGutter">Oraliq / Gutter (mm)</Label>
                    <Input
                      id="printGutter"
                      type="number"
                      step="0.5"
                      value={gutter}
                      onChange={(e) => setGutter(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="printGripper">Klapan / Gripper (mm)</Label>
                    <Input
                      id="printGripper"
                      type="number"
                      step="1"
                      value={gripper}
                      onChange={(e) => setGripper(e.target.value)}
                    />
                  </div>

                  <div className="space-y-1.5">
                    <Label>Texnik shablon uslubi</Label>
                    <Select
                      value={style}
                      onValueChange={(v) => v && setStyle(v)}
                    >
                      <SelectTrigger className="w-full">
                        <SelectValue>{PRINT_STYLE_LABELS[style]}</SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        {Object.entries(PRINT_STYLE_LABELS).map(
                          ([k, label]) => (
                            <SelectItem key={k} value={k}>
                              {label}
                            </SelectItem>
                          )
                        )}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Label>To'plam strategiyasi</Label>
                    <Select
                      value={strategy}
                      onValueChange={(v) => v && setStrategy(v)}
                    >
                      <SelectTrigger className="w-full">
                        <SelectValue>
                          {PRINT_STRATEGY_LABELS[strategy]}
                        </SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        {Object.entries(PRINT_STRATEGY_LABELS).map(
                          ([k, label]) => (
                            <SelectItem key={k} value={k}>
                              {label}
                            </SelectItem>
                          )
                        )}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="printQuantitiesCsv">
                      Har tur tirajlari (vergul bilan)
                    </Label>
                    <Input
                      id="printQuantitiesCsv"
                      placeholder="1000, 2000, 1500"
                      value={quantitiesCsv}
                      onChange={(e) => setQuantitiesCsv(e.target.value)}
                    />
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="printWaste">Priladka / brak (list)</Label>
                    <Input
                      id="printWaste"
                      type="number"
                      min={0}
                      value={waste}
                      onChange={(e) => setWaste(e.target.value)}
                    />
                  </div>
                </div>

                <Separator />

                <div className="flex items-center justify-between gap-4">
                  <Label htmlFor="printSeparateFiles">
                    Oldi, Orqa va Pichoqni alohida PDF fayllarga saqlash
                  </Label>
                  <Switch
                    id="printSeparateFiles"
                    checked={separateFiles}
                    onCheckedChange={setSeparateFiles}
                  />
                </div>
              </AccordionContent>
            </AccordionItem>
          </Accordion>

          {/* Live SVG Preview */}
          <PrintImpSvgPreview
            sheetW={Number(sheetW)}
            sheetH={Number(sheetH)}
            trimW={trimW.trim() ? Number(trimW) : null}
            trimH={trimH.trim() ? Number(trimH) : null}
            detectedTrim={
              preflight?.dieline_trim
                ? [
                    preflight.dieline_trim.trim_w_mm,
                    preflight.dieline_trim.trim_h_mm,
                  ]
                : preflight?.trim_box_mm && preflight.trim_box_mm[0] > 0
                  ? preflight.trim_box_mm
                  : null
            }
            innerBleed={Number(innerBleed)}
            outerBleed={Number(outerBleed)}
            gutter={Number(gutter)}
            gripper={Number(gripper)}
            mode={mode}
            style={style}
            orderQty={Number(qty)}
            waste={Number(waste)}
            orderNo={orderNo}
            jobName={jobName}
            variantNames={
              frontFiles.length > 0
                ? frontFiles.map((f) => f.name.replace(/\.pdf$/i, ""))
                : (handoff?.front_filenames.map((fn) =>
                    fn.replace(/\.pdf$/i, "")
                  ) ?? [])
            }
            preflightLoading={preflightLoading}
            hasFrontFiles={frontFiles.length > 0 || Boolean(handoff)}
          />

          {/* Optional Prepress Cleanup & Convert to Curves */}
          <div className="rounded-lg border px-3.5 py-3">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label
                  htmlFor="printPrepressClean"
                  className="flex items-center gap-1.5"
                >
                  <Sparkles className="size-3.5 text-primary" />
                  <span>Tozalash va Krivoy (Shriftlarni qotirish)</span>
                </Label>
                <p className="text-xs text-muted-foreground">
                  Chiquvchi montaj varag'ida shriftlarni 100% vektor konturga
                  (Curves) o'girish, qorani sof K=100% qilish va hairline
                  tuzatish (Registration krest va rang shkalasi saqlanadi)
                </p>
              </div>
              <Switch
                id="printPrepressClean"
                checked={prepressClean}
                onCheckedChange={setPrepressClean}
              />
            </div>

            {prepressClean && (
              <div className="mt-3 grid grid-cols-1 gap-2.5 rounded-md border bg-muted/30 p-3 sm:grid-cols-2">
                <div className="flex items-center justify-between gap-3">
                  <Label
                    htmlFor="printConvertToCurves"
                    className="text-xs font-medium"
                  >
                    Shriftlarni krivoyga o'girish (0 shrift)
                  </Label>
                  <Switch
                    id="printConvertToCurves"
                    checked={convertToCurves && gsAvailable !== false}
                    disabled={gsAvailable === false}
                    onCheckedChange={setConvertToCurves}
                  />
                </div>
                <div className="flex items-center justify-between gap-3">
                  <Label
                    htmlFor="printForceK100"
                    className="text-xs font-medium"
                  >
                    Dizayn qorasini sof K=100% qilish
                  </Label>
                  <Switch
                    id="printForceK100"
                    checked={forcePureBlackK100}
                    onCheckedChange={setForcePureBlackK100}
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Switch
                      id="printFixHairlines"
                      checked={fixHairlines}
                      onCheckedChange={setFixHairlines}
                    />
                    <Label
                      htmlFor="printFixHairlines"
                      className="text-xs font-medium"
                    >
                      Hairline ≥ (mm)
                    </Label>
                  </div>
                  <Input
                    id="printMinLineMm"
                    type="number"
                    step="0.05"
                    min="0.05"
                    disabled={!fixHairlines}
                    value={minLineMm}
                    onChange={(e) => setMinLineMm(e.target.value)}
                    className="h-7 w-20 text-xs tabular-nums"
                  />
                </div>
                <div className="flex items-center justify-between gap-3">
                  <Label
                    htmlFor="printStripClips"
                    className="text-xs font-medium"
                  >
                    Clipping maskalarni tozalash
                  </Label>
                  <Switch
                    id="printStripClips"
                    checked={stripRedundantClips}
                    onCheckedChange={setStripRedundantClips}
                  />
                </div>
                {gsAvailable === false && (
                  <div className="sm:col-span-2 flex items-start gap-1.5 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1.5 text-[11px] text-amber-800 dark:text-amber-300">
                    <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                    <span>
                      Ghostscript topilmadi — shriftlarni qotirish o'chirilgan,
                      faqat K=100%, Hairline va Clipping ishlaydi.
                    </span>
                  </div>
                )}
              </div>
            )}
          </div>

          <Button size="lg" onClick={() => void handleRun()} disabled={running}>
            {running ? <Loader2 className="animate-spin" /> : <Play />}
            <span>
              {running ? "Montaj bajarilmoqda..." : "Varaq Montajini Bajarish"}
            </span>
          </Button>
        </CardContent>
      </Card>

      {/* Step 3: Result */}
      {result && (
        <Card ref={resultCardRef}>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <CheckCircle2 className="size-4 text-emerald-600" />
              <span>Varaq Montaji Tayyor</span>
              {result.converted_to_curves &&
                (result.output_fonts_count ?? 0) === 0 && (
                  <Badge variant="secondary" className="font-normal">
                    Krivoy (0 shrift ✓)
                  </Badge>
                )}
              {result.prepress_cleaned && !result.converted_to_curves && (
                <Badge variant="outline" className="font-normal">
                  Prepress tozalangan
                </Badge>
              )}
            </CardTitle>
            <CardAction>
              <div className="flex flex-wrap items-center gap-2">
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
                {result.zip_file && (
                  <Button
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
              </div>
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-4">
            <Alert>
              <CheckCircle2 className="text-emerald-600" />
              <AlertTitle className="tabular-nums">
                Qolip: {result.cols}×{result.rows} ({result.items_per_sheet}{" "}
                dona/list) | Aylantirish: {result.rotation}° | Jami:{" "}
                {result.calculated_sheets} list
              </AlertTitle>
            </Alert>

            <CorelExportBar
              jobId={result.job_id}
              version={corel.version}
              onVersionChange={corel.setVersion}
              askOnRun={corel.askOnRun}
              onAskOnRunChange={corel.setAskOnRun}
            />

            <div className="flex flex-wrap gap-2">
              {result.output_files.map((f) => {
                const isPdf = f.filename.toLowerCase().endsWith(".pdf")
                return (
                  <div key={f.filename} className="inline-flex items-center gap-1">
                    <Button
                      variant="outline"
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
                    {isPdf && result.output_files.length > 1 && (
                      <Button
                        variant="secondary"
                        size="sm"
                        title={`${f.filename} faylini CorelDRAW (.cdr v${corel.version}) avto-konverteri bilan yuklab olish`}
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
                    )}
                  </div>
                )
              })}
            </div>

            {(() => {
              const pdfOutputs = result.output_files.filter((f) =>
                f.filename.toLowerCase().endsWith(".pdf")
              )
              if (pdfOutputs.length === 0) return null
              return (
                <div
                  className={
                    pdfOutputs.length === 1
                      ? "grid grid-cols-1 gap-4"
                      : "grid grid-cols-1 gap-4 xl:grid-cols-2"
                  }
                >
                  {pdfOutputs.map((f) => (
                    <PdfPreview
                      key={f.filename}
                      src={jobFileUrl(result.job_id, f.filename, true)}
                      downloadUrl={jobFileUrl(result.job_id, f.filename)}
                      downloadFilename={f.filename}
                      title={f.filename}
                      iframeClassName="h-[580px]"
                    />
                  ))}
                </div>
              )
            })()}
          </CardContent>
        </Card>
      )}
    </div>
  )
}
