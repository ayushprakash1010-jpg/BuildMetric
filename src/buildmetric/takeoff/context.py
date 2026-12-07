"""Lookup context shared by all calculators for one takeoff run."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from buildmetric.model.building import (
    Beam,
    BoqItem,
    ExternalFace,
    Footing,
    FootingType,
    Level,
    Opening,
    OpeningType,
    ProjectModel,
    Room,
    Wall,
)
from buildmetric.rules.ruleset import RuleSet


@dataclass(frozen=True)
class Context:
    model: ProjectModel
    rules: RuleSet
    levels: dict[str, Level]
    level_order: dict[str, int]
    rooms: dict[str, Room]
    types: dict[str, OpeningType]
    walls: dict[str, Wall]
    openings_by_room: dict[str, list[Opening]]
    openings_by_wall: dict[str, list[Opening]]
    openings: dict[str, Opening]
    beams_by_room: dict[str, list[Beam]]
    footing_types: dict[str, FootingType]

    @classmethod
    def build(cls, model: ProjectModel, rules: RuleSet) -> Context:
        by_room: dict[str, list[Opening]] = defaultdict(list)
        by_wall: dict[str, list[Opening]] = defaultdict(list)
        for op in model.openings:
            for space_id in op.spaces:
                by_room[space_id].append(op)
            if op.wall:
                by_wall[op.wall].append(op)
        beams: dict[str, list[Beam]] = defaultdict(list)
        for beam in model.beams:
            beams[beam.room].append(beam)
        return cls(
            model=model,
            rules=rules,
            levels={lv.id: lv for lv in model.levels},
            level_order={lv.id: i for i, lv in enumerate(model.levels)},
            rooms={r.id: r for r in model.rooms},
            types={t.tag: t for t in model.opening_types},
            walls={w.id: w for w in model.walls},
            openings_by_room=dict(by_room),
            openings_by_wall=dict(by_wall),
            openings={o.id: o for o in model.openings},
            beams_by_room=dict(beams),
            footing_types={t.tag: t for t in model.footing_types},
        )

    @property
    def places(self) -> int:
        """Decimal places of item totals."""
        return self.rules.rounding.quantity_decimals

    @property
    def line_places(self) -> int | None:
        """Decimal places of line quantities: None when only item totals are rounded."""
        return self.places if self.rules.rounding.round_at == "line" else None

    def rooms_for(self, item: BoqItem, level_id: str) -> list[Room]:
        """Rooms on a level whose finish for this item's calculator matches the item."""
        return [
            r
            for r in self.model.rooms
            if r.level == level_id and r.finishes.get(item.calculator) == item.finish
        ]

    def faces_for(self, item: BoqItem, level_id: str) -> list[ExternalFace]:
        """External faces on a level whose finish matches the item."""
        return [
            f for f in self.model.external_faces if f.level == level_id and f.finish == item.finish
        ]

    @staticmethod
    def wall_selected(item: BoqItem, wall: Wall) -> bool:
        return (item.material is None or wall.material == item.material) and (
            item.thickness_mm is None or wall.thickness_mm in item.thickness_mm
        )

    @staticmethod
    def footing_selected(item: BoqItem, footing: Footing) -> bool:
        return item.tags is None or footing.type in item.tags

    def footings_for(self, item: BoqItem, level_id: str) -> list[Footing]:
        """Footings on a level whose type the item selects (by ``tags``; None: every type)."""
        return [
            f for f in self.model.footings if f.level == level_id and self.footing_selected(item, f)
        ]

    def walls_for(self, item: BoqItem, level_id: str) -> list[Wall]:
        return [w for w in self.model.walls if w.level == level_id and self.wall_selected(item, w)]

    def wall_thickness(self, op: Opening) -> int | None:
        if op.wall:
            return self.walls[op.wall].thickness_mm
        return op.wall_thickness_mm
