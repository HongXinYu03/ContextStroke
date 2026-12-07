<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  addLayer,
  annotateInstance,
  deleteLayer,
  deleteScene,
  exportScene,
  fetchScene,
  fetchSceneGraph,
  fetchScenes,
  fetchVlmStatus,
  importScene,
  mergeLayers,
  renameScene,
  selectCandidateWithVlm,
  solveStroke,
  syncSceneDepths,
  updateLayer,
  updateSceneMeta,
} from './api'
import { loadBandColors, saveBandColors, type BandColorMap } from './bands'
import CandidatePanel from './components/CandidatePanel.vue'
import VlmDebugModal from './components/VlmDebugModal.vue'
import GraphPanel from './components/GraphPanel.vue'
import LayerPanel from './components/LayerPanel.vue'
import SceneGraphCanvas from './components/SceneGraphCanvas.vue'
import Viewport from './components/Viewport.vue'
import type { ExportPngMode } from './components/Viewport.vue'
import { pinBackground } from './depthOrder'
import {
  buildCandidateFile,
  depthsDiffer,
  downloadCandidateFile,
  parseCandidateFile,
  trackSignature,
  type PreferredCandidate,
} from './strokeFile'
import type {
  GraphEdgeFilter,
  LayerModel,
  SceneDetail,
  SceneGraph,
  SceneSummary,
  SolveResult,
  ViewMode,
  VlmSelectResult,
  VlmStatus,
  WorkspaceView,
} from './types'
import { loadVlmSettings } from './vlmSettings'
import { locale, setLocale, setTheme, t, themeName } from './i18n'

const scenes = ref<SceneSummary[]>([])
const scene = ref<SceneDetail | null>(null)
const layers = ref<LayerModel[]>([])
const activeLayerId = ref<string | null>(null)
const mode = ref<ViewMode>('draw')
const stroke = ref<number[][]>([])
const result = ref<SolveResult | null>(null)
const selectedTrackId = ref<string | null>(null)
const solving = ref(false)
const error = ref('')
const strokeNotice = ref('')
const loading = ref(true)
const inkGeneration = ref(0)
const layerBusy = ref(false)
const importInput = ref<HTMLInputElement | null>(null)
const viewportRef = ref<InstanceType<typeof Viewport> | null>(null)
const bandColors = ref<BandColorMap>(loadBandColors())
const pngMenuOpen = ref(false)
const pngExporting = ref(false)
const orderPreview = ref(false)
const showLayerBorders = ref(false)
const showGraph = ref(false)
const showSolidMask = ref(false)
const workspaceView = ref<WorkspaceView>('viewport')
const rightTab = ref<'candidates' | 'graph'>('candidates')
const graph = ref<SceneGraph | null>(null)
const graphLoading = ref(false)
const graphError = ref('')
const graphEdgeFilter = ref<GraphEdgeFilter>('all')
const activeNodeId = ref<string | null>(null)
const hoverNodeId = ref<string | null>(null)
const hoverEdgeId = ref<string | null>(null)
const renameDialogOpen = ref(false)
const renameInputValue = ref('')
const renameInputRef = ref<HTMLInputElement | null>(null)
const renameError = ref('')
const deleteDialogOpen = ref(false)
const deleteError = ref('')
const vlmStatus = ref<VlmStatus | null>(null)
const vlmRunning = ref(false)
const vlmElapsed = ref('0.0s')
const vlmError = ref('')
const vlmResult = ref<VlmSelectResult | null>(null)
const vlmDebugOpen = ref(false)
const vlmDebugTab = ref<'images' | 'prompt' | 'raw'>('prompt')
const userPickedDuringVlm = ref(false)
const vlmDot = computed(() => {
  if (vlmRunning.value) return 'busy'
  if (vlmStatus.value?.reachable) return 'ok'
  return 'down'
})

function setBandColor(label: string, hex: string) {
  bandColors.value = { ...bandColors.value, [label]: hex.toLowerCase() }
  saveBandColors(bandColors.value)
}

let token = 0
let vlmToken = 0
let vlmAbort: AbortController | null = null
let graphToken = 0
let graphTimer: ReturnType<typeof setTimeout> | null = null
let transformTimer: ReturnType<typeof setTimeout> | null = null
let transformToken = 0
let depthTimer: ReturnType<typeof setTimeout> | null = null

function clearPendingTimers() {
  if (graphTimer) {
    clearTimeout(graphTimer)
    graphTimer = null
  }
  if (transformTimer) {
    clearTimeout(transformTimer)
    transformTimer = null
  }
  if (depthTimer) {
    clearTimeout(depthTimer)
    depthTimer = null
  }
}

function setWorkspaceView(next: WorkspaceView) {
  workspaceView.value = next
  if (next === 'split' || next === 'graph') {
    rightTab.value = 'graph'
  }
}

function onSelectNode(id: string | null) {
  activeNodeId.value = id
  if (!id || !graph.value) return
  const node = graph.value.nodes.find((item) => item.id === id)
  if (node) activeLayerId.value = node.layerId
}

async function refreshGraph() {
  const currentScene = scene.value
  if (!currentScene) return
  const current = ++graphToken
  graphLoading.value = true
  graphError.value = ''
  try {
    const next = await fetchSceneGraph(currentScene.id, currentDepths())
    if (current !== graphToken) return
    graph.value = next
    if (activeNodeId.value && !next.nodes.some((n) => n.id === activeNodeId.value)) {
      activeNodeId.value = null
    }
  } catch (reason) {
    if (current !== graphToken) return
    graphError.value = reason instanceof Error ? reason.message : '场景图加载失败'
  } finally {
    if (current === graphToken) graphLoading.value = false
  }
}

function scheduleGraphRefresh(delay = 250) {
  if (graphTimer) clearTimeout(graphTimer)
  graphTimer = setTimeout(() => {
    graphTimer = null
    void refreshGraph()
  }, delay)
}

