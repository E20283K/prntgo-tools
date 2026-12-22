import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Crop,
  Download,
  FileCheck2,
  FileUp,
  Layers,
  LayoutGrid,
  Loader2,
  RotateCcw,
  Sparkles,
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
  type BleedDielineHandoff,
  type BleedInspectResponse,
  type BleedMode,
  type BleedRunResponse,
  type CutShape,
  type HolePosition,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
} from "@/lib/api"

interface BleedTabProps {
  handoff: BleedDielineHandoff | null
  onClearHandoff: () => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
}

const DEFAULT_BLEED_SETTINGS = {
  bleedMode: "edge_clamp" as BleedMode,
  bleedAllMm: "2",
  solidColorHex: "auto",
  cutEnabled: true,
  cutSpotName: "CutContour",
  cutShape: "rect" as CutShape,
  cornerRadiusMm: "0",
  includeCutOnDesign: true,
  exportSeparateDieline: true,
  holeEnabled: false,
  holeDiameterMm: "4",
  holePosition: "top-center" as HolePosition,
  holeOffsetMm: "7",
  creaseEnabled: false,
  creaseAxis: "horizontal" as "horizontal" | "vertical",
}

export function BleedTab({
  handoff,
  onClearHandoff,
  onSendToPrintImp,
  onSendToProof,
  onSendToPdfPrep,
}: BleedTabProps) {
  const pageTopRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const runAbortRef = useRef<AbortController | null>(null)
  const reqSeqRef = useRef(0)
  const corel = useCorelSettings()

  const [inspectData, setInspectData] = useState<BleedInspectResponse | null>(
    null
  )
  const [loading, setLoading] = useState(false)
  const [focusedId, setFocusedId] = useState<string | null>(null)

  // Bleed settings
  const [bleedMode, setBleedMode] = useState<BleedMode>(
    DEFAULT_BLEED_SETTINGS.bleedMode
  )
  const [bleedAllMm, setBleedAllMm] = useState<string>(
    DEFAULT_BLEED_SETTINGS.bleedAllMm
  )
  const [solidColorHex, setSolidColorHex] = useState<string>(
    DEFAULT_BLEED_SETTINGS.solidColorHex
  )

  // CutContour settings
  const [cutEnabled, setCutEnabled] = useState<boolean>(
    DEFAULT_BLEED_SETTINGS.cutEnabled
  )
  const [cutSpotName, setCutSpotName] = useState<string>(
    DEFAULT_BLEED_SETTINGS.cutSpotName
  )
  const [cutShape, setCutShape] = useState<CutShape>(
    DEFAULT_BLEED_SETTINGS.cutShape
  )
  const [cornerRadiusMm, setCornerRadiusMm] = useState<string>(
    DEFAULT_BLEED_SETTINGS.cornerRadiusMm
  )
  const [includeCutOnDesign, setIncludeCutOnDesign] = useState<boolean>(
    DEFAULT_BLEED_SETTINGS.includeCutOnDesign
  )
  const [exportSeparateDieline, setExportSeparateDieline] = useState<boolean>(
    DEFAULT_BLEED_SETTINGS.exportSeparateDieline
  )

  // Hangtag hole settings
  const [holeEnabled, setHoleEnabled] = useState<boolean>(
    DEFAULT_BLEED_SETTINGS.holeEnabled
  )
  const [holeDiameterMm, setHoleDiameterMm] = useState<string>(
    DEFAULT_BLEED_SETTINGS.holeDiameterMm
  )
  const [holePosition, setHolePosition] = useState<HolePosition>(
    DEFAULT_BLEED_SETTINGS.holePosition
  )
  const [holeOffsetMm, setHoleOffsetMm] = useState<string>(
    DEFAULT_BLEED_SETTINGS.holeOffsetMm
  )

  // Crease / Bigovka settings
  const [creaseEnabled, setCreaseEnabled] = useState<boolean>(
    DEFAULT_BLEED_SETTINGS.creaseEnabled
  )
  const [creaseAxis, setCreaseAxis] = useState<"horizontal" | "vertical">(
    DEFAULT_BLEED_SETTINGS.creaseAxis
  )

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<BleedRunResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const canReset = Boolean(
    handoff ||
      inspectData ||
      loading ||
      running ||
      result ||
      error ||
      bleedMode !== DEFAULT_BLEED_SETTINGS.bleedMode ||
      bleedAllMm !== DEFAULT_BLEED_SETTINGS.bleedAllMm ||
      solidColorHex !== DEFAULT_BLEED_SETTINGS.solidColorHex ||
      cutEnabled !== DEFAULT_BLEED_SETTINGS.cutEnabled ||
      cutSpotName !== DEFAULT_BLEED_SETTINGS.cutSpotName ||
      cutShape !== DEFAULT_BLEED_SETTINGS.cutShape ||
      cornerRadiusMm !== DEFAULT_BLEED_SETTINGS.cornerRadiusMm ||
      includeCutOnDesign !== DEFAULT_BLEED_SETTINGS.includeCutOnDesign ||
      exportSeparateDieline !== DEFAULT_BLEED_SETTINGS.exportSeparateDieline ||
      holeEnabled !== DEFAULT_BLEED_SETTINGS.holeEnabled ||
      holeDiameterMm !== DEFAULT_BLEED_SETTINGS.holeDiameterMm ||
      holePosition !== DEFAULT_BLEED_SETTINGS.holePosition ||
      holeOffsetMm !== DEFAULT_BLEED_SETTINGS.holeOffsetMm ||
      creaseEnabled !== DEFAULT_BLEED_SETTINGS.creaseEnabled ||
      creaseAxis !== DEFAULT_BLEED_SETTINGS.creaseAxis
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
    setLoading(false)
    setFocusedId(null)
    setBleedMode(DEFAULT_BLEED_SETTINGS.bleedMode)
    setBleedAllMm(DEFAULT_BLEED_SETTINGS.bleedAllMm)
    setSolidColorHex(DEFAULT_BLEED_SETTINGS.solidColorHex)
    setCutEnabled(DEFAULT_BLEED_SETTINGS.cutEnabled)
    setCutSpotName(DEFAULT_BLEED_SETTINGS.cutSpotName)
    setCutShape(DEFAULT_BLEED_SETTINGS.cutShape)
    setCornerRadiusMm(DEFAULT_BLEED_SETTINGS.cornerRadiusMm)
    setIncludeCutOnDesign(DEFAULT_BLEED_SETTINGS.includeCutOnDesign)
    setExportSeparateDieline(DEFAULT_BLEED_SETTINGS.exportSeparateDieline)
    setHoleEnabled(DEFAULT_BLEED_SETTINGS.holeEnabled)
    setHoleDiameterMm(DEFAULT_BLEED_SETTINGS.holeDiameterMm)
    setHolePosition(DEFAULT_BLEED_SETTINGS.holePosition)
    setHoleOffsetMm(DEFAULT_BLEED_SETTINGS.holeOffsetMm)
    setCreaseEnabled(DEFAULT_BLEED_SETTINGS.creaseEnabled)
    setCreaseAxis(DEFAULT_BLEED_SETTINGS.creaseAxis)
    setRunning(false)
    setResult(null)
    setError(null)

    toast.success("Bleed & Pichoq tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  const runInspect = useCallback(
    async (opts: { files?: File[]; handoffData?: BleedDielineHandoff }) => {
      const seq = ++reqSeqRef.current
      inspectAbortRef.current?.abort()
      const controller = new AbortController()
      inspectAbortRef.current = controller

      setLoading(true)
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
        const data = await apiJson<BleedInspectResponse>(
          "/api/bleed-dieline/inspect",
          { method: "POST", body: fd, signal: controller.signal }
        )
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        setInspectData(data)
        setFocusedId(data.items[0]?.id ?? null)
        toast.success(`${data.total_pages} ta sahifa yuklandi`)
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
          setLoading(false)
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

  const focusedItem = useMemo(
    () =>
      inspectData?.items.find((it) => it.id === focusedId) ??
      inspectData?.items[0] ??
      null,
    [inspectData, focusedId]
  )

  // Quick presets
  const applyPreset = (key: "hangtag" | "circle-sticker" | "offset" | "fold-tag") => {
    if (key === "hangtag") {
      setBleedMode("edge_clamp")
      setBleedAllMm("2")
      setCutEnabled(true)
      setCutShape("rect")
      setCornerRadiusMm("2")
      setHoleEnabled(true)
      setHoleDiameterMm("4")
      setHolePosition("top-center")
      setHoleOffsetMm("7")
      setCreaseEnabled(false)
      setExportSeparateDieline(true)
    } else if (key === "circle-sticker") {
      setBleedMode("mirror")
      setBleedAllMm("2")
      setCutEnabled(true)
      setCutShape("circle")
      setHoleEnabled(false)
      setCreaseEnabled(false)
      setExportSeparateDieline(true)
    } else if (key === "offset") {
      setBleedMode("edge_clamp")
      setBleedAllMm("3")
      setCutEnabled(false)
      setHoleEnabled(false)
      setCreaseEnabled(false)
      setIncludeCutOnDesign(false)
      setExportSeparateDieline(false)
    } else {
      setBleedMode("edge_clamp")
      setBleedAllMm("2")
      setCutEnabled(true)
      setCutShape("rect")
      setCornerRadiusMm("0")
      setHoleEnabled(true)
      setHoleDiameterMm("4")
      setHoleOffsetMm("7")
      setCreaseEnabled(true)
      setCreaseAxis("horizontal")
      setExportSeparateDieline(true)
    }
  }

  const bleedVal = bleedMode === "none" ? 0 : Math.max(0, parseFloat(bleedAllMm) || 0)

  const previewGeom = useMemo(() => {
    if (!focusedItem) return null
    const tw = focusedItem.media_w_mm
    const th = focusedItem.media_h_mm
    const fw = Number((tw + 2 * bleedVal).toFixed(2))
    const fh = Number((th + 2 * bleedVal).toFixed(2))
    const maxW = 370
    const maxH = 440
    const scale = Math.min(maxW / Math.max(fw, 1), maxH / Math.max(fh, 1))
    return {
      tw,
      th,
      fw,
      fh,
      wPx: Math.max(60, fw * scale),
      hPx: Math.max(60, fh * scale),
    }
  }, [focusedItem, bleedVal])

  const handleRun = async () => {
    if (!inspectData) return
    const seq = ++reqSeqRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    setError(null)
    try {
      const res = await apiJson<BleedRunResponse>("/api/bleed-dieline/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: inspectData.source_job_id,
          bleed_mode: bleedMode,
          bleed_top_mm: bleedVal,
          bleed_bottom_mm: bleedVal,
          bleed_left_mm: bleedVal,
          bleed_right_mm: bleedVal,
          solid_color_hex: solidColorHex,
          cut_enabled: cutEnabled,
          cut_spot_name: cutSpotName,
          cut_shape: cutShape,
          corner_radius_mm: Math.max(0, parseFloat(cornerRadiusMm) || 0),
          include_cutcontour_on_design: includeCutOnDesign,
          export_separate_dieline: exportSeparateDieline,
          hole_enabled: holeEnabled,
          hole_diameter_mm: Math.max(1, parseFloat(holeDiameterMm) || 4),
          hole_position: holePosition,
          hole_offset_mm: Math.max(1, parseFloat(holeOffsetMm) || 7),
          crease_enabled: creaseEnabled,
          crease_axis: creaseAxis,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setResult(res)
      toast.success(
        `${res.items_count} ta dizayn tayyor${res.dieline_files.length > 0 ? " + alohida Pichoq (Dieline) PDF!" : "!"}`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg = e instanceof Error ? e.message : "Bleed yaratishda xatolik"
      setError(msg)
      toast.error(msg)
    } finally {
      if (reqSeqRef.current === seq) {
        setRunning(false)
      }
    }
  }

  return (
    <div ref={pageTopRef} className="space-y-5">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Crop className="size-4 text-primary" />
                <span>
                  Bleed & Pichoq Ustasi (Avto-Bleed, CutContour, Bigovka, Teshik)
                </span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                Bleed'siz dizaynlarga choksiz Avto-Bleed (+2/+3 mm), aniq PDF{" "}
                <code>TrimBox</code>, plotterlar uchun haqiqiy spot-rangli{" "}
                <code>/Separation /CutContour</code>, birka teshigi va alohida{" "}
                <code>dieline.pdf</code> yaratadi.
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
                disabled={loading}
                onClick={() => fileInputRef.current?.click()}
              >
                {loading ? <Loader2 className="animate-spin" /> : <Upload />}
                <span>PDF yuklash</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canReset}
                onClick={() => handleResetAll()}
                title="Yuklangan fayllar, bleed/pichoq sozlamalari va natijani tozalab, hammasini qaytadan boshlash"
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
                className="h-6 px-2"
                onClick={onClearHandoff}
              >
                <X className="size-3.5" />
              </Button>
            </div>
          )}
        </CardHeader>

        {!inspectData && !loading && (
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
                Birka, stiker yoki ofset dizayn PDF faylini shu yerga tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                Markaziy dizayn 100% vektor holida qoladi, faqat tashqi bleed
                zahirasi va spot <code>CutContour</code> qo'shiladi.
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

      {inspectData && focusedItem && previewGeom && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left: Pages list */}
          <Card className="xl:col-span-3">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">
                Sahifalar ({inspectData.total_pages})
              </CardTitle>
            </CardHeader>
            <CardContent className="max-h-[540px] space-y-2 overflow-y-auto pr-2">
              {inspectData.items.map((it) => (
                <div
                  key={it.id}
                  onClick={() => setFocusedId(it.id)}
                  className={`flex cursor-pointer items-center gap-2.5 rounded-lg border p-2 transition-colors ${
                    it.id === focusedItem.id
                      ? "border-primary bg-primary/5 ring-1 ring-primary/30"
                      : "hover:bg-muted/40"
                  }`}
                >
                  <img
                    src={jobFileUrl(
                      inspectData.source_job_id,
                      it.preview_file,
                      true
                    )}
                    alt={it.label}
                    className="size-12 shrink-0 rounded border bg-white object-contain"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-xs font-medium">
                      {it.label}
                    </div>
                    <div className="text-[10px] text-muted-foreground tabular-nums">
                      {it.media_w_mm}×{it.media_h_mm} mm
                    </div>
                    <Badge
                      variant={
                        it.existing_bleed_mm >= 1.5 ? "secondary" : "outline"
                      }
                      className="mt-0.5 px-1.5 py-0 text-[9px]"
                    >
                      Mavjud bleed: {it.existing_bleed_mm} mm
                    </Badge>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>

          {/* Center: Live Interactive SVG Bleed + CutContour Preview */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">
                Jonli Bleed & Pichoq Ko'rinishi
              </CardTitle>
              <CardDescription className="text-xs tabular-nums">
                Toza kesim (Trim): <strong>{previewGeom.tw}×{previewGeom.th} mm</strong> →
                Bleed bilan: <strong>{previewGeom.fw}×{previewGeom.fh} mm</strong> (+{bleedVal} mm)
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="flex min-h-[470px] flex-col items-center justify-center rounded-xl border bg-neutral-900/90 p-6 select-none">
                <div
                  style={{ width: `${previewGeom.wPx}px` }}
                  className="mb-1.5 flex items-center gap-1.5 text-[11px] text-neutral-300 tabular-nums"
                >
                  <span className="h-px flex-1 bg-neutral-600" />
                  <span>{previewGeom.fw} mm</span>
                  <span className="h-px flex-1 bg-neutral-600" />
                </div>

                <div className="flex items-center gap-2">
                  <div
                    style={{
                      width: `${previewGeom.wPx}px`,
                      height: `${previewGeom.hPx}px`,
                      backgroundColor:
                        bleedMode === "solid" && solidColorHex !== "auto"
                          ? solidColorHex
                          : focusedItem.edge_color_hex,
                    }}
                    className="relative overflow-hidden shadow-2xl"
                  >
                    {/* Original center artwork */}
                    <img
                      src={jobFileUrl(
                        inspectData.source_job_id,
                        focusedItem.preview_file,
                        true
                      )}
                      alt={focusedItem.label}
                      style={{
                        left: `${(bleedVal / previewGeom.fw) * 100}%`,
                        top: `${(bleedVal / previewGeom.fh) * 100}%`,
                        width: `${(previewGeom.tw / previewGeom.fw) * 100}%`,
                        height: `${(previewGeom.th / previewGeom.fh) * 100}%`,
                      }}
                      className="absolute object-fill"
                    />

                    {/* Vector Overlay: CutContour (Magenta), Hole, Crease (Cyan) */}
                    <svg
                      viewBox={`0 0 ${previewGeom.fw} ${previewGeom.fh}`}
                      className="pointer-events-none absolute inset-0 h-full w-full"
                    >
                      {/* TrimBox green guide if CutContour disabled */}
                      {bleedVal > 0 && !cutEnabled && (
                        <rect
                          x={bleedVal}
                          y={bleedVal}
                          width={previewGeom.tw}
                          height={previewGeom.th}
                          fill="none"
                          stroke="#10b981"
                          strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.006}
                          strokeDasharray="1.8 1.4"
                        />
                      )}

                      {/* CutContour spot shape */}
                      {cutEnabled &&
                        (cutShape === "circle" ? (
                          <ellipse
                            cx={bleedVal + previewGeom.tw / 2}
                            cy={bleedVal + previewGeom.th / 2}
                            rx={previewGeom.tw / 2}
                            ry={previewGeom.th / 2}
                            fill="none"
                            stroke="#ec008c"
                            strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.008}
                          />
                        ) : (
                          <rect
                            x={bleedVal}
                            y={bleedVal}
                            width={previewGeom.tw}
                            height={previewGeom.th}
                            rx={
                              cutShape === "pill"
                                ? Math.min(previewGeom.tw, previewGeom.th) / 2
                                : Math.max(0, parseFloat(cornerRadiusMm) || 0)
                            }
                            fill="none"
                            stroke="#ec008c"
                            strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.008}
                          />
                        ))}

                      {/* Hangtag Hole */}
                      {holeEnabled &&
                        (() => {
                          const r = Math.max(0.5, (parseFloat(holeDiameterMm) || 4) / 2)
                          const off = Math.max(1, parseFloat(holeOffsetMm) || 7)
                          let cx = bleedVal + previewGeom.tw / 2
                          let cy = bleedVal + off
                          if (holePosition === "top-left") {
                            cx = bleedVal + off
                          } else if (holePosition === "top-right") {
                            cx = bleedVal + previewGeom.tw - off
                          } else if (holePosition === "left-center") {
                            cx = bleedVal + off
                            cy = bleedVal + previewGeom.th / 2
                          }
                          return (
                            <circle
                              cx={cx}
                              cy={cy}
                              r={r}
                              fill="rgba(255,255,255,0.45)"
                              stroke="#ec008c"
                              strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.008}
                            />
                          )
                        })()}

                      {/* Crease / Bigovka line */}
                      {creaseEnabled &&
                        (creaseAxis === "vertical" ? (
                          <line
                            x1={bleedVal + previewGeom.tw / 2}
                            y1={bleedVal}
                            x2={bleedVal + previewGeom.tw / 2}
                            y2={bleedVal + previewGeom.th}
                            stroke="#00aeef"
                            strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.007}
                            strokeDasharray="2 1.5"
                          />
                        ) : (
                          <line
                            x1={bleedVal}
                            y1={bleedVal + previewGeom.th / 2}
                            x2={bleedVal + previewGeom.tw}
                            y2={bleedVal + previewGeom.th / 2}
                            stroke="#00aeef"
                            strokeWidth={Math.max(previewGeom.fw, previewGeom.fh) * 0.007}
                            strokeDasharray="2 1.5"
                          />
                        ))}
                    </svg>
                  </div>

                  <div
                    style={{ height: `${previewGeom.hPx}px` }}
                    className="flex flex-col items-center gap-1.5 text-[11px] text-neutral-300 tabular-nums"
                  >
                    <span className="w-px flex-1 bg-neutral-600" />
                    <span className="[writing-mode:vertical-rl]">
                      {previewGeom.fh} mm
                    </span>
                    <span className="w-px flex-1 bg-neutral-600" />
                  </div>
                </div>

                {/* Legend */}
                <div className="mt-4 flex flex-wrap justify-center gap-3 text-[11px] text-neutral-300">
                  {cutEnabled && (
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2 w-4 rounded-xs bg-[#ec008c]" />
                      Spot: {cutSpotName}
                    </span>
                  )}
                  {creaseEnabled && (
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2 w-4 rounded-xs bg-[#00aeef]" />
                      Spot: Crease (Bigovka)
                    </span>
                  )}
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Right: Controls */}
          <Card className="xl:col-span-4">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Sozlamalar & Tezkor Presetlar</CardTitle>
              <div className="mt-2 flex flex-wrap gap-1">
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyPreset("hangtag")}
                >
                  Birka +2 mm + Teshik
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyPreset("circle-sticker")}
                >
                  Dumaloq stiker
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyPreset("offset")}
                >
                  Ofset +3 mm
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => applyPreset("fold-tag")}
                >
                  Buklama birka + Bigovka
                </Button>
              </div>
            </CardHeader>

            <CardContent className="space-y-3.5 text-xs">
              {/* Bleed */}
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">Bleed usuli</Label>
                  <Select
                    value={bleedMode}
                    onValueChange={(v) => v && setBleedMode(v as BleedMode)}
                  >
                    <SelectTrigger className="h-8 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="edge_clamp">
                        Chet rangini cho'zish (Tavsiya)
                      </SelectItem>
                      <SelectItem value="mirror">
                        Ko'zgu Bleed (Foto/naqsh)
                      </SelectItem>
                      <SelectItem value="solid">
                        100% Vektor bir rangli fon
                      </SelectItem>
                      <SelectItem value="none">Bleed qo'shmaslik (0 mm)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <Label className="text-xs">Bleed hajmi (mm)</Label>
                  <Input
                    type="number"
                    step="0.5"
                    min="0"
                    max="20"
                    disabled={bleedMode === "none"}
                    value={bleedAllMm}
                    onChange={(e) => setBleedAllMm(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              {bleedMode === "solid" && (
                <div className="flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5">
                  <Label className="text-xs">Fon rangi:</Label>
                  <div className="flex items-center gap-2">
                    <Button
                      variant={solidColorHex === "auto" ? "default" : "outline"}
                      size="sm"
                      className="h-6 px-2 text-[11px]"
                      onClick={() => setSolidColorHex("auto")}
                    >
                      Avto ({focusedItem.edge_color_hex})
                    </Button>
                    <Input
                      type="color"
                      value={
                        solidColorHex === "auto"
                          ? focusedItem.edge_color_hex
                          : solidColorHex
                      }
                      onChange={(e) => setSolidColorHex(e.target.value)}
                      className="h-6 w-10 p-0.5"
                    />
                  </div>
                </div>
              )}

              <Separator />

              {/* CutContour */}
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <Label className="text-xs font-semibold">
                    Pichoq chizig'i (/Separation /CutContour)
                  </Label>
                  <Switch checked={cutEnabled} onCheckedChange={setCutEnabled} />
                </div>

                {cutEnabled && (
                  <div className="grid grid-cols-3 gap-2">
                    <div className="space-y-1">
                      <Label className="text-[11px]">Shakl</Label>
                      <Select
                        value={cutShape}
                        onValueChange={(v) => v && setCutShape(v as CutShape)}
                      >
                        <SelectTrigger className="h-7 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="rect">To'rtburchak</SelectItem>
                          <SelectItem value="circle">Dumaloq / Oval</SelectItem>
                          <SelectItem value="pill">Kapsula (Pill)</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <Label className="text-[11px]">Burchak (mm)</Label>
                      <Input
                        type="number"
                        step="0.5"
                        min="0"
                        disabled={cutShape !== "rect"}
                        value={cornerRadiusMm}
                        onChange={(e) => setCornerRadiusMm(e.target.value)}
                        className="h-7 text-xs"
                      />
                    </div>

                    <div className="space-y-1">
                      <Label className="text-[11px]">Spot nomi</Label>
                      <Select
                        value={cutSpotName}
                        onValueChange={(v) => v && setCutSpotName(v)}
                      >
                        <SelectTrigger className="h-7 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="CutContour">CutContour</SelectItem>
                          <SelectItem value="PerfCutContour">
                            PerfCutContour
                          </SelectItem>
                          <SelectItem value="KissCut">KissCut</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                )}

                {/* Hangtag Punch Hole */}
                <div className="flex items-center justify-between pt-1">
                  <Label className="text-xs font-medium">
                    Birka teshigi (Punch Hole)
                  </Label>
                  <Switch
                    checked={holeEnabled}
                    onCheckedChange={setHoleEnabled}
                  />
                </div>
                {holeEnabled && (
                  <div className="grid grid-cols-3 gap-2">
                    <div className="space-y-1">
                      <Label className="text-[11px]">Diametr (mm)</Label>
                      <Input
                        type="number"
                        step="0.5"
                        min="1"
                        value={holeDiameterMm}
                        onChange={(e) => setHoleDiameterMm(e.target.value)}
                        className="h-7 text-xs"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[11px]">Joylashuv</Label>
                      <Select
                        value={holePosition}
                        onValueChange={(v) =>
                          v && setHolePosition(v as HolePosition)
                        }
                      >
                        <SelectTrigger className="h-7 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="top-center">Tepa markaz</SelectItem>
                          <SelectItem value="top-left">Tepa chap</SelectItem>
                          <SelectItem value="top-right">Tepa o'ng</SelectItem>
                          <SelectItem value="left-center">Chap markaz</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[11px]">Chetdan (mm)</Label>
                      <Input
                        type="number"
                        step="0.5"
                        min="2"
                        value={holeOffsetMm}
                        onChange={(e) => setHoleOffsetMm(e.target.value)}
                        className="h-7 text-xs"
                      />
                    </div>
                  </div>
                )}

                {/* Crease / Bigovka */}
                <div className="flex items-center justify-between pt-1">
                  <Label className="text-xs font-medium">
                    Bigovka / Bukish chizig'i (/Separation /Crease)
                  </Label>
                  <Switch
                    checked={creaseEnabled}
                    onCheckedChange={setCreaseEnabled}
                  />
                </div>
                {creaseEnabled && (
                  <Select
                    value={creaseAxis}
                    onValueChange={(v) =>
                      v && setCreaseAxis(v as "horizontal" | "vertical")
                    }
                  >
                    <SelectTrigger className="h-7 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="horizontal">
                        Gorizontal o'rta chiziq
                      </SelectItem>
                      <SelectItem value="vertical">
                        Vertikal o'rta chiziq
                      </SelectItem>
                    </SelectContent>
                  </Select>
                )}

                <Separator />

                <div className="flex items-center justify-between">
                  <Label className="text-[11px]">
                    CutContour ni dizayn ustiga ham qo'yish (plotter uchun)
                  </Label>
                  <Switch
                    checked={includeCutOnDesign}
                    onCheckedChange={setIncludeCutOnDesign}
                  />
                </div>
                <div className="flex items-center justify-between">
                  <Label className="text-[11px]">
                    Alohida Pichoq (dieline.pdf) chiqarish (Varaq Montajiga)
                  </Label>
                  <Switch
                    checked={exportSeparateDieline}
                    onCheckedChange={setExportSeparateDieline}
                  />
                </div>
              </div>

              <Button
                className="w-full"
                disabled={running}
                onClick={() => void handleRun()}
              >
                {running ? <Loader2 className="animate-spin" /> : <Sparkles />}
                <span>Bleed & Pichoq Yaratish</span>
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
                Tayyor! {result.items_count} ta dizayn (Trim: {result.trim_w_mm}×
                {result.trim_h_mm} mm
                {result.dieline_files.length > 0 ? " + Pichoq PDF" : ""})
              </span>
            </CardTitle>
            <CardAction className="flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={() =>
                  onSendToPrintImp({
                    job_id: result.job_id,
                    front_filenames:
                      result.design_files.length > 0
                        ? result.design_files
                        : [result.primary_file],
                    dieline_filename: result.primary_dieline_file ?? null,
                    trim_w_mm: result.trim_w_mm,
                    trim_h_mm: result.trim_h_mm,
                    source_label: `Bleed & Pichoq (${result.trim_w_mm}×${result.trim_h_mm} mm${result.primary_dieline_file ? " + Dieline" : ""})`,
                  })
                }
              >
                <LayoutGrid />
                <span>Varaq Montajiga (Dizayn + Pichoq) →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToProof({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `Bleed & Pichoq (${result.trim_w_mm}×${result.trim_h_mm} mm)`,
                  })
                }
              >
                <FileCheck2 />
                <span>Tasdiqlashga →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToPdfPrep({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `Bleed & Pichoq`,
                    initial_mode: "fix",
                  })
                }
              >
                <Wrench />
                <span>PDF Ustasiga →</span>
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
                title="Yuklangan fayllar, sozlamalar va natijani tozalab, qaytadan boshlash"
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
                    variant={
                      f.role === "combined" || f.role === "design"
                        ? "default"
                        : "outline"
                    }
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
