import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  Barcode,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Crop,
  Crosshair,
  Cylinder,
  Download,
  Expand,
  Eye,
  FileCheck2,
  FileSpreadsheet,
  FileUp,
  Hash,
  Layers,
  LayoutGrid,
  Loader2,
  Palette,
  Plus,
  QrCode,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
  Type,
  Upload,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
import { useTelegram } from "@/components/TelegramContext"
import { TelegramNotifyToggle } from "@/components/TelegramControls"
import { VdpCanvasEditor } from "@/components/VdpCanvasEditor"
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
  type ColorStudioHandoff,
  type FolderHandoff,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type ResizerHandoff,
  type VdpCoverMode,
  type VdpFieldSpec,
  type VdpFieldType,
  type VdpFontItem,
  type VdpHandoff,
  type VdpInspectTemplateResponse,
  type VdpParseDataResponse,
  type VdpPreviewRowResponse,
  type VdpRunResponse,
} from "@/lib/api"

interface VdpTabProps {
  handoff: VdpHandoff | null
  onClearHandoff: () => void
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
  onSendToResizer: (handoff: ResizerHandoff) => void
  onSendToFolder: (handoff: FolderHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
  onSendToColorStudio: (handoff: ColorStudioHandoff) => void
  onSendToBleed: (handoff: BleedDielineHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
}

const DEFAULT_COLUMNS = ["SIZE", "ART", "EAN13", "QTY"]
const DEFAULT_ROWS: Record<string, string>[] = [
  { SIZE: "S", ART: "ART-001", EAN13: "4620544686957", QTY: "1" },
  { SIZE: "M", ART: "ART-001", EAN13: "4620544686964", QTY: "2" },
  { SIZE: "L", ART: "ART-001", EAN13: "4620544686971", QTY: "2" },
  { SIZE: "XL", ART: "ART-001", EAN13: "4620544686988", QTY: "1" },
]

const VDP_PRESETS_STORAGE_KEY = "printgoo_vdp_field_presets_v1"

interface VdpSavedPreset {
  id: string
  name: string
  widthMm: number
  heightMm: number
  fields: VdpFieldSpec[]
  columns: string[]
}

function loadSavedVdpPresets(): VdpSavedPreset[] {
  try {
    const raw = window.localStorage.getItem(VDP_PRESETS_STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

const DEFAULT_VDP_SETTINGS = {
  drawMode: false,
  drawType: "text" as VdpFieldType,
  outputMode: "unique" as "unique" | "repeat_by_qty",
  qtyColumn: "QTY",
  nameColumn: "SIZE",
  convertToCurves: false,
}

function makeDefaultField(
  id: string,
  fieldType: VdpFieldType,
  rectMm: [number, number, number, number],
  existingCols: string[]
): VdpFieldSpec {
  const defaultCol =
    fieldType === "ean13"
      ? existingCols.find((c) => c.toUpperCase().includes("EAN")) || "EAN13"
      : fieldType === "qr"
        ? existingCols.find((c) => c.toUpperCase().includes("QR")) || "QR"
        : fieldType === "datamatrix"
          ? existingCols.find((c) => c.toUpperCase().includes("DM")) || "DM"
          : fieldType === "code128"
            ? existingCols.find((c) => c.toUpperCase().includes("ART")) ||
              "CODE128"
            : fieldType === "counter"
              ? "SEQ"
              : existingCols[0] || "SIZE"

  return {
    id,
    name: defaultCol,
    field_type: fieldType,
    column: defaultCol,
    template_str: "",
    rect_mm: rectMm,
    cover_existing: true,
    cover_mode: "auto",
    cover_color_hex: "#FFFFFF",
    font_name: "arial",
    font_size_pt: 9.0,
    auto_shrink: true,
    align: "center",
    valign: "middle",
    color_hex: "#000000",
    rotation: 0,
    show_barcode_text: true,
    bwr_pt: 0.08,
    counter_start: 1,
    counter_step: 1,
    counter_pad: 4,
    counter_prefix: "#",
    counter_suffix: "",
  }
}

export function VdpTab({
  handoff,
  onClearHandoff,
  onSendToLabelImp,
  onSendToPrintImp,
  onSendToResizer,
  onSendToFolder,
  onSendToPdfPrep,
  onSendToColorStudio,
  onSendToBleed,
  onSendToProof,
}: VdpTabProps) {
  const pageTopRef = useRef<HTMLDivElement | null>(null)
  const pdfInputRef = useRef<HTMLInputElement | null>(null)
  const dataInputRef = useRef<HTMLInputElement | null>(null)
  const fontInputRef = useRef<HTMLInputElement | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const previewAbortRef = useRef<AbortController | null>(null)
  const runAbortRef = useRef<AbortController | null>(null)
  const telegram = useTelegram()
  const [notifyTelegram, setNotifyTelegram] = useState(false)
  const reqSeqRef = useRef(0)
  const corel = useCorelSettings()

  const [template, setTemplate] = useState<VdpInspectTemplateResponse | null>(
    null
  )
  const [tplLoading, setTplLoading] = useState(false)
  const [fonts, setFonts] = useState<VdpFontItem[]>([])

  // Fields & Canvas Editor state
  const [fields, setFields] = useState<VdpFieldSpec[]>([])
  const [selectedFieldId, setSelectedFieldId] = useState<string | null>(null)
  const [drawMode, setDrawMode] = useState<boolean>(DEFAULT_VDP_SETTINGS.drawMode)
  const [drawType, setDrawType] = useState<VdpFieldType>(
    DEFAULT_VDP_SETTINGS.drawType
  )
  const [savedPresets, setSavedPresets] = useState<VdpSavedPreset[]>(() =>
    loadSavedVdpPresets()
  )

  // Tabular Data state
  const [columns, setColumns] = useState<string[]>(() => [...DEFAULT_COLUMNS])
  const [rows, setRows] = useState<Record<string, string>[]>(() =>
    DEFAULT_ROWS.map((r) => ({ ...r }))
  )
  const [activeRowIdx, setActiveRowIdx] = useState<number>(0)

  // Live Server Preview
  const [serverPreviewUrl, setServerPreviewUrl] = useState<string | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)

  // Run options
  const [outputMode, setOutputMode] = useState<"unique" | "repeat_by_qty">(
    DEFAULT_VDP_SETTINGS.outputMode
  )
  const [qtyColumn, setQtyColumn] = useState<string>(
    DEFAULT_VDP_SETTINGS.qtyColumn
  )
  const [nameColumn, setNameColumn] = useState<string>(
    DEFAULT_VDP_SETTINGS.nameColumn
  )
  const [convertToCurves, setConvertToCurves] = useState<boolean>(
    DEFAULT_VDP_SETTINGS.convertToCurves
  )

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<VdpRunResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const hasTableChanges = useMemo(() => {
    if (
      columns.length !== DEFAULT_COLUMNS.length ||
      columns.some((c, i) => c !== DEFAULT_COLUMNS[i])
    ) {
      return true
    }
    if (rows.length !== DEFAULT_ROWS.length) return true
    return rows.some((r, i) =>
      DEFAULT_COLUMNS.some((c) => (r[c] ?? "") !== (DEFAULT_ROWS[i][c] ?? ""))
    )
  }, [columns, rows])

  const canReset = Boolean(
    handoff ||
      template ||
      tplLoading ||
      fields.length > 0 ||
      drawMode !== DEFAULT_VDP_SETTINGS.drawMode ||
      drawType !== DEFAULT_VDP_SETTINGS.drawType ||
      hasTableChanges ||
      serverPreviewUrl ||
      previewLoading ||
      outputMode !== DEFAULT_VDP_SETTINGS.outputMode ||
      qtyColumn !== DEFAULT_VDP_SETTINGS.qtyColumn ||
      nameColumn !== DEFAULT_VDP_SETTINGS.nameColumn ||
      convertToCurves !== DEFAULT_VDP_SETTINGS.convertToCurves ||
      running ||
      result ||
      error
  )

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1
      inspectAbortRef.current?.abort()
      previewAbortRef.current?.abort()
      runAbortRef.current?.abort()
    }
  }, [])

  const handleResetAll = (options?: { scrollToTop?: boolean }) => {
    reqSeqRef.current += 1
    inspectAbortRef.current?.abort()
    inspectAbortRef.current = null
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    runAbortRef.current?.abort()
    runAbortRef.current = null

    if (handoff) {
      onClearHandoff()
    }
    if (pdfInputRef.current) pdfInputRef.current.value = ""
    if (dataInputRef.current) dataInputRef.current.value = ""
    if (fontInputRef.current) fontInputRef.current.value = ""

    setTemplate(null)
    setTplLoading(false)
    setFonts([])
    setFields([])
    setSelectedFieldId(null)
    setDrawMode(DEFAULT_VDP_SETTINGS.drawMode)
    setDrawType(DEFAULT_VDP_SETTINGS.drawType)
    setColumns([...DEFAULT_COLUMNS])
    setRows(DEFAULT_ROWS.map((r) => ({ ...r })))
    setActiveRowIdx(0)
    setServerPreviewUrl(null)
    setPreviewLoading(false)
    setOutputMode(DEFAULT_VDP_SETTINGS.outputMode)
    setQtyColumn(DEFAULT_VDP_SETTINGS.qtyColumn)
    setNameColumn(DEFAULT_VDP_SETTINGS.nameColumn)
    setConvertToCurves(DEFAULT_VDP_SETTINGS.convertToCurves)
    setRunning(false)
    setResult(null)
    setError(null)

    toast.success("VDP utiliti tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  const inspectTemplate = useCallback(
    async (opts: { file?: File; handoffData?: VdpHandoff }) => {
      const seq = ++reqSeqRef.current
      inspectAbortRef.current?.abort()
      const controller = new AbortController()
      inspectAbortRef.current = controller

      setTplLoading(true)
      setError(null)
      setResult(null)
      setServerPreviewUrl(null)
      try {
        const fd = new FormData()
        if (opts.handoffData) {
          fd.append("from_job_id", opts.handoffData.job_id)
          fd.append("from_filename", opts.handoffData.filename)
        } else if (opts.file) {
          fd.append("file", opts.file)
        }
        const data = await apiJson<VdpInspectTemplateResponse>(
          "/api/vdp/inspect-template",
          { method: "POST", body: fd, signal: controller.signal }
        )
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        setTemplate(data)
        setFonts(data.fonts)
        setFields(data.detected_fields)
        setSelectedFieldId(data.detected_fields[0]?.id ?? null)

        if (data.detected_fields.length > 0) {
          const detectedCols = Array.from(
            new Set(data.detected_fields.map((f) => f.column || f.name))
          )
          const mergedCols = Array.from(new Set([...detectedCols, "QTY"]))
          setColumns(mergedCols)
          setRows((prev) =>
            prev.map((r) => {
              const copy: Record<string, string> = {}
              for (const c of mergedCols) copy[c] = r[c] ?? ""
              return copy
            })
          )
          toast.success(
            `Shablon yuklandi — ${data.detected_fields.length} ta {{TAG}} maydon avtomatik aniqlandi!`
          )
        } else {
          toast.success(
            `Shablon yuklandi (${data.width_mm}×${data.height_mm} mm). Endi preview ustida zona chizing!`
          )
        }
      } catch (e) {
        if (
          reqSeqRef.current !== seq ||
          controller.signal.aborted ||
          (e instanceof DOMException && e.name === "AbortError")
        ) {
          return
        }
        const msg = e instanceof Error ? e.message : "Shablon yuklashda xatolik"
        setError(msg)
        toast.error(msg)
      } finally {
        if (reqSeqRef.current === seq) {
          setTplLoading(false)
        }
      }
    },
    []
  )

  useEffect(() => {
    if (!handoff) return
    const timer = window.setTimeout(() => {
      void inspectTemplate({ handoffData: handoff })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [handoff, inspectTemplate])

  const selectedField = useMemo(
    () => fields.find((f) => f.id === selectedFieldId) ?? null,
    [fields, selectedFieldId]
  )

  const activeRow = rows[activeRowIdx] ?? rows[0] ?? {}

  const persistPresets = (next: VdpSavedPreset[]) => {
    setSavedPresets(next)
    try {
      window.localStorage.setItem(VDP_PRESETS_STORAGE_KEY, JSON.stringify(next))
    } catch {
      // ignore storage quota errors
    }
  }

  const handleSavePreset = () => {
    if (!template || fields.length === 0) {
      toast.error("Saqlash uchun kamida bitta maydon belgilang")
      return
    }
    const defaultName = `${template.filename.replace(/\.pdf$/i, "")} (${template.width_mm}×${template.height_mm})`
    const input = window.prompt("Shablon (preset) nomini kiriting:", defaultName)
    const name = input?.trim()
    if (!name) return
    const nextItem: VdpSavedPreset = {
      id: `vdp_preset_${Date.now()}`,
      name,
      widthMm: template.width_mm,
      heightMm: template.height_mm,
      fields: fields.map((f) => ({ ...f, rect_mm: [...f.rect_mm] as [number, number, number, number] })),
      columns: [...columns],
    }
    const filtered = savedPresets.filter((p) => p.name !== name)
    persistPresets([nextItem, ...filtered].slice(0, 20))
    toast.success(`"${name}" VDP shabloni saqlandi`)
  }

  const handleApplyPreset = (preset: VdpSavedPreset) => {
    const clonedFields = preset.fields.map((f, idx) => ({
      ...f,
      id: `preset_f_${Date.now()}_${idx}`,
      rect_mm: [...f.rect_mm] as [number, number, number, number],
    }))
    setFields(clonedFields)
    setSelectedFieldId(clonedFields[0]?.id ?? null)
    setServerPreviewUrl(null)
    if (preset.columns.length > 0) {
      const mergedCols = Array.from(new Set([...columns, ...preset.columns]))
      setColumns(mergedCols)
      setRows((prev) =>
        prev.map((r) => {
          const copy: Record<string, string> = { ...r }
          for (const c of mergedCols) {
            if (!(c in copy)) copy[c] = ""
          }
          return copy
        })
      )
    }
    toast.success(`"${preset.name}" (${clonedFields.length} maydon) qo'llandi`)
  }

  const handleDeletePreset = (id: string) => {
    persistPresets(savedPresets.filter((p) => p.id !== id))
    toast.success("Shablon o'chirildi")
  }

  const updateSelectedField = (patch: Partial<VdpFieldSpec>) => {
    if (!selectedFieldId) return
    setServerPreviewUrl(null)
    setFields((prev) =>
      prev.map((f) => (f.id === selectedFieldId ? { ...f, ...patch } : f))
    )
  }

  const handleUploadDataFile = async (file: File) => {
    try {
      const fd = new FormData()
      fd.append("file", file)
      const parsed = await apiJson<VdpParseDataResponse>(
        "/api/vdp/parse-data",
        { method: "POST", body: fd }
      )
      setColumns(parsed.columns)
      setRows(parsed.rows.length > 0 ? parsed.rows : [{}])
      setActiveRowIdx(0)
      setServerPreviewUrl(null)
      const qCol = parsed.columns.find((c) =>
        ["qty", "soni", "count"].includes(c.toLowerCase())
      )
      if (qCol) setQtyColumn(qCol)
      const nCol = parsed.columns.find((c) =>
        ["size", "razmer", "art", "artikul"].includes(c.toLowerCase())
      )
      if (nCol) setNameColumn(nCol)
      toast.success(
        `${parsed.row_count} ta qator va ${parsed.columns.length} ta ustun yuklandi`
      )
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Excel/CSV o'qishda xatolik")
    }
  }

  const handleDownloadSampleXlsx = async () => {
    try {
      const colsToExport = Array.from(
        new Set([
          ...fields.map((f) => f.column || f.name).filter(Boolean),
          ...columns,
        ])
      )
      const res = await fetch("/api/vdp/export-sample-xlsx", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          columns: colsToExport.length > 0 ? colsToExport : DEFAULT_COLUMNS,
        }),
      })
      if (!res.ok) throw new Error("Shablon Excel yaratishda xatolik")
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = "printgoo_vdp_shablon.xlsx"
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Xatolik")
    }
  }

  const handleUploadCustomFont = async (file: File) => {
    try {
      const fd = new FormData()
      fd.append("file", file)
      const res = await apiJson<{
        uploaded: string
        key: string
        fonts: VdpFontItem[]
      }>("/api/vdp/fonts/upload", { method: "POST", body: fd })
      setFonts(res.fonts)
      if (selectedFieldId) updateSelectedField({ font_name: res.key })
      toast.success(`Shrift yuklandi: ${res.uploaded}`)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Shrift yuklashda xatolik")
    }
  }

  const handleQuickSizeRows = () => {
    const sizeCol =
      columns.find((c) =>
        ["size", "razmer"].includes(c.toLowerCase())
      ) ?? columns[0]
    if (!sizeCol) return
    const baseRow = rows[0] ?? {}
    const sizes = ["XS", "S", "M", "L", "XL", "XXL"]
    const nextRows = sizes.map((sz) => ({ ...baseRow, [sizeCol]: sz }))
    setRows(nextRows)
    setActiveRowIdx(0)
    setServerPreviewUrl(null)
    toast.success("XS–XXL (6 ta razmer qatori) yaratildi")
  }

  const handleServerPreview = async () => {
    if (!template || fields.length === 0) {
      toast.error("Avval kamida bitta maydon belgilang")
      return
    }
    const seq = reqSeqRef.current
    previewAbortRef.current?.abort()
    const controller = new AbortController()
    previewAbortRef.current = controller
    setPreviewLoading(true)
    try {
      const res = await apiJson<VdpPreviewRowResponse>("/api/vdp/preview-row", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: template.source_job_id,
          fields,
          row: activeRow,
          row_index: activeRowIdx,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setServerPreviewUrl(res.preview_data_url)
      if (res.warnings.length > 0) {
        toast.warning(res.warnings[0])
      } else {
        toast.success(`${activeRowIdx + 1}-qator haqiqiy PDF ko'rinishi yuklandi`)
      }
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      toast.error(e instanceof Error ? e.message : "Preview xatoligi")
    } finally {
      if (reqSeqRef.current === seq) {
        setPreviewLoading(false)
      }
    }
  }

  const handleRunVdp = async () => {
    if (!template || fields.length === 0 || rows.length === 0) return
    const seq = ++reqSeqRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    setError(null)
    try {
      const res = await apiJson<VdpRunResponse>("/api/vdp/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: template.source_job_id,
          fields,
          rows,
          output_mode: outputMode,
          qty_column: qtyColumn || null,
          name_column: nameColumn || null,
          convert_to_curves: convertToCurves,
          notify_telegram_chat_id:
            notifyTelegram && telegram.selectedChatId
              ? telegram.selectedChatId
              : null,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setResult(res)
      toast.success(
        notifyTelegram && telegram.selectedRecipient
          ? `${res.rows_count} ta qator (${res.total_pages} bet) yaratildi va ${telegram.selectedRecipient.name} Telegram'iga yuborildi!`
          : `${res.rows_count} ta qator (${res.total_pages} bet) 100% vektor PDF generatsiya qilindi!`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg = e instanceof Error ? e.message : "VDP generatsiyasida xatolik"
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
      {/* Header & Template Upload */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Barcode className="size-4 text-primary" />
                <span>
                  Razmer & Shtrixkod Generatori (Universal VDP — Excel → PDF)
                </span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                Istalgan birka, stiker yoki etiketka PDF shablonini Excel/CSV
                bilan ommaviy ko'paytiradi — vizual zona belgilash (redact +
                replace), <code>{"{{TAG}}"}</code> aniqlash va 100% vektor
                EAN-13 / EAN-8 / Code128 / QR / DataMatrix (Asl Belgisi).
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={pdfInputRef}
                type="file"
                accept=".pdf"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) {
                    onClearHandoff()
                    void inspectTemplate({ file: f })
                  }
                  e.target.value = ""
                }}
              />
              <Button
                variant="outline"
                size="sm"
                disabled={tplLoading}
                onClick={() => pdfInputRef.current?.click()}
              >
                {tplLoading ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <Upload />
                )}
                <span>Shablon PDF yuklash</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canReset}
                onClick={() => handleResetAll()}
                title="Shablon, maydonlar, jadval, sozlamalar va natijani tozalab, hammasini qaytadan boshlash"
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
                  Uzatilgan shablon:{" "}
                  <strong>{handoff.source_label || handoff.filename}</strong>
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

        {!template && !tplLoading && (
          <CardContent>
            <div
              onClick={() => pdfInputRef.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                const f = Array.from(e.dataTransfer.files).find((x) =>
                  x.name.toLowerCase().endsWith(".pdf")
                )
                if (f) {
                  onClearHandoff()
                  void inspectTemplate({ file: f })
                }
              }}
              className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-muted-foreground/25 bg-muted/20 px-6 py-12 text-center transition-colors hover:border-primary/50 hover:bg-muted/40"
            >
              <FileUp className="size-9 text-muted-foreground" />
              <div className="text-sm font-medium">
                Asosiy etiketka yoki birka PDF shablonini shu yerga tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                PDF ichida <code>{"{{SIZE}}"}</code> /{" "}
                <code>{"{{EAN13}}"}</code> bo'lsa avtomatik topiladi, bo'lmasa
                preview ustida sichqoncha bilan eski razmer/shtrixkod joyini
                belgilaysiz.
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

      {/* 3-Column VDP Workspace */}
      {template && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left Column: Excel/CSV Data & Inline Table */}
          <Card className="xl:col-span-4">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-1.5 text-sm">
                  <FileSpreadsheet className="size-4 text-primary" />
                  <span>Ma'lumotlar ({rows.length} qator)</span>
                </CardTitle>
                <div className="flex flex-wrap gap-1">
                  <input
                    ref={dataInputRef}
                    type="file"
                    accept=".xlsx,.xlsm,.csv,.tsv,.txt"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0]
                      if (f) void handleUploadDataFile(f)
                      e.target.value = ""
                    }}
                  />
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => dataInputRef.current?.click()}
                  >
                    <Upload className="size-3" />
                    <span>Excel / CSV</span>
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => void handleDownloadSampleXlsx()}
                  >
                    <Download className="size-3" />
                    <span>Shablon</span>
                  </Button>
                </div>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1">
                <Button
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={handleQuickSizeRows}
                >
                  XS–XXL (6 qator)
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => {
                    const empty: Record<string, string> = {}
                    for (const c of columns) empty[c] = ""
                    setRows((prev) => [...prev, empty])
                  }}
                >
                  <Plus className="size-3" />
                  <span>Qator</span>
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={() => {
                    const name = window.prompt(
                      "Yangi ustun nomi (masalan: PRICE, QR, DM):"
                    )
                    const clean = name?.trim()
                    if (!clean || columns.includes(clean)) return
                    setColumns((prev) => [...prev, clean])
                    setRows((prev) => prev.map((r) => ({ ...r, [clean]: "" })))
                  }}
                >
                  <Plus className="size-3" />
                  <span>Ustun</span>
                </Button>
              </div>
            </CardHeader>

            <CardContent className="space-y-3">
              <div className="max-h-[420px] overflow-auto rounded-md border">
                <table className="w-full border-collapse text-xs">
                  <thead className="sticky top-0 z-10 bg-muted">
                    <tr>
                      <th className="w-7 border-b px-1.5 py-1.5 text-left text-[10px]">
                        #
                      </th>
                      {columns.map((col) => (
                        <th
                          key={col}
                          className="min-w-[78px] border-b px-1.5 py-1.5 text-left text-[10px] font-semibold"
                        >
                          {col}
                        </th>
                      ))}
                      <th className="w-7 border-b" />
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, rIdx) => (
                      <tr
                        key={rIdx}
                        onClick={() => {
                          setActiveRowIdx(rIdx)
                          setServerPreviewUrl(null)
                        }}
                        className={`cursor-pointer border-b last:border-0 ${
                          rIdx === activeRowIdx
                            ? "bg-primary/10"
                            : "hover:bg-muted/40"
                        }`}
                      >
                        <td className="px-1.5 py-1 text-[10px] text-muted-foreground tabular-nums">
                          {rIdx + 1}
                        </td>
                        {columns.map((col) => (
                          <td key={col} className="p-0.5">
                            <input
                              type="text"
                              value={row[col] ?? ""}
                              onChange={(e) => {
                                const val = e.target.value
                                setServerPreviewUrl(null)
                                setRows((prev) =>
                                  prev.map((r, i) =>
                                    i === rIdx ? { ...r, [col]: val } : r
                                  )
                                )
                              }}
                              className="w-full rounded bg-transparent px-1.5 py-0.5 text-xs focus:bg-background focus:ring-1 focus:ring-primary focus:outline-none"
                            />
                          </td>
                        ))}
                        <td className="px-1 text-right">
                          {rows.length > 1 && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                setRows((prev) =>
                                  prev.filter((_, i) => i !== rIdx)
                                )
                                setActiveRowIdx((prev) =>
                                  Math.max(0, Math.min(prev, rows.length - 2))
                                )
                              }}
                              className="text-muted-foreground hover:text-destructive"
                            >
                              <Trash2 className="size-3" />
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <Separator />

              {/* Batch Run Controls */}
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1">
                    <Label className="text-[11px]">Chiqish rejimi</Label>
                    <Select
                      value={outputMode}
                      onValueChange={(v) =>
                        v && setOutputMode(v as "unique" | "repeat_by_qty")
                      }
                    >
                      <SelectTrigger className="h-7 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="unique">
                          Har qatordan 1 bet (Montajga)
                        </SelectItem>
                        <SelectItem value="repeat_by_qty">
                          Soni (QTY) bo'yicha takrorlash
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1">
                    <Label className="text-[11px]">Fayl nomi ustuni</Label>
                    <Select
                      value={nameColumn}
                      onValueChange={(v) => v && setNameColumn(v)}
                    >
                      <SelectTrigger className="h-7 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {columns.map((c) => (
                          <SelectItem key={c} value={c}>
                            {c}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {outputMode === "repeat_by_qty" && (
                  <div className="space-y-1">
                    <Label className="text-[11px]">Soni (QTY) ustuni</Label>
                    <Select
                      value={qtyColumn}
                      onValueChange={(v) => v && setQtyColumn(v)}
                    >
                      <SelectTrigger className="h-7 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {columns.map((c) => (
                          <SelectItem key={c} value={c}>
                            {c}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}

                <div className="flex items-center justify-between rounded-md border px-2.5 py-2">
                  <Label className="text-xs">
                    Shriftlarni krivoyga o'girish (CorelDRAW uchun)
                  </Label>
                  <Switch
                    checked={convertToCurves}
                    disabled={!template.ghostscript.available}
                    onCheckedChange={setConvertToCurves}
                  />
                </div>

                <TelegramNotifyToggle
                  id="vdp-notify-tg"
                  compact
                  checked={notifyTelegram}
                  onCheckedChange={setNotifyTelegram}
                />

                <Button
                  className="w-full"
                  disabled={
                    running || fields.length === 0 || rows.length === 0
                  }
                  onClick={() => void handleRunVdp()}
                >
                  {running ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <Sparkles />
                  )}
                  <span>{rows.length} ta Qatorni Generatsiya Qilish</span>
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* Center Column: Interactive 1:1 Template Canvas */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-sm">
                    Shablon Maydonlari ({template.width_mm}×{template.height_mm}{" "}
                    mm)
                  </CardTitle>
                  <CardDescription className="text-[11px]">
                    {drawMode
                      ? `Chizish rejimi faol (${drawType.toUpperCase()}): shablon ustida to'rtburchak torting`
                      : "Zonani bosib tanlang, suring yoki pastki-o'ng burchagidan cho'zing"}
                  </CardDescription>
                </div>

                <div className="flex items-center gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 w-7 p-0"
                    disabled={activeRowIdx <= 0}
                    onClick={() => {
                      setActiveRowIdx((i) => Math.max(0, i - 1))
                      setServerPreviewUrl(null)
                    }}
                  >
                    <ChevronLeft className="size-3.5" />
                  </Button>
                  <span className="px-1.5 text-xs font-medium tabular-nums">
                    {activeRowIdx + 1} / {rows.length}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 w-7 p-0"
                    disabled={activeRowIdx >= rows.length - 1}
                    onClick={() => {
                      setActiveRowIdx((i) => Math.min(rows.length - 1, i + 1))
                      setServerPreviewUrl(null)
                    }}
                  >
                    <ChevronRight className="size-3.5" />
                  </Button>
                  <Button
                    variant={serverPreviewUrl ? "default" : "secondary"}
                    size="sm"
                    className="h-7 px-2 text-xs"
                    disabled={previewLoading}
                    onClick={() => {
                      if (serverPreviewUrl) {
                        setServerPreviewUrl(null)
                      } else {
                        void handleServerPreview()
                      }
                    }}
                  >
                    {previewLoading ? (
                      <Loader2 className="size-3.5 animate-spin" />
                    ) : (
                      <Eye className="size-3.5" />
                    )}
                    <span>
                      {serverPreviewUrl ? "Tahrirga qaytish" : "Haqiqiy PDF"}
                    </span>
                  </Button>
                </div>
              </div>

              {/* Draw Tool Palette */}
              <div className="mt-2 flex flex-wrap items-center gap-1">
                {(
                  [
                    { t: "text", label: "Matn", icon: Type },
                    { t: "ean13", label: "EAN-13", icon: Barcode },
                    { t: "code128", label: "Code128", icon: Barcode },
                    { t: "qr", label: "QR", icon: QrCode },
                    { t: "datamatrix", label: "DataMatrix", icon: QrCode },
                    { t: "counter", label: "Raqam", icon: Hash },
                  ] as Array<{
                    t: VdpFieldType
                    label: string
                    icon: typeof Type
                  }>
                ).map(({ t, label, icon: Icon }) => {
                  const active = drawMode && drawType === t
                  return (
                    <Button
                      key={t}
                      variant={active ? "default" : "outline"}
                      size="sm"
                      className="h-7 px-2 text-[11px]"
                      onClick={() => {
                        setServerPreviewUrl(null)
                        if (active) {
                          setDrawMode(false)
                        } else {
                          setDrawType(t)
                          setDrawMode(true)
                        }
                      }}
                    >
                      <Icon className="size-3" />
                      <span>+ {label}</span>
                    </Button>
                  )
                })}
                {drawMode && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-[11px]"
                    onClick={() => setDrawMode(false)}
                  >
                    <Crosshair className="size-3" />
                    <span>Bekor</span>
                  </Button>
                )}
              </div>
            </CardHeader>

            <CardContent>
              <VdpCanvasEditor
                imageUrl={jobFileUrl(
                  template.source_job_id,
                  template.preview_file,
                  true
                )}
                widthMm={template.width_mm}
                heightMm={template.height_mm}
                fields={fields}
                selectedFieldId={selectedFieldId}
                drawMode={drawMode}
                drawType={drawType}
                activeRow={activeRow}
                activeRowIndex={activeRowIdx}
                serverPreviewUrl={serverPreviewUrl}
                onSelectField={setSelectedFieldId}
                onCreateField={(rectMm) => {
                  const id = `f_${Date.now()}`
                  const nf = makeDefaultField(id, drawType, rectMm, columns)
                  setFields((prev) => [...prev, nf])
                  setSelectedFieldId(id)
                  setDrawMode(false)
                  setServerPreviewUrl(null)
                }}
                onUpdateFieldRect={(id, rectMm) => {
                  setServerPreviewUrl(null)
                  setFields((prev) =>
                    prev.map((f) => (f.id === id ? { ...f, rect_mm: rectMm } : f))
                  )
                }}
              />
            </CardContent>
          </Card>

          {/* Right Column: Field List & Selected Field Properties */}
          <Card className="xl:col-span-3">
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  Maydonlar ({fields.length})
                </CardTitle>
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  disabled={fields.length === 0}
                  onClick={handleSavePreset}
                  title="Joriy maydon koordinatalari va sozlamalarini keyingi buyurtmalar uchun shablon sifatida saqlash"
                >
                  <Save className="size-3" />
                  <span>Saqlash</span>
                </Button>
              </div>
              {savedPresets.length > 0 && (
                <div className="mt-2 space-y-1">
                  <div className="text-[10px] font-medium text-muted-foreground">
                    Saqlangan shablonlar:
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {savedPresets.map((p) => {
                      const sizeMatches =
                        Math.abs(p.widthMm - template.width_mm) <= 1.5 &&
                        Math.abs(p.heightMm - template.height_mm) <= 1.5
                      return (
                        <div
                          key={p.id}
                          className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] ${
                            sizeMatches
                              ? "border-emerald-500/50 bg-emerald-500/10"
                              : "bg-muted/30"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => handleApplyPreset(p)}
                            title={`${p.name} (${p.widthMm}×${p.heightMm} mm · ${p.fields.length} maydon) ni qo'llash`}
                            className="max-w-[130px] truncate font-medium hover:text-primary"
                          >
                            {p.name}
                          </button>
                          <button
                            type="button"
                            onClick={() => handleDeletePreset(p.id)}
                            title="Shablonni o'chirish"
                            className="text-muted-foreground hover:text-destructive"
                          >
                            <X className="size-2.5" />
                          </button>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </CardHeader>
            <CardContent className="space-y-3">
              {/* Field list pills */}
              <div className="flex flex-wrap gap-1.5">
                {fields.map((f) => (
                  <div
                    key={f.id}
                    onClick={() => setSelectedFieldId(f.id)}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-1 text-xs ${
                      f.id === selectedFieldId
                        ? "border-primary bg-primary/10 font-semibold"
                        : "hover:bg-muted/50"
                    }`}
                  >
                    <span>{f.name}</span>
                    <Badge variant="outline" className="px-1 py-0 text-[9px]">
                      {f.field_type}
                    </Badge>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setFields((prev) => prev.filter((x) => x.id !== f.id))
                        if (selectedFieldId === f.id) setSelectedFieldId(null)
                        setServerPreviewUrl(null)
                      }}
                      className="text-muted-foreground hover:text-destructive"
                    >
                      <X className="size-3" />
                    </button>
                  </div>
                ))}
                {fields.length === 0 && (
                  <p className="text-xs text-muted-foreground">
                    Yuqoridagi tugmalardan (<code>+ Matn</code>,{" "}
                    <code>+ EAN-13</code>, <code>+ QR</code>,{" "}
                    <code>+ DataMatrix</code>) birini tanlab shablon ustida zona
                    chizing.
                  </p>
                )}
              </div>

              {selectedField && (
                <>
                  <Separator />
                  <div className="space-y-2.5 text-xs">
                    <div className="grid grid-cols-2 gap-2">
                      <div className="space-y-1">
                        <Label className="text-[11px]">Maydon nomi</Label>
                        <Input
                          value={selectedField.name}
                          onChange={(e) =>
                            updateSelectedField({ name: e.target.value })
                          }
                          className="h-7 text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <Label className="text-[11px]">Turi</Label>
                        <Select
                          value={selectedField.field_type}
                          onValueChange={(v) =>
                            v &&
                            updateSelectedField({
                              field_type: v as VdpFieldType,
                            })
                          }
                        >
                          <SelectTrigger className="h-7 text-xs">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="text">Matn</SelectItem>
                            <SelectItem value="ean13">EAN-13</SelectItem>
                            <SelectItem value="ean8">EAN-8</SelectItem>
                            <SelectItem value="code128">Code128</SelectItem>
                            <SelectItem value="qr">QR Kod</SelectItem>
                            <SelectItem value="datamatrix">
                              DataMatrix (Asl Belgisi)
                            </SelectItem>
                            <SelectItem value="counter">
                              Raqamlash (Counter)
                            </SelectItem>
                          </SelectContent>
                        </Select>
                      </div>
                    </div>

                    {selectedField.field_type !== "counter" ? (
                      <>
                        <div className="space-y-1">
                          <Label className="text-[11px]">
                            Excel / CSV ustuni
                          </Label>
                          <Select
                            value={selectedField.column}
                            onValueChange={(v) =>
                              v && updateSelectedField({ column: v, name: v })
                            }
                          >
                            <SelectTrigger className="h-7 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {columns.map((c) => (
                                <SelectItem key={c} value={c}>
                                  {c}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>

                        <div className="space-y-1">
                          <Label className="text-[11px]">
                            Formula (ixtiyoriy, masalan: {"{ART} — {SIZE}"})
                          </Label>
                          <Input
                            placeholder="Bo'sh qoldirilsa ustun qiymati olinadi"
                            value={selectedField.template_str}
                            onChange={(e) =>
                              updateSelectedField({
                                template_str: e.target.value,
                              })
                            }
                            className="h-7 text-xs"
                          />
                        </div>
                      </>
                    ) : (
                      <div className="grid grid-cols-3 gap-1.5">
                        <div className="space-y-1">
                          <Label className="text-[10px]">Prefiks</Label>
                          <Input
                            value={selectedField.counter_prefix}
                            onChange={(e) =>
                              updateSelectedField({
                                counter_prefix: e.target.value,
                              })
                            }
                            className="h-7 text-xs"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-[10px]">Boshlanish</Label>
                          <Input
                            type="number"
                            value={selectedField.counter_start}
                            onChange={(e) =>
                              updateSelectedField({
                                counter_start:
                                  parseInt(e.target.value, 10) || 1,
                              })
                            }
                            className="h-7 text-xs"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-[10px]">Xona (0001)</Label>
                          <Input
                            type="number"
                            min={1}
                            max={10}
                            value={selectedField.counter_pad}
                            onChange={(e) =>
                              updateSelectedField({
                                counter_pad: parseInt(e.target.value, 10) || 4,
                              })
                            }
                            className="h-7 text-xs"
                          />
                        </div>
                      </div>
                    )}

                    {/* Text-specific controls */}
                    {(selectedField.field_type === "text" ||
                      selectedField.field_type === "counter") && (
                      <>
                        <div className="space-y-1">
                          <div className="flex items-center justify-between">
                            <Label className="text-[11px]">Shrift</Label>
                            <input
                              ref={fontInputRef}
                              type="file"
                              accept=".ttf,.otf"
                              className="hidden"
                              onChange={(e) => {
                                const f = e.target.files?.[0]
                                if (f) void handleUploadCustomFont(f)
                                e.target.value = ""
                              }}
                            />
                            <button
                              type="button"
                              onClick={() => fontInputRef.current?.click()}
                              className="text-[10px] font-medium text-primary hover:underline"
                            >
                              + .TTF yuklash
                            </button>
                          </div>
                          <Select
                            value={selectedField.font_name}
                            onValueChange={(v) =>
                              v && updateSelectedField({ font_name: v })
                            }
                          >
                            <SelectTrigger className="h-7 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {fonts.map((f) => (
                                <SelectItem key={f.key} value={f.key}>
                                  {f.label}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>

                        <div className="grid grid-cols-3 gap-1.5">
                          <div className="space-y-1">
                            <Label className="text-[10px]">O'lcham (pt)</Label>
                            <Input
                              type="number"
                              step="0.5"
                              min="4"
                              value={selectedField.font_size_pt}
                              onChange={(e) =>
                                updateSelectedField({
                                  font_size_pt:
                                    parseFloat(e.target.value) || 9.0,
                                })
                              }
                              className="h-7 text-xs"
                            />
                          </div>
                          <div className="space-y-1">
                            <Label className="text-[10px]">Tekislash</Label>
                            <Select
                              value={selectedField.align}
                              onValueChange={(v) =>
                                v &&
                                updateSelectedField({
                                  align: v as "left" | "center" | "right",
                                })
                              }
                            >
                              <SelectTrigger className="h-7 text-xs">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="left">Chap</SelectItem>
                                <SelectItem value="center">Markaz</SelectItem>
                                <SelectItem value="right">O'ng</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                          <div className="space-y-1">
                            <Label className="text-[10px]">Rang</Label>
                            <Input
                              type="color"
                              value={selectedField.color_hex}
                              onChange={(e) =>
                                updateSelectedField({
                                  color_hex: e.target.value,
                                })
                              }
                              className="h-7 p-0.5"
                            />
                          </div>
                        </div>

                        <div className="flex items-center justify-between">
                          <Label className="text-[11px]">
                            Avto-kichraytirish (zonaga sig'dirish)
                          </Label>
                          <Switch
                            checked={selectedField.auto_shrink}
                            onCheckedChange={(v) =>
                              updateSelectedField({ auto_shrink: v })
                            }
                          />
                        </div>
                      </>
                    )}

                    {/* Barcode controls */}
                    {selectedField.field_type !== "text" &&
                      selectedField.field_type !== "counter" && (
                        <div className="space-y-2">
                          <div className="flex items-center justify-between">
                            <Label className="text-[11px]">
                              Pastki raqamlarni ko'rsatish
                            </Label>
                            <Switch
                              checked={selectedField.show_barcode_text}
                              onCheckedChange={(v) =>
                                updateSelectedField({ show_barcode_text: v })
                              }
                            />
                          </div>
                          {selectedField.field_type === "ean13" && (
                            <div className="flex items-center justify-between gap-2">
                              <Label className="text-[11px]">
                                BWR (ink spread, pt)
                              </Label>
                              <Input
                                type="number"
                                step="0.02"
                                min="0"
                                max="0.25"
                                value={selectedField.bwr_pt}
                                onChange={(e) =>
                                  updateSelectedField({
                                    bwr_pt: parseFloat(e.target.value) || 0,
                                  })
                                }
                                className="h-7 w-20 text-xs"
                              />
                            </div>
                          )}
                        </div>
                      )}

                    {/* Cover / Redact & Rotation */}
                    <div className="grid grid-cols-2 gap-2">
                      <div className="space-y-1">
                        <Label className="text-[10px]">
                          Eski matnni yopish
                        </Label>
                        <Select
                          value={selectedField.cover_mode}
                          onValueChange={(v) =>
                            v &&
                            updateSelectedField({
                              cover_mode: v as VdpCoverMode,
                              cover_existing: v !== "transparent",
                            })
                          }
                        >
                          <SelectTrigger className="h-7 text-xs">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="auto">
                              Avto (fon rangi)
                            </SelectItem>
                            <SelectItem value="white">Oq (#FFF)</SelectItem>
                            <SelectItem value="transparent">
                              Yopmasdan ustiga
                            </SelectItem>
                          </SelectContent>
                        </Select>
                      </div>
                      <div className="space-y-1">
                        <Label className="text-[10px]">Burish</Label>
                        <Select
                          value={String(selectedField.rotation)}
                          onValueChange={(v) =>
                            v &&
                            updateSelectedField({
                              rotation: Number(v) as 0 | 90 | 180 | 270,
                            })
                          }
                        >
                          <SelectTrigger className="h-7 text-xs">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="0">0°</SelectItem>
                            <SelectItem value="90">90°</SelectItem>
                            <SelectItem value="180">180°</SelectItem>
                            <SelectItem value="270">270°</SelectItem>
                          </SelectContent>
                        </Select>
                      </div>
                    </div>

                    {/* Exact mm coordinates */}
                    <div className="grid grid-cols-4 gap-1">
                      {(["X0", "Y0", "X1", "Y1"] as const).map((lbl, idx) => (
                        <div key={lbl} className="space-y-0.5">
                          <Label className="text-[9px] text-muted-foreground">
                            {lbl} (mm)
                          </Label>
                          <Input
                            type="number"
                            step="0.5"
                            value={selectedField.rect_mm[idx]}
                            onChange={(e) => {
                              const next = [...selectedField.rect_mm] as [
                                number,
                                number,
                                number,
                                number,
                              ]
                              next[idx] = parseFloat(e.target.value) || 0
                              updateSelectedField({ rect_mm: next })
                            }}
                            className="h-6 px-1 text-[11px]"
                          />
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}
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
                Tayyor! {result.rows_count} ta variant ({result.total_pages} bet,
                100% vektor)
              </span>
            </CardTitle>
            <CardAction className="flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={() =>
                  onSendToLabelImp({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    total_labels: result.total_pages,
                    source_label: `VDP (${result.rows_count} variant)`,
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
                      result.row_files.length > 0
                        ? result.row_files
                        : [result.primary_file],
                    dieline_filename: null,
                    trim_w_mm: first ? first.width_mm : null,
                    trim_h_mm: first ? first.height_mm : null,
                    source_label: `VDP (${result.rows_count} variant)`,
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
                  onSendToResizer({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `VDP (${result.rows_count} variant)`,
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
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `VDP (${result.rows_count} variant)`,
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
                  onSendToPdfPrep({
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `VDP (${result.rows_count} variant)`,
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
                  onSendToColorStudio({
                    job_id: result.job_id,
                    filename: result.primary_file,
                    source_label: `VDP (${result.rows_count} variant)`,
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
                    job_id: result.job_id,
                    filenames:
                      result.row_files.length > 0
                        ? result.row_files
                        : [result.primary_file],
                    source_label: `VDP (${result.rows_count} variant)`,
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
                    job_id: result.job_id,
                    filenames: [result.primary_file],
                    source_label: `VDP (${result.rows_count} variant)`,
                  })
                }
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
                title="Shablon, maydonlar, jadval va natijani tozalab, qaytadan boshlash"
              >
                <RotateCcw />
                <span>Qaytadan boshlash</span>
              </Button>
            </CardAction>
          </CardHeader>

          <CardContent className="space-y-4">
            {result.warnings.length > 0 && (
              <Alert className="border-amber-500/40 bg-amber-500/5 py-2">
                <AlertTriangle className="size-4 text-amber-600" />
                <AlertTitle className="text-xs">Ogohlantirishlar</AlertTitle>
                <AlertDescription className="text-xs">
                  {result.warnings.slice(0, 5).join(" • ")}
                </AlertDescription>
              </Alert>
            )}

            <CorelExportBar
              jobId={result.job_id}
              version={corel.version}
              onVersionChange={corel.setVersion}
              askOnRun={corel.askOnRun}
              onAskOnRunChange={corel.setAskOnRun}
            />

            <div className="flex flex-wrap gap-2">
              {result.output_files.slice(0, 12).map((f) => (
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
              {result.output_files.length > 12 && (
                <Badge variant="secondary" className="text-xs">
                  +{result.output_files.length - 12} ta fayl ZIP ichida
                </Badge>
              )}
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
