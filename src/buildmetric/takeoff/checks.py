"""Model-level checks. Their purpose is to make omissions visible, never to fix them silently."""

from __future__ import annotations

from collections import defaultdict

from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Severity
from buildmetric.model.results import Issue
from buildmetric.takeoff.context import Context


def _covers(part: BoqItem, level_id: str) -> bool:
    """The item measures this level (an item without ``levels`` measures every level)."""
    return part.levels is None or level_id in part.levels


def _share_a_level(a: BoqItem, b: BoqItem) -> bool:
    return a.levels is None or b.levels is None or bool(set(a.levels) & set(b.levels))


def check_model(ctx: Context) -> list[Issue]:
    model, rules = ctx.model, ctx.rules
    issues: list[Issue] = []

    if rules.status != "CONFIRMED":
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="RULESET_UNCONFIRMED",
                message=f"Rule set {rules.ref} is {rules.status}. The measurement conventions "
                "listed in the Review sheet must be confirmed by the engineer-in-charge "
                "before these quantities are used for billing.",
            )
        )

    missing: dict[str, list[str]] = defaultdict(list)
    missing_count: dict[str, int] = defaultdict(int)
    for op in model.openings:
        if op.type not in ctx.types:
            missing[op.type].append(op.id)
            missing_count[op.type] += op.count
    for tag, ids in missing.items():
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="TAG_NOT_IN_SCHEDULE",
                message=f"Opening type {tag} is used {missing_count[tag]} time(s) but is not in "
                "the door/window schedule. Its size is unknown, so dependent deductions "
                "cannot be computed.",
                entities=ids,
            )
        )

    used = {op.type for op in model.openings}
    for otype in model.opening_types:
        if otype.tag not in used:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="TYPE_UNUSED",
                    message=f"Schedule type {otype.tag} is not used by any opening.",
                    entities=[otype.tag],
                )
            )

    # What each item measures: the item itself and its "also" parts (same code).
    parts = [part for item in model.boq_items for part in item.parts()]
    brick_items = [p for p in parts if p.calculator == "brickwork"]
    for op in model.openings:
        if not op.spaces and not op.wall:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="OPENING_ORPHAN",
                    message=f"Opening {op.id} has neither spaces nor a host wall; "
                    "it affects no quantity.",
                    entities=[op.id],
                )
            )
        if brick_items and not op.wall:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="OPENING_NOT_IN_WALL",
                    message=f"Opening {op.id} has no host wall, so it is not deducted from "
                    "brickwork.",
                    entities=[op.id],
                )
            )
        if op.wall and op.wall_thickness_mm:
            wall_thickness = ctx.walls[op.wall].thickness_mm
            if wall_thickness != op.wall_thickness_mm:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="THICKNESS_CONFLICT",
                        message=f"Opening {op.id}: wall_thickness_mm {op.wall_thickness_mm} "
                        f"differs from host wall {op.wall} ({wall_thickness}); "
                        "the host wall value is used.",
                        entities=[op.id, op.wall],
                    )
                )

    if rules.flooring.include_door_sills:
        floor_finishes = {p.finish for p in parts if p.calculator == "flooring"}
        for op in model.openings:
            otype = ctx.types.get(op.type)
            if otype is None or otype.kind not in rules.flooring.sill_opening_kinds:
                continue
            if op.sill_finish:
                if op.sill_finish not in floor_finishes:
                    reason = f"its sill_finish '{op.sill_finish}' has no flooring BOQ item"
                else:
                    continue
            elif any(ctx.rooms[s].finishes.get("flooring") for s in op.spaces):
                continue
            else:
                reason = "no adjoining space has a floor finish and sill_finish is not set"
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="SILL_NOT_MEASURED",
                    message=f"Opening {op.id}: {reason}, so its door sill is not measured.",
                    entities=[op.id],
                )
            )

    selectors: dict[tuple[str, str], list[BoqItem]] = defaultdict(list)
    for part in parts:
        if part.finish:
            selectors[(part.calculator, part.finish)].append(part)
    for (calculator, finish), same in selectors.items():
        # Items that split one finish by level (up to plinth / above it) do not overlap.
        codes = [
            a.code
            for i, a in enumerate(same)
            if any(_share_a_level(a, b) for j, b in enumerate(same) if j != i)
        ]
        if len(codes) > 1:
            unique = list(dict.fromkeys(codes))
            who = (
                f"BOQ items {', '.join(unique)} all measure"
                if len(unique) > 1
                else f"BOQ item {unique[0]} measures twice"
            )
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="ITEMS_OVERLAP",
                    message=f"{who} {calculator} finish '{finish}', so the same rooms are "
                    "measured more than once.",
                    entities=[f"boq:{code}" for code in unique],
                )
            )

    used_types = {op.type for op in model.openings}
    for part in parts:
        for tag in part.tags or []:
            if tag not in used_types:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="TAG_SELECTS_NOTHING",
                        message=f"BOQ item {part.code} selects opening type {tag}, but no "
                        "opening of the model has that type, so it measures nothing for it.",
                        entities=[f"boq:{part.code}"],
                    )
                )

    def measured(calculator: str, finish: str, level_id: str) -> bool:
        return any(
            p.calculator == calculator and p.finish == finish and _covers(p, level_id)
            for p in parts
        )

    for room in model.rooms:
        if not room.finishes:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="ROOM_NOT_MEASURED",
                    message=f"Room {room.id} has no finishes, so no BOQ item measures it.",
                    entities=[room.id],
                )
            )
        for calculator, finish in room.finishes.items():
            if not measured(calculator, finish, room.level):
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FINISH_NOT_MEASURED",
                        message=f"Room {room.id}: {calculator} finish '{finish}' has no BOQ item, "
                        "so it is not measured.",
                        entities=[room.id],
                    )
                )
        for calculator in room.extra_lines:
            if calculator not in room.finishes:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="EXTRA_LINES_IGNORED",
                        message=f"Room {room.id} has {calculator} extra lines but no "
                        f"{calculator} finish, so they are not used.",
                        entities=[room.id],
                    )
                )

    for face in model.external_faces:
        if not face.finish:
            reason = "has no finish"
        elif not measured("external_plaster", face.finish, face.level):
            reason = f"has finish '{face.finish}', which no external_plaster BOQ item measures"
        else:
            continue
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="FACE_NOT_MEASURED",
                message=f"External face {face.id} ({face.description}, {face.length_mm} mm) "
                f"{reason}, so it is not measured.",
                entities=[face.id],
            )
        )
    for beam in model.beams:
        room = ctx.rooms[beam.room]
        if not room.finishes.get("ceiling_plaster"):
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BEAM_NOT_MEASURED",
                    message=f"Beam {beam.id} is in room {room.id}, which has no ceiling_plaster "
                    "finish, so its sides are not measured.",
                    entities=[beam.id, room.id],
                )
            )
        elif rules.ceiling is not None and not rules.ceiling.measure_beam_sides:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="BEAM_SIDES_NOT_MEASURED",
                    message=f"Beam {beam.id}: the rule set does not measure beam sides with the "
                    "ceiling (ceiling.measure_beam_sides is false).",
                    entities=[beam.id],
                )
            )

    if brick_items:
        for wall in model.walls:
            codes = [
                p.code for p in brick_items if ctx.wall_selected(p, wall) and _covers(p, wall.level)
            ]
            if len(codes) > 1:
                unique = list(dict.fromkeys(codes))
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="WALL_MEASURED_TWICE",
                        message=f"Wall {wall.id} is selected {len(codes)} times by brickwork "
                        f"item(s) {', '.join(unique)}, so it is measured more than once.",
                        entities=[wall.id, *(f"boq:{code}" for code in unique)],
                    )
                )
            if not codes:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="WALL_NOT_MEASURED",
                        message=f"Wall {wall.id} ({wall.thickness_mm} mm {wall.material}) is not "
                        "selected by any brickwork item, so it is not measured.",
                        entities=[wall.id],
                    )
                )
    return issues