async function onAnnotateInstance(payload: {
  instanceId: string
  category?: string | null
  metric_width?: number | null
  metric_height?: number | null
}) {
  const currentScene = scene.value
  if (!currentScene) return
  const current = ++graphToken
  graphError.value = ''
  try {
    const { instanceId, ...fields } = payload
    const next = await annotateInstance(currentScene.id, instanceId, {
      ...fields,
      depths: currentDepths(),
    })
    if (current !== graphToken) return
    graph.value = next
  } catch (reason) {
    if (current !== graphToken) return
    graphError.value = reason instanceof Error ? reason.message : '实例标注保存失败'
  }
}

async function onUpdateMpp(metersPerPixel: number | null) {
  const currentScene = scene.value
  if (!currentScene) return
  graphError.value = ''
  try {
    const updated = await updateSceneMeta(currentScene.id, { meters_per_pixel: metersPerPixel })
    if (scene.value && scene.value.id === updated.id) {
      scene.value = { ...scene.value, metersPerPixel: updated.metersPerPixel }
    }
    await refreshGraph()
  } catch (reason) {
    graphError.value = reason instanceof Error ? reason.message : '场景比例更新失败'
  }
}

const depthsMap = computed<Record<string, number>>(() => {
  const depths: Record<string, number> = {}
  for (const layer of layers.value) depths[layer.id] = layer.depth
  return depths
})

function currentDepths(): Record<string, number> {
  return { ...depthsMap.value }
}

const selectedTrack = computed(
  () => result.value?.tracks.find((track) => track.id === selectedTrackId.value) ?? null,
)

const canExportPng = computed(() => Boolean(scene.value && !layerBusy.value && !pngExporting.value))
const canExportStrokePng = computed(() => Boolean(canExportPng.value && selectedTrack.value))
const canExportStrokeOrder = computed(
  () => Boolean(scene.value && selectedTrack.value && !layerBusy.value && !pngExporting.value),
)
const canExportCandidate = computed(() => Boolean(scene.value && stroke.value.length >= 2 && selectedTrack.value))

async function onExportPng(mode: ExportPngMode) {
  if (!viewportRef.value || !scene.value) return
  const isClean = mode === 'clean' || mode === 'mask-clean'
  if (isClean) {
    if (!canExportPng.value) return
  } else if (!canExportStrokePng.value || !selectedTrack.value) {
    return
  }
  pngMenuOpen.value = false
  pngExporting.value = true
  error.value = ''
  try {
    const dataUrl = viewportRef.value.exportPng(mode)
    const anchor = document.createElement('a')
    anchor.href = dataUrl
    const suffix = isClean ? mode : `track-${selectedTrack.value?.id ?? '0'}-${mode}`
    anchor.download = `${scene.value.id}-${suffix}.png`
    anchor.click()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '导出 PNG 失败'
  } finally {
    pngExporting.value = false
  }
}

async function onExportStrokeOrder() {
  if (!viewportRef.value || !scene.value || !canExportStrokeOrder.value) return
  pngMenuOpen.value = false
  pngExporting.value = true
  error.value = ''
  try {
    const dataUrl = viewportRef.value.exportPng('order')
    const anchor = document.createElement('a')
    anchor.href = dataUrl
    anchor.download = `${scene.value.id}-track-${selectedTrack.value?.id ?? '0'}-stroke-order.png`
    anchor.click()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '导出笔触顺序失败'
  } finally {
    pngExporting.value = false
  }
}

const depthSignature = computed(() => layers.value.map((layer) => `${layer.id}:${layer.depth}`).join('|'))

function applyResult(next: SolveResult, preferred?: PreferredCandidate): boolean {
  result.value = next
  const hasPreferred = Boolean(preferred?.signature || preferred?.summary || preferred?.id)
  const matchedPreferred =
    (preferred?.signature
      ? next.tracks.find((track) => trackSignature(track.segments) === preferred.signature)
      : undefined) ??
    (preferred?.summary ? next.tracks.find((track) => track.summary === preferred.summary) : undefined) ??
    (preferred?.id ? next.tracks.find((track) => track.id === preferred.id) : undefined)
  const fallback = next.tracks.find((track) => track.selected) ?? next.tracks[0]
  selectedTrackId.value = (matchedPreferred ?? fallback)?.id ?? null
  return !hasPreferred || Boolean(matchedPreferred)
}

async function solveCurrent(preferred?: PreferredCandidate): Promise<boolean> {
  const currentScene = scene.value
  const points = stroke.value
  if (!currentScene || points.length < 2) return true
  const current = ++token
  solving.value = true
  error.value = ''
  const depths: Record<string, number> = {}
  for (const layer of layers.value) depths[layer.id] = layer.depth
  try {
    const next = await solveStroke({ scene: currentScene.id, depths, stroke: points })
    if (current !== token) return true
    return applyResult(next, preferred)
  } catch (reason) {
    if (current !== token) return true
    error.value = reason instanceof Error ? reason.message : '求解失败'
    return false
  } finally {
    if (current === token) solving.value = false
  }
}

async function loadScene(id: string) {
  clearPendingTimers()
  cancelVlm()
  token += 1
  graphToken += 1
  loading.value = true
  error.value = ''
  strokeNotice.value = ''
  stroke.value = []
  result.value = null
  selectedTrackId.value = null
  graph.value = null
  activeNodeId.value = null
  hoverNodeId.value = null
  hoverEdgeId.value = null
  inkGeneration.value += 1
  try {
    const next = await fetchScene(id)
    scene.value = next
    layers.value = next.layers
    activeLayerId.value = next.layers[0]?.id ?? null
    loading.value = false
    void refreshGraph()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '场景加载失败'
    loading.value = false
  }
}

