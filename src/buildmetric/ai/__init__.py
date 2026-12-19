"""Optional AI helper. It only proposes (provenance AI_INFERRED); a person accepts or rejects each
proposal. The takeoff engine, Excel writer and drawing reader never import this package.

Off for a project until a person allows it there. ``gateway.py`` is the only way a project's
content is sent, ``client.py`` the only code that talks to the service, ``readers/`` what is
asked, ``checks.py`` what code checks of the answers, ``prepare.py`` the whole run."""

from buildmetric.ai.client import AIBusy, AIError, AIStopped, DailyLimit, GeminiClient, Question
from buildmetric.ai.gateway import Gateway, NotAllowed
from buildmetric.ai.settings import AISettings, load_settings, save_settings
from buildmetric.ai.tasks import suggest_boq_mapping, suggest_layer_roles, suggest_room_finishes

__all__ = [
    "AIBusy",
    "AIError",
    "AISettings",
    "AIStopped",
    "DailyLimit",
    "Gateway",
    "GeminiClient",
    "NotAllowed",
    "Question",
    "load_settings",
    "save_settings",
    "suggest_boq_mapping",
    "suggest_layer_roles",
    "suggest_room_finishes",
]
