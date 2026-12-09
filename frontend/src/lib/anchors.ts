import type { AnchorPoint } from "@/lib/api"

export interface AnchorCellMeta {
  key: AnchorPoint
  col: 0 | 1 | 2
  row: 0 | 1 | 2
  label: string
  hint: string
}

export const ANCHOR_CELLS: AnchorCellMeta[] = [
  {
    key: "top-left",
    col: 0,
    row: 0,
    label: "Yuqori-chap",
    hint: "Kontent yuqori-chap burchakda qoladi",
  },
  {
    key: "top-center",
    col: 1,
    row: 0,
    label: "Yuqori-markaz",
    hint: "Kontent yuqorida qoladi (bo'sh joy pastga qo'shiladi)",
  },
  {
    key: "top-right",
    col: 2,
    row: 0,
    label: "Yuqori-o'ng",
    hint: "Kontent yuqori-o'ng burchakda qoladi",
  },
  {
    key: "middle-left",
    col: 0,
    row: 1,
    label: "O'rta-chap",
    hint: "Kontent chapda qoladi (bo'sh joy o'ngga qo'shiladi)",
  },
  {
    key: "center",
    col: 1,
    row: 1,
    label: "Markaz",
    hint: "Kontent markazda qoladi (barcha tomonga teng taqsimlanadi)",
  },
  {
    key: "middle-right",
    col: 2,
    row: 1,
    label: "O'rta-o'ng",
    hint: "Kontent o'ngda qoladi (bo'sh joy chapga qo'shiladi)",
  },
  {
    key: "bottom-left",
    col: 0,
    row: 2,
    label: "Pastki-chap",
    hint: "Kontent pastki-chap burchakda qoladi",
  },
  {
    key: "bottom-center",
    col: 1,
    row: 2,
    label: "Pastki-markaz",
    hint: "Kontent pastda qoladi (tikish joyi yuqoriga qo'shiladi)",
  },
  {
    key: "bottom-right",
    col: 2,
    row: 2,
    label: "Pastki-o'ng",
    hint: "Kontent pastki-o'ng burchakda qoladi",
  },
]

export const ANCHOR_FACTORS_MAP: Record<AnchorPoint, [number, number]> = {
  "top-left": [0, 0],
  "top-center": [0.5, 0],
  "top-right": [1, 0],
  "middle-left": [0, 0.5],
  center: [0.5, 0.5],
  "middle-right": [1, 0.5],
  "bottom-left": [0, 1],
  "bottom-center": [0.5, 1],
  "bottom-right": [1, 1],
}

export function getAnchorLabel(anchor: AnchorPoint): string {
  return ANCHOR_CELLS.find((c) => c.key === anchor)?.label ?? "Pastki-markaz"
}
