"""Model-level checks. Their purpose is to make omissions visible, never to fix them silently."""

from __future__ import annotations

from collections import defaultdict

from buildmetric.model.enums import Severity
from buildmetric.model.results import Issue
from buildmetric.takeoff.context import Context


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

    brick_items = [i for i in model.boq_items if i.calculator == "brickwork"]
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
        floor_finishes = {i.finish for i in model.boq_items if i.calculator == "flooring"}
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

    selectors: dict[tuple[str, str], list[str]] = defaultdict(list)
    for item in model.boq_items:
        if item.finish:
            selectors[(item.calculator, item.finish)].append(item.code)
    for (calculator, finish), codes in selectors.items():
        if len(codes) > 1:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="ITEMS_OVERLAP",
                    message=f"BOQ items {', '.join(codes)} all measure {calculator} finish "
                    f"'{finish}', so the same rooms are measured more than once.",
                    entities=[f"boq:{code}" for code in codes],
                )
            )

    measured = {(i.calculator, i.finish) for i in model.boq_items if i.finish}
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
            if (calculator, finish) not in measured:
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

    if brick_items:
        for wall in model.walls:
            codes = [i.code for i in brick_items if ctx.wall_selected(i, wall)]
            if len(codes) > 1:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="WALL_MEASURED_TWICE",
                        message=f"Wall {wall.id} is selected by brickwork items "
                        f"{', '.join(codes)}, so it is measured more than once.",
                        entities=[wall.id, *(f"boq:{code}" for code in codes)],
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
