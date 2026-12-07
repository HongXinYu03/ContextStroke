export type LayerModel = {
  id: string
  name: string
  depth: number
  x: number
  y: number
  scale: number
  background: boolean
  /** Frontend-only: hide plane in the viewport without deleting the layer. */
  visible: boolean
  pixelWidth: number
  pixelHeight: number
  imageUrl: string
}

export type SceneSummary = {
  id: string
  name: string
}

export type SceneDetail = {
  id: string
  name: string
  width: number
  height: number
  metersPerPixel: number | null
  layers: LayerModel[]
}

export type Hit = {
  id: string
  name: string
  depth: number
}

export type StrokePoint = {
  sample: number
  x: number
  y: number
  slotDepth: number
}

export type Segment = {
  start: number
  end: number
  relation: 'band' | 'off'
  label: string
  layerIds: string[]
  slotDepth: number | null
  points: StrokePoint[]
}

export type Track = {
  id: string
  cost: number | null
  selected: boolean
  summary: string
  segments: Segment[]
  breaks: { x: number; y: number }[]
}

export type SolveResult = {
  status: 'ok' | 'all_off' | 'discontinuous' | 'insufficient_input'
  message: string
  samples: { x: number; y: number; on: boolean; hits: Hit[] }[]
  sequences: { start: number; end: number; on: boolean }[]
  discontinuities: number[]
  tracks: Track[]
}

export type ViewMode = 'draw' | 'edit' | 'observe'

export type MetricSource = 'manual' | 'estimated' | 'unknown'

export type GraphMetric = {
  width: number | null
  height: number | null
  widthSource: MetricSource
  heightSource: MetricSource
  source: MetricSource | 'mixed'
}

export type GraphNode = {
  id: string
  layerId: string
  name: string
  category: string
  depth: number
  center: [number, number]
  centroid: [number, number]
  bbox: [number, number, number, number]
  pixelSize: [number, number]
  areaPx: number
  metric: GraphMetric
  annotated: boolean
}

export type GraphOcclusion = {
  occluded: boolean
  occluder: string | null
  overlapRatio: number
  coplanarOverlap: boolean
}

export type GraphEdge = {
  id: string
  u: string
  v: string
  dx: number
  dy: number
  distance: number
  angleDeg: number
  direction: string
  depthDelta: number
  sameLayer: boolean
  occlusion: GraphOcclusion
}

export type GraphFrame = {
  x: number
  y: number
  width: number
  height: number
  source: 'background' | 'canvas'
}

export type UnmatchedAnnotation = {
  layerId: string
  layerName: string
  seed: [number, number]
  category: string | null
  metricWidth: number | null
  metricHeight: number | null
}

export type SceneGraph = {
  frame: GraphFrame
  metersPerPixel: number | null
  metersPerPixelSource: 'manual' | 'derived' | null
  nodes: GraphNode[]
  edges: GraphEdge[]
  unmatchedAnnotations: UnmatchedAnnotation[]
}

export type WorkspaceView = 'viewport' | 'split' | 'graph'
export type GraphEdgeFilter = 'all' | 'occluded' | 'selected'

export type VlmScope = 'global' | 'local'

export type VlmFlags = {
  user_intent: string
  stroke_order: boolean
  occlusion_text: boolean
  scene_triplets: boolean
  triplet_depth: boolean
  scene_scope: VlmScope
  scene_overlay: boolean
  solid_mask: boolean
  intent_rules: boolean
  segment_annotation: boolean
  autoRun: boolean
  usePromptDraft: boolean
  promptDraft: string
  promptBlocks: PromptBlock[]
  promptSeed: number | null
}

export type PromptBlock = {
  condition: string
  title: string
  text: string
}

export type SegmentRecord = {
  step: number
  object_name: string
  relation: 'in_front_of' | 'behind'
  arc_px: number
}

export type VlmConditionMeta = {
  id: string
  name: string
  description: string
}

export type VlmPreset = {
  id: string
  name: string
  description: string
  flags: Partial<VlmFlags>
}

export type VlmStatus = {
  configured: boolean
  reachable: boolean
  error: string | null
  base_url: string
  model: string
  available_models: string[]
  conditions: VlmConditionMeta[]
  presets: VlmPreset[]
}

export type VlmTopItem = {
  rank: number
  option: string
  track_id: string
  signature: string
  plausibility_score: number | null
  is_physically_plausible: boolean | null
  perceived_behavior: string
  reason: string
}

export type VlmEliminatedItem = {
  option: string
  track_id: string
  signature: string
  reason: string
}

export type VlmDebugImage = {
  index: number
  label: string
  url: string
  width: number
  height: number
  condition?: string
}

export type VlmSelectResult = {
  status: 'ok' | 'single_candidate' | 'no_candidates' | 'parse_error'
  message?: string
  run_id: string | null
  intent_mode: string
  model: string | null
  total_candidates: number
  evaluated_candidates: number
  truncated_from: number | null
  best_track_id: string | null
  best_signature: string | null
  best_option: string | null
  top3: VlmTopItem[]
  inferred_intent: string
  selection_rationale: string
  eliminated: VlmEliminatedItem[]
  parse_warnings: string[]
  occlusion_direction: string | null
  usage: { prompt_tokens: number | null; completion_tokens: number | null; total_tokens: number | null } | null
  timing_ms: { solve: number; render: number; vlm: number; total: number }
  debug: {
    seed: number
    option_to_track_id: Record<string, string>
    option_to_signature: Record<string, string>
    images: VlmDebugImage[]
    prompt: string
    blocks?: PromptBlock[]
    prompt_overridden?: boolean
    thinking: string | null
    raw_response: string
    parsed_json: unknown
  } | null
}
