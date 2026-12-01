import type { LayerModel, SceneDetail, Segment, Track } from './types'

export const CANDIDATE_FORMAT = 'contextstroke-candidate-v1'
export const LEGACY_STROKE_FORMAT = 'contextstroke-stroke-v1'

export type ExportedLayerSnapshot = {
  id: string
  name: string
  depth: number
  background: boolean
}

export type ExportedPoint = {
  sample: number
  x: number
  y: number
  slot_depth: number
}

export type ExportedSegment = {
  start: number
  end: number
  relation: Segment['relation']
  label: string
  layer_ids: string[]
  slot_depth: number | null
  points: ExportedPoint[]
}

export type ExportedCandidate = {
  id: string
  summary: string
  cost: number | null
  segments: ExportedSegment[]
  breaks: { x: number; y: number }[]
}

export type CandidateFileData = {
  format: typeof CANDIDATE_FORMAT
  scene_id: string
  scene_name: string
  canvas_width: number
  canvas_height: number
  exported_at: string
  depths: Record<string, number>
  layers: ExportedLayerSnapshot[]
  stroke: [number, number][]
  candidate: ExportedCandidate
}

export type PreferredCandidate = {
  signature?: string | null
  summary?: string | null
  id?: string | null
}

export type ParsedCandidateImport = {
  stroke: [number, number][]
  sceneId: string | null
  depths: Record<string, number> | null
  preferred: PreferredCandidate
}

function roundCoord(value: number): number {
  return Math.round(value * 100) / 100
}

function roundDepth(value: number): number {
  return Math.round(value * 10000) / 10000
}

export function trackSignature(
  segments: {
    relation: string
    label: string
    layerIds?: string[]
    layer_ids?: string[]
    slotDepth?: number | null
    slot_depth?: number | null
  }[],
): string {
  return segments
    .map((segment) => {
      const ids = segment.layerIds ?? segment.layer_ids ?? []
      const depth = segment.slotDepth !== undefined ? segment.slotDepth : (segment.slot_depth ?? null)
      const depthText = depth === null ? '' : String(roundDepth(depth))
      return `${segment.relation}|${segment.label}|${ids.join(',')}|${depthText}`
    })
    .join(';')
}

export function buildCandidateFile(params: {
  scene: SceneDetail
  layers: LayerModel[]
  depths: Record<string, number>
  stroke: number[][]
  selectedTrack: Track
}): CandidateFileData {
  const normalized: [number, number][] = params.stroke
    .filter(
      (point): point is [number, number] =>
        Array.isArray(point) &&
        point.length >= 2 &&
        Number.isFinite(point[0]) &&
        Number.isFinite(point[1]),
    )
    .map((point) => [roundCoord(point[0]), roundCoord(point[1])])

  const segments: ExportedSegment[] = params.selectedTrack.segments.map((segment) => ({
    start: segment.start,
    end: segment.end,
    relation: segment.relation,
    label: segment.label,
    layer_ids: [...segment.layerIds],
    slot_depth: segment.slotDepth === null ? null : roundDepth(segment.slotDepth),
    points: segment.points.map((point) => ({
      sample: point.sample,
      x: roundCoord(point.x),
      y: roundCoord(point.y),
      slot_depth: roundDepth(point.slotDepth),
    })),
  }))

  const layers: ExportedLayerSnapshot[] = params.layers.map((layer) => ({
    id: layer.id,
    name: layer.name,
    depth: layer.depth,
    background: layer.background,
  }))

  return {
    format: CANDIDATE_FORMAT,
    scene_id: params.scene.id,
    scene_name: params.scene.name,
    canvas_width: params.scene.width,
    canvas_height: params.scene.height,
    exported_at: new Date().toISOString(),
    depths: { ...params.depths },
    layers,
    stroke: normalized,
    candidate: {
      id: params.selectedTrack.id,
      summary: params.selectedTrack.summary,
      cost: params.selectedTrack.cost,
      segments,
      breaks: params.selectedTrack.breaks.map((point) => ({
        x: roundCoord(point.x),
        y: roundCoord(point.y),
      })),
    },
  }
}

