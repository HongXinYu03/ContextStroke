import type { LayerModel } from './types'

export interface MaskSwatch {
  hex: string
  name: string
}

/** Neutral dark-slate background for solid-mask exports (maximizes contrast for all hues & red stroke). */
export const MASK_BG_HEX = '#1c2029'

/** High-contrast bright red stroke color used for solid-mask geometry-only stroke exports. */
export const MASK_STROKE_COLOR = 0xff2626

/**
 * 16 high-distinction categorical colors that avoid pure red hues ([-25 deg, +30 deg])
 * so bright red strokes (#ff2626) remain unmistakably sharp over every foreground object.
 *
 * Keep in exact sync with experiments/pre_stage_b_enhanced/solid_mask.py.
 */
export const MASK_PALETTE: readonly MaskSwatch[] = [
  { hex: '#2563eb', name: '电光蓝' },
  { hex: '#facc15', name: '明黄' },
  { hex: '#06b6d4', name: '青色' },
  { hex: '#22c55e', name: '翠绿' },
  { hex: '#a855f7', name: '亮紫' },
  { hex: '#f59e0b', name: '琥珀橙' },
  { hex: '#a3e635', name: '嫩绿' },
  { hex: '#ec4899', name: '品红' },
  { hex: '#38bdf8', name: '浅天蓝' },
  { hex: '#14b8a6', name: '青绿' },
  { hex: '#c4b5fd', name: '薰衣草紫' },
  { hex: '#fde047', name: '柠檬黄' },
  { hex: '#4f46e5', name: '深靛蓝' },
  { hex: '#86efac', name: '浅薄荷' },
  { hex: '#d946ef', name: '紫红' },
  { hex: '#94a3b8', name: '蓝灰' },
] as const

const GOLDEN_ANGLE = 137.508

function hslToHex(h: number, s: number, l: number): string {
  const sat = s / 100
  const light = l / 100
  const chroma = (1 - Math.abs(2 * light - 1)) * sat
  const x = chroma * (1 - Math.abs(((h / 60) % 2) - 1))
  const m = light - chroma / 2
  let r = 0
  let g = 0
  let b = 0
  if (h < 60) [r, g, b] = [chroma, x, 0]
  else if (h < 120) [r, g, b] = [x, chroma, 0]
  else if (h < 180) [r, g, b] = [0, chroma, x]
  else if (h < 240) [r, g, b] = [0, x, chroma]
  else if (h < 300) [r, g, b] = [x, 0, chroma]
  else [r, g, b] = [chroma, 0, x]
  const toHex = (c: number) =>
    Math.round((c + m) * 255)
      .toString(16)
      .padStart(2, '0')
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`
}

function fallbackSwatch(index: number): MaskSwatch {
  // Map golden-angle hue strictly into [35 deg, 330 deg] to avoid pure red hues.
  const raw = (index * GOLDEN_ANGLE) % 295
  const hue = 35 + raw
  const light = index % 2 === 0 ? 58 : 70
  return { hex: hslToHex(hue, 78, light), name: `扩展色${index - MASK_PALETTE.length + 1}` }
}

/**
 * Assign deterministic, non-depth-ordered distinct solid mask colors to all subject layers.
 * Sorted by layer.id (never by depth) so color order never leaks depth ordering.
 */
export function buildLayerMaskColorMap(layers: readonly LayerModel[]): Map<string, MaskSwatch> {
  const subjectIds = layers
    .filter((layer) => !layer.background)
    .map((layer) => layer.id)
    .sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))

  const result = new Map<string, MaskSwatch>()
  subjectIds.forEach((id, index) => {
    const swatch = index < MASK_PALETTE.length ? MASK_PALETTE[index]! : fallbackSwatch(index)
    result.set(id, swatch)
  })
  return result
}
