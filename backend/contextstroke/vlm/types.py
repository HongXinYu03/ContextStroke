"""Request flags for one selection call."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


Scope = Literal["global", "local"]


@dataclass
class SelectConditions:
    user_intent: str = ""
    stroke_order: bool = False
    occlusion_text: bool = False
    scene_triplets: bool = False
    triplet_depth: bool = False
    scene_scope: Scope = "global"
    scene_overlay: bool = False
    solid_mask: bool = False
    intent_rules: bool = False
    segment_annotation: bool = False
    prompt_override: str = ""

    def intent_mode(self) -> str:
        return "intent_guided" if self.user_intent.strip() else "intent_free"


@dataclass
class PackedImage:
    label: str
    png: bytes
    width: int
    height: int
    condition: str = "base"


@dataclass
class SelectionPackage:
    images: list[PackedImage]
    prompt: str
    option_to_track_id: dict[str, str]
    option_to_signature: dict[str, str]
    signatures_by_track_id: dict[str, str]
    occlusion_direction: str | None
    total_candidates: int
    evaluated_candidates: int
    truncated_from: int | None
    seed: int
    conditions: SelectConditions = field(default_factory=SelectConditions)
    prompt_blocks: list[dict] = field(default_factory=list)
    prompt_overridden: bool = False