function openRenameDialog() {
  if (!scene.value || layerBusy.value || loading.value) return
  renameInputValue.value = scene.value.name
  renameError.value = ''
  renameDialogOpen.value = true
  void nextTick(() => {
    renameInputRef.value?.focus()
    renameInputRef.value?.select()
  })
}

function closeRenameDialog() {
  if (layerBusy.value) return
  renameDialogOpen.value = false
  renameError.value = ''
}

async function confirmRenameScene() {
  const current = scene.value
  if (!current || layerBusy.value) return
  const nextName = renameInputValue.value.trim()
  if (!nextName) {
    renameError.value = '场景名称不能为空'
    return
  }
  layerBusy.value = true
  renameError.value = ''
  error.value = ''
  try {
    if (depthTimer) {
      clearTimeout(depthTimer)
      depthTimer = null
      await syncSceneDepths(current.id, currentDepths())
    }
    clearPendingTimers()
    const renamed = await renameScene(current.id, nextName)
    applyScene(renamed)
    scenes.value = await fetchScenes()
    renameDialogOpen.value = false
  } catch (reason) {
    renameError.value = reason instanceof Error ? reason.message : '场景重命名失败'
  } finally {
    layerBusy.value = false
  }
}

function openDeleteDialog() {
  if (!scene.value || layerBusy.value || loading.value) return
  deleteError.value = ''
  deleteDialogOpen.value = true
}

function closeDeleteDialog() {
  if (layerBusy.value) return
  deleteDialogOpen.value = false
  deleteError.value = ''
}

async function confirmDeleteScene() {
  const current = scene.value
  if (!current || layerBusy.value) return
  layerBusy.value = true
  deleteError.value = ''
  error.value = ''
  const previousIndex = scenes.value.findIndex((item) => item.id === current.id)
  try {
    clearPendingTimers()
    token += 1
    graphToken += 1
    await deleteScene(current.id)
    deleteDialogOpen.value = false
    const remaining = await fetchScenes()
    scenes.value = remaining
    if (remaining.length === 0) {
      scene.value = null
      layers.value = []
      activeLayerId.value = null
      stroke.value = []
      result.value = null
      selectedTrackId.value = null
      graph.value = null
      activeNodeId.value = null
      hoverNodeId.value = null
      hoverEdgeId.value = null
      inkGeneration.value += 1
      error.value = '当前没有可用场景，可点击右上角「导入场景」导入。'
    } else {
      const nextIndex = Math.min(Math.max(previousIndex, 0), remaining.length - 1)
      const nextScene = remaining[nextIndex] ?? remaining[0]
      if (nextScene) await loadScene(nextScene.id)
    }
  } catch (reason) {
    deleteError.value = reason instanceof Error ? reason.message : '删除场景失败'
  } finally {
    layerBusy.value = false
  }
}

function keepLocalFields(next: SceneDetail): LayerModel[] {
  const local = new Map(layers.value.map((layer) => [layer.id, layer]))
  return pinBackground(
    next.layers.map((layer) => {
      const previous = local.get(layer.id)
      return {
        ...layer,
        depth: previous?.depth ?? layer.depth,
        visible: previous?.visible ?? layer.visible,
      }
    }),
  )
}

function onToggleVisible(id: string) {
  layers.value = layers.value.map((layer) =>
    layer.id === id ? { ...layer, visible: !layer.visible } : layer,
  )
  if (scene.value) scene.value = { ...scene.value, layers: layers.value }
}

function applyScene(next: SceneDetail) {
  const merged = keepLocalFields(next)
  scene.value = { ...next, layers: merged, width: next.width, height: next.height }
  layers.value = merged
}

function applyLocalTransform(payload: { id: string; x: number; y: number; scale: number }) {
  layers.value = layers.value.map((layer) =>
    layer.id === payload.id ? { ...layer, x: payload.x, y: payload.y, scale: payload.scale } : layer,
  )
  if (scene.value) scene.value = { ...scene.value, layers: layers.value }
}

async function persistTransform(payload: { id: string; x: number; y: number; scale: number }) {
  const current = scene.value
  if (!current) return
  cancelVlm()
  const currentToken = ++transformToken
  try {
    const next = await updateLayer(current.id, payload.id, {
      x: payload.x,
      y: payload.y,
      scale: payload.scale,
    })
    if (currentToken !== transformToken) return
    applyScene(next)
    if (stroke.value.length >= 2) void solveCurrent()
    scheduleGraphRefresh()
  } catch (reason) {
    if (currentToken !== transformToken) return
    error.value = reason instanceof Error ? reason.message : '图层位置更新失败'
  }
}

function onTransform(payload: { id: string; x: number; y: number; scale: number }) {
  applyLocalTransform(payload)
  if (transformTimer) clearTimeout(transformTimer)
  transformTimer = setTimeout(() => {
    transformTimer = null
    void persistTransform(payload)
  }, 180)
}

async function onBackground(id: string) {
  const current = scene.value
  if (!current || layerBusy.value) return
  cancelVlm()
  layerBusy.value = true
  error.value = ''
  try {
    applyScene(await updateLayer(current.id, id, { background: true }))
    activeLayerId.value = id
    if (stroke.value.length >= 2) void solveCurrent()
    scheduleGraphRefresh()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '设置背景失败'
  } finally {
    layerBusy.value = false
  }
}

function onReorder(next: LayerModel[]) {
  layers.value = pinBackground(next)
  if (depthTimer) clearTimeout(depthTimer)
  depthTimer = setTimeout(() => {
    depthTimer = null
    void persistDepths()
  }, 250)
}

async function persistDepths() {
  const current = scene.value
  if (!current) return
  try {
    await syncSceneDepths(current.id, currentDepths())
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '深度顺序保存失败'
  }
}

