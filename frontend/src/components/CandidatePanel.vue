<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { bandHex, OFF_LABEL, offHex, type BandColorMap } from '../bands'
import { trackSignature } from '../strokeFile'
import type { SolveResult, Track, VlmFlags, VlmSelectResult } from '../types'
import { loadVlmSettings, saveVlmSettings } from '../vlmSettings'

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

watch(vlmOpen, (open) => localStorage.setItem('contextstroke-vlm-open', open ? '1' : '0'))

watch(flags, (value) => saveVlmSettings(value), { deep: true })

const canRunVlm = computed(() => props.hasStroke && (props.result?.tracks.length ?? 0) > 0 && !props.vlmRunning)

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
  if (top?.rank === 1) return { text: 'VLM 首选', title: top.reason, kind: 'best' }
  if (top) return { text: `VLM #${top.rank}`, title: top.reason, kind: 'rank' }
  const eliminated = props.vlmResult?.eliminated.find((item) => item.signature === signature)
  if (eliminated) return { text: '不合理', title: eliminated.reason, kind: 'bad' }
  return null
}

function costText(track: Track): string {
  return track.cost === null ? '' : `深度变化 ${track.cost}`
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
      <h2>深度候选</h2>
      <button type="button" :disabled="!hasStroke && !result" @click="emit('clear')">清除笔触</button>
    </header>
    <div class="stroke-io">
      <button
        type="button"
        :disabled="solving"
        title="导入带笔触信息的深度候选 JSON，自动重算并恢复对应候选"
        @click="strokeInput?.click()"
      >
        导入候选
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
        导出选中候选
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
        <span class="vlm-title">{{ vlmOpen ? '收起' : '展开' }} Qwen-VL </span>
        <span v-if="!vlmOpen && vlmRunning" class="chip">解析中 {{ vlmElapsed }}</span>
        <span v-else-if="!vlmOpen && vlmResult?.best_track_id" class="chip">首选候选 {{ vlmResult.best_track_id }}</span>
      </button>
      <template v-if="vlmOpen">
      <input
        v-model="flags.user_intent"
        class="intent"
        type="text"
        placeholder="绘画意图，留空则按物理常识"
        @keydown.enter="saveAndRun"
      />
      <div class="vlm-actions">
        <button type="button" :disabled="!canRunVlm" @click="saveAndRun">
          {{ vlmRunning ? `选优中 ${vlmElapsed}` : 'Qwen-VL 选优' }}
        </button>
        <button v-if="vlmRunning" type="button" @click="emit('vlm-cancel')">取消</button>
        <button type="button" :disabled="!sceneId || stroke.length < 2" @click="emit('vlm-debug', 'prompt')">编辑提示词</button>
      </div>
      <div class="checks">
        <label class="check"><input v-model="flags.stroke_order" type="checkbox" />笔触顺序图</label>
        <label class="check"><input v-model="flags.occlusion_text" type="checkbox" />遮挡序列</label>
        <label class="check"><input v-model="flags.scene_triplets" type="checkbox" />场景三元组</label>
        <label class="check"><input v-model="flags.intent_rules" type="checkbox" />意图守则</label>
      </div>
      <button type="button" class="text-btn" @click="advanced = !advanced">{{ advanced ? '收起' : '更多条件' }}</button>
      <div v-if="advanced" class="checks">
        <label class="check"><input v-model="flags.autoRun" type="checkbox" />松笔自动</label>
        <label class="check"><input v-model="flags.triplet_depth" type="checkbox" :disabled="!flags.scene_triplets && !flags.scene_overlay" />深度编号</label>
        <label class="check"><input v-model="flags.scene_overlay" type="checkbox" />场景叠图</label>
        <label class="check"><input v-model="flags.solid_mask" type="checkbox" />纯色候选</label>
        <label class="check">
          范围
          <select v-model="flags.scene_scope">
            <option value="global">全场景</option>
            <option value="local">笔触局部</option>
          </select>
        </label>
      </div>
      <p v-if="flags.promptDraft.trim()" class="hint">下次选优会使用已编辑的提示词。</p>
      <p v-if="vlmError" class="status error">{{ vlmError }}</p>
      <div v-if="vlmResult" class="vlm-result">
        <p v-if="vlmResult.status === 'parse_error'" class="status notice">模型回复没有通过 JSON 校验，可以打开调试查看原文。</p>
        <p v-else-if="vlmResult.status === 'single_candidate'" class="status">只有一条候选，未调用模型。</p>
        <p v-else-if="vlmResult.status === 'no_candidates'" class="status">没有可送审的候选。</p>
        <div v-else class="top3">
          <button v-for="item in vlmResult.top3" :key="item.signature" type="button" :title="item.reason" @click="selectSignature(item.signature)">
            {{ item.option }} 候选 {{ item.track_id }}
          </button>
        </div>
        <div class="vlm-actions">
          <button v-if="vlmResult.best_signature" type="button" @click="emit('vlm-apply')">应用首选</button>
          <button type="button" @click="emit('vlm-debug', vlmResult.debug ? 'raw' : 'prompt')">查看调试详情</button>
        </div>
      </div>
      </template>
    </section>
    <p v-if="notice && !error && !solving" class="status notice">{{ notice }}</p>
    <p v-if="solving" class="status">正在计算前后关系…</p>
    <p v-else-if="error" class="status error">{{ error }}</p>
    <p v-else-if="result?.message" class="status">{{ result.message }}</p>
    <p v-else-if="!result" class="status">在正视图里画一笔或导入深度候选 JSON。每一段 on 选择一条深度带，例如 0-1、1-2。默认是深度变化最小的一条。</p>
    <div v-if="result && result.tracks.length" class="sort-row">
      <span>排序</span>
      <button type="button" :class="{ active: sortMode === 'geometry' }" @click="sortMode = 'geometry'">几何默认</button>
      <button type="button" :class="{ active: sortMode === 'vlm' }" :disabled="!vlmResult" @click="sortMode = 'vlm'">VLM 推荐</button>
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
        空白（可跨层）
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
.vlm-actions,
.checks,
.sort-row,
.top3 {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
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
