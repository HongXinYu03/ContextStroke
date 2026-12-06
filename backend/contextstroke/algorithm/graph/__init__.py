"""3D scene graph derived from the layered scene.

Nodes are object instances (connected parts of each layer's own mask); edges
connect every pair and carry a canonical front-to-back vector plus occlusion.
"""

from __future__ import annotations

from .build import build_scene_graph, reference_frame
from .export import (
    LayerNodeSummary,
    LayerPairRelation,
    aggregate_layer_relations,
    export_relation_matrix,
    export_relation_triplets,
    render_graph_overlay_png,
    select_export_layers,
)
from .instances import Instance, detect_instances, match_notes, seed_for
from .types import Occlusion, SceneEdge, SceneGraph, SceneNode

__all__ = [
    "Instance",
    "LayerNodeSummary",
    "LayerPairRelation",
    "Occlusion",
    "SceneEdge",
    "SceneGraph",
    "SceneNode",
    "aggregate_layer_relations",
    "build_scene_graph",
    "detect_instances",
    "export_relation_matrix",
    "export_relation_triplets",
    "match_notes",
    "reference_frame",
    "render_graph_overlay_png",
    "seed_for",
    "select_export_layers",
]