async function onExportScene() {
  const current = scene.value
  if (!current || layerBusy.value) return
  layerBusy.value = true
  error.value = ''
  try {
    await exportScene(current.id, currentDepths())
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '导出场景失败'
  } finally {
    layerBusy.value = false
  }
}

async function onImportFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || layerBusy.value) return
  layerBusy.value = true
  error.value = ''
  try {
    const imported = await importScene(file)
    scenes.value = await fetchScenes()
    await loadScene(imported.id)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '导入场景失败'
    loading.value = false
  } finally {
    layerBusy.value = false
  }
}

async function onAddLayer(file: File) {
  const current = scene.value
  if (!current || layerBusy.value) return
  layerBusy.value = true
  error.value = ''
  const previous = new Set(layers.value.map((layer) => layer.id))
  const depth = layers.value.reduce((max, layer) => Math.max(max, layer.depth), 0) + 1
  try {
    const next = await addLayer(current.id, file, depth)
    applyScene(next)
    activeLayerId.value = layers.value.find((layer) => !previous.has(layer.id))?.id ?? activeLayerId.value
    scheduleGraphRefresh()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '添加图层失败'
  } finally {
    layerBusy.value = false
  }
}

async function onDeleteLayer() {
  const current = scene.value
  const layerId = activeLayerId.value
  if (!current || !layerId || layerBusy.value) return
  layerBusy.value = true
  error.value = ''
  try {
    applyScene(await deleteLayer(current.id, layerId))
    if (!layers.value.some((layer) => layer.id === activeLayerId.value)) {
      activeLayerId.value = layers.value[0]?.id ?? null
    }
    scheduleGraphRefresh()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '删除图层失败'
  } finally {
    layerBusy.value = false
  }
}

async function onMergeLayers(ids: string[]) {
  const current = scene.value
  const first = ids[0]
  const second = ids[1]
  if (!current || !first || !second || layerBusy.value) return
  const left = layers.value.find((layer) => layer.id === first)
  const right = layers.value.find((layer) => layer.id === second)
  if (!left || !right) return
  layerBusy.value = true
  error.value = ''
  const previous = new Set(layers.value.map((layer) => layer.id))
  try {
    applyScene(await mergeLayers(current.id, [first, second], Math.min(left.depth, right.depth)))
    activeLayerId.value = layers.value.find((layer) => !previous.has(layer.id))?.id ?? layers.value[0]?.id ?? null
    scheduleGraphRefresh()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '合并图层失败'
  } finally {
    layerBusy.value = false
  }
}

function cancelVlm(clearResult = true) {
  vlmToken += 1
  vlmAbort?.abort()
  vlmAbort = null
  vlmRunning.value = false
  if (clearResult) {
    vlmResult.value = null
    vlmError.value = ''
    vlmDebugOpen.value = false
  }
}

function trackBySignature(signature: string | null) {
  if (!signature) return null
  return result.value?.tracks.find((track) => trackSignature(track.segments) === signature) ?? null
}

async function runVlm() {
  const currentScene = scene.value
  if (!currentScene || stroke.value.length < 2 || !(result.value?.tracks.length)) return
  const current = ++vlmToken
  vlmAbort?.abort()
  const controller = new AbortController()
  vlmAbort = controller
  vlmRunning.value = true
  vlmError.value = ''
  userPickedDuringVlm.value = false
  const started = performance.now()
  vlmElapsed.value = '0.0s'
  const timer = setInterval(() => {
    vlmElapsed.value = `${((performance.now() - started) / 1000).toFixed(1)}s`
  }, 200)
  const settings = loadVlmSettings()
  try {
    const payload = await selectCandidateWithVlm(
      {
        scene: currentScene.id,
        depths: currentDepths(),
        stroke: stroke.value,
        user_intent: settings.user_intent,
        stroke_order: settings.stroke_order,
        occlusion_text: settings.occlusion_text,
        scene_triplets: settings.scene_triplets,
        triplet_depth: settings.triplet_depth,
        scene_scope: settings.scene_scope,
        scene_overlay: settings.scene_overlay,
        solid_mask: settings.solid_mask,
        intent_rules: settings.intent_rules,
        segment_annotation: settings.segment_annotation,
        annotation_signature: settings.segment_annotation && selectedTrack.value
          ? trackSignature(selectedTrack.value.segments)
          : null,
        prompt_override: settings.promptDraft.trim(),
        seed: settings.promptDraft.trim() ? settings.promptSeed : null,
      },
      controller.signal,
    )
    if (current !== vlmToken) return
    vlmResult.value = payload
    if (!userPickedDuringVlm.value) {
      const match = trackBySignature(payload.best_signature)
      if (match) selectedTrackId.value = match.id
    }
  } catch (reason) {
    if (current !== vlmToken) return
    if (reason instanceof DOMException && reason.name === 'AbortError') return
    vlmError.value = reason instanceof Error ? reason.message : '选优失败'
  } finally {
    clearInterval(timer)
    if (current === vlmToken) vlmRunning.value = false
  }
}

function onSelectTrack(id: string) {
  if (vlmRunning.value) userPickedDuringVlm.value = true
  selectedTrackId.value = id
}

function openVlmDebug(tab: 'images' | 'prompt' | 'raw') {
  vlmDebugTab.value = tab
  vlmDebugOpen.value = true
}

function applyVlmBest() {
  const match = trackBySignature(vlmResult.value?.best_signature ?? null)
  if (match) selectedTrackId.value = match.id
}

async function refreshVlmStatus() {
  try {
    vlmStatus.value = await fetchVlmStatus()
  } catch (reason) {
    vlmStatus.value = {
      configured: false,
      reachable: false,
      error: reason instanceof Error ? reason.message : '状态获取失败',
      base_url: '',
      model: '',
      available_models: [],
      conditions: [],
      presets: [],
    }
  }
}

