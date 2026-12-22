import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react"
import { toast } from "sonner"

import {
  apiFetch,
  type TelegramDeliveryResponse,
  type TelegramRecipient,
  type TelegramStatusResponse,
} from "@/lib/api"

const STORAGE_CHAT_KEY = "printhub_tg_chat_id"

export interface SendJobToTelegramOptions {
  jobId: string
  filenames?: string[]
  note?: string
  includeCdr?: boolean
  cdrVersion?: number
  title?: string
  chatId?: number
}

export interface SendTerminalToTelegramOptions {
  filename: string
  note?: string
  includeCdr?: boolean
  cdrVersion?: number
  chatId?: number
}

interface TelegramContextValue {
  ready: boolean
  loading: boolean
  botOnline: boolean
  botUsername: string
  botName: string
  recipients: TelegramRecipient[]
  selectedChatId: number | null
  selectedRecipient: TelegramRecipient | null
  setSelectedChatId: (chatId: number | null) => void
  refreshStatus: () => Promise<TelegramStatusResponse | null>
  pickerOpen: boolean
  setPickerOpen: (open: boolean) => void
  sendJobToTelegram: (opts: SendJobToTelegramOptions) => Promise<boolean>
  sendTerminalOutputToTelegram: (
    opts: SendTerminalToTelegramOptions
  ) => Promise<boolean>
}

const TelegramContext = createContext<TelegramContextValue | null>(null)

function loadSavedChatId(): number | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_CHAT_KEY)
    if (!raw) return null
    const parsed = parseInt(raw, 10)
    return Number.isFinite(parsed) ? parsed : null
  } catch {
    return null
  }
}

async function pollDeliveryStatus(
  deliveryId: string,
  maxWaitMs = 25000
): Promise<TelegramDeliveryResponse | null> {
  const deadline = Date.now() + maxWaitMs
  while (Date.now() < deadline) {
    await new Promise((r) => window.setTimeout(r, 900))
    try {
      const res = await apiFetch(
        `/api/telegram/deliveries/${encodeURIComponent(deliveryId)}`
      )
      const data = (await res.json()) as TelegramDeliveryResponse
      if (data.status === "done" || data.status === "failed") {
        return data
      }
    } catch {
      // Transient fetch hiccup; keep polling briefly
    }
  }
  return null
}

