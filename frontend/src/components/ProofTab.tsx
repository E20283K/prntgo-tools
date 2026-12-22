import { useCallback, useEffect, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  ClipboardCopy,
  Download,
  FileCheck2,
  FileUp,
  Image as ImageIcon,
  Layers,
  Loader2,
  Plus,
  RotateCcw,
  Trash2,
  Upload,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { PdfPreview } from "@/components/PdfPreview"
import { TelegramSendButton } from "@/components/TelegramControls"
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
  jobFileUrl,
  type ProofColorItem,
  type ProofHandoff,
  type ProofInspectResponse,
  type ProofLanguage,
  type ProofOrientation,
  type ProofRunResponse,
} from "@/lib/api"

interface ProofTabProps {
  handoff: ProofHandoff | null
  onClearHandoff: () => void
}

const CONTACT_STORAGE_KEY = "printgoo_proof_contact_footer"
const MATERIAL_PRESETS = [
  "Satin oq (Tekstil)",
  "Neylon (Tekstil)",
  "Paxta / Cotton lenta",
  "Karton 350 g/m² (Birka)",
  "O'ziyopishqoq stiker (Oq)",
  "Kraft qog'oz 300 g/m²",
]

const DEFAULT_SETTINGS = {
  language: "uz" as ProofLanguage,
  orientation: "landscape" as ProofOrientation,
  orderNumber: "№ 2026-001",
  revision: "v1",
  clientName: "",
  productName: "",
  material: "Satin oq (Tekstil)",
  quantity: "5 000 dona",
  finishing: "Tikma / O'rtadan bukish",
  notes: "",
  pairFrontBack: true,
  showTrimbox: true,
  sewTopMm: "0",
  sewBottomMm: "0",
  sewLeftMm: "0",
  sewRightMm: "0",
  foldAxis: "none" as "none" | "horizontal" | "vertical",
}