export function downloadCandidateFile(data: CandidateFileData) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${data.scene_id}-candidate-${data.candidate.id}.json`
  anchor.click()
  URL.revokeObjectURL(url)
}

function parsePoint(item: unknown): [number, number] | null {
  if (Array.isArray(item) && item.length >= 2) {
    const x = Number(item[0])
    const y = Number(item[1])
    if (Number.isFinite(x) && Number.isFinite(y)) return [x, y]
    return null
  }
  if (item && typeof item === 'object') {
    const record = item as Record<string, unknown>
    const x = Number(record.x)
    const y = Number(record.y)
    if (Number.isFinite(x) && Number.isFinite(y)) return [x, y]
  }
  return null
}

function hasDistinctPoints(points: [number, number][]): boolean {
  if (points.length < 2) return false
  const first = points[0]!
  return points.some((point) => Math.hypot(point[0] - first[0], point[1] - first[1]) > 1e-3)
}

function parseDepths(value: unknown): Record<string, number> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const result: Record<string, number> = {}
  for (const [key, raw] of Object.entries(value as Record<string, unknown>)) {
    const num = Number(raw)
    if (Number.isInteger(num) && num >= 1) {
      result[key] = num
    }
  }
  return Object.keys(result).length > 0 ? result : null
}

function extractPreferred(record: Record<string, unknown>): PreferredCandidate {
  const candidate = (record.candidate ?? record.selected_track) as Record<string, unknown> | undefined
  if (!candidate || typeof candidate !== 'object') return {}

  const summary =
    typeof candidate.summary === 'string' && candidate.summary.trim() ? candidate.summary.trim() : null
  const id = typeof candidate.id === 'string' && candidate.id.trim() ? candidate.id.trim() : null

  let signature: string | null = null
  if (Array.isArray(candidate.segments) && candidate.segments.length > 0) {
    const validSegments = candidate.segments.filter(
      (item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'),
    )
    if (validSegments.length === candidate.segments.length) {
      signature = trackSignature(
        validSegments.map((segment) => ({
          relation: String(segment.relation ?? ''),
          label: String(segment.label ?? ''),
          layer_ids: Array.isArray(segment.layer_ids)
            ? segment.layer_ids.map(String)
            : Array.isArray(segment.layerIds)
              ? segment.layerIds.map(String)
              : [],
          slot_depth:
            segment.slot_depth === null || segment.slot_depth === undefined
              ? segment.slotDepth === null || segment.slotDepth === undefined
                ? null
                : Number(segment.slotDepth)
              : Number(segment.slot_depth),
        })),
      )
    }
  }

  return { signature, summary, id }
}

export function parseCandidateFile(rawText: string): ParsedCandidateImport {
  let parsed: unknown
  try {
    parsed = JSON.parse(rawText)
  } catch {
    throw new Error('候选文件不是合法的 JSON 格式')
  }

  let rawPoints: unknown = null
  let sceneId: string | null = null
  let depths: Record<string, number> | null = null
  let preferred: PreferredCandidate = {}

  if (Array.isArray(parsed)) {
    rawPoints = parsed
  } else if (parsed && typeof parsed === 'object') {
    const record = parsed as Record<string, unknown>
    rawPoints = record.stroke ?? record.points
    if (typeof record.scene_id === 'string' && record.scene_id.trim()) {
      sceneId = record.scene_id.trim()
    }
    depths = parseDepths(record.depths)
    preferred = extractPreferred(record)
  }

  if (!Array.isArray(rawPoints)) {
    throw new Error('文件缺少有效的 stroke 笔触坐标数组')
  }

  const points: [number, number][] = []
  for (const item of rawPoints) {
    const point = parsePoint(item)
    if (!point) {
      throw new Error('笔触坐标包含无效数值')
    }
    points.push(point)
  }

  if (!hasDistinctPoints(points)) {
    throw new Error('笔触至少需要 2 个不同的有效坐标点')
  }

  return {
    stroke: points,
    sceneId,
    depths,
    preferred,
  }
}

export function depthsDiffer(
  saved: Record<string, number> | null,
  current: Record<string, number>,
): boolean {
  if (!saved) return false
  for (const [layerId, depth] of Object.entries(saved)) {
    if (layerId in current && current[layerId] !== depth) return true
  }
  return false
}