export function TelegramProvider({
  ready,
  children,
}: {
  ready: boolean
  children: ReactNode
}) {
  const [loading, setLoading] = useState(false)
  const [botOnline, setBotOnline] = useState(false)
  const [botUsername, setBotUsername] = useState("")
  const [botName, setBotName] = useState("")
  const [recipients, setRecipients] = useState<TelegramRecipient[]>([])
  const [selectedChatId, setSelectedChatIdState] = useState<number | null>(
    loadSavedChatId
  )
  const [pickerOpen, setPickerOpen] = useState(false)
  const fetchedOnceRef = useRef(false)

  const setSelectedChatId = useCallback((chatId: number | null) => {
    setSelectedChatIdState(chatId)
    try {
      if (chatId === null) {
        window.localStorage.removeItem(STORAGE_CHAT_KEY)
      } else {
        window.localStorage.setItem(STORAGE_CHAT_KEY, String(chatId))
      }
    } catch {
      // ignore storage errors
    }
  }, [])

  const refreshStatus =
    useCallback(async (): Promise<TelegramStatusResponse | null> => {
      if (!ready) return null
      setLoading(true)
      try {
        const res = await apiFetch("/api/telegram/status")
        const data = (await res.json()) as TelegramStatusResponse
        setBotOnline(Boolean(data.bot_online))
        setBotUsername(data.bot_username || "")
        setBotName(data.bot_name || "")
        const list = data.recipients ?? []
        setRecipients(list)

        setSelectedChatIdState((prev) => {
          if (prev !== null && list.some((r) => r.chat_id === prev)) {
            return prev
          }
          const nextId = list.length > 0 ? list[0].chat_id : null
          try {
            if (nextId === null) {
              window.localStorage.removeItem(STORAGE_CHAT_KEY)
            } else {
              window.localStorage.setItem(STORAGE_CHAT_KEY, String(nextId))
            }
          } catch {
            // ignore
          }
          return nextId
        })

        return data
      } catch {
        return null
      } finally {
        setLoading(false)
      }
    }, [ready])

  useEffect(() => {
    if (!ready) return
    if (!fetchedOnceRef.current) {
      fetchedOnceRef.current = true
      void refreshStatus()
    }
  }, [ready, refreshStatus])

  const selectedRecipient = useMemo(
    () => recipients.find((r) => r.chat_id === selectedChatId) ?? null,
    [recipients, selectedChatId]
  )

  const finishDeliveryFeedback = useCallback(
    async (
      queued: TelegramDeliveryResponse,
      recipientLabel: string
    ): Promise<boolean> => {
      const toastId = toast.loading(
        `Telegram bot orqali ${recipientLabel} ga yuborilmoqda...`
      )
      const finalState = await pollDeliveryStatus(queued.delivery_id)
      if (!finalState) {
        toast.info(
          botOnline
            ? `Navbatga qo'yildi — fayllar katta bo'lsa biroz vaqt olishi mumkin (${recipientLabel}).`
            : `Navbatga saqlandi — Telegram bot ishga tushishi bilan ${recipientLabel} ga yuboriladi.`,
          { id: toastId }
        )
        return true
      }
      if (finalState.status === "done") {
        toast.success(`Telegram botga yuborildi (${recipientLabel})!`, {
          id: toastId,
        })
        return true
      }
      toast.error(
        finalState.error || "Telegram botga yuborishda xatolik yuz berdi.",
        { id: toastId }
      )
      return false
    },
    [botOnline]
  )

  const sendJobToTelegram = useCallback(
    async (opts: SendJobToTelegramOptions): Promise<boolean> => {
      const targetChatId = opts.chatId ?? selectedChatId
      if (!targetChatId) {
        setPickerOpen(true)
        toast.info("Avval Telegram qabul qiluvchini tanlang yoki botni ulang.")
        return false
      }
      const targetRec = recipients.find((r) => r.chat_id === targetChatId)
      const recipientLabel = targetRec?.name || `Chat ${targetChatId}`
      try {
        const res = await apiFetch("/api/telegram/send-job", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: opts.jobId,
            chat_id: targetChatId,
            filenames: opts.filenames ?? null,
            note: opts.note ?? "",
            include_cdr: Boolean(opts.includeCdr),
            cdr_version: opts.cdrVersion ?? 18,
            title: opts.title ?? "",
          }),
        })
        const queued = (await res.json()) as TelegramDeliveryResponse
        return await finishDeliveryFeedback(queued, recipientLabel)
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : "Telegram'ga yuborishda xatolik"
        )
        return false
      }
    },
    [selectedChatId, recipients, finishDeliveryFeedback]
  )

  const sendTerminalOutputToTelegram = useCallback(
    async (opts: SendTerminalToTelegramOptions): Promise<boolean> => {
      const targetChatId = opts.chatId ?? selectedChatId
      if (!targetChatId) {
        setPickerOpen(true)
        toast.info("Avval Telegram qabul qiluvchini tanlang yoki botni ulang.")
        return false
      }
      const targetRec = recipients.find((r) => r.chat_id === targetChatId)
      const recipientLabel = targetRec?.name || `Chat ${targetChatId}`
      try {
        const res = await apiFetch("/api/telegram/send-terminal-output", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            filename: opts.filename,
            chat_id: targetChatId,
            note: opts.note ?? "",
            include_cdr: Boolean(opts.includeCdr),
            cdr_version: opts.cdrVersion ?? 18,
          }),
        })
        const queued = (await res.json()) as TelegramDeliveryResponse
        return await finishDeliveryFeedback(queued, recipientLabel)
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : "Terminal faylini Telegram'ga yuborishda xatolik"
        )
        return false
      }
    },
    [selectedChatId, recipients, finishDeliveryFeedback]
  )

  const value = useMemo<TelegramContextValue>(
    () => ({
      ready,
      loading,
      botOnline,
      botUsername,
      botName,
      recipients,
      selectedChatId,
      selectedRecipient,
      setSelectedChatId,
      refreshStatus,
      pickerOpen,
      setPickerOpen,
      sendJobToTelegram,
      sendTerminalOutputToTelegram,
    }),
    [
      ready,
      loading,
      botOnline,
      botUsername,
      botName,
      recipients,
      selectedChatId,
      selectedRecipient,
      setSelectedChatId,
      refreshStatus,
      pickerOpen,
      sendJobToTelegram,
      sendTerminalOutputToTelegram,
    ]
  )

  return (
    <TelegramContext.Provider value={value}>
      {children}
    </TelegramContext.Provider>
  )
}

export function useTelegram(): TelegramContextValue {
  const ctx = useContext(TelegramContext)
  if (!ctx) {
    throw new Error("useTelegram must be used within a TelegramProvider")
  }
  return ctx
}
