export interface SelaTemplate {
  name: string
  size_kb: number
}

export interface SelaGeneralSetItem {
  name: string
  label: string
}

export interface SelaSostavGroup {
  key: string
  label: string
  files: string[]
}

export interface SelaConfigResponse {
  templates: SelaTemplate[]
  set_catalog: {
    general: SelaGeneralSetItem[]
    sostav_groups: SelaSostavGroup[]
  }
}

export interface SelaQueueItem {
  artikul: string
  colour: string
  size: string
  barcode: string
  qty: number
  general_sets?: string[]
  sostav_key?: string | null
}

export interface SelaGenerateResponse {
  job_id: string
  output_file: string
  preview_file: string
  total_labels: number
  page_count: number
  size_kb: number
}

export interface LabelHandoff {
  job_id: string
  filename: string
  filenames?: string[]
  total_labels: number
  source_label?: string
}

export interface ExtractorHandoff {
  job_id: string
  filename: string
  source_label?: string
}

export interface PrintHandoff {
  job_id: string
  front_filenames: string[]
  dieline_filename?: string | null
  trim_w_mm?: number | null
  trim_h_mm?: number | null
  source_label?: string
}

export type AnchorPoint =
  | "top-left"
  | "top-center"
  | "top-right"
  | "middle-left"
  | "center"
  | "middle-right"
  | "bottom-left"
  | "bottom-center"
  | "bottom-right"

export type ResizerMode = "exact" | "delta"
export type ResizerBorderMode = "auto" | "always" | "none"
export type ResizerStitchStyle = "dashed" | "ticks"

export interface ResizerHandoff {
  job_id: string
  filenames: string[]
  source_label?: string
}

export interface ResizerSourceFileMeta {
  file_index: number
  orig_filename: string
  stored_filename: string
  page_count: number
}

export interface ResizerInspectItem {
  id: string
  index: number
  file_index: number
  filename: string
  stored_filename: string
  page_index: number
  page_number: number
  total_pages_in_file: number
  label: string
  width_mm: number
  height_mm: number
  has_outer_border: boolean
  border_color_hex?: string | null
  border_width_mm: number
  has_background_fill: boolean
  background_fill_hex?: string | null
  content_bbox_mm?: [number, number, number, number] | null
  preview_file: string
  preview_px: [number, number]
}

export interface ResizerInspectResponse {
  source_job_id: string
  tool: string
  files_count: number
  total_pages: number
  source_files: ResizerSourceFileMeta[]
  items: ResizerInspectItem[]
}

export interface ResizerOutputItem {
  index: number
  id: string
  label: string
  source_filename: string
  page_index: number
  orig_width_mm: number
  orig_height_mm: number
  width_mm: number
  height_mm: number
  pad_left_mm: number
  pad_right_mm: number
  pad_top_mm: number
  pad_bottom_mm: number
  anchor: AnchorPoint
  filename: string
  thumb_file: string
  size_kb: number
}

export interface ResizerRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  items_count: number
  items: ResizerOutputItem[]
  output_files: ExtractorOutputFileItem[]
  resized_files: string[]
  combined_file?: string | null
  primary_file: string
  zip_file?: string | null
}

export interface ExtractorHoleInfo {
  center_x_mm: number
  center_y_mm: number
  diameter_mm: number
}

export interface ExtractorCandidate {
  id: string
  page_index: number
  role: "design" | "dieline"
  label: string
  bbox_mm: [number, number, number, number]
  width_mm: number
  height_mm: number
  has_outer_border: boolean
  has_fill: boolean
  fill_color_hex?: string | null
  interior_paths_count: number
  interior_texts_count: number
  has_hole: boolean
  holes_count: number
  holes: ExtractorHoleInfo[]
  confidence: number
  matches_text_hint: boolean
  selected_by_default: boolean
}

export interface ExtractorPageMeta {
  page_index: number
  page_number: number
  width_mm: number
  height_mm: number
  preview_file: string
  preview_px: [number, number]
  dimension_hints: Array<[number, number]>
  candidates_count: number
  designs_count: number
  dielines_count: number
}

export interface ExtractorInspectResponse {
  source_job_id: string
  filename: string
  page_count: number
  pages: ExtractorPageMeta[]
  candidates: ExtractorCandidate[]
}