function onStroke(points: number[][]) {
  cancelVlm()
  strokeNotice.value = ''
  stroke.value = points
  result.value = null
  selectedTrackId.value = null
  const mark = token
  void solveCurrent().then((ok) => {
    if (!ok || token !== mark + 1) return
    if (loadVlmSettings().autoRun && stroke.value.length >= 2) void runVlm()
  })
}

function onExportCandidate() {
  const currentScene = scene.value
  const track = selectedTrack.value
  if (!currentScene || !track || stroke.value.length < 2) return
  error.value = ''
  const data = buildCandidateFile({
    scene: currentScene,
    layers: layers.value,
    depths: currentDepths(),
    stroke: stroke.value,
    selectedTrack: track,
  })
  downloadCandidateFile(data)
}

async function onImportCandidate(file: File) {
  const currentScene = scene.value
  if (!currentScene || solving.value) return
  cancelVlm()
  error.value = ''
  strokeNotice.value = ''
  try {
    const parsed = parseCandidateFile(await file.text())
    stroke.value = parsed.stroke
    result.value = null
    selectedTrackId.value = null
    inkGeneration.value += 1
    rightTab.value = 'candidates'
    const hints: string[] = []
    if (parsed.sceneId && parsed.sceneId !== currentScene.id) {
      hints.push(`该候选导出自场景「${parsed.sceneId}」`)
    }
    if (depthsDiffer(parsed.depths, currentDepths())) {
      hints.push('当前图层深度与导出时存在差异，已按当前深度重算')
    }
    const matched = await solveCurrent(parsed.preferred)
    if (!matched) {
      hints.push('未找到完全一致的原候选，已自动选中默认候选')
    }
    if (hints.length) {
      strokeNotice.value = `${hints.join('；')}。`
    }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '导入深度候选失败'
  }
}

function clearStroke() {
  cancelVlm()
  token += 1
  stroke.value = []
  result.value = null
  selectedTrackId.value = null
  solving.value = false
  error.value = ''
  strokeNotice.value = ''
  inkGeneration.value += 1
}

onMounted(async () => {
  try {
    scenes.value = await fetchScenes()
    const first = scenes.value[0]
    if (!first) {
      error.value = '没有可用场景'
      loading.value = false
      return
    }
    await loadScene(first.id)
    void refreshVlmStatus()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '场景加载失败'
    loading.value = false
  }
})

watch(depthSignature, (value, previous) => {
  if (previous === undefined || value === previous) return
  cancelVlm()
  if (stroke.value.length >= 2) void solveCurrent()
  scheduleGraphRefresh()
})
</script>

