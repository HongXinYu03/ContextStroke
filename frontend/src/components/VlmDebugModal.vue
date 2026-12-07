<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { previewVlmPrompt } from '../api'
import { conditionColor } from '../conditionColors'
import type { MsgKey } from '../i18n'
import type { PromptBlock, VlmFlags, VlmSelectResult } from '../types'
import { loadVlmSettings, saveVlmSettings } from '../vlmSettings'
import { t } from '../i18n'

const CONDITION_KEYS: Record<string, MsgKey> = {
  base: 'cond_base',
  user_intent: 'cond_user_intent',
  stroke_order: 'cond_stroke_order',
  occlusion_text: 'cond_occlusion_text',
  scene_triplets: 'cond_scene_triplets',
  scene_overlay: 'cond_scene_overlay',
  solid_mask: 'cond_solid_mask',
  intent_rules: 'cond_intent_rules',
  segment_annotation: 'cond_segment_annotation',
  custom: 'cond_custom',
}

const props = defineProps<{
  result: VlmSelectResult | null
  initialTab: 'images' | 'prompt' | 'raw'
  sceneId: string | null
  depths: Record<string, number>
  stroke: number[][]
  annotationSignature: string
}>()

const emit = defineEmits<{
  close: []
}>()

const tab = ref(props.initialTab)
const activeImage = ref(0)
const flags = ref<VlmFlags>(loadVlmSettings())
const drafting = ref(false)
const draftError = ref('')
const currentImage = computed(() => props.result?.debug?.images[activeImage.value])

watch(
  () => props.initialTab,
  (value) => {
    tab.value = value
  },
)

function conditionLabel(id: string) {
  const key = CONDITION_KEYS[id]
  return key ? t(key) : id
}

function frameStyle(id: string) {
  return { borderColor: conditionColor(id) }
}

function joinBlocks(blocks: PromptBlock[]) {
  return blocks.map((block) => block.text.trim()).filter(Boolean).join('\n\n')
}

function sentBlocks(): PromptBlock[] {
  const debug = props.result?.debug
  if (!debug?.prompt) return []
  if (debug.prompt_overridden || !debug.blocks?.length) {
    return [{ condition: 'custom', title: conditionLabel('custom'), text: debug.prompt }]
  }
  return debug.blocks
}

function currentBlocks(): PromptBlock[] {
  const current = flags.value
  if (current.promptBlocks.length) return current.promptBlocks
  if (current.promptDraft.trim()) {
    return [{ condition: 'custom', title: conditionLabel('custom'), text: current.promptDraft }]
  }
  return sentBlocks()
}

const shownBlocks = computed(() => currentBlocks())

const imageLegend = computed(() => legendOf((props.result?.debug?.images ?? []).map((image) => image.condition || 'base')))
const promptLegend = computed(() => legendOf(shownBlocks.value.map((block) => block.condition)))

function legendOf(ids: string[]) {
  const seen = new Set<string>()
  return ids.flatMap((id) => {
    if (seen.has(id)) return []
    seen.add(id)
    return [{ id, name: conditionLabel(id), color: conditionColor(id) }]
  })
}

function writeBlocks(blocks: PromptBlock[], seed: number | null = loadVlmSettings().promptSeed) {
  const next = loadVlmSettings()
  const prompt = joinBlocks(blocks)
  next.promptBlocks = blocks
  next.promptDraft = prompt
  next.promptSeed = prompt.trim() ? seed : null
  next.usePromptDraft = Boolean(prompt.trim())
  saveVlmSettings(next)
  flags.value = next
}

function updateBlock(index: number, text: string) {
  writeBlocks(currentBlocks().map((block, blockIndex) => (blockIndex === index ? { ...block, text } : block)))
}

function copyPrompt() {
  const text = joinBlocks(shownBlocks.value) || props.result?.debug?.prompt
  if (text) void navigator.clipboard.writeText(text)
}

async function fillPrompt() {
  if (!props.sceneId || props.stroke.length < 2 || drafting.value) return
  drafting.value = true
  draftError.value = ''
  const current = loadVlmSettings()
  try {
    const preview = await previewVlmPrompt({
      scene: props.sceneId,
      depths: props.depths,
      stroke: props.stroke,
      user_intent: current.user_intent,
      stroke_order: current.stroke_order,
      occlusion_text: current.occlusion_text,
      scene_triplets: current.scene_triplets,
      triplet_depth: current.triplet_depth,
      scene_scope: current.scene_scope,
      scene_overlay: current.scene_overlay,
      solid_mask: current.solid_mask,
      intent_rules: current.intent_rules,
      segment_annotation: current.segment_annotation,
      annotation_signature: current.segment_annotation ? props.annotationSignature || null : null,
    })
    if (!preview.prompt) {
      draftError.value = preview.message || '当前笔触生成不了提示词。'
      return
    }
    const blocks = preview.blocks?.length
      ? preview.blocks
      : [{ condition: 'custom', title: conditionLabel('custom'), text: preview.prompt }]
    writeBlocks(blocks, preview.seed)
  } catch (reason) {
    draftError.value = reason instanceof Error ? reason.message : '生成提示词失败'
  } finally {
    drafting.value = false
  }
}