export interface ExtractorExtractedItem {
  index: number
  id: string
  label: string
  role: "design" | "dieline"
  page_index: number
  width_mm: number
  height_mm: number
  bleed_mm: number
  filename: string
  thumb_file: string
  size_kb: number
}

export interface ExtractorOutputFileItem extends OutputFileItem {
  role?: string
  width_mm?: number
  height_mm?: number
  thumb_file?: string | null
}

export interface ExtractorRunResponse {
  job_id: string
  source_job_id: string
  source_filename: string
  items_count: number
  items: ExtractorExtractedItem[]
  output_files: ExtractorOutputFileItem[]
  design_files: string[]
  dieline_files: string[]
  combined_designs_file?: string | null
  combined_all_file?: string | null
  primary_design_file: string
  zip_file?: string | null
}

export interface LabelInspectDesign {
  index?: number
  display_name: string
  width_mm: number
  length_mm: number
  orig_width_mm?: number
  orig_length_mm?: number
  rotation_deg?: number
  recommended_gear: number | null
  recommended_copies: number | null
  printing_length_mm?: number | null
  film_length_mm?: number | null
}

export interface LabelInspectResponse {
  designs: LabelInspectDesign[]
  ghostscript?: {
    available: boolean
    path?: string | null
    version?: string | null
  }
  fonts_count?: number
  font_names?: string[]
  unembedded_fonts?: string[]
}

export interface RecentJobPdfFile {
  filename: string
  size_kb: number
}

export interface RecentJobItem {
  job_id: string
  tool: string
  created_at: number
  primary_file?: string | null
  pdf_files: RecentJobPdfFile[]
  pdf_count: number
  zip_file?: string | null
  summary: string
}

export interface RecentJobsResponse {
  jobs: RecentJobItem[]
}

export interface OutputFileItem {
  filename: string
  size_kb: number
  preview_file?: string | null
}

export interface LabelRunDesign {
  design_name: string
  width_mm: number
  length_mm: number
  rotation_deg?: number
  gear: number
  copies: number
  printing_length_mm: number
  film_length_mm: number
  colors: string[]
  grayscale_passed: boolean
}

export interface LabelRunResponse {
  job_id: string
  output_files: OutputFileItem[]
  zip_file?: string | null
  designs: LabelRunDesign[]
  converted_to_curves?: boolean
  prepress_cleaned?: boolean
  output_fonts_count?: number
}

export interface LabelRunStatusResponse {
  run_id: string
  status: "running" | "done" | "error"
  current: number
  total: number
  percent: number
  message: string
  elapsed_sec: number
  result?: LabelRunResponse | null
  error?: string | null
}

export interface PrintPreset {
  name: string
  description: string
  sheet_w: number
  sheet_h: number
  gripper: number
  inner_bleed: number
  outer_bleed: number
  gutter: number
  style: string
  category: string
  cut_style: string
}

export interface PrintPresetsResponse {
  presets: Record<string, PrintPreset>
  ghostscript?: {
    available: boolean
    path?: string | null
    version?: string | null
  }
}

export interface PrintPreflightIssue {
  severity: "ERROR" | "WARNING" | "INFO" | string
  message: string
}

export interface PrintPreflightResponse {
  page_count: number
  trim_box_mm: [number, number]
  detected_bleed_mm: number
  colors: Array<{ name: string }>
  issues: PrintPreflightIssue[]
  dieline_trim?: {
    trim_w_mm: number
    trim_h_mm: number
  } | null
}

export interface PrintRunResponse {
  job_id: string
  cols: number
  rows: number
  items_per_sheet: number
  rotation: number
  calculated_sheets: number
  output_files: OutputFileItem[]
  zip_file?: string | null
  converted_to_curves?: boolean
  prepress_cleaned?: boolean
  output_fonts_count?: number
}

export interface GearItem {
  gear: number
  pitch_diameter: number
  plate_thickness: number
  cylinder_diameter: number
  film_length: number
  printing_length: number
  available: boolean
}

export interface GearsResponse {
  gears: GearItem[]
}

export interface AuthStatusResponse {
  auth_enabled: boolean
  authenticated: boolean
}

let unauthorizedHandler: (() => void) | null = null

export function setUnauthorizedHandler(fn: () => void) {
  unauthorizedHandler = fn
}