export function ProofTab({ handoff, onClearHandoff }: ProofTabProps) {
  const pageTopRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const inspectAbortRef = useRef<AbortController | null>(null)
  const runAbortRef = useRef<AbortController | null>(null)
  const reqSeqRef = useRef(0)

  const [inspectData, setInspectData] = useState<ProofInspectResponse | null>(
    null
  )
  const [loading, setLoading] = useState(false)

  // Proof sheet metadata
  const [language, setLanguage] = useState<ProofLanguage>(
    DEFAULT_SETTINGS.language
  )
  const [orientation, setOrientation] = useState<ProofOrientation>(
    DEFAULT_SETTINGS.orientation
  )
  const [orderNumber, setOrderNumber] = useState<string>(
    DEFAULT_SETTINGS.orderNumber
  )
  const [revision, setRevision] = useState<string>(DEFAULT_SETTINGS.revision)
  const [clientName, setClientName] = useState<string>(
    DEFAULT_SETTINGS.clientName
  )
  const [productName, setProductName] = useState<string>(
    DEFAULT_SETTINGS.productName
  )
  const [material, setMaterial] = useState<string>(DEFAULT_SETTINGS.material)
  const [quantity, setQuantity] = useState<string>(DEFAULT_SETTINGS.quantity)
  const [finishing, setFinishing] = useState<string>(DEFAULT_SETTINGS.finishing)
  const [notes, setNotes] = useState<string>(DEFAULT_SETTINGS.notes)
  const [contactFooter, setContactFooter] = useState<string>(() => {
    try {
      return (
        window.localStorage.getItem(CONTACT_STORAGE_KEY) ||
        "PrintGoo  •  Telegram: @printgoo  •  Toshkent"
      )
    } catch {
      return "PrintGoo  •  Telegram: @printgoo  •  Toshkent"
    }
  })

  // Technical overlays
  const [pairFrontBack, setPairFrontBack] = useState<boolean>(
    DEFAULT_SETTINGS.pairFrontBack
  )
  const [showTrimbox, setShowTrimbox] = useState<boolean>(
    DEFAULT_SETTINGS.showTrimbox
  )
  const [sewTopMm, setSewTopMm] = useState<string>(DEFAULT_SETTINGS.sewTopMm)
  const [sewBottomMm, setSewBottomMm] = useState<string>(
    DEFAULT_SETTINGS.sewBottomMm
  )
  const [sewLeftMm, setSewLeftMm] = useState<string>(DEFAULT_SETTINGS.sewLeftMm)
  const [sewRightMm, setSewRightMm] = useState<string>(
    DEFAULT_SETTINGS.sewRightMm
  )
  const [foldAxis, setFoldAxis] = useState<"none" | "horizontal" | "vertical">(
    DEFAULT_SETTINGS.foldAxis
  )

  // Editable color palette
  const [colors, setColors] = useState<ProofColorItem[]>([])

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<ProofRunResponse | null>(null)
  const [activePngIdx, setActivePngIdx] = useState<number>(0)
  const [copying, setCopying] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const hasModifiedSettings =
    language !== DEFAULT_SETTINGS.language ||
    orientation !== DEFAULT_SETTINGS.orientation ||
    orderNumber !== DEFAULT_SETTINGS.orderNumber ||
    revision !== DEFAULT_SETTINGS.revision ||
    clientName !== DEFAULT_SETTINGS.clientName ||
    productName !== DEFAULT_SETTINGS.productName ||
    material !== DEFAULT_SETTINGS.material ||
    quantity !== DEFAULT_SETTINGS.quantity ||
    finishing !== DEFAULT_SETTINGS.finishing ||
    notes !== DEFAULT_SETTINGS.notes ||
    pairFrontBack !== DEFAULT_SETTINGS.pairFrontBack ||
    showTrimbox !== DEFAULT_SETTINGS.showTrimbox ||
    sewTopMm !== DEFAULT_SETTINGS.sewTopMm ||
    sewBottomMm !== DEFAULT_SETTINGS.sewBottomMm ||
    sewLeftMm !== DEFAULT_SETTINGS.sewLeftMm ||
    sewRightMm !== DEFAULT_SETTINGS.sewRightMm ||
    foldAxis !== DEFAULT_SETTINGS.foldAxis

  const canReset = Boolean(
    handoff ||
      inspectData ||
      loading ||
      colors.length > 0 ||
      running ||
      result ||
      error ||
      hasModifiedSettings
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
    setLanguage(DEFAULT_SETTINGS.language)
    setOrientation(DEFAULT_SETTINGS.orientation)
    setOrderNumber(DEFAULT_SETTINGS.orderNumber)
    setRevision(DEFAULT_SETTINGS.revision)
    setClientName(DEFAULT_SETTINGS.clientName)
    setProductName(DEFAULT_SETTINGS.productName)
    setMaterial(DEFAULT_SETTINGS.material)
    setQuantity(DEFAULT_SETTINGS.quantity)
    setFinishing(DEFAULT_SETTINGS.finishing)
    setNotes(DEFAULT_SETTINGS.notes)
    setPairFrontBack(DEFAULT_SETTINGS.pairFrontBack)
    setShowTrimbox(DEFAULT_SETTINGS.showTrimbox)
    setSewTopMm(DEFAULT_SETTINGS.sewTopMm)
    setSewBottomMm(DEFAULT_SETTINGS.sewBottomMm)
    setSewLeftMm(DEFAULT_SETTINGS.sewLeftMm)
    setSewRightMm(DEFAULT_SETTINGS.sewRightMm)
    setFoldAxis(DEFAULT_SETTINGS.foldAxis)
    setColors([])
    setRunning(false)
    setResult(null)
    setActivePngIdx(0)
    setError(null)

    toast.success("Tasdiqlash blankasi tozalandi")

    if (options?.scrollToTop) {
      window.setTimeout(() => {
        pageTopRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
      }, 50)
    }
  }

  useEffect(() => {
    try {
      window.localStorage.setItem(CONTACT_STORAGE_KEY, contactFooter)
    } catch {
      // ignore storage errors
    }
  }, [contactFooter])

  const runInspect = useCallback(
    async (opts: { files?: File[]; handoffData?: ProofHandoff }) => {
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
        const data = await apiJson<ProofInspectResponse>("/api/proof/inspect", {
          method: "POST",
          body: fd,
          signal: controller.signal,
        })
        if (reqSeqRef.current !== seq || controller.signal.aborted) return
        setInspectData(data)
        setColors(data.detected_colors)
        if (data.pages[0]) {
          setProductName(data.pages[0].label)
        }
        setSewTopMm(String(opts.handoffData?.sew_top_mm ?? 0))
        setSewBottomMm(String(opts.handoffData?.sew_bottom_mm ?? 0))
        setSewLeftMm(String(opts.handoffData?.sew_left_mm ?? 0))
        setSewRightMm(String(opts.handoffData?.sew_right_mm ?? 0))
        setFoldAxis(opts.handoffData?.fold_axis ?? "none")
        toast.success(
          `${data.total_pages} ta dizayn va ${data.detected_colors.length} ta rang aniqlandi`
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

  const handleGenerate = async () => {
    if (!inspectData) return
    const seq = ++reqSeqRef.current
    runAbortRef.current?.abort()
    const controller = new AbortController()
    runAbortRef.current = controller
    setRunning(true)
    setError(null)
    try {
      const res = await apiJson<ProofRunResponse>("/api/proof/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          source_job_id: inspectData.source_job_id,
          language,
          orientation,
          order_number: orderNumber,
          revision,
          client_name: clientName,
          product_name: productName,
          material,
          quantity,
          finishing,
          notes,
          contact_footer: contactFooter,
          pair_front_back: pairFrontBack,
          show_trimbox: showTrimbox,
          sew_top_mm: Math.max(0, parseFloat(sewTopMm) || 0),
          sew_bottom_mm: Math.max(0, parseFloat(sewBottomMm) || 0),
          sew_left_mm: Math.max(0, parseFloat(sewLeftMm) || 0),
          sew_right_mm: Math.max(0, parseFloat(sewRightMm) || 0),
          fold_axis: foldAxis,
          colors,
        }),
      })
      if (reqSeqRef.current !== seq || controller.signal.aborted) return
      setResult(res)
      setActivePngIdx(0)
      toast.success(
        `Tasdiqlash blankasi tayyor (${res.sheet_count} varaq PDF + 200 DPI PNG)!`
      )
    } catch (e) {
      if (
        reqSeqRef.current !== seq ||
        controller.signal.aborted ||
        (e instanceof DOMException && e.name === "AbortError")
      ) {
        return
      }
      const msg = e instanceof Error ? e.message : "Blanka yaratishda xatolik"
      setError(msg)
      toast.error(msg)
    } finally {
      if (reqSeqRef.current === seq) {
        setRunning(false)
      }
    }
  }

  const handleCopyPngToClipboard = async () => {
    if (!result) return
    const pngName = result.png_files[activePngIdx] || result.primary_png
    setCopying(true)
    try {
      const resp = await fetch(jobFileUrl(result.job_id, pngName, true))
      const blob = await resp.blob()
      if (navigator.clipboard && typeof ClipboardItem !== "undefined") {
        await navigator.clipboard.write([
          new ClipboardItem({ "image/png": blob }),
        ])
        toast.success(
          "Rasm nusxalandi! Endi Telegram / WhatsApp oynasida Ctrl+V bosing."
        )
      } else {
        toast.info("Brauzer Clipboard rasmni qo'llamadi — PNG tugmasidan yuklab oling.")
      }
    } catch {
      toast.error(
        "Clipboard ruxsati berilmadi — PNG yuklab olish tugmasidan foydalaning."
      )
    } finally {
      setCopying(false)
    }
  }

  return (
    <div ref={pageTopRef} className="space-y-5">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <FileCheck2 className="size-4 text-primary" />
                <span>
                  Tasdiqlash Blankasi (Client Proof Sheet — UZ / RU / EN)
                </span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                Mijozga Telegram / WhatsApp orqali tasdiqlashga (утверждение)
                yuborish uchun PrintGoo logotipli, o'lcham strelkali, rang
                palitrali va imzo blokli A4 PDF hamda 200 DPI PNG yaratadi.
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
                <span>Dizayn PDF yuklash</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canReset}
                onClick={() => handleResetAll()}
                title="Yuklangan fayllar, buyurtma ma'lumotlari, ranglar va natijani tozalab, hammasini qaytadan boshlash"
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
                Tasdiqlash blankasi yasash uchun dizayn PDF faylini tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                Yoki istalgan utilitdan (Dizayn Ajratish, Ramka O'lchami,
                Buklama, Bleed, VDP) 1 tugmada yuboring.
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

      {inspectData && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left: Form & Settings */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Blanka Ma'lumotlari</CardTitle>
              <CardDescription className="text-xs">
                {inspectData.total_pages} ta dizayn yuklandi (
                {inspectData.pages[0]?.width_mm}×
                {inspectData.pages[0]?.height_mm} mm)
              </CardDescription>
            </CardHeader>

            <CardContent className="space-y-3.5 text-xs">
              {/* Language & Orientation */}
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">Blanka tili</Label>
                  <Select
                    value={language}
                    onValueChange={(v) => v && setLanguage(v as ProofLanguage)}
                  >
                    <SelectTrigger className="h-8 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="uz">O'zbekcha (UZ)</SelectItem>
                      <SelectItem value="ru">Русский (RU)</SelectItem>
                      <SelectItem value="en">English (EN)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <Label className="text-xs">A4 yo'nalishi</Label>
                  <Select
                    value={orientation}
                    onValueChange={(v) =>
                      v && setOrientation(v as ProofOrientation)
                    }
                  >
                    <SelectTrigger className="h-8 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="landscape">
                        A4 Gorizontal (297×210 mm)
                      </SelectItem>
                      <SelectItem value="portrait">
                        A4 Vertikal (210×297 mm)
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>

              {/* Order Meta */}
              <div className="grid grid-cols-3 gap-2">
                <div className="col-span-2 space-y-1">
                  <Label className="text-xs">Buyurtma №</Label>
                  <Input
                    value={orderNumber}
                    onChange={(e) => setOrderNumber(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <Label className="text-xs">Versiya</Label>
                  <Input
                    value={revision}
                    onChange={(e) => setRevision(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">Mijoz / Brend nomi</Label>
                  <Input
                    placeholder="Masalan: UzTex Apparel"
                    value={clientName}
                    onChange={(e) => setClientName(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <Label className="text-xs">Mahsulot / Artikul</Label>
                  <Input
                    value={productName}
                    onChange={(e) => setProductName(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div className="space-y-1">
                <Label className="text-xs">Material</Label>
                <Input
                  value={material}
                  onChange={(e) => setMaterial(e.target.value)}
                  className="h-8 text-xs"
                />
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {MATERIAL_PRESETS.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setMaterial(m)}
                      className="rounded border bg-muted/40 px-1.5 py-0.5 text-[10px] hover:bg-muted"
                    >
                      {m}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label className="text-xs">Tiraj (soni)</Label>
                  <Input
                    placeholder="5 000 dona"
                    value={quantity}
                    onChange={(e) => setQuantity(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <Label className="text-xs">Bukish / Kesish</Label>
                  <Input
                    placeholder="Loop-fold / 4 mm teshik"
                    value={finishing}
                    onChange={(e) => setFinishing(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div className="space-y-1">
                <Label className="text-xs">Qo'shimcha izoh</Label>
                <Input
                  placeholder="Masalan: Kesimdan so'ng issiq kesish bilan"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  className="h-8 text-xs"
                />
              </div>

              <Separator />

              {/* Technical Guide Overlays */}
              <div className="space-y-2">
                <Label className="text-xs font-semibold">
                  Texnik Belgilar (Maket ustida ko'rsatish)
                </Label>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                  <div className="space-y-1">
                    <Label className="text-[11px]">Tepa tikish (mm)</Label>
                    <Input
                      type="number"
                      step="1"
                      min="0"
                      value={sewTopMm}
                      onChange={(e) => setSewTopMm(e.target.value)}
                      className="h-7 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-[11px]">Past tikish (mm)</Label>
                    <Input
                      type="number"
                      step="1"
                      min="0"
                      value={sewBottomMm}
                      onChange={(e) => setSewBottomMm(e.target.value)}
                      className="h-7 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-[11px]">Chap tikish (mm)</Label>
                    <Input
                      type="number"
                      step="1"
                      min="0"
                      value={sewLeftMm}
                      onChange={(e) => setSewLeftMm(e.target.value)}
                      className="h-7 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-[11px]">O'ng tikish (mm)</Label>
                    <Input
                      type="number"
                      step="1"
                      min="0"
                      value={sewRightMm}
                      onChange={(e) => setSewRightMm(e.target.value)}
                      className="h-7 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-[11px]">Bukish chizig'i</Label>
                    <Select
                      value={foldAxis}
                      onValueChange={(v) =>
                        v &&
                        setFoldAxis(v as "none" | "horizontal" | "vertical")
                      }
                    >
                      <SelectTrigger className="h-7 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="none">Yo'q</SelectItem>
                        <SelectItem value="horizontal">Gorizontal</SelectItem>
                        <SelectItem value="vertical">Vertikal</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  {inspectData.total_pages >= 2 && (
                    <div className="flex items-center gap-2">
                      <Switch
                        checked={pairFrontBack}
                        onCheckedChange={setPairFrontBack}
                      />
                      <Label className="text-[11px]">
                        Old + Orqa bitta varaqda
                      </Label>
                    </div>
                  )}
                  <div className="flex items-center gap-2">
                    <Switch
                      checked={showTrimbox}
                      onCheckedChange={setShowTrimbox}
                    />
                    <Label className="text-[11px]">TrimBox / Bleed</Label>
                  </div>
                </div>
              </div>

              <Separator />

              {/* Editable Color Palette */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <Label className="text-xs font-semibold">
                    Ranglar Palitrasi ({colors.length})
                  </Label>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-6 px-2 text-[10px]"
                    onClick={() =>
                      setColors((prev) => [
                        ...prev,
                        { name: "PANTONE", hex: "#000000", cmyk_label: "Spot" },
                      ])
                    }
                  >
                    <Plus className="size-3" />
                    <span>Rang</span>
                  </Button>
                </div>
                <div className="space-y-1.5">
                  {colors.map((c, idx) => (
                    <div key={idx} className="flex items-center gap-1.5">
                      <Input
                        type="color"
                        value={c.hex}
                        onChange={(e) => {
                          const v = e.target.value
                          setColors((prev) =>
                            prev.map((x, i) => (i === idx ? { ...x, hex: v } : x))
                          )
                        }}
                        className="h-7 w-9 shrink-0 p-0.5"
                      />
                      <Input
                        value={c.name}
                        onChange={(e) => {
                          const v = e.target.value
                          setColors((prev) =>
                            prev.map((x, i) =>
                              i === idx ? { ...x, name: v } : x
                            )
                          )
                        }}
                        className="h-7 flex-1 text-xs"
                      />
                      <Input
                        value={c.cmyk_label}
                        onChange={(e) => {
                          const v = e.target.value
                          setColors((prev) =>
                            prev.map((x, i) =>
                              i === idx ? { ...x, cmyk_label: v } : x
                            )
                          )
                        }}
                        className="h-7 w-28 text-[11px]"
                      />
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-7 w-7 p-0 text-destructive"
                        onClick={() =>
                          setColors((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="size-3" />
                      </Button>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-1">
                <Label className="text-[11px] text-muted-foreground">
                  Kompaniya kontakt satri (footer, brauzerda saqlanadi)
                </Label>
                <Input
                  value={contactFooter}
                  onChange={(e) => setContactFooter(e.target.value)}
                  className="h-7 text-xs"
                />
              </div>

              <Button
                className="w-full"
                disabled={running}
                onClick={() => void handleGenerate()}
              >
                {running ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <FileCheck2 />
                )}
                <span>Tasdiqlash Blankasini Yaratish (PDF + PNG)</span>
              </Button>
            </CardContent>
          </Card>

          {/* Right: Live Result PNG & Telegram 1-Click Share */}
          <Card className="xl:col-span-7">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-sm">
                    {result ? (
                      <>
                        <CheckCircle2 className="size-4 text-emerald-600" />
                        <span>Tayyor Tasdiqlash Blankasi (200 DPI)</span>
                      </>
                    ) : (
                      <span>Blanka Ko'rinishi</span>
                    )}
                  </CardTitle>
                  <CardDescription className="text-xs">
                    {result
                      ? `${result.pdf_file} (${result.pdf_size_kb} KB) • ${result.sheet_count} varaq`
                      : "Chap tomondagi ma'lumotlarni to'ldirib «Tasdiqlash Blankasini Yaratish» tugmasini bosing."}
                  </CardDescription>
                </div>

                {result && (
                  <CardAction className="flex flex-wrap gap-1.5">
                    <TelegramSendButton
                      jobId={result.job_id}
                      label="Telegram'ga (Forward)"
                      size="sm"
                      variant="default"
                      className="bg-sky-600 text-white hover:bg-sky-700"
                    />
                    <Button
                      size="sm"
                      disabled={copying}
                      onClick={() => void handleCopyPngToClipboard()}
                    >
                      {copying ? (
                        <Loader2 className="animate-spin" />
                      ) : (
                        <ClipboardCopy />
                      )}
                      <span>Rasmni Nusxalash (Ctrl+V)</span>
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      nativeButton={false}
                      render={
                        <a
                          href={jobFileUrl(
                            result.job_id,
                            result.png_files[activePngIdx] || result.primary_png
                          )}
                          download={
                            result.png_files[activePngIdx] || result.primary_png
                          }
                        />
                      }
                    >
                      <ImageIcon />
                      <span>PNG</span>
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      nativeButton={false}
                      render={
                        <a
                          href={jobFileUrl(result.job_id, result.pdf_file)}
                          download={result.pdf_file}
                        />
                      }
                    >
                      <Download />
                      <span>PDF</span>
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
                      title="Barcha fayllar, buyurtma ma'lumotlari va natijani tozalab, qaytadan boshlash"
                    >
                      <RotateCcw />
                      <span>Qaytadan boshlash</span>
                    </Button>
                  </CardAction>
                )}
              </div>
            </CardHeader>

            <CardContent className="space-y-4">
              {result ? (
                <>
                  {result.png_files.length > 1 && (
                    <div className="flex flex-wrap gap-1.5">
                      {result.png_files.map((pf, idx) => (
                        <Badge
                          key={pf}
                          variant={activePngIdx === idx ? "default" : "outline"}
                          className="cursor-pointer"
                          onClick={() => setActivePngIdx(idx)}
                        >
                          {idx + 1}-varaq
                        </Badge>
                      ))}
                    </div>
                  )}

                  <div className="flex items-center justify-center rounded-xl border bg-neutral-900/90 p-4">
                    <img
                      src={jobFileUrl(
                        result.job_id,
                        result.png_files[activePngIdx] || result.primary_png,
                        true
                      )}
                      alt="Tasdiqlash Blankasi"
                      className="max-h-[560px] max-w-full rounded bg-white object-contain shadow-2xl"
                    />
                  </div>

                  <PdfPreview
                    src={jobFileUrl(result.job_id, result.pdf_file, true)}
                    title={result.pdf_file}
                    downloadUrl={jobFileUrl(result.job_id, result.pdf_file)}
                    downloadFilename={result.pdf_file}
                  />
                </>
              ) : (
                <div className="flex min-h-[460px] flex-col items-center justify-center gap-3 rounded-xl border bg-muted/20 p-6 text-center">
                  <div className="flex flex-wrap justify-center gap-3">
                    {inspectData.pages.slice(0, 4).map((pg) => (
                      <div
                        key={pg.id}
                        className="rounded-lg border bg-card p-2 text-center shadow-xs"
                      >
                        <img
                          src={jobFileUrl(
                            inspectData.source_job_id,
                            pg.preview_file,
                            true
                          )}
                          alt={pg.label}
                          className="mx-auto h-36 w-28 object-contain"
                        />
                        <div className="mt-1 text-[11px] font-medium">
                          {pg.label}
                        </div>
                        <div className="text-[10px] text-muted-foreground tabular-nums">
                          {pg.width_mm}×{pg.height_mm} mm
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  )
}
