import { useCallback, useEffect, useState } from "react"
import { ThemeProvider } from "next-themes"

import { AiDesignTab } from "@/components/AiDesignTab"
import { AppSidebar, type TabKey } from "@/components/AppSidebar"
import { BleedTab } from "@/components/BleedTab"
import { ColorTab } from "@/components/ColorTab"
import { ExtractorTab } from "@/components/ExtractorTab"
import { FolderTab } from "@/components/FolderTab"
import { GearsTab } from "@/components/GearsTab"
import { LabelImpTab } from "@/components/LabelImpTab"
import { LoginDialog } from "@/components/LoginDialog"
import { ModeToggle } from "@/components/ModeToggle"
import { PdfPrepTab } from "@/components/PdfPrepTab"
import { PrintImpTab } from "@/components/PrintImpTab"
import { ProofTab } from "@/components/ProofTab"
import { RecentJobsSheet } from "@/components/RecentJobsSheet"
import { ResizerTab } from "@/components/ResizerTab"
import { SelaTab } from "@/components/SelaTab"
import { TelegramProvider } from "@/components/TelegramContext"
import { TelegramHeaderControl } from "@/components/TelegramControls"
import { VdpTab } from "@/components/VdpTab"
import { VectorCraftTab } from "@/components/VectorCraftTab"
import { Separator } from "@/components/ui/separator"
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import {
  setUnauthorizedHandler,
  type AuthStatusResponse,
  type BleedDielineHandoff,
  type ColorStudioHandoff,
  type ExtractorHandoff,
  type FolderHandoff,
  type LabelHandoff,
  type PdfPrepHandoff,
  type PrintHandoff,
  type ProofHandoff,
  type ResizerHandoff,
  type VdpHandoff,
  type VectorCraftHandoff,
} from "@/lib/api"

const TAB_TITLES: Record<TabKey, string> = {
  sela: "Sela Etiketka",
  folder: "Buklama Etiketka (Center-Fold / Loop-Fold)",
  extractor: "Dizayn va Pichoq Ajratish",
  resizer: "Ramka O'lchami",
  "pdf-prep": "PDF Ustasi (Sahifa + Krivoy)",
  "color-studio": "Rang Ustasi (Tahlil, Birlashtirish va Plyonka)",
  "bleed-dieline": "Bleed & Pichoq (Avto-Bleed, CutContour, Bigovka)",
  vdp: "Razmer & Shtrixkod (Universal VDP)",
  proof: "Tasdiqlash Blankasi (Client Proof Sheet)",
  "label-imp": "Val Montaji",
  "print-imp": "Varaq Montaji",
  "ai-design": "AI Dizayn & Skills (Claude Code + VectorCraft MCP)",
  vectorcraft: "VectorCraft Web Muharriri",
  gears: "Vallar (Gears)",
}

