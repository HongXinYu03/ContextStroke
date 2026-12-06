<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { previewVlmPrompt } from '../api'
import type { VlmFlags, VlmSelectResult } from '../types'
import { loadVlmSettings, saveVlmSettings } from '../vlmSettings'

const props = defineProps<{
  result: VlmSelectResult | null
  initialTab: 'images' | 'prompt' | 'raw'
  sceneId: string | null
  depths: Record<string, number>
  stroke: number[][]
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
watch(flags, (value) => saveVlmSettings(value), { deep: true })

function copyPrompt() {
  const text = flags.value.promptDraft || props.result?.debug?.prompt
  if (text) void navigator.clipboard.writeText(text)
}

async function fillPrompt() {
  if (!props.sceneId || props.stroke.length < 2 || drafting.value) return
  drafting.value = true
  draftError.value = ''
  try {
    const preview = await previewVlmPrompt({
      scene: props.sceneId,
      depths: props.depths,
      stroke: props.stroke,
      user_intent: flags.value.user_intent,
      stroke_order: flags.value.stroke_order,
      occlusion_text: flags.value.occlusion_text,
      scene_triplets: flags.value.scene_triplets,
      triplet_depth: flags.value.triplet_depth,
      scene_scope: flags.value.scene_scope,
      scene_overlay: flags.value.scene_overlay,
      solid_mask: flags.value.solid_mask,
      intent_rules: flags.value.intent_rules,
    })
    if (!preview.prompt) {
      draftError.value = preview.message || '当前笔触生成不了提示词。'
      return
    }
    flags.value.promptDraft = preview.prompt
    flags.value.promptSeed = preview.seed
    flags.value.usePromptDraft = true
  } catch (reason) {
    draftError.value = reason instanceof Error ? reason.message : '生成提示词失败'
  } finally {
    drafting.value = false
  }
}

function clearDraft() {
  flags.value.promptDraft = ''
  flags.value.promptSeed = null
  flags.value.usePromptDraft = false
}
</script>

<template>
  <div class="backdrop" @click.self="emit('close')">
    <section class="drawer" role="dialog" aria-modal="true" aria-labelledby="vlm-debug-title">
      <header class="drawer-head">
        <div>
          <h3 id="vlm-debug-title">发给模型的材料</h3>
          <p class="sub">图像、提示词和回复</p>
        </div>
        <button type="button" class="close" @click="emit('close')">关闭</button>
      </header>
      <div class="tabs" role="tablist">
        <button type="button" :class="{ active: tab === 'images' }" @click="tab = 'images'">图像</button>
        <button type="button" :class="{ active: tab === 'prompt' }" @click="tab = 'prompt'">提示词</button>
        <button type="button" :class="{ active: tab === 'raw' }" @click="tab = 'raw'">回复</button>
      </div>

      <div v-if="tab === 'images'" class="body">
        <p v-if="!result?.debug" class="empty">还没有选优结果。先跑一次选优，才能看到发出去的图。</p>
        <template v-else>
          <div class="image-list">
            <button
              v-for="image in result.debug.images"
              :key="image.index"
              type="button"
              :class="{ active: activeImage === image.index }"
              @click="activeImage = image.index"
            >
              {{ image.label }}
            </button>
          </div>
          <figure v-if="currentImage" class="frame">
            <img class="preview" :src="currentImage.url" :alt="currentImage.label" />
            <figcaption>{{ currentImage.label }}</figcaption>
          </figure>
          <div class="map">
            <span v-for="(trackId, option) in result.debug.option_to_track_id" :key="option">
              {{ option }} · 候选 {{ trackId }}
            </span>
          </div>
        </template>
      </div>

      <div v-else-if="tab === 'prompt'" class="body prompt-body">
        <div class="toolbar">
          <button type="button" class="primary" :disabled="!sceneId || stroke.length < 2 || drafting" @click="fillPrompt">
            {{ drafting ? '正在生成…' : '按当前勾选填入' }}
          </button>
          <button type="button" :disabled="!flags.promptDraft" @click="copyPrompt">复制</button>
          <button type="button" :disabled="!flags.promptDraft" @click="clearDraft">改回自动生成</button>
          <span class="status" :class="{ error: draftError, live: flags.promptDraft.trim() && !draftError }">
            {{ draftError || (flags.promptDraft.trim() ? '下一次选优会发送这段文字' : '留空则按右侧勾选自动生成') }}
          </span>
        </div>
        <textarea
          v-model="flags.promptDraft"
          class="prompt"
          placeholder="点「按当前勾选填入」，或直接在这里写提示词。"
        />
      </div>

      <div v-else class="body">
        <p v-if="!result" class="empty">还没有选优结果。</p>
        <template v-else>
          <div v-if="result.inferred_intent || result.selection_rationale" class="cards">
            <p v-if="result.inferred_intent" class="card">
              <span>推断意图</span>
              {{ result.inferred_intent }}
            </p>
            <p v-if="result.selection_rationale" class="card">
              <span>推荐理由</span>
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
          <p v-if="result.debug?.thinking" class="card"><span>思考</span>{{ result.debug.thinking }}</p>
          <pre>{{ result.debug?.raw_response || '没有原始回复。' }}</pre>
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
  overflow: hidden;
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
  flex: 1;
  min-height: 0;
  width: 100%;
  resize: none;
  padding: 14px 16px;
  border: 1px solid #2e2e2e;
  border-radius: 12px;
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
  border: 1px solid #2e2e2e;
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
