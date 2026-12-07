export const CONDITION_COLOR: Record<string, string> = {
  base: '#9a9a9a',
  user_intent: '#f0a202',
  stroke_order: '#60a5fa',
  occlusion_text: '#fbbf24',
  scene_triplets: '#c4b5fd',
  scene_overlay: '#22d3ee',
  solid_mask: '#f472b6',
  intent_rules: '#fb923c',
  segment_annotation: '#4ade80',
  custom: '#e8e8e8',
}

export function conditionColor(id: string): string {
  return CONDITION_COLOR[id] ?? '#9a9a9a'
}
