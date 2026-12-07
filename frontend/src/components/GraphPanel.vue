<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { depthBounds, depthColorHex, edgeVectorFrom } from '../graphUtils'
import { t } from '../i18n'
import type { GraphEdge, GraphNode, SceneGraph } from '../types'

const props = defineProps<{
  graph: SceneGraph | null
  loading: boolean
  error: string
  activeNodeId: string | null
  hoverNodeId: string | null
  hoverEdgeId: string | null
}>()

const emit = defineEmits<{
  'select-node': [id: string | null]
  'hover-node': [id: string | null]
  'hover-edge': [id: string | null]
  annotate: [
    payload: {
      instanceId: string
      category?: string | null
      metric_width?: number | null
      metric_height?: number | null
    },
  ]
  'update-mpp': [metersPerPixel: number | null]
}>()

const onlySelectedEdges = ref(false)
const onlyOccludedEdges = ref(false)
const mppInput = ref('')

const bounds = computed(() => depthBounds(props.graph))

const nodeMap = computed(() => {
  const map = new Map<string, GraphNode>()
  if (!props.graph) return map
  for (const node of props.graph.nodes) map.set(node.id, node)
  return map
})

const occludedCount = computed(
  () => props.graph?.edges.filter((edge) => edge.occlusion.occluded).length ?? 0,
)

function sourceLabel(source: string | null | undefined): string {
  if (source === 'manual') return t('manual')
  if (source === 'estimated') return t('estimated')
  if (source === 'mixed') return t('mixed')
  if (source === 'derived') return t('derived')
  return t('none')
}

watch(
  () => props.graph?.metersPerPixel,
  (val) => {
    mppInput.value = val !== null && val !== undefined ? String(val) : ''
  },
  { immediate: true },
)

function commitMpp() {
  const trimmed = mppInput.value.trim()
  if (!trimmed) {
    if (props.graph?.metersPerPixelSource === 'manual') {
      emit('update-mpp', null)
    } else if (props.graph?.metersPerPixel !== null && props.graph?.metersPerPixel !== undefined) {
      mppInput.value = String(props.graph.metersPerPixel)
    }
    return
  }
  const parsed = Number(trimmed)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    mppInput.value =
      props.graph?.metersPerPixel !== null && props.graph?.metersPerPixel !== undefined
        ? String(props.graph.metersPerPixel)
        : ''
    return
  }
  if (props.graph?.metersPerPixel === parsed && props.graph?.metersPerPixelSource === 'manual') return
  emit('update-mpp', parsed)
}

function clearMpp() {
  mppInput.value = ''
  emit('update-mpp', null)
}

function commitCategory(node: GraphNode, event: Event) {
  const value = (event.target as HTMLInputElement).value.trim()
  if (value === node.category) return
  emit('annotate', {
    instanceId: node.id,
    category: value === '' ? null : value,
  })
}

function commitMetric(node: GraphNode, field: 'metric_width' | 'metric_height', event: Event) {
  const input = event.target as HTMLInputElement
  const trimmed = input.value.trim()
  const currentVal = field === 'metric_width' ? node.metric.width : node.metric.height
  const currentSource = field === 'metric_width' ? node.metric.widthSource : node.metric.heightSource

  if (!trimmed) {
    if (currentSource === 'manual') {
      emit('annotate', { instanceId: node.id, [field]: null })
    }
    return
  }
  const parsed = Number(trimmed)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    input.value = currentSource === 'manual' && currentVal !== null ? String(currentVal) : ''
    return
  }
  if (currentSource === 'manual' && currentVal === parsed) return
  emit('annotate', { instanceId: node.id, [field]: parsed })
}

function metricInputValue(node: GraphNode, dim: 'width' | 'height'): string {
  const val = dim === 'width' ? node.metric.width : node.metric.height
  const source = dim === 'width' ? node.metric.widthSource : node.metric.heightSource
  if (source === 'manual' && val !== null) return String(val)
  return ''
}

function metricPlaceholder(node: GraphNode, dim: 'width' | 'height'): string {
  const val = dim === 'width' ? node.metric.width : node.metric.height
  const source = dim === 'width' ? node.metric.widthSource : node.metric.heightSource
  if (source === 'estimated' && val !== null) return `${Number(val.toFixed(2))}`
  return t('unset')
}

