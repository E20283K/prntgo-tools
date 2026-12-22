import { useEffect, useState } from "react"
import {
  BellRing,
  Check,
  ExternalLink,
  Link2,
  Loader2,
  RefreshCw,
  Send,
  User,
  Users,
} from "lucide-react"
import { toast } from "sonner"

import { useTelegram } from "@/components/TelegramContext"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import {
  apiFetch,
  type TelegramLinkCheckResponse,
  type TelegramLinkTokenResponse,
} from "@/lib/api"

/**
 * Header status & recipient selector pill + link dialog.
 * Allows picking any authorized private user or linked group, or 1-click deep-linking a new user.
 */
export function TelegramHeaderControl() {
  const {
    ready,
    loading,
    botOnline,
    botUsername,
    recipients,
    selectedChatId,
    selectedRecipient,
    setSelectedChatId,
    refreshStatus,
    pickerOpen,
    setPickerOpen,
  } = useTelegram()

  const [linkToken, setLinkToken] = useState<TelegramLinkTokenResponse | null>(
    null
  )
  const [creatingLink, setCreatingLink] = useState(false)

  useEffect(() => {
    if (pickerOpen && ready) {
      void refreshStatus()
    } else if (!pickerOpen) {
      setLinkToken(null)
    }
  }, [pickerOpen, ready, refreshStatus])

  // Poll link token while dialog is open & waiting for /start link_<token>
  useEffect(() => {
    if (!pickerOpen || !linkToken?.token) return
    let active = true
    const timer = window.setInterval(async () => {
      try {
        const res = await apiFetch(
          `/api/telegram/link-token/${encodeURIComponent(linkToken.token)}`
        )
        const data = (await res.json()) as TelegramLinkCheckResponse
        if (!active) return
        if (data.linked && data.recipient) {
          window.clearInterval(timer)
          setLinkToken(null)
          await refreshStatus()
          setSelectedChatId(data.recipient.chat_id)
          toast.success(
            `${data.recipient.name} Telegram hisobi muvaffaqiyatli ulandi!`
          )
        } else if (data.expired) {
          window.clearInterval(timer)
          setLinkToken(null)
        }
      } catch {
        // ignore transient poll errors
      }
    }, 1500)

    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [pickerOpen, linkToken, refreshStatus, setSelectedChatId])

  async function handleCreateLink() {
    setCreatingLink(true)
    try {
      const res = await apiFetch("/api/telegram/link-token", { method: "POST" })
      const data = (await res.json()) as TelegramLinkTokenResponse
      setLinkToken(data)
      if (data.deep_link_url) {
        window.open(data.deep_link_url, "_blank", "noopener,noreferrer")
      }
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Ulash havolasini yaratishda xato"
      )
    } finally {
      setCreatingLink(false)
    }
  }

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="gap-1.5"
        onClick={() => setPickerOpen(true)}
        title="Telegram Bot qabul qiluvchisini tanlash yoki ulash"
      >
        <span
          className={`size-2 shrink-0 rounded-full ${
            botOnline ? "bg-emerald-500" : "bg-amber-500"
          }`}
        />
        <Send className="size-3.5 text-sky-600 dark:text-sky-400" />
        <span className="hidden max-w-[130px] truncate md:inline">
          {selectedRecipient ? selectedRecipient.name : "Telegram Bot"}
        </span>
      </Button>

      <Dialog open={pickerOpen} onOpenChange={setPickerOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <div className="flex items-center justify-between pr-7">
              <DialogTitle className="flex items-center gap-2">
                <Send className="size-4 text-sky-600 dark:text-sky-400" />
                <span>Telegram Bot Yetkazish</span>
              </DialogTitle>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                disabled={loading}
                onClick={() => void refreshStatus()}
                title="Holatni yangilash"
              >
                <RefreshCw
                  className={loading ? "size-3.5 animate-spin" : "size-3.5"}
                />
              </Button>
            </div>
            <DialogDescription className="text-xs">
              Kompyuterdan yuborilgan yoki fonda tayyor bo'lgan natijalar
              tanlangan Telegram chatga avtomatik keladi.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            {/* Bot status banner */}
            <div className="flex items-center justify-between rounded-lg border bg-muted/30 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <span
                  className={`size-2 rounded-full ${
                    botOnline ? "bg-emerald-500" : "bg-amber-500"
                  }`}
                />
                <span className="font-medium">
                  {botOnline ? "Bot faol (online)" : "Bot aloqasi kutilyapti"}
                </span>
              </div>
              {botUsername && (
                <a
                  href={`https://t.me/${botUsername}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-mono text-[11px] text-sky-600 hover:underline dark:text-sky-400"
                >
                  @{botUsername}
                </a>
              )}
            </div>

            {/* Recipients list */}
            <div className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">
                Qabul qiluvchi ({recipients.length} ta ulangan):
              </Label>
              {recipients.length === 0 ? (
                <div className="rounded-lg border border-dashed p-4 text-center text-xs text-muted-foreground">
                  Hali ulangan Telegram profil topilmadi. Botga{" "}
                  <code className="rounded bg-muted px-1 py-0.5 font-mono">
                    /start
                  </code>{" "}
                  yuboring yoki quyidagi 1-bosish tugmasidan foydalaning.
                </div>
              ) : (
                <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
                  {recipients.map((rec) => {
                    const isSelected = rec.chat_id === selectedChatId
                    const isGroup =
                      rec.chat_type === "group" ||
                      rec.chat_type === "supergroup"
                    return (
                      <button
                        key={rec.chat_id}
                        type="button"
                        onClick={() => {
                          setSelectedChatId(rec.chat_id)
                          toast.success(
                            `Telegram qabul qiluvchi: ${rec.name}`
                          )
                        }}
                        className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-xs transition-colors ${
                          isSelected
                            ? "border-sky-500/60 bg-sky-500/10"
                            : "bg-card hover:bg-muted/50"
                        }`}
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          {isGroup ? (
                            <Users className="size-4 shrink-0 text-sky-600 dark:text-sky-400" />
                          ) : (
                            <User className="size-4 shrink-0 text-muted-foreground" />
                          )}
                          <div className="min-w-0">
                            <div className="truncate font-medium">
                              {rec.name}
                            </div>
                            <div className="truncate text-[11px] text-muted-foreground">
                              {rec.username
                                ? `@${rec.username}`
                                : `ID: ${rec.chat_id}`}
                              {isGroup ? " · Guruh" : ""}
                            </div>
                          </div>
                        </div>
                        {isSelected && (
                          <Badge
                            variant="secondary"
                            className="shrink-0 gap-1 border-sky-500/30 bg-sky-500/15 text-[10px] text-sky-700 dark:text-sky-300"
                          >
                            <Check className="size-3" />
                            Faol
                          </Badge>
                        )}
                      </button>
                    )
                  })}
                </div>
              )}
            </div>

            {/* 1-click link section */}
            <div className="space-y-2 rounded-lg border bg-muted/20 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium">
                  Yangi Telegram hisob ulash
                </span>
                <Button
                  type="button"
                  size="xs"
                  variant="secondary"
                  disabled={creatingLink}
                  onClick={() => void handleCreateLink()}
                >
                  {creatingLink ? (
                    <Loader2 className="size-3 animate-spin" />
                  ) : (
                    <Link2 className="size-3" />
                  )}
                  <span>1-bosishda ulash</span>
                </Button>
              </div>

              {linkToken && (
                <div className="space-y-1.5 rounded-md border border-sky-500/30 bg-sky-500/5 p-2.5 text-[11px]">
                  <div className="flex items-center gap-1.5 font-medium text-sky-700 dark:text-sky-300">
                    <Loader2 className="size-3 animate-spin" />
                    <span>Botda «Start» bosilishi kutilmoqda...</span>
                  </div>
                  {linkToken.deep_link_url ? (
                    <a
                      href={linkToken.deep_link_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-sky-600 underline dark:text-sky-400"
                    >
                      <ExternalLink className="size-3" />
                      <span>Telegram botni ochish</span>
                    </a>
                  ) : (
                    <p className="text-muted-foreground">
                      Botga quyidagini yuboring:{" "}
                      <code className="rounded bg-muted px-1 py-0.5 font-mono">
                        /start link_{linkToken.token}
                      </code>
                    </p>
                  )}
                </div>
              )}

              <p className="text-[11px] text-muted-foreground">
                <strong>Ishchi guruh ulash:</strong> Botni sex/buyurtmalar
                guruhiga qo'shing va guruhda{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono">
                  /link_group
                </code>{" "}
                yozing.
              </p>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}

