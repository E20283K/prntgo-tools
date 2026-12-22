import { useCallback, useMemo, useState } from "react"
import {
  Archive,
  Cylinder,
  Download,
  FileCheck2,
  History,
  LayoutGrid,
  Loader2,
  RefreshCw,
  Scissors,
  Search,
  Trash2,
  Wrench,
} from "lucide-react"
import { toast } from "sonner"

import { useCorelSettings } from "@/components/CorelExportBar"
import { TelegramSendButton } from "@/components/TelegramControls"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import {
  apiFetch,
  jobCdrBundleUrl,
  jobFileUrl,
  type ExtractorHandoff,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type RecentJobItem,
  type RecentJobsResponse,
} from "@/lib/api"

interface RecentJobsSheetProps {
  ready: boolean
  onSendToLabelImp: (handoff: LabelHandoff) => void
  onSendToPrintImp: (handoff: PrintHandoff) => void
  onSendToExtractor: (handoff: ExtractorHandoff) => void
  onSendToPdfPrep: (handoff: PdfPrepHandoff) => void
  onSendToProof: (handoff: ProofHandoff) => void
}

const TOOL_LABELS: Record<string, string> = {
  label_imp: "Val Montaji",
  print_imp: "Varaq Montaji",
  extractor: "Dizayn Ajratish",
  resizer: "Ramka O'lchami",
  folder: "Buklama",
  pdf_prep: "PDF Ustasi",
  pdf_prep_organize: "PDF Sahifa",
  pdf_prep_fix: "PDF Krivoy",
  vdp: "VDP",
  color_studio: "Rang Ustasi",
  bleed_dieline: "Bleed & Pichoq",
  proof: "Tasdiqlash Blankasi",
  sela: "Sela Etiketka",
  claude_design: "AI Dizayn",
  vectorcraft_export: "VectorCraft",
}

function formatJobTime(ts: number): string {
  if (!ts) return ""
  try {
    const d = new Date(ts * 1000)
    const now = new Date()
    const sameDay =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate()
    const hh = String(d.getHours()).padStart(2, "0")
    const mm = String(d.getMinutes()).padStart(2, "0")
    if (sameDay) return `Bugun ${hh}:${mm}`
    const dd = String(d.getDate()).padStart(2, "0")
    const mo = String(d.getMonth() + 1).padStart(2, "0")
    return `${dd}.${mo} ${hh}:${mm}`
  } catch {
    return ""
  }
}

