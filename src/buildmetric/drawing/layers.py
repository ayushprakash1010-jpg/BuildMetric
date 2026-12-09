"""Layer profile: what each CAD layer holds (walls, doors, dimensions, ...).

Guessed from layer names; a human (optionally helped by an AI suggestion) confirms or corrects
it, and the geometry reader uses only the layers mapped to a role.
"""

from __future__ import annotations

import re
from typing import Literal, get_args

#: ``edge``: lines that close a space without being a wall (a railing, the outline of a cut-out
#: or courtyard); the sides of a space along them are open and get no wall finish.
#: ``footing``, ``beam``, ``slab``: outlines on structural drawings (foundation and framing
#: plans); the architectural reader does not use them.
LayerRole = Literal[
    "wall",
    "column",
    "edge",
    "door",
    "window",
    "tag",
    "dimension",
    "text",
    "grid",
    "footing",
    "beam",
    "slab",
    "other",
]
ROLES: tuple[str, ...] = get_args(LayerRole)

# First match wins: "DOOR WINDOW TAGS" is a tag layer, "AR - Col-Grid" a grid layer.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("dimension", re.compile(r"DIM|OLCU|BEMASS|COTATION", re.I)),
    ("tag", re.compile(r"TAG", re.I)),
    ("grid", re.compile(r"GRID|AXES|(?:^|[^A-Z])AKS(?=$|[^A-Z])", re.I)),
    # S-COLS (the NCS structural layer) as a whole word only.
    ("column", re.compile(r"\bCOL\b|COLUMN|COLOUMN|COL[-_ ]|(?:^|[^A-Z])COLS(?=$|[^A-Z])", re.I)),
    # Railings are not guessed as edges: a stair railing would split a stair hall. A floor or
    # slab opening (a shaft, A-FLOR-OPEN) is an edge, matched here before OPEN means a door.
    (
        "edge",
        re.compile(
            r"CUT[- ]?OUT|\bO\.?T\.?S\b|COURT ?YARD|\bVOID\b|OPEN TO SKY|\bEDGE\b"
            r"|FLOO?R[-_ ]?OPEN|SLAB[-_ ]?OPEN",
            re.I,
        ),
    ),
    (
        "window",
        re.compile(
            r"WINDOW|(?:^|[^A-Z])WIND?(?=$|[^A-Z])|GLAZ|GLASS|VENT|PENCERE|FENSTER|VENTANA|OKN",
            re.I,
        ),
    ),
    (
        "door",
        re.compile(
            r"DOOR|KAPI|TUER|PUERTA|(?:^|[^A-Z])OPEN(?:ING|INGS)?(?=$|[^A-Z])",
            re.I,
        ),
    ),
    # A hatch pattern fills walls ("brick hatch", BRICKPATTERN, A-WALL-PATT); its lines are not
    # wall faces. WINDOW and PATTERN match anywhere; only the short WIN/WIND/PATT need a boundary.
    (
        "other",
        re.compile(
            r"HATCH|PATTERN|(?:^|[^A-Z])PATT(?=$|[^A-Z])|TARAMA|SCHRAFFUR",
            re.I,
        ),
    ),
    # Structural outlines, after edge (slab or floor openings) and other (hatching) and before
    # wall, with word boundaries for the short forms (BM, FTG, FDN).
    (
        "footing",
        re.compile(
            r"FOOTING|FOUNDATION|PILE[-_ ]?CAP|(?:^|[^A-Z])(?:FTGS?|FDN|FOOT)(?=$|[^A-Z])", re.I
        ),
    ),
    ("beam", re.compile(r"BEAM|GIRDER|(?:^|[^A-Z])BMS?(?=$|[^A-Z])", re.I)),
    ("slab", re.compile(r"SLAB", re.I)),
    ("wall", re.compile(r"WALL|MASONRY|BRICK|DUVAR|WAND|MURO", re.I)),
    (
        "text",
        re.compile(r"TEXT|ANNO|NOTE|LABEL|ROOM|AREA[-_ ]?IDEN|METIN|BESCHRIFT", re.I),
    ),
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