type EdgeRow = {
  edge: GraphEdge
  fromLabel: string
  toLabel: string
  direction: string
  angleDeg: number
  distance: number
  depthDelta: number
  occBadge: string
  occKind: 'occludes' | 'occluded' | 'coplanar' | 'none'
}

const filteredEdges = computed<EdgeRow[]>(() => {
  if (!props.graph) return []
  const activeId = props.activeNodeId
  const rows: EdgeRow[] = []
  for (const edge of props.graph.edges) {
    if (onlyOccludedEdges.value && !edge.occlusion.occluded && !edge.occlusion.coplanarOverlap) continue
    if (onlySelectedEdges.value && activeId && edge.u !== activeId && edge.v !== activeId) continue

    const fromId = activeId && (edge.u === activeId || edge.v === activeId) ? activeId : edge.u
    const vec = edgeVectorFrom(edge, fromId)
    const fromNode = nodeMap.value.get(fromId)
    const toNode = nodeMap.value.get(vec.otherId)
    const pct = Math.round(edge.occlusion.overlapRatio * 100)

    let occBadge = ''
    let occKind: EdgeRow['occKind'] = 'none'
    if (edge.occlusion.occluded) {
      if (edge.occlusion.occluder === fromId) {
        occBadge = `${t('blocks')} ${pct}%`
        occKind = 'occludes'
      } else {
        occBadge = `${t('behind')} ${pct}%`
        occKind = 'occluded'
      }
    } else if (edge.occlusion.coplanarOverlap) {
      occBadge = `${t('flat')} ${pct}%`
      occKind = 'coplanar'
    }

    rows.push({
      edge,
      fromLabel: fromNode?.category ?? fromId,
      toLabel: toNode?.category ?? vec.otherId,
      direction: vec.direction,
      angleDeg: vec.angleDeg,
      distance: edge.distance,
      depthDelta: vec.depthDelta,
      occBadge,
      occKind,
    })
  }
  return rows
})
</script>

