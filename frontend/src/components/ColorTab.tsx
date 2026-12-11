import { useCallback, useEffect, useRef, useState } from "react"
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Combine,
  Crop,
  Cylinder,
  Download,
  FileCheck2,
  FileUp,
  Layers,
  LayoutGrid,
  Loader2,
  Palette,
  RefreshCw,
  Upload,
  Wrench,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { CorelExportBar, useCorelSettings } from "@/components/CorelExportBar"
import { PdfPreview } from "@/components/PdfPreview"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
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
  type ColorStudioInspectResponse,
  type ColorStudioRunResponse,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type StudioColorSwatch,
} from "@/lib/api"

interface ColorTabProps {
  handoff: ColorStudioHandoff | null
  onClearHandoff: () => void
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
  onSendToBleed: (handoff: BleedDielineHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
}

type ColorActionMode = "keep" | "merge" | "replace" | "delete"

interface EditableColorRow {
  swatch: StudioColorSwatch
  action: ColorActionMode
  targetId: string
  targetHex: string
  targetPureK100: boolean
}

export function ColorTab({
  handoff,
  onClearHandoff,
  onSendToLabelImp,
  onSendToPrintImp,
  onSendToBleed,
  onSendToPdfPrep,
  onSendToProof,
}: ColorTabProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const corel = useCorelSettings()

  const [inspectData, setInspectData] =
    useState<ColorStudioInspectResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [tolerance, setTolerance] = useState<number>(0.04)
  const [rows, setRows] = useState<EditableColorRow[]>([])

  // Plate export options
  const [exportPlates, setExportPlates] = useState<boolean>(true)
  const [mirrorX, setMirrorX] = useState<boolean>(false)
  const [negative, setNegative] = useState<boolean>(false)
  const [trappingMm, setTrappingMm] = useState<string>("0")
  const [regMarks, setRegMarks] = useState<boolean>(false)

  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<ColorStudioRunResponse | null>(null)
  const [activePlateIdx, setActivePlateIdx] = useState<number>(0)
  const [error, setError] = useState<string | null>(null)

  const syncRows = (colors: StudioColorSwatch[]) => {
    setRows(
      colors.map((sw) => ({
        swatch: sw,
        action: "keep",
        targetId: colors[0]?.id ?? sw.id,
        targetHex: sw.hex,
        targetPureK100: sw.is_black_like,
      }))
    )
  }

  const runInspect = useCallback(
    async (opts: {
      file?: File
      handoffData?: ColorStudioHandoff
      tol?: number
    }) => {
      setLoading(true)
      setError(null)
      setResult(null)
      try {
        const fd = new FormData()
        if (opts.handoffData) {
          fd.append("from_job_id", opts.handoffData.job_id)
          fd.append("from_filename", opts.handoffData.filename)
        } else if (opts.file) {
          fd.append("file", opts.file)
        }
        fd.append("tolerance", String(opts.tol ?? 0.04))
        const data = await apiJson<ColorStudioInspectResponse>(
          "/api/color-studio/inspect",
          { method: "POST", body: fd }
        )
        setInspectData(data)
        syncRows(data.colors)
        toast.success(
          `${data.colors.length} ta alohida vektor rang aniqlandi (${data.width_mm}×${data.height_mm} mm)`
        )
      } catch (e) {
        const msg = e instanceof Error ? e.message : "Rang tahlilida xatolik"
        setError(msg)
        toast.error(msg)
      } finally {
        setLoading(false)
      }
    },
    []
  )

  useEffect(() => {
    if (!handoff) return
    const timer = window.setTimeout(() => {
      void runInspect({ handoffData: handoff })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [handoff, runInspect])

  const handleReinspect = async () => {
    if (!inspectData) return
    setLoading(true)
    try {
      const data = await apiJson<ColorStudioInspectResponse>(
        "/api/color-studio/reinspect",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_job_id: inspectData.source_job_id,
            tolerance,
          }),
        }
      )
      setInspectData(data)
      syncRows(data.colors)
      toast.success(`Qayta tekshirildi: ${data.colors.length} ta rang`)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Xatolik")
    } finally {
      setLoading(false)
    }
  }

  const handleMergeAllBlacks = () => {
    const blackRows = rows.filter((r) => r.swatch.is_black_like)
    if (blackRows.length < 2) {
      toast.info("Birlashtirish uchun kamida 2 ta qora tus topilmadi")
      return
    }
    const primaryBlackId = blackRows[0].swatch.id
    setRows((prev) =>
      prev.map((r) => {
        if (!r.swatch.is_black_like) return r
        if (r.swatch.id === primaryBlackId) {
          return {
            ...r,
            action: "replace",
            targetHex: "#000000",
            targetPureK100: true,
          }
        }
        return {
          ...r,
          action: "merge",
          targetId: primaryBlackId,
          targetPureK100: true,
        }
      })
    )
    toast.success(
      `${blackRows.length} ta qora rang bitta sof K=100% qora kanalga birlashtirildi`
    )
  }

  const handleRun = async () => {
    if (!inspectData) return
    setRunning(true)
    setError(null)
    try {
      const res = await apiJson<ColorStudioRunResponse>(
        "/api/color-studio/run",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_job_id: inspectData.source_job_id,
            tolerance,
            export_plates: exportPlates,
            mirror_x: mirrorX,
            negative,
            trapping_mm: Math.max(0, parseFloat(trappingMm) || 0),
            registration_marks: regMarks,
            actions: rows.map((r) => ({
              id: r.swatch.id,
              rgb: r.swatch.rgb,
              spot_name: r.swatch.spot_name,
              action: r.action,
              target_id: r.action === "merge" ? r.targetId : null,
              target_hex: r.action === "replace" ? r.targetHex : null,
              target_pure_k100: r.targetPureK100,
            })),
          }),
        }
      )
      setResult(res)
      setActivePlateIdx(0)
      toast.success(
        `Tayyor! ${res.final_colors.length} ta rang qoldi${res.plates_count > 0 ? `, ${res.plates_count} ta plyonka chiqarildi` : ""}`
      )
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Ranglarni qayta ishlashda xato"
      setError(msg)
      toast.error(msg)
    } finally {
      setRunning(false)
    }
  }

  const blackLikeCount = rows.filter((r) => r.swatch.is_black_like).length

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Palette className="size-4 text-primary" />
                <span>
                  Rang Ustasi — Rang Tekshiruvi, Birlashtirish va Klişe Plyonkalari
                </span>
              </CardTitle>
              <CardDescription className="mt-1 text-xs">
                PDF ichidagi barcha vektor ranglarni nozik aniqlikda ko'ring,
                o'xshash qora/qizil ranglarni bitta kanalga birlashtiring,
                keraksiz rangni o'chiring yoki 100% Grayscale Black klişe
                plyonkalarini (Mirror / Negativ / Trapping) chiqaring.
              </CardDescription>
            </div>
            <div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) {
                    onClearHandoff()
                    void runInspect({ file: f, tol: tolerance })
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
            </div>
          </div>

          {handoff && (
            <div className="mt-2 flex items-center justify-between rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <Layers className="size-3.5 text-primary" />
                <span>
                  Uzatilgan:{" "}
                  <strong>{handoff.source_label || handoff.filename}</strong>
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
                const f = Array.from(e.dataTransfer.files).find((x) =>
                  x.name.toLowerCase().endsWith(".pdf")
                )
                if (f) {
                  onClearHandoff()
                  void runInspect({ file: f, tol: tolerance })
                }
              }}
              className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-muted-foreground/25 bg-muted/20 px-6 py-12 text-center transition-colors hover:border-primary/50 hover:bg-muted/40"
            >
              <FileUp className="size-9 text-muted-foreground" />
              <div className="text-sm font-medium">
                Ranglarini tekshirish va ajratish uchun PDF tashlang
              </div>
              <div className="text-xs text-muted-foreground">
                CMYK, RGB, Grayscale va Spot / Pantone ranglarni avtomatik
                aniqlaydi.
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
          {/* Left: Detected Colors & Actions */}
          <Card className="xl:col-span-5">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="text-sm">
                  Aniqlangan ranglar ({rows.length} ta)
                </CardTitle>
                {blackLikeCount >= 2 && (
                  <Button
                    variant="secondary"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={handleMergeAllBlacks}
                  >
                    <Combine className="size-3.5" />
                    <span>Barcha qoralarni birlashtirish ({blackLikeCount})</span>
                  </Button>
                )}
              </div>

              {/* Tolerance slider */}
              <div className="mt-2 flex items-center gap-2 rounded-md border bg-muted/30 px-2.5 py-1.5 text-xs">
                <Label className="shrink-0 text-[11px]">Sezgirlik:</Label>
                <input
                  type="range"
                  min={0.01}
                  max={0.25}
                  step={0.01}
                  value={tolerance}
                  onChange={(e) => setTolerance(parseFloat(e.target.value))}
                  className="flex-1"
                />
                <span className="w-10 text-right font-mono text-[11px]">
                  {tolerance.toFixed(2)}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  disabled={loading}
                  onClick={() => void handleReinspect()}
                >
                  <RefreshCw className="size-3" />
                </Button>
              </div>
            </CardHeader>

            <CardContent className="max-h-[540px] space-y-2.5 overflow-y-auto pr-2">
              {rows.map((row) => (
                <div
                  key={row.swatch.id}
                  className={`rounded-lg border p-2.5 text-xs ${
                    row.action === "delete"
                      ? "border-destructive/40 bg-destructive/5 opacity-70"
                      : row.action !== "keep"
                        ? "border-primary/40 bg-primary/5"
                        : ""
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        style={{ backgroundColor: row.swatch.hex }}
                        className="size-6 shrink-0 rounded border border-black/20 shadow-xs"
                      />
                      <div>
                        <div className="font-semibold">{row.swatch.name}</div>
                        <div className="text-[10px] text-muted-foreground tabular-nums">
                          {row.swatch.space} • C{row.swatch.cmyk_pct[0]} M
                          {row.swatch.cmyk_pct[1]} Y{row.swatch.cmyk_pct[2]} K
                          {row.swatch.cmyk_pct[3]} • {row.swatch.object_count}{" "}
                          obyekt
                        </div>
                      </div>
                    </div>

                    <Select
                      value={row.action}
                      onValueChange={(v) => {
                        if (!v) return
                        setRows((prev) =>
                          prev.map((x) =>
                            x.swatch.id === row.swatch.id
                              ? { ...x, action: v as ColorActionMode }
                              : x
                          )
                        )
                      }}
                    >
                      <SelectTrigger className="h-7 w-32 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="keep">Saqlash</SelectItem>
                        <SelectItem value="merge">Birlashtirish</SelectItem>
                        <SelectItem value="replace">Almashtirish</SelectItem>
                        <SelectItem value="delete">O'chirish</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  {row.action === "merge" && (
                    <div className="mt-2 flex items-center gap-2 border-t pt-2">
                      <Label className="text-[11px] text-muted-foreground">
                        Qaysi rangga:
                      </Label>
                      <Select
                        value={row.targetId}
                        onValueChange={(v) => {
                          if (!v) return
                          setRows((prev) =>
                            prev.map((x) =>
                              x.swatch.id === row.swatch.id
                                ? { ...x, targetId: v }
                                : x
                            )
                          )
                        }}
                      >
                        <SelectTrigger className="h-7 flex-1 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {rows
                            .filter((other) => other.swatch.id !== row.swatch.id)
                            .map((other) => (
                              <SelectItem
                                key={other.swatch.id}
                                value={other.swatch.id}
                              >
                                {other.swatch.name}
                              </SelectItem>
                            ))}
                        </SelectContent>
                      </Select>
                    </div>
                  )}

                  {row.action === "replace" && (
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t pt-2">
                      <div className="flex items-center gap-2">
                        <Label className="text-[11px]">Yangi rang:</Label>
                        <Input
                          type="color"
                          value={row.targetHex}
                          onChange={(e) => {
                            const hx = e.target.value
                            setRows((prev) =>
                              prev.map((x) =>
                                x.swatch.id === row.swatch.id
                                  ? {
                                      ...x,
                                      targetHex: hx,
                                      targetPureK100: hx.toLowerCase() === "#000000",
                                    }
                                  : x
                              )
                            )
                          }}
                          className="h-7 w-12 p-0.5"
                        />
                        <span className="font-mono text-[11px]">
                          {row.targetHex}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Switch
                          checked={row.targetPureK100}
                          onCheckedChange={(v) =>
                            setRows((prev) =>
                              prev.map((x) =>
                                x.swatch.id === row.swatch.id
                                  ? { ...x, targetPureK100: v }
                                  : x
                              )
                            )
                          }
                        />
                        <Label className="text-[10px]">Sof K=100%</Label>
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </CardContent>
          </Card>

          {/* Center: Source Preview */}
          <Card className="xl:col-span-4">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">
                Asl Dizayn ({inspectData.width_mm}×{inspectData.height_mm} mm)
              </CardTitle>
              <CardDescription className="text-xs">
                {inspectData.filename} ({inspectData.page_count} bet)
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="flex min-h-[420px] items-center justify-center rounded-xl border bg-neutral-900/90 p-5">
                <img
                  src={jobFileUrl(
                    inspectData.source_job_id,
                    inspectData.preview_file,
                    true
                  )}
                  alt={inspectData.filename}
                  className="max-h-[400px] max-w-full rounded bg-white object-contain shadow-xl"
                />
              </div>
            </CardContent>
          </Card>

          {/* Right: Separation Plate Settings */}
          <Card className="xl:col-span-3">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Klişe / Plyonka Sozlamalari</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3.5">
              <div className="flex items-center justify-between rounded-lg border p-2.5">
                <div>
                  <Label className="text-xs font-semibold">
                    Alohida plyonkalar chiqarish
                  </Label>
                  <p className="text-[10px] text-muted-foreground">
                    Har bir rang uchun 100% Grayscale Black (0 g)
                  </p>
                </div>
                <Switch
                  checked={exportPlates}
                  onCheckedChange={setExportPlates}
                />
              </div>

              {exportPlates && (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between rounded-lg border px-2.5 py-2">
                    <Label className="text-xs">Ko'zgu (Mirror X)</Label>
                    <Switch checked={mirrorX} onCheckedChange={setMirrorX} />
                  </div>
                  <div className="flex items-center justify-between rounded-lg border px-2.5 py-2">
                    <Label className="text-xs">Negativ plyonka</Label>
                    <Switch checked={negative} onCheckedChange={setNegative} />
                  </div>
                  <div className="flex items-center justify-between rounded-lg border px-2.5 py-2">
                    <Label className="text-xs">
                      4 burchakda krest belgilari (+6 mm)
                    </Label>
                    <Switch checked={regMarks} onCheckedChange={setRegMarks} />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">
                      Trapping (qoplama, mm — 0..0.3)
                    </Label>
                    <Input
                      type="number"
                      step="0.05"
                      min="0"
                      max="0.3"
                      value={trappingMm}
                      onChange={(e) => setTrappingMm(e.target.value)}
                      className="h-8 text-xs"
                    />
                  </div>
                </div>
              )}

              <Separator />

              <Button
                className="w-full"
                disabled={running}
                onClick={() => void handleRun()}
              >
                {running ? <Loader2 className="animate-spin" /> : <Palette />}
                <span>Qo'llash va Plyonka Yaratish</span>
              </Button>
            </CardContent>
          </Card>
        </div>
      )}

      {/* Result Card with Plate Gallery */}
      {result && (
        <Card className="border-emerald-500/40">
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-base text-emerald-700 dark:text-emerald-400">
              <CheckCircle2 className="size-5" />
              <span>
                Tayyor! {result.final_colors.length} ta rang
                {result.plates_count > 0
                  ? ` • ${result.plates_count} ta klişe plyonka`
                  : ""}
              </span>
            </CardTitle>
            <CardAction className="flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={() =>
                  onSendToLabelImp({
                    job_id: result.job_id,
                    filename: result.remapped_file,
                    total_labels: 1,
                    source_label: `Rang Ustasi (${result.final_colors.length} rang)`,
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
                    job_id: result.job_id,
                    front_filenames: [result.remapped_file],
                    dieline_filename: null,
                    source_label: `Rang Ustasi (${result.final_colors.length} rang)`,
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
                  onSendToBleed({
                    job_id: result.job_id,
                    filenames: [result.remapped_file],
                    source_label: `Rang Ustasi (${result.final_colors.length} rang)`,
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
                  onSendToPdfPrep({
                    job_id: result.job_id,
                    filenames: [result.remapped_file],
                    source_label: `Rang Ustasi (${result.final_colors.length} rang)`,
                    initial_mode: "fix",
                  })
                }
              >
                <Wrench />
                <span>PDF Ustasi →</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onSendToProof({
                    job_id: result.job_id,
                    filenames: [result.remapped_file],
                    source_label: `Rang Ustasi (${result.final_colors.length} rang)`,
                  })
                }
              >
                <FileCheck2 />
                <span>Tasdiqlashga →</span>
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
            </CardAction>
          </CardHeader>

          <CardContent className="space-y-4">
            {/* Separation Plates Visual Gallery */}
            {result.plates.length > 0 && (
              <div className="space-y-2">
                <Label className="text-xs font-semibold">
                  Alohida Klişe Plyonkalari (100% Pure Grayscale Black)
                </Label>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6">
                  {result.plates.map((pl, idx) => (
                    <div
                      key={pl.filename}
                      onClick={() => setActivePlateIdx(idx)}
                      className={`cursor-pointer rounded-lg border p-2 transition-colors ${
                        activePlateIdx === idx
                          ? "border-primary bg-primary/5 ring-1 ring-primary/40"
                          : "hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex h-28 items-center justify-center overflow-hidden rounded border bg-neutral-900/90 p-1">
                        <img
                          src={jobFileUrl(result.job_id, pl.thumb_file, true)}
                          alt={pl.swatch.name}
                          className="max-h-full max-w-full bg-white object-contain"
                        />
                      </div>
                      <div className="mt-1.5 flex items-center gap-1.5">
                        <span
                          style={{ backgroundColor: pl.swatch.hex }}
                          className="size-3 shrink-0 rounded-xs border"
                        />
                        <span className="truncate text-[11px] font-medium">
                          {pl.swatch.name}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[10px] text-muted-foreground">
                        <span>{pl.size_kb} KB</span>
                        <a
                          href={jobFileUrl(result.job_id, pl.filename)}
                          download={pl.filename}
                          onClick={(e) => e.stopPropagation()}
                          className="font-medium text-primary hover:underline"
                        >
                          PDF ↓
                        </a>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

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
                      f.role === "remapped" || f.role === "combined_plates"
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
              src={jobFileUrl(
                result.job_id,
                result.plates[activePlateIdx]?.filename || result.remapped_file,
                true
              )}
              title={
                result.plates[activePlateIdx]?.filename || result.remapped_file
              }
              downloadUrl={jobFileUrl(
                result.job_id,
                result.plates[activePlateIdx]?.filename || result.remapped_file
              )}
              downloadFilename={
                result.plates[activePlateIdx]?.filename || result.remapped_file
              }
            />
          </CardContent>
        </Card>
      )}
    </div>
  )
}