export async function apiFetch(
  url: string,
  options: RequestInit = {}
): Promise<Response> {
  const res = await fetch(url, options)
  if (res.status === 401) {
    unauthorizedHandler?.()
    throw new Error("Tizimga kirish talab qilinadi.")
  }
  if (!res.ok) {
    let detail = `Xatolik (${res.status})`
    try {
      const data = await res.json()
      if (data.detail) detail = String(data.detail)
    } catch {
      // ignore json parse errors
    }
    throw new Error(detail)
  }
  return res
}

export async function apiJson<T>(
  url: string,
  options: RequestInit = {}
): Promise<T> {
  const res = await apiFetch(url, options)
  return (await res.json()) as T
}

export function jobFileUrl(
  jobId: string,
  filename: string,
  inline = false
): string {
  const base = `/api/jobs/${jobId}/files/${encodeURIComponent(filename)}`
  return inline ? `${base}?inline=true` : base
}

export function selaSetPreviewUrl(filename: string): string {
  return `/api/sela/set-preview/${encodeURIComponent(filename)}`
}

export function selaSetPreviewImgUrl(filename: string, dpi = 150): string {
  return `/api/sela/set-preview/${encodeURIComponent(filename)}?format=png&dpi=${dpi}`
}

export interface CorelExportOptions {
  filename?: string
  version?: number
  ask?: boolean
}

export function jobCdrBundleUrl(
  jobId: string,
  options: CorelExportOptions = {}
): string {
  const params = new URLSearchParams()
  if (options.filename) params.set("filename", options.filename)
  params.set("version", String(options.version ?? 18))
  if (options.ask) params.set("ask", "true")
  return `/api/jobs/${encodeURIComponent(jobId)}/cdr-bundle?${params.toString()}`
}

export function standaloneCdrConverterUrl(
  version = 18,
  ask = false
): string {
  const params = new URLSearchParams()
  params.set("version", String(version))
  if (ask) params.set("ask", "true")
  return `/api/corel/standalone-converter?${params.toString()}`
}

// ---------------------------------------------------------------------------
// AI Design Studio (Claude Code + VectorCraft MCP + Skills & Assets)
// ---------------------------------------------------------------------------
export interface ClaudeLoginSessionState {
  status: "idle" | "waiting_for_code" | "completed" | "error" | string
  oauth_url?: string | null
  message: string
  output: string
}

export interface AiDesignStatusResponse {
  claude_cli: {
    installed: boolean
    version: string
  }
  vectorcraft_cli: {
    installed: boolean
    version: string
  }
  vectorcraft_web: {
    installed: boolean
    url: string
  }
  auth: {
    authenticated: boolean
    auth_method: string
    account_info: string
    has_saved_oauth_token: boolean
    has_saved_api_key: boolean
    masked_oauth_token: string
    masked_api_key: string
    login_session: ClaudeLoginSessionState
  }
  workspace_dir: string
  skills_count: number
  assets_count: number
  fonts_count?: number
  vtracer_installed?: boolean
}

export interface AiSkillFileItem {
  name: string
  size_kb: number
}

export interface AiSkillSummary {
  slug: string
  name: string
  description: string
  has_skill_md: boolean
  extra_files: AiSkillFileItem[]
  updated_at: number
}

export interface AiSkillDetail {
  slug: string
  name: string
  description: string
  content: string
  extra_files: AiSkillFileItem[]
}

export interface AiAssetItem {
  name: string
  ext: string
  size_kb: number
  updated_at: number
}

export interface AiDesignOutputFile {
  filename: string
  ext: string
  size_kb: number
  preview_file?: string | null
}

export interface AiDesignGenerateResponse {
  job_id: string
  assistant_reply: string
  duration_sec: number
  cost_usd?: number | null
  num_turns?: number | null
  conversion_notes: string[]
  routing?: {
    mode: string
    skills: string[]
    skipped_skills: string[]
    reason: string
    auto_routed: boolean
  }
  width_mm?: number | null
  height_mm?: number | null
  output_files: AiDesignOutputFile[]
  vectorcraft_file?: string | null
  pdf_file?: string | null
  pdf_files?: string[]
  svg_file?: string | null
  preview_file?: string | null
  zip_file?: string | null
}

export interface VectorCraftHandoff {
  filename: string
  downloadUrl: string
  sourceLabel?: string
}

