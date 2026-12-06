/** Start hue 220° (blue) through to 0° (red), matching draw order. */
const START_HUE = 220 / 360

function srgbChannelToLinear(channel: number): number {
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
}

function hueToLinearRgb(t: number): [number, number, number] {
  const hue = START_HUE * (1 - Math.min(1, Math.max(0, t)))
  const saturation = 1
  const lightness = 0.5
  const q = lightness < 0.5 ? lightness * (1 + saturation) : lightness + saturation - lightness * saturation
  const p = 2 * lightness - q
  const channel = (offset: number) => {
    let value = hue + offset
    if (value < 0) value += 1
    if (value > 1) value -= 1
    let rgb: number
    if (value < 1 / 6) rgb = p + (q - p) * 6 * value
    else if (value < 1 / 2) rgb = q
    else if (value < 2 / 3) rgb = p + (q - p) * (2 / 3 - value) * 6
    else rgb = p
    return srgbChannelToLinear(rgb)
  }
  return [channel(1 / 3), channel(0), channel(-1 / 3)]
}

/**
 * Per-vertex linear RGB for one polyline. `t` follows arc length, so dense
 * bends do not stall the gradient. A zero-length stroke stays at the start hue.
 */
export function strokeOrderVertexColors(points: number[][]): number[] {
  const count = points.length
  const colors: number[] = []
  if (count === 0) return colors
  const distance = new Array<number>(count).fill(0)
  for (let index = 1; index < count; index += 1) {
    const previous = points[index - 1]
    const current = points[index]
    const ax = previous?.[0] ?? 0
    const ay = previous?.[1] ?? 0
    const bx = current?.[0] ?? 0
    const by = current?.[1] ?? 0
    distance[index] = (distance[index - 1] ?? 0) + Math.hypot(bx - ax, by - ay)
  }
  const total = distance[count - 1] ?? 0
  for (let index = 0; index < count; index += 1) {
    const t = total > 0 ? (distance[index] ?? 0) / total : 0
    colors.push(...hueToLinearRgb(t))
  }
  return colors
}
