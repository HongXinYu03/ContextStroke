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
  autoRun: false,
  usePromptDraft: false,
  promptDraft: '',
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