export function aiAssetFileUrl(filename: string): string {
  return `/api/ai-design/assets/${encodeURIComponent(filename)}`
}

export interface AiTerminalUploadItem {
  name?: string
  filename?: string
  ext?: string
  rel_path?: string
  mention: string
  size_kb: number
  updated_at?: number
}

export interface AiTerminalOutputItem {
  filename: string
  stem: string
  ext: string
  size_kb: number
  updated_at: number
  preview_file?: string | null
}

export function terminalOutputFileUrl(filename: string, inline = false): string {
  // `filename` may include subfolders of outputs/, so keep the slashes
  const path = filename.split("/").map(encodeURIComponent).join("/")
  const base = `/api/ai-design/terminal/outputs/${path}`
  return inline ? `${base}?inline=true` : base
}

// ---------------------------------------------------------------------------
// Phase 1A: Buklama Etiketka (Folded Label Builder)
// ---------------------------------------------------------------------------
export type FoldPreset =
  | "vertical-bottom-fold"
  | "vertical-top-fold"
  | "horizontal-book"
  | "end-fold"

export type FoldMarkStyle = "dashed" | "ticks" | "none"

export interface FolderHandoff {
  job_id: string
  filenames: string[]
  source_label?: string
}

export interface FolderInspectPage {
  id: string
  index: number
  file_index: number
  filename: string
  stored_filename: string
  page_index: number
  page_number: number
  total_pages_in_file: number
  label: string
  width_mm: number
  height_mm: number
  has_outer_border: boolean
  border_color_hex?: string | null
  border_width_mm: number
  has_background_fill: boolean
  background_fill_hex?: string | null
  preview_file: string
  preview_px: [number, number]
}

export interface FolderInspectResponse {
  source_job_id: string
  tool: string
  files_count: number
  total_pages: number
  source_files: ResizerSourceFileMeta[]
  pages: FolderInspectPage[]
}

export interface FolderOutputItem {
  index: number
  label: string
  front_label: string
  back_label?: string | null
  preset: FoldPreset
  width_mm: number
  height_mm: number
  filename: string
  thumb_file: string
  size_kb: number
}

export interface FolderRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  items_count: number
  items: FolderOutputItem[]
  output_files: ExtractorOutputFileItem[]
  folded_files: string[]
  combined_file?: string | null
  primary_file: string
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Phase 1B & 1C: PDF Ustasi (Page Organizer & Prepress Fixer)
// ---------------------------------------------------------------------------
export interface PdfPrepHandoff {
  job_id: string
  filenames: string[]
  source_label?: string
  initial_mode?: "organize" | "fix"
}

export interface GhostscriptInfo {
  available: boolean
  path?: string | null
  version?: string | null
}

export interface PrepressLowDpiImage {
  page_number: number
  width_px: number
  height_px: number
  effective_dpi: number
  filename?: string
}

export interface PrepressAuditSummary {
  page_count: number
  fonts_count: number
  font_names: string[]
  rgb_objects_count: number
  cmyk_objects_count: number
  gray_objects_count: number
  spot_color_names: string[]
  rich_black_count: number
  hairline_count: number
  fullpage_clip_count: number
  low_dpi_images: PrepressLowDpiImage[]
}

export interface PdfPrepSourceFileMeta extends ResizerSourceFileMeta {
  size_kb: number
  audit: PrepressAuditSummary
}

export interface PdfPrepInspectPage {
  id: string
  index: number
  file_index: number
  filename: string
  stored_filename: string
  page_index: number
  page_number: number
  total_pages_in_file: number
  label: string
  width_mm: number
  height_mm: number
  rotation: number
  preview_file: string
  preview_px: [number, number]
}

export interface PdfPrepInspectResponse {
  source_job_id: string
  tool: string
  files_count: number
  total_pages: number
  ghostscript: GhostscriptInfo
  source_files: PdfPrepSourceFileMeta[]
  pages: PdfPrepInspectPage[]
  aggregate_audit: PrepressAuditSummary
}

export interface PdfPrepOrganizeResponse {
  job_id: string
  tool: string
  source_job_id: string
  output_mode: "merged" | "split" | "both"
  total_output_pages: number
  output_files: ExtractorOutputFileItem[]
  split_files: string[]
  combined_file?: string | null
  primary_file: string
  zip_file?: string | null
}

