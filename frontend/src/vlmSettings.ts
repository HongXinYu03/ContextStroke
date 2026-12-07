import type { VlmFlags } from './types'

const KEY = 'contextstroke-vlm-settings'

export const defaultVlmFlags = (): VlmFlags => ({
  user_intent: '',
  stroke_order: false,
  occlusion_text: false,
  scene_triplets: false,
  triplet_depth: false,
  scene_scope: 'global',
  scene_overlay: false,
  solid_mask: false,
  intent_rules: false,
  segment_annotation: false,
  autoRun: false,
  usePromptDraft: false,
  promptDraft: '',
  promptBlocks: [],
  promptSeed: null,
})

export function loadVlmSettings(): VlmFlags {
  const defaults = defaultVlmFlags()
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return defaults
    const parsed = JSON.parse(raw) as Partial<VlmFlags>
    const seed = typeof parsed.promptSeed === 'number' ? parsed.promptSeed : null
    return {
      ...defaults,
      ...parsed,
      scene_scope: parsed.scene_scope === 'local' ? 'local' : 'global',
      promptDraft: typeof parsed.promptDraft === 'string' ? parsed.promptDraft : '',
      promptBlocks: normalizeBlocks(parsed.promptBlocks),
      promptSeed: seed,
      usePromptDraft: Boolean(parsed.usePromptDraft),
    }
  } catch {
    return defaults
  }
}

export function saveVlmSettings(flags: VlmFlags) {
  localStorage.setItem(KEY, JSON.stringify(flags))
}

function normalizeBlocks(value: unknown): VlmFlags['promptBlocks'] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const block = item as Partial<VlmFlags['promptBlocks'][number]>
    if (typeof block.condition !== 'string' || typeof block.text !== 'string') return []
    return [{ condition: block.condition, title: typeof block.title === 'string' ? block.title : '', text: block.text }]
  })
}
