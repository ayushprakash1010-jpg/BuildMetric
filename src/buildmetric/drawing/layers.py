"""Layer profile: what each CAD layer holds (walls, doors, dimensions, ...).

Guessed from layer names; a human (optionally helped by an AI suggestion) confirms or corrects
it, and the geometry reader uses only the layers mapped to a role.
"""

from __future__ import annotations

import re
from typing import Literal, get_args

LayerRole = Literal["wall", "column", "door", "window", "tag", "dimension", "text", "grid", "other"]
ROLES: tuple[str, ...] = get_args(LayerRole)

# First match wins: "DOOR WINDOW TAGS" is a tag layer, "AR - Col-Grid" a grid layer.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("dimension", re.compile(r"DIM", re.I)),
    ("tag", re.compile(r"TAG", re.I)),
    ("grid", re.compile(r"GRID", re.I)),
    ("column", re.compile(r"\bCOL\b|COLUMN|COLOUMN|COL[-_ ]", re.I)),
    ("window", re.compile(r"WINDOW|GLAZ|GLASS|\bWIN\b|VENT", re.I)),
    ("door", re.compile(r"DOOR", re.I)),
    # A hatch pattern fills walls ("brick hatch"); its lines are not wall faces.
    ("other", re.compile(r"HATCH|PATTERN", re.I)),
    ("wall", re.compile(r"WALL|MASONRY|BRICK", re.I)),
    ("text", re.compile(r"TEXT|ANNO|NOTE|LABEL|ROOM", re.I)),
]


def guess_role(layer: str) -> str:
    for role, pattern in _PATTERNS:
        if pattern.search(layer):
            return role
    return "other"


def auto_profile(layers: list[str]) -> dict[str, str]:
    return {layer: guess_role(layer) for layer in layers}


def layers_with(profile: dict[str, str], role: str) -> set[str]:
    return {layer for layer, r in profile.items() if r == role}