export default function App() {
  const [activeTab, setActiveTab] = useState<TabKey>("sela")
  const [authEnabled, setAuthEnabled] = useState(false)
  const [authenticated, setAuthenticated] = useState(false)
  const [authChecked, setAuthChecked] = useState(false)
  const [labelHandoff, setLabelHandoff] = useState<LabelHandoff | null>(null)
  const [printHandoff, setPrintHandoff] = useState<PrintHandoff | null>(null)
  const [extractorHandoff, setExtractorHandoff] =
    useState<ExtractorHandoff | null>(null)
  const [resizerHandoff, setResizerHandoff] = useState<ResizerHandoff | null>(
    null
  )
  const [folderHandoff, setFolderHandoff] = useState<FolderHandoff | null>(null)
  const [pdfPrepHandoff, setPdfPrepHandoff] = useState<PdfPrepHandoff | null>(
    null
  )
  const [vdpHandoff, setVdpHandoff] = useState<VdpHandoff | null>(null)
  const [colorHandoff, setColorHandoff] = useState<ColorStudioHandoff | null>(
    null
  )
  const [bleedHandoff, setBleedHandoff] = useState<BleedDielineHandoff | null>(
    null
  )
  const [proofHandoff, setProofHandoff] = useState<ProofHandoff | null>(null)
  const [vectorCraftHandoff, setVectorCraftHandoff] =
    useState<VectorCraftHandoff | null>(null)

  const checkAuth = useCallback(async () => {
    try {
      const res = await fetch("/api/auth/status")
      const data: AuthStatusResponse = await res.json()
      setAuthEnabled(data.auth_enabled)
      setAuthenticated(data.authenticated)
    } catch {
      setAuthenticated(true)
    } finally {
      setAuthChecked(true)
    }
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(() => setAuthenticated(false))
    void checkAuth()
  }, [checkAuth])

  async function handleLogout() {
    await fetch("/api/auth/logout", { method: "POST" })
    window.location.reload()
  }

  function handleSendToLabelImp(handoff: LabelHandoff) {
    setLabelHandoff(handoff)
    setActiveTab("label-imp")
  }

  function handleSendToPrintImp(handoff: PrintHandoff) {
    setPrintHandoff(handoff)
    setActiveTab("print-imp")
  }

  function handleSendToExtractor(handoff: ExtractorHandoff) {
    setExtractorHandoff(handoff)
    setActiveTab("extractor")
  }

  function handleSendToResizer(handoff: ResizerHandoff) {
    setResizerHandoff(handoff)
    setActiveTab("resizer")
  }

  function handleSendToFolder(handoff: FolderHandoff) {
    setFolderHandoff(handoff)
    setActiveTab("folder")
  }

  function handleSendToPdfPrep(handoff: PdfPrepHandoff) {
    setPdfPrepHandoff(handoff)
    setActiveTab("pdf-prep")
  }

  function handleSendToVdp(handoff: VdpHandoff) {
    setVdpHandoff(handoff)
    setActiveTab("vdp")
  }

  function handleSendToColorStudio(handoff: ColorStudioHandoff) {
    setColorHandoff(handoff)
    setActiveTab("color-studio")
  }

  function handleSendToBleed(handoff: BleedDielineHandoff) {
    setBleedHandoff(handoff)
    setActiveTab("bleed-dieline")
  }

  function handleSendToProof(handoff: ProofHandoff) {
    setProofHandoff(handoff)
    setActiveTab("proof")
  }

  function handleOpenInVectorCraft(handoff: VectorCraftHandoff) {
    setVectorCraftHandoff(handoff)
    setActiveTab("vectorcraft")
  }

  const appReady = authChecked && authenticated

  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem>
      <TooltipProvider>
        <TelegramProvider ready={appReady}>
          <SidebarProvider>
          <AppSidebar
            activeTab={activeTab}
            onSelectTab={setActiveTab}
            authEnabled={authEnabled}
            onLogout={() => void handleLogout()}
          />

          <SidebarInset>
            <header className="sticky top-0 z-10 flex h-12 shrink-0 items-center justify-between gap-2 border-b bg-background/95 px-4 backdrop-blur-xs">
              <div className="flex items-center gap-2">
                <SidebarTrigger className="-ml-1" />
                <Separator orientation="vertical" className="mr-2 h-4" />
                <span className="text-sm font-medium">
                  {TAB_TITLES[activeTab]}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <TelegramHeaderControl />
                <RecentJobsSheet
                  ready={appReady}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToExtractor={handleSendToExtractor}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToProof={handleSendToProof}
                />
                <ModeToggle />
              </div>
            </header>

            <main
              className={`mx-auto w-full flex-1 p-4 md:p-6 ${
                activeTab === "label-imp" ||
                activeTab === "extractor" ||
                activeTab === "resizer" ||
                activeTab === "folder" ||
                activeTab === "pdf-prep" ||
                activeTab === "color-studio" ||
                activeTab === "bleed-dieline" ||
                activeTab === "vdp" ||
                activeTab === "proof" ||
                activeTab === "ai-design" ||
                activeTab === "vectorcraft"
                  ? "max-w-[1800px]"
                  : "max-w-6xl"
              }`}
            >
              <div className={activeTab === "sela" ? "block" : "hidden"}>
                <SelaTab
                  ready={appReady}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div className={activeTab === "folder" ? "block" : "hidden"}>
                <FolderTab
                  handoff={folderHandoff}
                  onClearHandoff={() => setFolderHandoff(null)}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div className={activeTab === "extractor" ? "block" : "hidden"}>
                <ExtractorTab
                  handoff={extractorHandoff}
                  onClearHandoff={() => setExtractorHandoff(null)}
                  onSendToResizer={handleSendToResizer}
                  onSendToFolder={handleSendToFolder}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                />
              </div>

              <div className={activeTab === "resizer" ? "block" : "hidden"}>
                <ResizerTab
                  handoff={resizerHandoff}
                  onClearHandoff={() => setResizerHandoff(null)}
                  onSendToFolder={handleSendToFolder}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                />
              </div>

              <div className={activeTab === "pdf-prep" ? "block" : "hidden"}>
                <PdfPrepTab
                  handoff={pdfPrepHandoff}
                  onClearHandoff={() => setPdfPrepHandoff(null)}
                  onSendToExtractor={handleSendToExtractor}
                  onSendToResizer={handleSendToResizer}
                  onSendToFolder={handleSendToFolder}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                />
              </div>

              <div className={activeTab === "color-studio" ? "block" : "hidden"}>
                <ColorTab
                  handoff={colorHandoff}
                  onClearHandoff={() => setColorHandoff(null)}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToBleed={handleSendToBleed}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div
                className={activeTab === "bleed-dieline" ? "block" : "hidden"}
              >
                <BleedTab
                  handoff={bleedHandoff}
                  onClearHandoff={() => setBleedHandoff(null)}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToProof={handleSendToProof}
                  onSendToPdfPrep={handleSendToPdfPrep}
                />
              </div>

              <div className={activeTab === "vdp" ? "block" : "hidden"}>
                <VdpTab
                  handoff={vdpHandoff}
                  onClearHandoff={() => setVdpHandoff(null)}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToResizer={handleSendToResizer}
                  onSendToFolder={handleSendToFolder}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div className={activeTab === "proof" ? "block" : "hidden"}>
                <ProofTab
                  handoff={proofHandoff}
                  onClearHandoff={() => setProofHandoff(null)}
                />
              </div>

              <div className={activeTab === "label-imp" ? "block" : "hidden"}>
                <LabelImpTab
                  handoff={labelHandoff}
                  onClearHandoff={() => setLabelHandoff(null)}
                />
              </div>

              <div className={activeTab === "print-imp" ? "block" : "hidden"}>
                <PrintImpTab
                  ready={appReady}
                  handoff={printHandoff}
                  onClearHandoff={() => setPrintHandoff(null)}
                />
              </div>

              <div className={activeTab === "ai-design" ? "block" : "hidden"}>
                <AiDesignTab
                  ready={appReady}
                  onOpenInVectorCraft={handleOpenInVectorCraft}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToResizer={handleSendToResizer}
                  onSendToFolder={handleSendToFolder}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div className={activeTab === "vectorcraft" ? "block" : "hidden"}>
                <VectorCraftTab
                  ready={appReady}
                  active={appReady && activeTab === "vectorcraft"}
                  handoff={vectorCraftHandoff}
                  onClearHandoff={() => setVectorCraftHandoff(null)}
                  onSendToLabelImp={handleSendToLabelImp}
                  onSendToPrintImp={handleSendToPrintImp}
                  onSendToResizer={handleSendToResizer}
                  onSendToFolder={handleSendToFolder}
                  onSendToPdfPrep={handleSendToPdfPrep}
                  onSendToVdp={handleSendToVdp}
                  onSendToColorStudio={handleSendToColorStudio}
                  onSendToBleed={handleSendToBleed}
                  onSendToProof={handleSendToProof}
                />
              </div>

              <div className={activeTab === "gears" ? "block" : "hidden"}>
                <GearsTab active={appReady && activeTab === "gears"} />
              </div>
            </main>
          </SidebarInset>

          <LoginDialog
            open={authChecked && !authenticated}
            onSuccess={() => setAuthenticated(true)}
          />
          <Toaster position="bottom-right" richColors />
        </SidebarProvider>
        </TelegramProvider>
      </TooltipProvider>
    </ThemeProvider>
  )
}
