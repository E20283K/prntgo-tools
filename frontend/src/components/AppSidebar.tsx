import {
  Barcode,
  BookOpen,
  Cog,
  Crop,
  Cylinder,
  Expand,
  FileCheck2,
  LayoutGrid,
  LogOut,
  Palette,
  PenTool,
  Scissors,
  Sparkles,
  Tag,
  Wrench,
} from "lucide-react"

import printgooLogo from "@/assets/printgoo_logo.svg"

import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
} from "@/components/ui/sidebar"

export type TabKey =
  | "sela"
  | "folder"
  | "extractor"
  | "resizer"
  | "pdf-prep"
  | "color-studio"
  | "bleed-dieline"
  | "vdp"
  | "proof"
  | "label-imp"
  | "print-imp"
  | "ai-design"
  | "vectorcraft"
  | "gears"

interface AppSidebarProps {
  activeTab: TabKey
  onSelectTab: (tab: TabKey) => void
  authEnabled: boolean
  onLogout: () => void
}

export function AppSidebar({
  activeTab,
  onSelectTab,
  authEnabled,
  onLogout,
}: AppSidebarProps) {
  return (
    <Sidebar collapsible="icon">
      <SidebarHeader className="justify-center border-b border-sidebar-border px-3 py-2.5 group-data-[collapsible=icon]:h-12 group-data-[collapsible=icon]:px-0 group-data-[collapsible=icon]:py-0">
        <div className="flex items-center select-none group-data-[collapsible=icon]:hidden">
          <img
            src={printgooLogo}
            alt="PrintGoo"
            className="h-14 w-auto max-w-full object-contain"
          />
        </div>
      </SidebarHeader>

      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>Tekstil etiketka</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "sela"}
                  tooltip="Sela Etiketka"
                  onClick={() => onSelectTab("sela")}
                >
                  <Tag />
                  <span>Sela Etiketka</span>
                </SidebarMenuButton>
                <SidebarMenuBadge>1</SidebarMenuBadge>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "folder"}
                  tooltip="Buklama Etiketka (Center-Fold)"
                  onClick={() => onSelectTab("folder")}
                >
                  <BookOpen />
                  <span>Buklama Etiketka</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "label-imp"}
                  tooltip="Val Montaji"
                  onClick={() => onSelectTab("label-imp")}
                >
                  <Cylinder />
                  <span>Val Montaji</span>
                </SidebarMenuButton>
                <SidebarMenuBadge>2</SidebarMenuBadge>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>

        <SidebarGroup>
          <SidebarGroupLabel>Prepress va bosma</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "extractor"}
                  tooltip="Dizayn Ajratish"
                  onClick={() => onSelectTab("extractor")}
                >
                  <Scissors />
                  <span>Dizayn Ajratish</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "resizer"}
                  tooltip="Ramka O'lchami"
                  onClick={() => onSelectTab("resizer")}
                >
                  <Expand />
                  <span>Ramka O'lchami</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "pdf-prep"}
                  tooltip="PDF Ustasi (Sahifa + Krivoy)"
                  onClick={() => onSelectTab("pdf-prep")}
                >
                  <Wrench />
                  <span>PDF Ustasi</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "color-studio"}
                  tooltip="Rang Ustasi (Tahlil + Plyonka)"
                  onClick={() => onSelectTab("color-studio")}
                >
                  <Palette />
                  <span>Rang Ustasi</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "bleed-dieline"}
                  tooltip="Bleed & Pichoq (CutContour)"
                  onClick={() => onSelectTab("bleed-dieline")}
                >
                  <Crop />
                  <span>Bleed & Pichoq</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "vdp"}
                  tooltip="Razmer & Shtrixkod (VDP)"
                  onClick={() => onSelectTab("vdp")}
                >
                  <Barcode />
                  <span>Razmer & Shtrixkod</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "print-imp"}
                  tooltip="Varaq Montaji"
                  onClick={() => onSelectTab("print-imp")}
                >
                  <LayoutGrid />
                  <span>Varaq Montaji</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>

        <SidebarGroup>
          <SidebarGroupLabel>Mijoz va nazorat</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "proof"}
                  tooltip="Tasdiqlash Blankasi (Client Proof)"
                  onClick={() => onSelectTab("proof")}
                >
                  <FileCheck2 />
                  <span>Tasdiqlash Blankasi</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>

        <SidebarGroup>
          <SidebarGroupLabel>AI va VectorCraft</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "ai-design"}
                  tooltip="AI Dizayn & Skills (Claude)"
                  onClick={() => onSelectTab("ai-design")}
                >
                  <Sparkles />
                  <span>AI Dizayn & Skills</span>
                </SidebarMenuButton>
                <SidebarMenuBadge>AI</SidebarMenuBadge>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "vectorcraft"}
                  tooltip="VectorCraft Web Editor"
                  onClick={() => onSelectTab("vectorcraft")}
                >
                  <PenTool />
                  <span>VectorCraft Web</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>

        <SidebarGroup>
          <SidebarGroupLabel>Boshqaruv</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={activeTab === "gears"}
                  tooltip="Vallar (Gears)"
                  onClick={() => onSelectTab("gears")}
                >
                  <Cog />
                  <span>Vallar (Gears)</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>

      {authEnabled && (
        <SidebarFooter className="border-t border-sidebar-border">
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton tooltip="Chiqish" onClick={onLogout}>
                <LogOut />
                <span>Chiqish</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarFooter>
      )}

      <SidebarRail />
    </Sidebar>
  )
}