export interface PdfPrepFixAuditTotals {
  page_count: number
  fonts_count: number
  rgb_objects_count: number
  cmyk_objects_count: number
  gray_objects_count: number
  rich_black_count: number
  hairline_count: number
  fullpage_clip_count: number
  low_dpi_count: number
}

export interface PdfPrepFixResponse {
  job_id: string
  tool: string
  source_job_id: string
  files_count: number
  summary_before: PdfPrepFixAuditTotals
  summary_after: PdfPrepFixAuditTotals
  actions_applied: string[]
  output_files: ExtractorOutputFileItem[]
  fixed_files: string[]
  combined_file?: string | null
  primary_file: string
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Phase 1D: Universal VDP (Razmer & Shtrixkod Generatori)
// ---------------------------------------------------------------------------
export type VdpFieldType =
  | "text"
  | "ean13"
  | "ean8"
  | "code128"
  | "qr"
  | "datamatrix"
  | "counter"

export type VdpCoverMode = "auto" | "white" | "custom" | "transparent"

export interface VdpHandoff {
  job_id: string
  filename: string
  source_label?: string
}

export interface VdpFontItem {
  key: string
  label: string
  source: string
}

export interface VdpFieldSpec {
  id: string
  name: string
  field_type: VdpFieldType
  column: string
  template_str: string
  rect_mm: [number, number, number, number]
  cover_existing: boolean
  cover_mode: VdpCoverMode
  cover_color_hex: string
  font_name: string
  font_size_pt: number
  auto_shrink: boolean
  align: "left" | "center" | "right"
  valign: "top" | "middle" | "bottom"
  color_hex: string
  rotation: 0 | 90 | 180 | 270
  show_barcode_text: boolean
  bwr_pt: number
  counter_start: number
  counter_step: number
  counter_pad: number
  counter_prefix: string
  counter_suffix: string
  from_placeholder?: boolean
}

export interface VdpInspectTemplateResponse {
  source_job_id: string
  tool: string
  filename: string
  stored_filename: string
  page_count: number
  page_index: number
  width_mm: number
  height_mm: number
  preview_file: string
  preview_px: [number, number]
  detected_fields: VdpFieldSpec[]
  fonts: VdpFontItem[]
  ghostscript: GhostscriptInfo
}

export interface VdpParseDataResponse {
  columns: string[]
  rows: Record<string, string>[]
  row_count: number
  warnings: string[]
}

export interface VdpPreviewRowResponse {
  preview_data_url: string
  preview_px: [number, number]
  warnings: string[]
}

export interface VdpRunOutputItem {
  index: number
  tag: string
  qty: number
  width_mm: number
  height_mm: number
  filename: string
  thumb_file?: string | null
  size_kb: number
}

export interface VdpRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  rows_count: number
  total_pages: number
  converted_to_curves: boolean
  warnings: string[]
  items: VdpRunOutputItem[]
  output_files: ExtractorOutputFileItem[]
  row_files: string[]
  combined_file?: string | null
  primary_file: string
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Phase 2A: Rang Ustasi (Color Studio & Separation Plates)
// ---------------------------------------------------------------------------
export interface ColorStudioHandoff {
  job_id: string
  filename: string
  source_label?: string
}

export interface StudioColorSwatch {
  id: string
  name: string
  hex: string
  rgb: [number, number, number]
  cmyk_pct: [number, number, number, number]
  space: "CMYK" | "RGB" | "Gray" | "Spot" | string
  spot_name?: string | null
  object_count: number
  is_black_like: boolean
}

export interface ColorStudioInspectResponse {
  source_job_id: string
  tool: string
  filename: string
  stored_filename: string
  page_count: number
  width_mm: number
  height_mm: number
  tolerance: number
  preview_file: string
  preview_px: [number, number]
  colors: StudioColorSwatch[]
}

export interface ColorPlateItem {
  index: number
  swatch: StudioColorSwatch
  filename: string
  thumb_file: string
  width_mm: number
  height_mm: number
  size_kb: number
}

export interface ColorStudioRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  remapped_file: string
  remapped_thumb: string
  final_colors: StudioColorSwatch[]
  plates_count: number
  plates: ColorPlateItem[]
  plate_files: string[]
  combined_plates_file?: string | null
  primary_file: string
  output_files: ExtractorOutputFileItem[]
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Phase 2B: Bleed & Pichoq (Auto-Bleed, CutContour, Crease, Hangtag Hole)
// ---------------------------------------------------------------------------
export type BleedMode = "edge_clamp" | "mirror" | "solid" | "none"
export type CutShape = "rect" | "circle" | "pill"
export type HolePosition =
  | "top-center"
  | "top-left"
  | "top-right"
  | "left-center"
  | "custom"

export interface BleedDielineHandoff {
  job_id: string
  filenames: string[]
  source_label?: string
}

export interface BleedInspectItem {
  id: string
  index: number
  file_index: number
  filename: string
  stored_filename: string
  page_index: number
  page_number: number
  label: string
  media_w_mm: number
  media_h_mm: number
  trim_w_mm: number
  trim_h_mm: number
  existing_bleed_mm: number
  edge_color_hex: string
  preview_file: string
  preview_px: [number, number]
}

export interface BleedInspectResponse {
  source_job_id: string
  tool: string
  files_count: number
  total_pages: number
  source_files: ResizerSourceFileMeta[]
  items: BleedInspectItem[]
}

export interface BleedRunOutputItem {
  index: number
  label: string
  design_file: string
  dieline_file?: string | null
  thumb_file: string
  size_kb: number
  trim_w_mm: number
  trim_h_mm: number
  full_w_mm: number
  full_h_mm: number
  bleed_mode: string
  has_cutcontour: boolean
  has_crease: boolean
  cut_spot_name?: string | null
}

export interface BleedRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  items_count: number
  items: BleedRunOutputItem[]
  design_files: string[]
  dieline_files: string[]
  combined_design_file?: string | null
  combined_dieline_file?: string | null
  primary_file: string
  primary_dieline_file?: string | null
  trim_w_mm: number
  trim_h_mm: number
  output_files: ExtractorOutputFileItem[]
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Phase 2C: Tasdiqlash Blankasi (Client Proof Sheet Generator)
// ---------------------------------------------------------------------------
export type ProofLanguage = "uz" | "ru" | "en"
export type ProofOrientation = "landscape" | "portrait"

export interface ProofHandoff {
  job_id: string
  filenames: string[]
  source_label?: string
  sew_top_mm?: number
  sew_bottom_mm?: number
  sew_left_mm?: number
  sew_right_mm?: number
  fold_axis?: "none" | "horizontal" | "vertical"
}

export interface ProofColorItem {
  name: string
  hex: string
  cmyk_label: string
}

export interface ProofInspectPage {
  id: string
  index: number
  file_index: number
  filename: string
  stored_filename: string
  page_index: number
  label: string
  width_mm: number
  height_mm: number
  media_w_mm: number
  media_h_mm: number
  existing_bleed_mm: number
  preview_file: string
}

export interface ProofInspectResponse {
  source_job_id: string
  tool: string
  files_count: number
  total_pages: number
  source_files: ResizerSourceFileMeta[]
  pages: ProofInspectPage[]
  detected_colors: ProofColorItem[]
}

export interface ProofRunResponse {
  job_id: string
  tool: string
  source_job_id: string
  sheet_count: number
  language: ProofLanguage
  orientation: ProofOrientation
  pdf_file: string
  pdf_size_kb: number
  png_files: string[]
  primary_png: string
  zip_file?: string | null
}

// ---------------------------------------------------------------------------
// Telegram Bot Bridge (Web -> Telegram Delivery)
// ---------------------------------------------------------------------------
export interface TelegramRecipient {
  chat_id: number
  name: string
  username: string
  chat_type: "private" | "group" | "supergroup" | string
  last_seen_at?: number
}

export interface TelegramStatusResponse {
  bot_online: boolean
  bot_username: string
  bot_name: string
  updated_at?: number | null
  recipients: TelegramRecipient[]
}

export interface TelegramLinkTokenResponse {
  token: string
  deep_link_url: string
  bot_username: string
  bot_online: boolean
  expires_at: number
}

export interface TelegramLinkCheckResponse {
  token: string
  linked: boolean
  expired: boolean
  recipient?: TelegramRecipient | null
}

export interface TelegramDeliveryResponse {
  delivery_id: string
  status: "pending" | "processing" | "done" | "failed"
  kind?: string
  chat_id?: number
  recipient_name?: string
  job_id?: string | null
  created_at?: number
  finished_at?: number | null
  error?: string | null
}