export function RecentJobsSheet({
  ready,
  onSendToLabelImp,
  onSendToPrintImp,
  onSendToExtractor,
  onSendToPdfPrep,
  onSendToProof,
}: RecentJobsSheetProps) {
  const corel = useCorelSettings()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [jobs, setJobs] = useState<RecentJobItem[]>([])
  const [query, setQuery] = useState("")
  const [toolFilter, setToolFilter] = useState<string>("all")

  const loadJobs = useCallback(async () => {
    if (!ready) return
    setLoading(true)
    try {
      const res = await apiFetch("/api/jobs/recent?limit=40")
      const data: RecentJobsResponse = await res.json()
      setJobs(data.jobs ?? [])
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Tarixni yuklashda xatolik")
    } finally {
      setLoading(false)
    }
  }, [ready])

  const handleOpenChange = (nextOpen: boolean) => {
    setOpen(nextOpen)
    if (nextOpen && ready) {
      void loadJobs()
    }
  }

  const availableTools = useMemo(() => {
    const set = new Set<string>()
    for (const j of jobs) set.add(j.tool)
    return Array.from(set)
  }, [jobs])

  const filteredJobs = useMemo(() => {
    const q = query.trim().toLowerCase()
    return jobs.filter((j) => {
      if (toolFilter !== "all" && j.tool !== toolFilter) return false
      if (!q) return true
      const label = (TOOL_LABELS[j.tool] || j.tool).toLowerCase()
      return (
        label.includes(q) ||
        j.summary.toLowerCase().includes(q) ||
        (j.primary_file || "").toLowerCase().includes(q) ||
        j.pdf_files.some((f) => f.filename.toLowerCase().includes(q))
      )
    })
  }, [jobs, query, toolFilter])

  const handleDeleteJob = async (jobId: string) => {
    try {
      await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}`, {
        method: "DELETE",
      })
      setJobs((prev) => prev.filter((j) => j.job_id !== jobId))
      toast.success("Ish tarixdan o'chirildi")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "O'chirishda xatolik")
    }
  }

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetTrigger
        render={
          <Button
            type="button"
            variant="outline"
            size="sm"
            title="Oxirgi bajarilgan ishlar tarixi — qayta yuklab olish va utilitlarga uzatish"
          />
        }
      >
        <History className="size-4" />
        <span className="hidden sm:inline">Oxirgi ishlar</span>
      </SheetTrigger>

      <SheetContent side="right" className="w-full sm:max-w-lg">
        <SheetHeader className="border-b pb-3">
          <div className="flex items-center justify-between pr-7">
            <SheetTitle className="flex items-center gap-2">
              <History className="size-4 text-primary" />
              <span>Oxirgi ishlar tarixi</span>
            </SheetTitle>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              disabled={loading}
              onClick={() => void loadJobs()}
              title="Yangilash"
            >
              <RefreshCw className={loading ? "size-3.5 animate-spin" : "size-3.5"} />
            </Button>
          </div>
          <SheetDescription className="text-xs">
            Serverda saqlangan oxirgi natijalarni qayta yuklab oling yoki 1
            bosishda boshqa utilitga yuboring.
          </SheetDescription>
        </SheetHeader>

        <div className="flex flex-1 flex-col gap-3 overflow-hidden px-4 pb-4">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Fayl nomi yoki utilit bo'yicha qidirish..."
              className="h-8 pl-8 text-xs"
            />
          </div>

          {availableTools.length > 1 && (
            <div className="flex flex-wrap gap-1">
              <Badge
                variant={toolFilter === "all" ? "default" : "outline"}
                className="cursor-pointer text-[11px]"
                onClick={() => setToolFilter("all")}
              >
                Barchasi ({jobs.length})
              </Badge>
              {availableTools.map((t) => (
                <Badge
                  key={t}
                  variant={toolFilter === t ? "default" : "outline"}
                  className="cursor-pointer text-[11px]"
                  onClick={() => setToolFilter(t)}
                >
                  {TOOL_LABELS[t] || t}
                </Badge>
              ))}
            </div>
          )}

          <div className="flex-1 space-y-2.5 overflow-y-auto pr-1">
            {loading && jobs.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-muted-foreground">
                <Loader2 className="size-4 animate-spin" />
                <span>Yuklanmoqda...</span>
              </div>
            ) : filteredJobs.length === 0 ? (
              <div className="rounded-lg border border-dashed py-12 text-center text-xs text-muted-foreground">
                Mos keluvchi tayyor ishlar topilmadi.
              </div>
            ) : (
              filteredJobs.map((job) => {
                const toolTitle = TOOL_LABELS[job.tool] || job.tool
                const pdfNames = job.pdf_files.map((f) => f.filename)
                const primaryPdf =
                  (job.primary_file &&
                  job.primary_file.toLowerCase().endsWith(".pdf")
                    ? job.primary_file
                    : pdfNames[0]) ?? null

                return (
                  <div
                    key={job.job_id}
                    className="space-y-2 rounded-lg border bg-card p-3 text-xs"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant="secondary" className="text-[10px]">
                            {toolTitle}
                          </Badge>
                          <span className="text-[11px] text-muted-foreground tabular-nums">
                            {formatJobTime(job.created_at)}
                          </span>
                        </div>
                        <div className="truncate font-medium">
                          {job.primary_file || job.zip_file || job.job_id}
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          {job.summary}
                        </div>
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        title="Tarixdan o'chirish"
                        onClick={() => void handleDeleteJob(job.job_id)}
                      >
                        <Trash2 className="size-3.5 text-muted-foreground hover:text-destructive" />
                      </Button>
                    </div>

                    {/* Downloads */}
                    <div className="flex flex-wrap gap-1.5">
                      {primaryPdf && (
                        <>
                          <Button
                            variant="outline"
                            size="xs"
                            nativeButton={false}
                            render={
                              <a
                                href={jobFileUrl(job.job_id, primaryPdf)}
                                download={primaryPdf}
                              />
                            }
                          >
                            <Download className="size-3" />
                            <span>PDF</span>
                          </Button>
                          <Button
                            variant="secondary"
                            size="xs"
                            nativeButton={false}
                            render={
                              <a
                                href={jobCdrBundleUrl(job.job_id, {
                                  filename: primaryPdf,
                                  version: corel.version,
                                  ask: corel.askOnRun,
                                })}
                                download
                              />
                            }
                          >
                            <span>.CDR (v{corel.version})</span>
                          </Button>
                        </>
                      )}
                      {job.zip_file && (
                        <Button
                          variant="outline"
                          size="xs"
                          nativeButton={false}
                          render={
                            <a
                              href={jobFileUrl(job.job_id, job.zip_file)}
                              download={job.zip_file}
                            />
                          }
                        >
                          <Archive className="size-3" />
                          <span>ZIP</span>
                        </Button>
                      )}
                      <TelegramSendButton
                        jobId={job.job_id}
                        size="xs"
                        variant="outline"
                        label="Telegram"
                      />
                    </div>

                    {/* 1-Click Handoffs */}
                    {primaryPdf && (
                      <div className="flex flex-wrap gap-1 border-t pt-2">
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => {
                            onSendToLabelImp({
                              job_id: job.job_id,
                              filename: primaryPdf,
                              filenames: pdfNames.length > 0 ? pdfNames : [primaryPdf],
                              total_labels: pdfNames.length || 1,
                              source_label: `Tarix (${toolTitle})`,
                            })
                            setOpen(false)
                          }}
                        >
                          <Cylinder className="size-3" />
                          <span>Val →</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => {
                            onSendToPrintImp({
                              job_id: job.job_id,
                              front_filenames:
                                pdfNames.length > 0 ? pdfNames : [primaryPdf],
                              dieline_filename: null,
                              source_label: `Tarix (${toolTitle})`,
                            })
                            setOpen(false)
                          }}
                        >
                          <LayoutGrid className="size-3" />
                          <span>Varaq →</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => {
                            onSendToExtractor({
                              job_id: job.job_id,
                              filename: primaryPdf,
                              source_label: `Tarix (${toolTitle})`,
                            })
                            setOpen(false)
                          }}
                        >
                          <Scissors className="size-3" />
                          <span>Ajratish →</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => {
                            onSendToPdfPrep({
                              job_id: job.job_id,
                              filenames:
                                pdfNames.length > 0 ? pdfNames : [primaryPdf],
                              source_label: `Tarix (${toolTitle})`,
                              initial_mode: "fix",
                            })
                            setOpen(false)
                          }}
                        >
                          <Wrench className="size-3" />
                          <span>PDF Ustasi →</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => {
                            onSendToProof({
                              job_id: job.job_id,
                              filenames:
                                pdfNames.length > 0 ? pdfNames : [primaryPdf],
                              source_label: `Tarix (${toolTitle})`,
                            })
                            setOpen(false)
                          }}
                        >
                          <FileCheck2 className="size-3" />
                          <span>Tasdiqlash →</span>
                        </Button>
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  )
}
