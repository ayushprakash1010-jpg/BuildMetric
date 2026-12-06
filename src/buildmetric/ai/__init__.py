"""Optional AI helper. It only suggests (provenance AI_INFERRED); a human accepts or rejects each
suggestion. The takeoff engine, Excel writer and drawing reader never import this package."""

from buildmetric.ai.provider import AIError, CachedModel, GeminiModel
from buildmetric.ai.settings import AISettings, load_settings, save_settings
from buildmetric.ai.tasks import suggest_boq_mapping, suggest_layer_roles, suggest_room_finishes

__all__ = [
    "AIError",
    "AISettings",
    "CachedModel",
    "GeminiModel",
    "load_settings",
    "save_settings",
    "suggest_boq_mapping",
    "suggest_layer_roles",
    "suggest_room_finishes",
]