<template>
  <div class="app">
    <header class="topbar">
      <div class="brand">ContextStroke</div>
      <div class="pref-switch" role="group" aria-label="theme">
        <button type="button" :class="{ active: themeName === 'day' }" @click="setTheme('day')">日</button>
        <button type="button" :class="{ active: themeName === 'night' }" @click="setTheme('night')">夜</button>
      </div>
      <div class="pref-switch" role="group" aria-label="language">
        <button type="button" :class="{ active: locale === 'zh' }" @click="setLocale('zh')">中</button>
        <button type="button" :class="{ active: locale === 'en' }" @click="setLocale('en')">EN</button>
      </div>
      <button type="button" class="vlm-pill" :class="vlmDot" :title="vlmStatus?.error || vlmStatus?.base_url || ''" @click="refreshVlmStatus">
        <i />
        {{ vlmRunning ? t('selectingShort') : vlmStatus?.model || 'Qwen-VL' }}
      </button>
      <div class="modes" role="group" aria-label="视图模式">
        <button type="button" :class="{ active: mode === 'draw' }" :aria-pressed="mode === 'draw'" @click="mode = 'draw'">
          {{ t('draw') }}
        </button>
        <button type="button" :class="{ active: mode === 'edit' }" :aria-pressed="mode === 'edit'" @click="mode = 'edit'">
          {{ t('edit') }}
        </button>
        <button
          type="button"
          :class="{ active: mode === 'observe' }"
          :aria-pressed="mode === 'observe'"
          @click="mode = 'observe'"
        >
          {{ t('observe') }}
        </button>
      </div>
      <button
        type="button"
        class="border-toggle"
        :class="{ active: showLayerBorders }"
        :aria-pressed="showLayerBorders"
        :disabled="!scene"
        :title="showLayerBorders ? '隐藏图层边框' : '显示图层边框'"
        @click="showLayerBorders = !showLayerBorders"
      >
        {{ t('edges') }}
      </button>
      <button
        type="button"
        class="border-toggle"
        :class="{ active: showGraph }"
        :aria-pressed="showGraph"
        :disabled="!scene"
        :title="showGraph ? '隐藏 3D 画布上的场景图' : '在 3D 画布上显示场景图'"
        @click="showGraph = !showGraph"
      >
        {{ t('sceneGraph') }}
      </button>
      <button
        type="button"
        class="border-toggle"
        :class="{ active: showSolidMask }"
        :aria-pressed="showSolidMask"
        :disabled="!scene"
        :title="showSolidMask ? '切换回原始图层纹理显示' : '在场景中直接以同掩膜高区分度纯色 Mask 显示'"
        @click="showSolidMask = !showSolidMask"
      >
        {{ t('mask') }}
      </button>
      <div class="modes view-switch" role="group" aria-label="工作区视图">
        <button
          type="button"
          :class="{ active: workspaceView === 'viewport' }"
          :aria-pressed="workspaceView === 'viewport'"
          @click="setWorkspaceView('viewport')"
        >
          {{ t('viewScene') }}
        </button>
        <button
          type="button"
          :class="{ active: workspaceView === 'split' }"
          :aria-pressed="workspaceView === 'split'"
          @click="setWorkspaceView('split')"
        >
          {{ t('split') }}
        </button>
        <button
          type="button"
          :class="{ active: workspaceView === 'graph' }"
          :aria-pressed="workspaceView === 'graph'"
          @click="setWorkspaceView('graph')"
        >
          {{ t('topo') }}
        </button>
      </div>
      <div class="scene-tools">
        <label v-if="scenes.length > 0" class="scene-picker">
          {{ t('scene') }}
          <select
            :value="scene?.id ?? ''"
            :disabled="layerBusy || loading"
            @change="loadScene(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="item in scenes" :key="item.id" :value="item.id">{{ item.name }}</option>
          </select>
        </label>
        <div class="png-export">
          <button type="button" class="scene-menu-btn" :disabled="!scene || loading" @click="pngMenuOpen = !pngMenuOpen">
            {{ t('sceneMenu') }}
          </button>
          <div v-if="pngMenuOpen" class="png-menu" role="menu">
            <button type="button" role="menuitem" :disabled="!scene || layerBusy || loading" @click="pngMenuOpen = false; openRenameDialog()">
              {{ t('rename') }}
            </button>
            <button type="button" role="menuitem" class="danger-btn" :disabled="!scene || layerBusy || loading" @click="pngMenuOpen = false; openDeleteDialog()">
              {{ t('delete') }}
            </button>
            <button type="button" role="menuitem" :disabled="!scene || layerBusy" @click="pngMenuOpen = false; onExportScene()">
              {{ t('exportScene') }}
            </button>
            <button type="button" role="menuitem" :disabled="layerBusy" @click="pngMenuOpen = false; importInput?.click()">
              {{ t('importScene') }}
            </button>
            <div class="png-menu-sep" />
            <button
              type="button"
              role="menuitem"
              class="order-toggle"
              :class="{ active: orderPreview }"
              :disabled="!selectedTrack"
              title="用蓝到红渐变显示当前深度候选，并保留笔触与主体的前后关系。绘制过程中仍是白线。"
              @click="orderPreview = !orderPreview; pngMenuOpen = false"
            >
              {{ orderPreview ? t('strokePreviewOff') : t('strokePreview') }}
            </button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokeOrder"
              title="导出当前深度候选的笔触顺序渐变，保留与主体的前后遮挡"
              @click="onExportStrokeOrder"
            >
              {{ t('exportStroke') }}
            </button>
            <div class="png-menu-sep" />
            <div class="png-menu-title">{{ t('exportOrig') }}</div>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="canExportStrokePng ? '' : '请先选择一条深度候选'"
              @click="onExportPng('occlude')"
            >
              {{ t('occlude') }}
            </button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="canExportStrokePng ? '' : '请先选择一条深度候选'"
              @click="onExportPng('ghost')"
            >
              {{ t('ghost') }}
            </button>
            <button type="button" role="menuitem" @click="onExportPng('clean')">{{ t('clean') }}</button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="
                canExportStrokePng
                  ? '场景底图 + 连续笔触几何（不分 on/off，无遮挡）'
                  : '请先选择一条深度候选'
              "
              @click="onExportPng('stroke')"
            >
              {{ t('strokeOnly') }}
            </button>
            <div class="png-menu-sep" />
            <div class="png-menu-title">{{ t('exportMask') }}</div>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="canExportStrokePng ? '各前景主体同掩膜高区分度纯色 + 真遮挡笔触' : '请先选择一条深度候选'"
              @click="onExportPng('mask-occlude')"
            >
              {{ t('maskOcclude') }}
            </button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="canExportStrokePng ? '各前景主体同掩膜高区分度纯色 + 遮挡可辨笔触' : '请先选择一条深度候选'"
              @click="onExportPng('mask-ghost')"
            >
              {{ t('maskGhost') }}
            </button>
            <button
              type="button"
              role="menuitem"
              title="各前景主体保持原掩膜的纯色分割底图"
              @click="onExportPng('mask-clean')"
            >
              {{ t('maskClean') }}
            </button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canExportStrokePng"
              :title="
                canExportStrokePng
                  ? '纯色 Mask 底图 + 完整无遮挡亮红笔触'
                  : '请先选择一条深度候选'
              "
              @click="onExportPng('mask-stroke')"
            >
              {{ t('maskStroke') }}
            </button>
          </div>
        </div>
        <input
          ref="importInput"
          class="file"
          type="file"
          accept=".zip,application/zip"
          @change="onImportFile"
        />
      </div>
    </header>
    <p v-if="loading" class="banner">{{ t('loadingScene') }}</p>
    <p v-else-if="!scene && error" class="banner error">{{ error }}</p>
    <main v-else-if="scene" class="workspace">
      <LayerPanel
        :layers="layers"
        :active-id="activeLayerId"
        :busy="layerBusy"
        @select="activeLayerId = $event"
        @reorder="onReorder"
        @add="onAddLayer"
        @remove="onDeleteLayer"
        @merge="onMergeLayers"
        @transform="onTransform"
        @background="onBackground"
        @toggle-visible="onToggleVisible"
      />
      <div class="center-stage" :class="workspaceView">
        <Viewport
          v-show="workspaceView !== 'graph'"
          ref="viewportRef"
          :layers="layers"
          :canvas-width="scene.width"
          :canvas-height="scene.height"
          :active-layer-id="activeLayerId"
          :mode="mode"
          :track="selectedTrack"
          :stroke="stroke"
          :order-preview="orderPreview"
          :ink-generation="inkGeneration"
          :band-colors="bandColors"
          :show-layer-borders="showLayerBorders"
          :show-solid-mask="showSolidMask"
          :graph="graph"
          :show-graph="showGraph"
          :edge-filter="graphEdgeFilter"
          :active-node-id="activeNodeId"
          :hover-node-id="hoverNodeId"
          :hover-edge-id="hoverEdgeId"
          @stroke="onStroke"
          @select="activeLayerId = $event"
          @transform="onTransform"
          @select-node="onSelectNode"
          @hover-node="hoverNodeId = $event"
        />
        <SceneGraphCanvas
          v-if="workspaceView !== 'viewport'"
          :graph="graph"
          :scene-id="scene.id"
          :depths="depthsMap"
          :stroke="stroke"
          :edge-filter="graphEdgeFilter"
          :active-node-id="activeNodeId"
          :hover-node-id="hoverNodeId"
          :hover-edge-id="hoverEdgeId"
          @update:edge-filter="graphEdgeFilter = $event"
          @select-node="onSelectNode"
          @hover-node="hoverNodeId = $event"
          @hover-edge="hoverEdgeId = $event"
        />
      </div>
      <div class="right-pane">
        <div class="right-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            :class="{ active: rightTab === 'candidates' }"
            :aria-selected="rightTab === 'candidates'"
            @click="rightTab = 'candidates'"
          >
            {{ t('depthCandidates') }}
          </button>
          <button
            type="button"
            role="tab"
            :class="{ active: rightTab === 'graph' }"
            :aria-selected="rightTab === 'graph'"
            @click="rightTab = 'graph'"
          >
            {{ t('sceneGraph') }}
            <span v-if="graph" class="tab-badge">{{ graph.nodes.length }}</span>
          </button>
        </div>
        <CandidatePanel
          v-if="rightTab === 'candidates'"
          :result="result"
          :selected-id="selectedTrackId"
          :solving="solving"
          :error="error"
          :notice="strokeNotice"
          :has-stroke="stroke.length >= 2"
          :can-export-candidate="canExportCandidate"
          :band-colors="bandColors"
          :vlm-running="vlmRunning"
          :vlm-elapsed="vlmElapsed"
          :vlm-error="vlmError"
          :vlm-result="vlmResult"
          :scene-id="scene?.id ?? null"
          :depths="currentDepths()"
          :stroke="stroke"
          @select="onSelectTrack"
          @clear="clearStroke"
          @vlm-run="runVlm"
          @vlm-cancel="cancelVlm(false)"
          @vlm-apply="applyVlmBest"
          @vlm-debug="openVlmDebug"
          @export-candidate="onExportCandidate"
          @import-candidate="onImportCandidate"
          @set-band-color="setBandColor"
        />
        <GraphPanel
          v-else
          :graph="graph"
          :loading="graphLoading"
          :error="graphError"
          :active-node-id="activeNodeId"
          :hover-node-id="hoverNodeId"
          :hover-edge-id="hoverEdgeId"
          @select-node="onSelectNode"
          @hover-node="hoverNodeId = $event"
          @hover-edge="hoverEdgeId = $event"
          @annotate="onAnnotateInstance"
          @update-mpp="onUpdateMpp"
        />
      </div>
    </main>

    <VlmDebugModal
      v-if="vlmDebugOpen"
      :result="vlmResult"
      :initial-tab="vlmDebugTab"
      :scene-id="scene?.id ?? null"
      :depths="currentDepths()"
      :stroke="stroke"
      :annotation-signature="selectedTrack ? trackSignature(selectedTrack.segments) : ''"
      @close="vlmDebugOpen = false"
    />

    <div v-if="renameDialogOpen" class="modal-backdrop" @click.self="closeRenameDialog">
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="rename-scene-title">
        <h3 id="rename-scene-title" class="modal-title">{{ t('renameTitle') }}</h3>
        <p class="modal-desc">{{ t('renameDesc') }} <code>{{ scene?.id }}</code></p>
        <input
          ref="renameInputRef"
          v-model="renameInputValue"
          type="text"
          class="modal-input"
          maxlength="40"
          :placeholder="t('renamePh')"
          :disabled="layerBusy"
          @keydown.enter="confirmRenameScene"
          @keydown.escape="closeRenameDialog"
        />
        <p v-if="renameError" class="modal-error">{{ renameError }}</p>
        <div class="modal-actions">
          <button type="button" class="modal-btn" :disabled="layerBusy" @click="closeRenameDialog">{{ t('cancel') }}</button>
          <button
            type="button"
            class="modal-btn primary"
            :disabled="layerBusy || !renameInputValue.trim()"
            @click="confirmRenameScene"
          >
            {{ layerBusy ? t('saving') : t('confirmRename') }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="deleteDialogOpen" class="modal-backdrop" @click.self="closeDeleteDialog">
      <div
        class="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-scene-title"
        @keydown.escape="closeDeleteDialog"
      >
        <h3 id="delete-scene-title" class="modal-title">{{ t('deleteTitle') }}</h3>
        <p class="modal-desc">
          <strong>{{ scene?.name }}</strong> · <code>{{ scene?.id }}</code>. {{ t('deleteDesc') }}
        </p>
        <p v-if="deleteError" class="modal-error">{{ deleteError }}</p>
        <div class="modal-actions">
          <button type="button" class="modal-btn" :disabled="layerBusy" @click="closeDeleteDialog">{{ t('cancel') }}</button>
          <button type="button" class="modal-btn danger" :disabled="layerBusy" @click="confirmDeleteScene">
            {{ layerBusy ? t('deleting') : t('confirmDelete') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.app {
  display: flex;
  flex-direction: column;
  height: 100vh;
  background: #121212;
  color: #ececec;
}
.topbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  min-height: 52px;
  padding: 6px 14px;
  border-bottom: 1px solid #2a2a2a;
  background: #171717;
}
.brand {
  font-weight: 680;
  letter-spacing: 0.01em;
  white-space: nowrap;
}
.vlm-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #3d3d3d;
  border-radius: 999px;
  background: #2a2a2a;
  color: #d5d5d5;
  font: inherit;
  font-size: 12px;
  padding: 4px 10px;
  cursor: pointer;
}
.vlm-pill i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #777;
}
.vlm-pill.ok i {
  background: #3dd68c;
}
.vlm-pill.busy i {
  background: #f0a202;
}
.vlm-pill.down i {
  background: #ff6b6b;
}
.modes {
  display: flex;
  padding: 2px;
  border-radius: 8px;
  background: #2a2a2a;
}
.modes button,
.scene-picker select {
  border: 0;
  background: transparent;
  color: #d5d5d5;
  font: inherit;
  cursor: pointer;
}
.modes button {
  padding: 6px 12px;
  border-radius: 6px;
  white-space: nowrap;
}
.modes button.active {
  background: #f0a202;
  color: #1a1a1a;
}
.border-toggle {
  padding: 6px 11px;
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #2a2a2a;
  color: #d5d5d5;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}
.border-toggle.active {
  border-color: #f0a202;
  color: #f0a202;
}
.border-toggle:disabled {
  opacity: 0.45;
  cursor: default;
}
.scene-tools {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
  color: #bdbdbd;
  font-size: 13px;
}
.png-export {
  position: relative;
}
.png-menu {
  position: absolute;
  top: calc(100% + 4px);
  right: 0;
  z-index: 20;
  display: flex;
  flex-direction: column;
  min-width: 196px;
  padding: 4px;
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #1f1f1f;
  box-shadow: 0 8px 24px rgb(0 0 0 / 45%);
}
.png-menu-title {
  padding: 4px 10px 2px;
  color: #8f98a6;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
}
.png-menu-sep {
  height: 1px;
  margin: 4px 6px;
  background: #333;
}
.png-menu button {
  width: 100%;
  margin: 0;
  padding: 6px 10px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #ececec;
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.png-menu button:hover:not(:disabled) {
  background: #2c2618;
  color: #f0a202;
}
.png-menu button:disabled {
  opacity: 0.4;
  cursor: default;
}
.scene-picker select,
.scene-tools button {
  margin-left: 0;
  padding: 4px 8px;
  border: 1px solid #3d3d3d;
  border-radius: 4px;
  background: #2a2a2a;
  color: #ececec;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.scene-tools button:hover:not(:disabled) {
  border-color: #f0a202;
}
.scene-tools button.order-toggle.active {
  border-color: #f0a202;
  color: #f0a202;
}
.scene-tools button.danger-btn:hover:not(:disabled) {
  border-color: #ff6b6b;
  color: #ff8d8d;
}
.scene-tools button {
  white-space: nowrap;
}
.scene-picker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
.scene-picker select {
  max-width: 150px;
}
.scene-tools button:disabled,
.scene-picker select:disabled {
  opacity: 0.45;
  cursor: default;
}
.file {
  display: none;
}
.banner {
  margin: 24px;
  color: #bdbdbd;
}
.banner.error {
  color: #ff8d8d;
}
.workspace {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr) 320px;
  flex: 1;
  min-height: 0;
}
.workspace > :first-child,
.workspace > :last-child {
  min-height: 0;
  border-right: 1px solid #2a2a2a;
}
.workspace > :last-child {
  border-right: 0;
  border-left: 1px solid #2a2a2a;
}
.center-stage {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
}
.center-stage.split {
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
}
.center-stage.split > :first-child {
  border-right: 1px solid #2a2a2a;
}
.right-pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: #1b1b1b;
}
.right-pane > :last-child {
  flex: 1;
  min-height: 0;
}
.right-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid #2a2a2a;
  background: #171717;
}
.right-tabs button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 9px 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: #9f9f9f;
  font: inherit;
  font-size: 13px;
  font-weight: 550;
  cursor: pointer;
}
.right-tabs button.active {
  color: #f0a202;
  border-bottom-color: #f0a202;
  background: #1f1d17;
}
.tab-badge {
  padding: 0 6px;
  border-radius: 10px;
  background: #2c2c2c;
  color: #d5d5d5;
  font-size: 11px;
  font-weight: 600;
}
.right-tabs button.active .tab-badge {
  background: #3a2f14;
  color: #ffd166;
}
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgb(0 0 0 / 62%);
}
.modal {
  width: min(420px, calc(100vw - 32px));
  padding: 18px 20px;
  border: 1px solid #383838;
  border-radius: 10px;
  background: #1d1d1d;
  color: #ececec;
  box-shadow: 0 16px 40px rgb(0 0 0 / 55%);
}
.modal-title {
  margin: 0 0 8px;
  font-size: 15px;
  font-weight: 650;
}
.modal-desc {
  margin: 0 0 12px;
  color: #bdbdbd;
  font-size: 13px;
  line-height: 1.5;
}
.modal-desc code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #2a2a2a;
  color: #ffd166;
  font-size: 12px;
}
.modal-input {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 10px;
  border: 1px solid #444;
  border-radius: 6px;
  background: #131313;
  color: #ececec;
  font: inherit;
  font-size: 13px;
}
.modal-input:focus {
  outline: none;
  border-color: #f0a202;
}
.modal-error {
  margin: 8px 0 0;
  color: #ff8d8d;
  font-size: 12.5px;
}
.modal-actions {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.modal-btn {
  padding: 6px 14px;
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #2a2a2a;
  color: #ececec;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.modal-btn:hover:not(:disabled) {
  border-color: #666;
}
.modal-btn.primary {
  border-color: #f0a202;
  background: #f0a202;
  color: #181818;
  font-weight: 600;
}
.modal-btn.primary:hover:not(:disabled) {
  background: #ffba26;
}
.modal-btn.danger {
  border-color: #d94848;
  background: #c93b3b;
  color: #ffffff;
  font-weight: 600;
}
.modal-btn.danger:hover:not(:disabled) {
  background: #e04848;
}
.modal-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