/**
 * Pre-run toggle for long-running tasks (AI Design, Val Montaji, VDP, PDF Krivoy).
 * When enabled, the server automatically sends outputs to Telegram on completion
 * even if the user closes the browser tab.
 */
interface TelegramNotifyToggleProps {
  id: string
  checked: boolean
  onCheckedChange: (next: boolean) => void
  className?: string
  compact?: boolean
}

export function TelegramNotifyToggle({
  id,
  checked,
  onCheckedChange,
  className = "",
  compact = false,
}: TelegramNotifyToggleProps) {
  const { selectedRecipient, botOnline, setPickerOpen } = useTelegram()

  function handleToggle(next: boolean) {
    if (next && !selectedRecipient) {
      setPickerOpen(true)
      toast.info(
        "Avval Telegram qabul qiluvchini tanlang yoki botni ulang, keyin qayta yoqing."
      )
      return
    }
    onCheckedChange(next)
  }

  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 ${
        checked
          ? "border-sky-500/40 bg-sky-500/5"
          : "border-border bg-muted/20"
      } ${className}`}
    >
      <div className="flex items-center gap-2">
        <Switch id={id} checked={checked} onCheckedChange={handleToggle} />
        <Label
          htmlFor={id}
          className="flex cursor-pointer items-center gap-1.5 text-xs font-medium"
        >
          <BellRing
            className={`size-3.5 ${
              checked
                ? "text-sky-600 dark:text-sky-400"
                : "text-muted-foreground"
            }`}
          />
          <span>
            {compact
              ? "Tayyor bo'lgach Telegram'ga yuborish"
              : "Tayyor bo'lganda natijani Telegram botga yuborish"}
          </span>
        </Label>
      </div>

      <button
        type="button"
        onClick={() => setPickerOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-md border bg-background/80 px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:border-sky-500/50 hover:text-foreground"
        title="Telegram qabul qiluvchini o'zgartirish"
      >
        <span
          className={`size-1.5 rounded-full ${
            botOnline ? "bg-emerald-500" : "bg-amber-500"
          }`}
        />
        <span className="max-w-[140px] truncate">
          {selectedRecipient ? selectedRecipient.name : "Botni ulash"}
        </span>
      </button>
    </div>
  )
}

/**
 * Post-job 1-click "Send to Telegram Bot" button usable across all 13 utilities & Recent Jobs.
 */
interface TelegramSendButtonProps {
  jobId: string
  filenames?: string[]
  title?: string
  note?: string
  includeCdr?: boolean
  cdrVersion?: number
  label?: string
  size?: "xs" | "sm" | "default"
  variant?: "default" | "secondary" | "outline" | "ghost"
  className?: string
}

export function TelegramSendButton({
  jobId,
  filenames,
  title,
  note,
  includeCdr = false,
  cdrVersion = 18,
  label = "Telegram botga yuborish",
  size = "sm",
  variant = "outline",
  className = "",
}: TelegramSendButtonProps) {
  const { sendJobToTelegram, selectedRecipient } = useTelegram()
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState(false)

  async function handleClick() {
    if (sending) return
    setSending(true)
    try {
      const ok = await sendJobToTelegram({
        jobId,
        filenames,
        title,
        note,
        includeCdr,
        cdrVersion,
      })
      if (ok) {
        setSent(true)
        window.setTimeout(() => setSent(false), 4000)
      }
    } finally {
      setSending(false)
    }
  }

  return (
    <Button
      type="button"
      size={size}
      variant={variant}
      disabled={sending}
      onClick={() => void handleClick()}
      className={`gap-1.5 ${
        variant === "outline"
          ? "border-sky-500/40 text-sky-700 hover:bg-sky-500/10 dark:text-sky-300"
          : ""
      } ${className}`}
      title={
        selectedRecipient
          ? `Natijani ${selectedRecipient.name} Telegram'iga yuborish`
          : "Telegram botga yuborish"
      }
    >
      {sending ? (
        <Loader2 className="size-3.5 animate-spin" />
      ) : sent ? (
        <Check className="size-3.5 text-emerald-600" />
      ) : (
        <Send className="size-3.5" />
      )}
      <span>{sent ? "Yuborildi" : label}</span>
    </Button>
  )
}