function clearDraft() {
  writeBlocks([], null)
}
</script>

<template>
  <div class="backdrop" @click.self="emit('close')">
    <section class="drawer" role="dialog" aria-modal="true" aria-labelledby="vlm-debug-title">
      <header class="drawer-head">
        <div>
          <h3 id="vlm-debug-title">{{ t('materials') }}</h3>
          <p class="sub">{{ t('materialsSub') }}</p>
        </div>
        <button type="button" class="close" @click="emit('close')">{{ t('close') }}</button>
      </header>
      <div class="tabs" role="tablist">
        <button type="button" :class="{ active: tab === 'images' }" @click="tab = 'images'">{{ t('tabImages') }}</button>
        <button type="button" :class="{ active: tab === 'prompt' }" @click="tab = 'prompt'">{{ t('tabPrompt') }}</button>
        <button type="button" :class="{ active: tab === 'raw' }" @click="tab = 'raw'">{{ t('tabReply') }}</button>
      </div>

      <div v-if="tab === 'images'" class="body">
        <p v-if="!result?.debug" class="empty">{{ t('noImagesYet') }}</p>
        <template v-else>
          <div class="legend">
            <span v-for="item in imageLegend" :key="item.id"><i :style="{ background: item.color }" />{{ item.name }}</span>
          </div>
          <div class="thumbs">
            <button
              v-for="image in result.debug.images"
              :key="image.index"
              type="button"
              class="thumb"
              :class="{ active: activeImage === image.index }"
              :style="frameStyle(image.condition || 'base')"
              @click="activeImage = image.index"
            >
              <img :src="image.url" :alt="image.label" />
              <span class="name">{{ conditionLabel(image.condition || 'base') }}</span>
              <small>{{ image.label }}</small>
            </button>
          </div>
          <figure v-if="currentImage" class="frame" :style="frameStyle(currentImage.condition || 'base')">
            <img class="preview" :src="currentImage.url" :alt="currentImage.label" />
            <figcaption>{{ conditionLabel(currentImage.condition || 'base') }} · {{ currentImage.label }}</figcaption>
          </figure>
          <div class="map">
            <span v-for="(trackId, option) in result.debug.option_to_track_id" :key="option">
              {{ option }} · {{ t('candidate') }} {{ trackId }}
            </span>
          </div>
        </template>
      </div>

      <div v-else-if="tab === 'prompt'" class="body prompt-body">
        <div class="toolbar">
          <button type="button" class="primary" :disabled="!sceneId || stroke.length < 2 || drafting" @click="fillPrompt">
            {{ drafting ? t('filling') : t('fillPrompt') }}
          </button>
          <button type="button" :disabled="!flags.promptDraft" @click="copyPrompt">{{ t('copy') }}</button>
          <button type="button" :disabled="!flags.promptDraft" @click="clearDraft">{{ t('backToAuto') }}</button>
          <span class="status" :class="{ error: draftError, live: flags.promptDraft.trim() && !draftError }">
            {{ draftError || (flags.promptDraft.trim() ? t('draftOn') : t('draftOff')) }}
          </span>
        </div>
        <div v-if="promptLegend.length" class="legend">
          <span v-for="item in promptLegend" :key="item.id"><i :style="{ background: item.color }" />{{ item.name }}</span>
        </div>
        <p v-if="!shownBlocks.length" class="empty">{{ t('promptPh') }}</p>
        <div v-for="(block, index) in shownBlocks" :key="`${block.condition}-${index}`" class="block" :style="frameStyle(block.condition)">
          <span class="block-label" :style="{ color: conditionColor(block.condition) }">
            {{ conditionLabel(block.condition) }}<template v-if="block.title && block.title !== conditionLabel(block.condition)"> · {{ block.title }}</template>
          </span>
          <textarea class="prompt" :value="block.text" @input="updateBlock(index, ($event.target as HTMLTextAreaElement).value)" />
        </div>
      </div>

      <div v-else class="body">
        <p v-if="!result" class="empty">{{ t('noResult') }}</p>
        <template v-else>
          <div v-if="result.inferred_intent || result.selection_rationale" class="cards">
            <p v-if="result.inferred_intent" class="card">
              <span>{{ t('intentLabel') }}</span>
              {{ result.inferred_intent }}
            </p>
            <p v-if="result.selection_rationale" class="card">
              <span>{{ t('reasonLabel') }}</span>
              {{ result.selection_rationale }}
            </p>
          </div>
          <p v-if="result.usage || result.occlusion_direction" class="status">
            <template v-if="result.occlusion_direction">方向 {{ result.occlusion_direction }} · </template>
            <template v-if="result.usage">
              {{ result.usage.prompt_tokens ?? '—' }} / {{ result.usage.completion_tokens ?? '—' }} tokens ·
            </template>
            {{ result.timing_ms.total }} ms
          </p>
          <p v-if="result.debug?.thinking" class="card"><span>{{ t('thinking') }}</span>{{ result.debug.thinking }}</p>
          <pre>{{ result.debug?.raw_response || t('noRaw') }}</pre>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.backdrop {
  position: fixed;
  inset: 0;
  z-index: 30;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  justify-content: flex-end;
}
.drawer {
  width: min(640px, 100%);
  height: 100%;
  background: #161616;
  color: #ececec;
  display: flex;
  flex-direction: column;
  border-left: 1px solid #2e2e2e;
  box-shadow: -16px 0 40px rgb(0 0 0 / 35%);
}
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px 12px;
}
h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}
.sub {
  margin: 2px 0 0;
  color: #8d8d8d;
  font-size: 12px;
}
.close {
  border: 0;
  background: transparent;
  color: #c8c8c8;
  font: inherit;
  cursor: pointer;
}
.tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 4px;
  margin: 0 18px 12px;
  padding: 4px;
  border-radius: 10px;
  background: #242424;
}
.tabs button {
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #b5b5b5;
  font: inherit;
  font-size: 13px;
  padding: 7px 0;
  cursor: pointer;
}
.tabs button.active {
  background: #323232;
  color: #f0a202;
}
.body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 0 18px 18px;
}
.prompt-body {
  overflow: auto;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #d0d0d0;
  font-size: 12px;
}
.legend i {
  width: 10px;
  height: 10px;
  border-radius: 999px;
}
.thumbs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.thumb {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px;
  border-width: 2px;
  border-style: solid;
  border-radius: 10px;
  background: #101010;
  text-align: left;
}
.thumb img {
  width: 100%;
  border-radius: 6px;
  display: block;
}
.thumb .name {
  font-size: 12px;
}
.thumb small {
  color: #9a9a9a;
  font-size: 11px;
  line-height: 1.4;
}
.thumb.active {
  box-shadow: inset 0 0 0 1px #f0a202;
}
.block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-width: 2px;
  border-style: solid;
  border-radius: 12px;
}
.block-label {
  font-size: 12px;
  font-weight: 650;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
button {
  border: 1px solid #3a3a3a;
  border-radius: 8px;
  background: #2a2a2a;
  color: #ececec;
  font: inherit;
  font-size: 12px;
  padding: 6px 10px;
  cursor: pointer;
}
button:disabled {
  opacity: 0.4;
  cursor: default;
}
.primary {
  background: #3a2d10;
  border-color: #f0a202;
  color: #f0c05a;
}
.prompt {
  width: 100%;
  min-height: 140px;
  resize: vertical;
  padding: 12px 14px;
  border: 0;
  border-radius: 8px;
  background: #101010;
  color: #f2f2f2;
  font: 13px/1.65 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.status,
.empty {
  margin: 0;
  color: #8d8d8d;
  font-size: 12px;
  line-height: 1.5;
}
.status.live {
  color: #d7b15a;
}
.status.error {
  color: #ff8d8d;
}
.image-list,
.map {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.image-list button.active {
  border-color: #f0a202;
  color: #f0c05a;
}
.frame {
  margin: 0;
  padding: 8px;
  border-radius: 12px;
  background: #101010;
  border-width: 2px;
  border-style: solid;
}
.preview {
  display: block;
  width: 100%;
  border-radius: 8px;
}
figcaption {
  margin-top: 8px;
  color: #9a9a9a;
  font-size: 12px;
}
.map span {
  padding: 4px 8px;
  border-radius: 999px;
  background: #242424;
  color: #c8c8c8;
  font-size: 12px;
}
.cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.card {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #222;
  line-height: 1.5;
}
.card span {
  display: block;
  margin-bottom: 4px;
  color: #f0a202;
  font-size: 11px;
}
pre {
  margin: 0;
  padding: 14px 16px;
  border-radius: 12px;
  background: #101010;
  border: 1px solid #2e2e2e;
  white-space: pre-wrap;
  font-size: 12px;
  line-height: 1.6;
}
</style>
