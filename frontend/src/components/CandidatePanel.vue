<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { bandHex, OFF_LABEL, offHex, type BandColorMap } from '../bands'
import { fetchSegmentAnnotation } from '../api'
import { trackSignature } from '../strokeFile'
import type { SegmentRecord, SolveResult, Track, VlmFlags, VlmSelectResult } from '../types'
import { conditionColor } from '../conditionColors'
import { loadVlmSettings, saveVlmSettings } from '../vlmSettings'
import { t } from '../i18n'

const props = defineProps<{
  result: SolveResult | null
  selectedId: string | null
  solving: boolean
  error: string
  notice?: string
  hasStroke: boolean
  canExportCandidate: boolean
  bandColors: BandColorMap
  vlmRunning: boolean
  vlmElapsed: string
  vlmError: string
  vlmResult: VlmSelectResult | null
  sceneId: string | null
  depths: Record<string, number>
  stroke: number[][]
}>()

const strokeInput = ref<HTMLInputElement | null>(null)
const flags = ref<VlmFlags>(loadVlmSettings())
const sortMode = ref<'geometry' | 'vlm'>('geometry')
const advanced = ref(false)
const vlmOpen = ref(localStorage.getItem('contextstroke-vlm-open') === '1')
const segmentsOpen = ref(false)
const segments = ref<SegmentRecord[]>([])
const segmentError = ref('')
const segmentBusy = ref(false)

watch(vlmOpen, (open) => localStorage.setItem('contextstroke-vlm-open', open ? '1' : '0'))

watch(
  flags,
  (value) => {
    const latest = loadVlmSettings()
    saveVlmSettings({
      ...value,
      promptDraft: latest.promptDraft,
      promptBlocks: latest.promptBlocks,
      promptSeed: latest.promptSeed,
      usePromptDraft: latest.usePromptDraft,
    })
  },
  { deep: true },
)

const canRunVlm = computed(() => props.hasStroke && (props.result?.tracks.length ?? 0) > 0 && !props.vlmRunning)
const selectedSignature = computed(() => {
  const track = props.result?.tracks.find((item) => item.id === props.selectedId)
  return track ? trackSignature(track.segments) : ''
})
watch(selectedSignature, () => {
  segments.value = []
  segmentError.value = ''
  if (segmentsOpen.value && selectedSignature.value) void loadSegments()
})

const shownTracks = computed(() => {
  const tracks = props.result?.tracks ?? []
  if (sortMode.value !== 'vlm' || !props.vlmResult) return tracks
  const rank = new Map(props.vlmResult.top3.map((item, index) => [item.signature, index]))
  const eliminated = new Set(props.vlmResult.eliminated.map((item) => item.signature))
  return [...tracks].sort((left, right) => rankOf(left) - rankOf(right))

  function rankOf(track: Track): number {
    const signature = trackSignature(track.segments)
    if (rank.has(signature)) return rank.get(signature) ?? 0
    if (eliminated.has(signature)) return 1000
    return 100
  }
})

const bands = computed(() => {
  const track = props.result?.tracks.find((item) => item.id === props.selectedId)
  if (!track) return []
  const labels: string[] = []
  for (const segment of track.segments) {
    if (segment.relation !== 'band' || labels.includes(segment.label)) continue
    labels.push(segment.label)
  }
  return labels
})

const emit = defineEmits<{
  select: [id: string]
  clear: []
  'export-candidate': []
  'import-candidate': [file: File]
  'set-band-color': [label: string, hex: string]
  'vlm-run': []
  'vlm-cancel': []
  'vlm-apply': []
  'vlm-debug': [tab: 'images' | 'prompt' | 'raw']
}>()

async function loadSegments() {
  if (!props.sceneId || !selectedSignature.value || segmentBusy.value) return
  segmentBusy.value = true
  segmentError.value = ''
  try {
    const payload = await fetchSegmentAnnotation({
      scene: props.sceneId,
      depths: props.depths,
      stroke: props.stroke,
      signature: selectedSignature.value,
    })
    segments.value = payload.segments
  } catch (reason) {
    segmentError.value = reason instanceof Error ? reason.message : '分段关系读取失败'
  } finally {
    segmentBusy.value = false
  }
}