/**
 * 1-click Telegram send button for files inside Claude Terminal `outputs/`.
 */
export function TelegramTerminalSendButton({
  filename,
  className = "",
}: {
  filename: string
  className?: string
}) {
  const { sendTerminalOutputToTelegram, selectedRecipient } = useTelegram()
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState(false)

  async function handleClick() {
    if (sending) return
    setSending(true)
    try {
      const ok = await sendTerminalOutputToTelegram({ filename })
      if (ok) {
        setSent(true)
        window.setTimeout(() => setSent(false), 4000)
      }
    } finally {
      setSending(false)
    }
  }

  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={sending}
      onClick={() => void handleClick()}
      className={`h-6 gap-1 border-sky-500/40 px-2 text-[11px] text-sky-700 hover:bg-sky-500/10 dark:text-sky-300 ${className}`}
      title={
        selectedRecipient
          ? `${filename} faylini ${selectedRecipient.name} Telegram'iga yuborish`
          : "Telegram botga yuborish"
      }
    >
      {sending ? (
        <Loader2 className="size-3 animate-spin" />
      ) : sent ? (
        <Check className="size-3 text-emerald-600" />
      ) : (
        <Send className="size-3" />
      )}
      <span>{sent ? "Yuborildi" : "Telegram"}</span>
    </Button>
  )
}