<template>
  <section class="graph-panel">
    <p v-if="loading && !graph" class="status">{{ t('graphLoading') }}</p>
    <p v-else-if="error" class="status error">{{ error }}</p>
    <template v-else-if="graph">
      <!-- Overview -->
      <div class="overview">
        <div class="stats">
          <span><strong>{{ graph.nodes.length }}</strong> {{ t('instances') }}</span>
          <span><strong>{{ graph.edges.length }}</strong> {{ t('edgesCount') }}</span>
          <span class="occ"><strong>{{ occludedCount }}</strong> {{ t('occlusions') }}</span>
        </div>
        <div class="mpp-row">
          <label class="mpp-label">
            <span>{{ t('metersPerPx') }}</span>
            <span class="source-tag" :class="graph.metersPerPixelSource ?? 'none'">{{ sourceLabel(graph.metersPerPixelSource) }}</span>
          </label>
          <div class="mpp-controls">
            <input
              v-model="mppInput"
              type="text"
              inputmode="decimal"
              placeholder="如 0.002"
              @blur="commitMpp"
              @keydown.enter="($event.target as HTMLInputElement).blur()"
            />
            <button
              v-if="graph.metersPerPixelSource === 'manual'"
              type="button"
              class="mini-btn"
              title="清除手填值，恢复自动推算"
              @click="clearMpp"
            >
              {{ t('auto') }}
            </button>
          </div>
        </div>
        <div v-if="graph.unmatchedAnnotations.length > 0" class="unmatched-box">
          有 {{ graph.unmatchedAnnotations.length }} 条旧标注未匹配到当前实例：
          <span v-for="(item, idx) in graph.unmatchedAnnotations" :key="idx" class="unmatched-item">
            {{ item.layerName }}({{ item.category ?? '未命名' }})
          </span>
        </div>
      </div>

      <!-- Nodes List -->
      <div class="section-head">
        <h3>{{ t('nodes') }}</h3>
        <button v-if="activeNodeId" type="button" class="mini-btn" @click="emit('select-node', null)">{{ t('clearSelection') }}</button>
      </div>
      <div class="nodes-list">
        <div
          v-for="node in graph.nodes"
          :key="node.id"
          class="node-card"
          :class="{ active: node.id === activeNodeId, hovered: node.id === hoverNodeId }"
          :title="node.id"
          @click="emit('select-node', node.id)"
          @pointerenter="emit('hover-node', node.id)"
          @pointerleave="emit('hover-node', null)"
        >
          <div class="node-head">
            <i
              class="depth-dot"
              :style="{ background: depthColorHex(node.depth, bounds.min, bounds.max) }"
            />
            <span class="depth-tag">D{{ node.depth }}</span>
            <span class="node-title">{{ node.name }}</span>
            <span class="coords">{{ node.center[0].toFixed(2) }}, {{ node.center[1].toFixed(2) }}</span>
          </div>
          <div class="node-fields" @click.stop>
            <input
              class="cat-input"
              type="text"
              :value="node.category"
              :placeholder="t('category')"
              aria-label="实例类别"
              @blur="commitCategory(node, $event)"
              @keydown.enter="($event.target as HTMLInputElement).blur()"
            />
            <label class="metric-field">
              <span>{{ t('widthM') }}</span>
              <input
                type="text"
                inputmode="decimal"
                :value="metricInputValue(node, 'width')"
                :placeholder="metricPlaceholder(node, 'width')"
                :class="{ manual: node.metric.widthSource === 'manual' }"
                @blur="commitMetric(node, 'metric_width', $event)"
                @keydown.enter="($event.target as HTMLInputElement).blur()"
              />
            </label>
            <label class="metric-field">
              <span>{{ t('heightM') }}</span>
              <input
                type="text"
                inputmode="decimal"
                :value="metricInputValue(node, 'height')"
                :placeholder="metricPlaceholder(node, 'height')"
                :class="{ manual: node.metric.heightSource === 'manual' }"
                @blur="commitMetric(node, 'metric_height', $event)"
                @keydown.enter="($event.target as HTMLInputElement).blur()"
              />
            </label>
          </div>
        </div>
      </div>

      <!-- Edges List -->
      <div class="section-head edges-head">
        <h3>{{ t('relations') }} ({{ filteredEdges.length }})</h3>
        <div class="edge-filters">
          <label class="check-pill">
            <input v-model="onlySelectedEdges" type="checkbox" :disabled="!activeNodeId" />
            <span>{{ t('relatedOnly') }}</span>
          </label>
          <label class="check-pill">
            <input v-model="onlyOccludedEdges" type="checkbox" />
            <span>{{ t('occlusionOnly') }}</span>
          </label>
        </div>
      </div>
      <div class="edges-list">
        <p v-if="filteredEdges.length === 0" class="empty-edges">{{ t('noEdges') }}</p>
        <div
          v-for="row in filteredEdges"
          :key="row.edge.id"
          class="edge-row"
          :class="{ hovered: row.edge.id === hoverEdgeId }"
          @pointerenter="emit('hover-edge', row.edge.id)"
          @pointerleave="emit('hover-edge', null)"
        >
          <div class="edge-endpoints">
            <span class="ep">{{ row.fromLabel }}</span>
            <span class="arrow">→</span>
            <span class="ep">{{ row.toLabel }}</span>
            <span v-if="row.occBadge" class="occ-pill" :class="row.occKind">{{ row.occBadge }}</span>
          </div>
          <div class="edge-meta">
            <span>{{ row.direction }} · {{ row.angleDeg.toFixed(0) }}° · d={{ row.distance.toFixed(2) }}</span>
            <span>{{ t('depthDelta') }} {{ row.depthDelta > 0 ? `+${row.depthDelta}` : row.depthDelta }}</span>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.graph-panel {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  background: #161616;
  color: #ececec;
  overflow: hidden;
}
.status {
  margin: 0;
  padding: 16px;
  color: #9a9a9a;
  font-size: 13px;
}
.status.error {
  color: #ff8d8d;
}
.overview {
  margin: 12px 12px 4px;
  padding: 12px;
  border: 1px solid #2e2e2e;
  border-radius: 12px;
  background: #1c1c1c;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.stats {
  display: flex;
  gap: 14px;
  color: #9a9a9a;
  font-size: 12px;
}
.stats strong {
  color: #f2f2f2;
  font-weight: 650;
}
.stats .occ strong {
  color: #ff8d8d;
}
.mpp-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.mpp-label {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  font-size: 12px;
  color: #9a9a9a;
}
.source-tag {
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  background: #2a2a2a;
  color: #9a9a9a;
}
.source-tag.manual {
  background: #2f2814;
  color: #f0a202;
}
.source-tag.derived {
  background: #172d2b;
  color: #2ec4b6;
}
.mpp-controls {
  display: flex;
  gap: 6px;
}
.mpp-controls input {
  flex: 1;
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid #3a3a3a;
  border-radius: 8px;
  background: #101010;
  color: #ececec;
  font: inherit;
  font-size: 12px;
}
.mpp-controls input:focus {
  outline: none;
  border-color: #f0a202;
}
.unmatched-box {
  padding: 8px 10px;
  border-radius: 10px;
  background: #2f2018;
  border: 1px solid #593a24;
  color: #f4a261;
  font-size: 12px;
  line-height: 1.45;
}
.unmatched-item {
  margin-left: 4px;
  color: #ffd166;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 8px;
}
.section-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
  color: #f0a202;
}
.edges-head {
  margin-top: 4px;
}
.mini-btn {
  padding: 4px 8px;
  border: 1px solid #3d3d3d;
  border-radius: 8px;
  background: #2a2a2a;
  color: #d5d5d5;
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}
.mini-btn:hover {
  border-color: #f0a202;
  color: #f0a202;
}
.nodes-list {
  flex: 1 1 46%;
  min-height: 0;
  overflow: auto;
  padding: 0 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.node-card {
  padding: 10px;
  border: 1px solid #2e2e2e;
  border-radius: 12px;
  background: #1c1c1c;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.node-card:hover,
.node-card.hovered {
  border-color: #4a4a4a;
}
.node-card.active {
  border-color: #f0a202;
  background: #241f14;
}
.node-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.depth-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.depth-tag {
  color: #f0a202;
  font-size: 11px;
  font-weight: 650;
}
.node-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 650;
}
.coords {
  margin-left: auto;
  color: #8a8a8a;
  font-size: 11px;
  flex-shrink: 0;
}
.node-fields {
  display: grid;
  grid-template-columns: 1fr 72px 72px;
  gap: 6px;
}
.cat-input,
.metric-field input {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid #333;
  border-radius: 8px;
  background: #101010;
  color: #ececec;
  font: inherit;
  font-size: 12px;
}
.cat-input:focus,
.metric-field input:focus {
  outline: none;
  border-color: #f0a202;
}
.metric-field {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 10px;
  color: #8c8c8c;
}
.metric-field input.manual {
  border-color: #6b531c;
  color: #ffd166;
}
.edge-filters {
  display: flex;
  gap: 8px;
}
.check-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  background: #242424;
  font-size: 11px;
  color: #c8c8c8;
  cursor: pointer;
}
.check-pill input {
  margin: 0;
  accent-color: #f0a202;
}
.edges-list {
  flex: 1 1 54%;
  min-height: 0;
  overflow: auto;
  padding: 0 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.empty-edges {
  margin: 4px 2px;
  color: #8d8d8d;
  font-size: 12px;
}
.edge-row {
  padding: 10px 12px;
  border: 1px solid #2e2e2e;
  border-radius: 12px;
  background: #1c1c1c;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.edge-row.hovered {
  border-color: #f0a202;
  background: #2b2519;
}
.edge-endpoints {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  flex-wrap: wrap;
}
.ep {
  font-weight: 600;
  color: #ececec;
}
.arrow {
  color: #777;
}
.occ-pill {
  margin-left: auto;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
}
.occ-pill.occludes {
  background: #3b1c1c;
  color: #ff8585;
}
.occ-pill.occluded {
  background: #331e28;
  color: #f48fb1;
}
.occ-pill.coplanar {
  background: #382716;
  color: #f4a261;
}
.edge-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: #9a9a9a;
}
</style>