function toggleSegments() {
  segmentsOpen.value = !segmentsOpen.value
  if (segmentsOpen.value && !segments.value.length) void loadSegments()
}

async function exportSegment() {
  if (!props.sceneId || !selectedSignature.value || segmentBusy.value) return
  segmentBusy.value = true
  segmentError.value = ''
  try {
    const payload = await fetchSegmentAnnotation({
      scene: props.sceneId,
      depths: props.depths,
      stroke: props.stroke,
      signature: selectedSignature.value,
    })
    segments.value = payload.segments
    const bytes = Uint8Array.from(atob(payload.png_base64), (char) => char.charCodeAt(0))
    const url = URL.createObjectURL(new Blob([bytes], { type: 'image/png' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${props.sceneId}-segment-annotation.png`
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (reason) {
    segmentError.value = reason instanceof Error ? reason.message : '导出分段标注失败'
  } finally {
    segmentBusy.value = false
  }
}

function saveAndRun() {
  if (!canRunVlm.value) return
  saveVlmSettings(flags.value)
  emit('vlm-run')
}

function trackTitle(track: Track): string {
  const mark = badge(track)
  return mark?.title ? `${track.summary}\n${mark.title}` : track.summary
}

function selectSignature(signature: string) {
  const track = props.result?.tracks.find((item) => trackSignature(item.segments) === signature)
  if (track) emit('select', track.id)
}

function badge(track: Track): { text: string; title: string; kind: string } | null {
  const signature = trackSignature(track.segments)
  const top = props.vlmResult?.top3.find((item) => item.signature === signature)
  if (top?.rank === 1) return { text: t('vlmBest'), title: top.reason, kind: 'best' }
  if (top) return { text: `#${top.rank}`, title: top.reason, kind: 'rank' }
  const eliminated = props.vlmResult?.eliminated.find((item) => item.signature === signature)
  if (eliminated) return { text: t('vlmBad'), title: eliminated.reason, kind: 'bad' }
  return null
}

function costText(track: Track): string {
  return track.cost === null ? '' : `${t('depthCost')} ${track.cost}`
}

function onColorInput(label: string, event: Event) {
  const value = (event.target as HTMLInputElement).value
  emit('set-band-color', label, value)
}

function onStrokeFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) emit('import-candidate', file)
}
</script>

<template>
  <aside class="panel">
    <header class="panel-title">
      <h2>{{ t('depthCandidates') }}</h2>
      <button type="button" :disabled="!hasStroke && !result" @click="emit('clear')">{{ t('clearStroke') }}</button>
    </header>
    <div class="stroke-io">
      <button
        type="button"
        :disabled="solving"
        title="导入带笔触信息的深度候选 JSON，自动重算并恢复对应候选"
        @click="strokeInput?.click()"
      >
        {{ t('importCandidate') }}
      </button>
      <button
        type="button"
        :disabled="!canExportCandidate || solving"
        :title="
          canExportCandidate
            ? '将当前选中的深度候选（含笔触坐标、分段深度与图层归属）导出为 JSON'
            : '请先绘制笔触并选中一条深度候选'
        "
        @click="emit('export-candidate')"
      >
        {{ t('exportCandidate') }}
      </button>
      <button type="button" :disabled="!selectedSignature || segmentBusy" @click="exportSegment">
        {{ t('exportSegment') }}
      </button>
      <input
        ref="strokeInput"
        class="file-input"
        type="file"
        accept=".json,application/json"
        @change="onStrokeFileChange"
      />
    </div>
    <section class="vlm" :class="{ collapsed: !vlmOpen }">
      <button type="button" class="vlm-toggle" :aria-expanded="vlmOpen" @click="vlmOpen = !vlmOpen">
        <span class="vlm-title">{{ vlmOpen ? t('collapseVlm') : t('expandVlm') }}</span>
        <span v-if="!vlmOpen && vlmRunning" class="chip">{{ t('selecting') }} {{ vlmElapsed }}</span>
        <span v-else-if="!vlmOpen && vlmResult?.best_track_id" class="chip">{{ t('bestTrack') }} {{ vlmResult.best_track_id }}</span>
      </button>
      <template v-if="vlmOpen">
      <input
        v-model="flags.user_intent"
        class="intent"
        type="text"
        :placeholder="t('intentPh')"
        :style="{ borderColor: conditionColor('user_intent') }"
        @keydown.enter="saveAndRun"
      />
      <div class="vlm-actions">
        <button type="button" :disabled="!canRunVlm" @click="saveAndRun">
          {{ vlmRunning ? `${t('selecting')} ${vlmElapsed}` : t('runVlm') }}
        </button>
        <button v-if="vlmRunning" type="button" @click="emit('vlm-cancel')">{{ t('cancel') }}</button>
        <button type="button" :disabled="!sceneId || stroke.length < 2" @click="emit('vlm-debug', 'prompt')">{{ t('editPrompt') }}</button>
      </div>
      <div class="checks">
        <label class="check"><i class="dot" :style="{ background: conditionColor('stroke_order') }" /><input v-model="flags.stroke_order" type="checkbox" />{{ t('orderImg') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('occlusion_text') }" /><input v-model="flags.occlusion_text" type="checkbox" />{{ t('occlusion') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('segment_annotation') }" /><input v-model="flags.segment_annotation" type="checkbox" :disabled="!selectedSignature" />{{ t('segmentMark') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('scene_triplets') }" /><input v-model="flags.scene_triplets" type="checkbox" />{{ t('triplets') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('intent_rules') }" /><input v-model="flags.intent_rules" type="checkbox" />{{ t('rules') }}</label>
      </div>
      <button type="button" class="text-btn" @click="advanced = !advanced">{{ advanced ? t('less') : t('more') }}</button>
      <div v-if="advanced" class="checks">
        <label class="check"><input v-model="flags.autoRun" type="checkbox" />{{ t('autoRun') }}</label>
        <label class="check"><input v-model="flags.triplet_depth" type="checkbox" :disabled="!flags.scene_triplets && !flags.scene_overlay" />{{ t('depthNo') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('scene_overlay') }" /><input v-model="flags.scene_overlay" type="checkbox" />{{ t('overlay') }}</label>
        <label class="check"><i class="dot" :style="{ background: conditionColor('solid_mask') }" /><input v-model="flags.solid_mask" type="checkbox" />{{ t('solid') }}</label>
        <label class="check">
          {{ t('scope') }}
          <select v-model="flags.scene_scope">
            <option value="global">{{ t('scopeGlobal') }}</option>
            <option value="local">{{ t('scopeLocal') }}</option>
          </select>
        </label>
      </div>
      <p v-if="flags.promptDraft.trim()" class="hint">{{ t('usingDraft') }}</p>
      <p v-if="vlmError" class="status error">{{ vlmError }}</p>
      <div v-if="vlmResult" class="vlm-result">
        <p v-if="vlmResult.status === 'parse_error'" class="status notice">{{ t('parseError') }}</p>
        <p v-else-if="vlmResult.status === 'single_candidate'" class="status">{{ t('singleCandidate') }}</p>
        <p v-else-if="vlmResult.status === 'no_candidates'" class="status">{{ t('noCandidates') }}</p>
        <div v-else class="top3">
          <button v-for="item in vlmResult.top3" :key="item.signature" type="button" :title="item.reason" @click="selectSignature(item.signature)">
            {{ item.option }} {{ t('candidate') }} {{ item.track_id }}
          </button>
        </div>
        <div class="vlm-actions">
          <button v-if="vlmResult.best_signature" type="button" @click="emit('vlm-apply')">{{ t('applyBest') }}</button>
          <button type="button" @click="emit('vlm-debug', vlmResult.debug ? 'raw' : 'prompt')">{{ t('debug') }}</button>
        </div>
      </div>
      </template>
    </section>
    <p v-if="notice && !error && !solving" class="status notice">{{ notice }}</p>
    <p v-if="solving" class="status">{{ t('solving') }}</p>
    <p v-else-if="error" class="status error">{{ error }}</p>
    <p v-else-if="result?.message" class="status">{{ result.message }}</p>
    <p v-else-if="!result" class="status">{{ t('emptyHint') }}</p>
    <div v-if="result && result.tracks.length" class="sort-row">
      <span>{{ t('sort') }}</span>
      <button type="button" :class="{ active: sortMode === 'geometry' }" @click="sortMode = 'geometry'">{{ t('sortGeometry') }}</button>
      <button type="button" :class="{ active: sortMode === 'vlm' }" :disabled="!vlmResult" @click="sortMode = 'vlm'">{{ t('sortVlm') }}</button>
    </div>
    <div v-if="result && result.tracks.length" class="tracks">
      <button
        v-for="track in shownTracks"
        :key="track.id"
        type="button"
        class="track"
        :class="{ active: track.id === selectedId }"
        :title="trackTitle(track)"
        @click="emit('select', track.id)"
      >
        <span class="index">{{ track.id }}</span>
        <span v-if="badge(track)" class="badge" :class="badge(track)?.kind">{{ badge(track)?.text }}</span>
        <span class="cost">{{ costText(track) }}</span>
      </button>
    </div>
    <div v-if="selectedSignature" class="segment-box">
      <button type="button" class="text-btn" @click="toggleSegments">
        {{ segmentsOpen ? t('less') : t('segmentList') }}
      </button>
      <p v-if="segmentError" class="status error">{{ segmentError }}</p>
      <ul v-else-if="segmentsOpen" class="segments">
        <li v-if="segmentBusy">{{ t('solving') }}</li>
        <li v-for="item in segments" :key="item.step">
          {{ item.step }}. {{ item.object_name }}，{{ item.relation === 'in_front_of' ? t('inFront') : t('segmentBehind') }}，{{ item.arc_px }}px
        </li>
      </ul>
    </div>
    <ul v-if="selectedId" class="legend">
      <li v-for="label in bands" :key="label">
        <label class="swatch-wrap" :title="`调整 ${label} 颜色`">
          <input
            class="swatch-input"
            type="color"
            :value="bandHex(label, bandColors)"
            @input="onColorInput(label, $event)"
          />
          <i class="swatch" :style="{ background: bandHex(label, bandColors) }" />
        </label>
        {{ label }}
      </li>
      <li>
        <label class="swatch-wrap" title="调整空白段颜色">
          <input
            class="swatch-input"
            type="color"
            :value="offHex(bandColors)"
            @input="onColorInput(OFF_LABEL, $event)"
          />
          <i class="swatch" :style="{ background: offHex(bandColors) }" />
        </label>
        {{ t('blank') }}
      </li>
    </ul>
  </aside>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: #1b1b1b;
  color: #ececec;
}
.panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 16px 8px;
}
h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}
.panel-title button,
.stroke-io button,
.track {
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #2a2a2a;
  color: #ececec;
  font: inherit;
  cursor: pointer;
}
.panel-title button {
  font-size: 12px;
  padding: 4px 8px;
}
.panel-title button:disabled,
.stroke-io button:disabled {
  opacity: 0.45;
  cursor: default;
}
.stroke-io {
  display: flex;
  gap: 8px;
  padding: 0 16px 10px;
}
.stroke-io button {
  flex: 1;
  font-size: 12px;
  padding: 5px 8px;
}
.file-input {
  display: none;
}
.vlm {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0 12px 12px;
  padding: 10px;
  border: 1px solid #3d3d3d;
  border-radius: 8px;
  background: #161616;
}
.vlm.collapsed {
  gap: 0;
  padding: 0;
}
.vlm-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  padding: 0;
  cursor: pointer;
}
.vlm.collapsed .vlm-toggle {
  padding: 10px;
}
.vlm-title {
  font-size: 13px;
  font-weight: 650;
}
.prompt {
  width: 100%;
  min-height: 120px;
  max-height: 220px;
  resize: vertical;
  padding: 8px;
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #111;
  color: #ececec;
  font: 12px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.hint {
  margin: 0;
  color: #9a9a9a;
  font-size: 12px;
  line-height: 1.4;
}
.intent,
.vlm select,
.vlm button {
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: #2a2a2a;
  color: #ececec;
  font: inherit;
}
.vlm .vlm-toggle {
  border: 0;
  border-radius: 0;
  background: transparent;
  padding: 0;
}
.intent {
  width: 100%;
  padding: 6px 8px;
  font-size: 12px;
}
.vlm-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.checks {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}
.check {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sort-row,
.top3 {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.sort-row button,
.top3 button,
.vlm-actions button {
  min-width: 4.6rem;
  text-align: center;
  white-space: nowrap;
}
.vlm button,
.sort-row button {
  font-size: 12px;
  padding: 4px 8px;
  cursor: pointer;
}
.vlm button:disabled,
.sort-row button:disabled {
  opacity: 0.45;
  cursor: default;
}
.check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #bdbdbd;
  font-size: 12px;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  flex: none;
}
.text-btn {
  align-self: flex-start;
  border: 0;
  background: transparent;
  color: #f0a202;
  padding: 0;
}
.chip,
.rationale {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
}
.chip {
  color: #f0c05a;
}
.rationale {
  color: #d5d5d5;
}
.sort-row {
  padding: 0 16px 8px;
  color: #9a9a9a;
  font-size: 12px;
}
.sort-row button.active {
  border-color: #f0a202;
  color: #f0a202;
}
.badge {
  justify-self: start;
  border-radius: 999px;
  padding: 1px 6px;
  font-size: 11px;
}
.badge.best {
  background: #3a2d10;
  color: #f0a202;
}
.badge.rank {
  background: #2a2a2a;
  color: #f0c05a;
}
.badge.bad {
  background: #3a1c1c;
  color: #ff8d8d;
}
.status {
  margin: 0;
  padding: 0 16px 12px;
  color: #bdbdbd;
  font-size: 13px;
  line-height: 1.5;
}
.status.error {
  color: #ff8d8d;
}
.status.notice {
  color: #f0c05a;
  font-size: 12px;
}
.tracks {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  gap: 8px;
  overflow: auto;
  padding: 0 12px 12px;
}
.track {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  text-align: left;
}
.track.active {
  border-color: #f0a202;
  background: #2c2618;
}
.index {
  color: #f0a202;
  font-weight: 650;
  min-width: 1.5em;
}
.track .cost {
  margin-left: auto;
}
.summary {
  font-size: 13px;
  line-height: 1.4;
}
.cost {
  color: #9a9a9a;
  font-size: 12px;
}
.segment-box {
  padding: 0 16px 8px;
}
.segments {
  margin: 6px 0 0;
  padding-left: 18px;
  color: #c8c8c8;
  font-size: 12px;
  line-height: 1.45;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  margin: auto 0 0;
  padding: 12px 16px 16px;
  list-style: none;
  color: #bdbdbd;
  font-size: 12px;
}
.legend li {
  display: flex;
  align-items: center;
  gap: 6px;
}
.swatch-wrap {
  position: relative;
  display: inline-flex;
  width: 14px;
  height: 14px;
  cursor: pointer;
}
.swatch-input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  opacity: 0;
  cursor: pointer;
}
.swatch {
  display: block;
  width: 14px;
  height: 14px;
  border-radius: 3px;
  border: 1px solid #555;
  pointer-events: none;
}
.break {
  background: #ff5a5a;
}
</style>
