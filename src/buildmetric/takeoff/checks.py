"""Model-level checks. Their purpose is to make omissions visible, never to fix them silently."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal

from buildmetric.model.building import (
    FOOTING_CALCULATORS,
    FRAME_ELEMENTS,
    FRAME_KEYS,
    STAIR_CALCULATORS,
    BarGroup,
    BoqItem,
    ExternalFace,
    Room,
)
from buildmetric.model.enums import Severity, Unit
from buildmetric.model.floors import listed
from buildmetric.model.results import BarSchedule, BbsLine, Issue, SteelAbstract
from buildmetric.model.unfinished import NO_TAG
from buildmetric.rules.ruleset import BbsRules
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.doubts import noted
from buildmetric.takeoff.footings import footing_concrete
from buildmetric.takeoff.frame import beam_concrete, column_concrete, slab_concrete
from buildmetric.takeoff.stairs import stair_concrete
from buildmetric.units import MM_PER_M, round_half_up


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

    issues += _repeated_floors(ctx)

    # Those with something wrong about them have an issue of their own (ROW_NOT_FINISHED).
    unfinished = {u.item for u in ctx.partial.unfinished if not u.line}
    pending = [
        item.code
        for item in model.boq_items
        if item.calculator == "not_measured" and item.code not in unfinished
    ]
    if pending:
        shown = ", ".join(pending[:12]) + (f" and {len(pending) - 12} more" * (len(pending) > 12))
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="ITEMS_NOT_MEASURED",
                message=f"{len(pending)} BOQ item(s) are not measured yet: {shown}. They have no "
                "quantity, which is not 0. Choose the calculator that measures each on the BOQ "
                "tab, or enter its lines (calculator manual).",
                entities=[f"boq:{code}" for code in pending],
            )
        )

    # A noted opening type can matter where no line shows it (too small to be deducted).
    doubtful = noted(ctx)
    if doubtful:
        counts = ", ".join(f"{len(ids)} {kind}(s)" for kind, ids in doubtful.items())
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="REVIEW_NOTES_OPEN",
                message=f"{counts} still have a review note: check each against the drawing or "
                "the BOQ and clear its note. Until then the lines measured from them need review.",
                entities=[entity for ids in doubtful.values() for entity in ids],
            )
        )

    missing: dict[str, list[str]] = defaultdict(list)
    missing_count: dict[str, int] = defaultdict(int)
    for op in model.openings:
        if op.type not in ctx.types and op.type != NO_TAG:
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
                    message=f"Opening {op.id} has neither spaces nor a host wall: it is deducted "
                    "nowhere, but an item that measures openings counts it. Choose its rooms and "
                    "wall, or delete it if it is in the list already under another id.",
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

    if rules.flooring.include_door_sills and any(p.calculator == "flooring" for p in parts):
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
            what = (
                "external faces"
                if calculator in ("external_plaster", "external_paint")
                else "rooms"
            )
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="ITEMS_OVERLAP",
                    message=f"{who} {calculator} finish '{finish}', so the same {what} are "
                    "measured more than once.",
                    entities=[f"boq:{code}" for code in unique],
                )
            )

    used_types = {op.type for op in model.openings}
    for part in parts:
        if part.calculator != "openings":
            continue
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
        if face.steps:
            step_sum = sum(s.length_mm * s.count for s in face.steps)
            if step_sum != face.length_mm:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FACE_STEPS_LENGTH_MISMATCH",
                        message=f"External face {face.id} ({face.description}): step lengths sum "
                        f"to {step_sum} mm, which differs from face length {face.length_mm} mm.",
                        entities=[face.id],
                    )
                )
        reasons: list[str] = []
        if not face.finish and not face.paint_finish:
            reasons.append("has no finish or paint_finish")
        else:
            if face.finish and not measured("external_plaster", face.finish, face.level):
                reasons.append(
                    f"has finish '{face.finish}', which no external_plaster BOQ item measures"
                )
            if face.paint_finish and not measured("external_paint", face.paint_finish, face.level):
                reasons.append(
                    f"has paint_finish '{face.paint_finish}', which no external_paint BOQ item "
                    "measures"
                )
        for reason in reasons:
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
        if not (room.finishes.get("ceiling_plaster") or room.finishes.get("ceiling_paint")):
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BEAM_NOT_MEASURED",
                    message=f"Beam {beam.id} is in room {room.id}, which has no ceiling_plaster "
                    "(or ceiling_paint) finish, so its sides are not measured.",
                    entities=[beam.id, room.id],
                )
            )
            continue
        for calculator, block, what in (
            ("ceiling_plaster", rules.ceiling, "ceiling"),
            ("ceiling_paint", rules.ceiling_paint, "ceiling_paint"),
        ):
            if room.finishes.get(calculator) and block is not None and not block.measure_beam_sides:
                with_what = "ceiling" if what == "ceiling" else "ceiling paint"
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        code="BEAM_SIDES_NOT_MEASURED",
                        message=f"Beam {beam.id}: the rule set does not measure beam sides with "
                        f"the {with_what} ({what}.measure_beam_sides is false).",
                        entities=[beam.id],
                    )
                )

    issues += _lintel_checks(ctx, parts)
    issues += _count_checks(ctx, parts)
    issues += _face_checks(ctx, parts)
    issues += _finish_checks(ctx, parts)
    issues += _footing_checks(ctx, parts)
    issues += _frame_checks(ctx, parts)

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


def _repeated_floors(ctx: Context) -> list[Issue]:
    """Says which floors were repeated from which, for whoever reads the quantities: nothing is
    wrong with them, but each stands on what was entered, or read, for another floor."""
    model = ctx.model
    names = {lv.id: f"{lv.name} ({lv.id})" if lv.name != lv.id else lv.id for lv in model.levels}
    rooms = {r.id: r.level for r in model.rooms}
    copies = {rooms.get(b.room) for b in model.beams if b.copy_of}
    for key in ("rooms", "openings", "walls", "external_faces", *FRAME_KEYS, "bar_groups"):
        copies |= {e.level for e in getattr(model, key) if e.copy_of}
    repeated: dict[str, list[str]] = defaultdict(list)
    for level in model.levels:
        for of in level.repeats:
            if level.id in copies or of.lines:
                repeated[of.level].append(names[level.id])
    return [
        Issue(
            severity=Severity.INFO,
            code="FLOORS_REPEATED",
            message=f"{listed(levels)} {'was' if len(levels) == 1 else 'were'} repeated from "
            f"{names.get(source, source)}: copies of what is on that floor, measured on their own "
            "levels. Check each floor against its own drawings.",
        )
        for source, levels in repeated.items()
    ]


def _lintel_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Lintels in walls measured as brickwork: entered but not deducted by a rule the engineer has
    not confirmed, or to be deducted but not entered."""
    rules = ctx.rules
    rule = rules.brickwork.lintel_deduction
    deducted = rule not in (None, "none")
    if rule == "none" and rules.status == "CONFIRMED":
        return []  # the engineer was asked, and said none
    ids: list[str] = []
    for level in ctx.model.levels:
        walls = {
            wall.id: wall
            for part in parts
            if part.calculator == "brickwork"
            for wall in ctx.walls_for(part, level.id)
        }
        for wall in walls.values():
            height = wall.height_mm or level.brick_height_mm
            for op in ctx.openings_by_wall.get(wall.id, []):
                otype = ctx.types.get(op.type)
                if otype is None or height is None or otype.top_mm >= height:
                    continue  # no size, or no wall over the opening
                if otype.area_m2 <= rules.brickwork.min_deductible_opening_m2:
                    continue
                if (ctx.lintel_rule(op) is None) == deducted:
                    ids.append(op.id)
    if not ids:
        return []
    number = sum(ctx.openings[oid].count for oid in ids)
    if deducted:
        code = "LINTEL_NOT_ENTERED"
        message = (
            f"Lintels are deducted from brickwork (brickwork.lintel_deduction: {rule}), but "
            f"{number} opening(s) in the walls measured have none in the model, so nothing is "
            "deducted over them. Add them under Lintels, or set this aside where a beam carries "
            "the wall."
        )
    else:
        code = "LINTELS_NOT_DEDUCTED"
        stated = f"is {rule}" if rule else "is not stated"
        message = (
            f"Brickwork is measured over the lintels of {number} opening(s): "
            f"brickwork.lintel_deduction {stated} in rule set {rules.ref}. IS 1200 (Part 3):1976 "
            "cl. 4.1.4 Note counts a separate lintel with its opening, without its ends "
            "(clear_width). The engineer has to say which holds for this contract."
        )
    return [Issue(severity=Severity.WARNING, code=code, message=message, entities=ids)]


#: Room finishes that openings are deducted from (or, for floors, that door sills are added to).
_OPENING_FINISHES = frozenset({"flooring", "skirting", "dado", "wall_plaster", "wall_paint"})


def _count_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Rooms, walls or faces entered once for several alike, whose openings do not share out
    evenly among them: a count left at 1 deducts one door in fourteen rooms, and every line still
    says CALCULATED. Openings of a type are added up, so they may be entered one by one."""
    model = ctx.model
    issues: list[Issue] = []

    def check(eid: str, what: str, alike: int, openings: list[str]) -> None:
        if alike == 1:
            return
        ids: dict[str, list[str]] = defaultdict(list)
        for oid in openings:  # a door between two rooms of one entry is there twice
            ids[ctx.openings[oid].type].append(oid)
        for tag, mine in ids.items():
            total = sum(ctx.openings[oid].count for oid in mine)
            if total % alike == 0:
                continue
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="OPENING_COUNT_MISMATCH",
                    message=f"{what} {eid} stands for {alike} alike, but its openings of type "
                    f"{tag} are {total} in all, which does not share out evenly: only {total} "
                    f"{'is' if total == 1 else 'are'} deducted. Give the number there is in all "
                    f"(one in each: {alike}), or enter those that differ on their own.",
                    entities=[*dict.fromkeys(mine), eid],
                )
            )

    for room in model.rooms:
        if _OPENING_FINISHES & room.finishes.keys():
            here = [op.id for op in ctx.openings_by_room.get(room.id, [])]
            check(room.id, "Room", room.count, here)
    if any(p.calculator == "brickwork" for p in parts):
        for wall in model.walls:
            here = [op.id for op in ctx.openings_by_wall.get(wall.id, [])]
            check(wall.id, "Wall", wall.count, here)
    for face in model.external_faces:
        check(face.id, "External face", face.count, list(face.openings))
        for step in face.steps:
            what = f"Step '{step.description}' of external face"
            check(face.id, what, face.count * step.count, list(step.openings))
    return issues


def _face_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Openings that stand in one room only, so in an outside wall, but are on no external face:
    they are never deducted from external plaster or paint. One issue a level and type."""
    model, rules = ctx.model, ctx.rules
    outside = [
        (part, face)
        for part in parts
        if part.calculator in ("external_plaster", "external_paint")
        for face in model.external_faces
        if part.finish and part.finish == _face_finish(part, face) and _covers(part, face.level)
    ]
    if not outside:
        return []
    listed = {
        oid
        for face in model.external_faces
        for oid in (*face.openings, *(o for step in face.steps for o in step.openings))
    }
    items = list({id(part): part for part, _ in outside}.values())
    with_faces = {face.level for face in model.external_faces}
    left: dict[tuple[str, str], list[str]] = defaultdict(list)
    for op in model.openings:
        if op.id in listed or len(op.spaces) > 1 or not (op.spaces or op.wall):
            continue  # between two rooms; or nowhere (OPENING_ORPHAN says so)
        otype = ctx.types.get(op.type)
        bands = [getattr(rules, p.calculator) for p in items if _covers(p, op.level)]
        if any(
            b is not None and (otype is None or b.band_for(otype.area_m2).mode != "none")
            for b in bands
        ):
            left[(op.level, op.type)].append(op.id)
    issues = []
    for (level_id, tag), ids in left.items():
        number = sum(ctx.openings[oid].count for oid in ids)
        no_face = "" if level_id in with_faces else f" Level {level_id} has no external face."
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="OPENING_NOT_ON_FACE",
                message=f"{number} opening(s) of type {tag} on level {level_id} have a room on one "
                "side only, but are on no external face, so they are not deducted from the "
                f"external finishes.{no_face} Add them to the face they are in, or give the "
                "space on their other side.",
                entities=ids,
            )
        )
    return issues


def _face_finish(part: BoqItem, face: ExternalFace) -> str | None:
    return face.paint_finish if part.calculator == "external_paint" else face.finish


#: Finishes most rooms of a floor have, compared between the rooms of one level. A dado depends on
#: what the room is for: it is compared between rooms of one name only.
_FLOOR_WIDE = (
    "flooring",
    "skirting",
    "wall_plaster",
    "wall_paint",
    "ceiling_plaster",
    "ceiling_paint",
)


def _finish_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Rooms without a finish that most other rooms of their level, or of their name, have: easily
    left out, and no line says so. Rooms with no finish at all are ROOM_NOT_MEASURED."""
    rooms = [r for r in ctx.model.rooms if r.finishes]
    issues = []
    for level_id in ctx.levels:
        on_level = [r for r in rooms if r.level == level_id]
        for calculator in (*_FLOOR_WIDE, "dado"):
            if not any(p.calculator == calculator and _covers(p, level_id) for p in parts):
                continue
            lacking = []
            have = sum(1 for r in on_level if r.finishes.get(calculator))
            most = calculator != "dado" and have >= 2 and 2 * have > len(on_level)
            for room in on_level:
                if room.finishes.get(calculator):
                    continue
                if calculator == "skirting" and room.finishes.get("dado"):
                    continue  # its wall tiles take the skirting's place
                alike = [r for r in rooms if r is not room and _room_name(r) == _room_name(room)]
                theirs = sum(1 for r in alike if r.finishes.get(calculator))
                if most or 2 * theirs > len(alike):
                    lacking.append(room)
            if not lacking:
                continue
            names = ", ".join(f"{r.id} ({r.name})" for r in lacking)
            why = (
                f"{have} of its {len(on_level)} rooms have" if most else "others of that name have"
            )
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="FINISH_LEFT_OUT",
                    message=f"Level {level_id}: no {calculator} finish on {names}, though {why} "
                    f"one. Nothing is measured there for {calculator}: set the finish, or set "
                    "this aside if there is none.",
                    entities=[r.id for r in lacking],
                )
            )
    return issues


def _room_name(room: Room) -> str:
    return " ".join(room.name.split()).casefold()


def _footing_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Footing types not in the schedule or not used; footings no item measures, or two items
    measure; footing items whose tags select no footing."""
    model = ctx.model
    issues: list[Issue] = []
    unknown: dict[str, list[str]] = defaultdict(list)
    for footing in model.footings:
        if footing.type not in ctx.footing_types:
            unknown[footing.type].append(footing.id)
    for tag, ids in unknown.items():
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="FOOTING_TYPE_NOT_IN_SCHEDULE",
                message=f"Footing type {tag} is used by {len(ids)} footing entr"
                f"{'y' if len(ids) == 1 else 'ies'} but is not in the footing schedule. Its "
                "size is unknown, so its lines have no quantity.",
                entities=ids,
            )
        )
    used = {f.type for f in model.footings}
    for ftype in model.footing_types:
        if ftype.tag not in used:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="FOOTING_TYPE_UNUSED",
                    message=f"Footing type {ftype.tag} is not used by any footing.",
                    entities=[ftype.tag],
                )
            )

    footing_parts = [p for p in parts if p.calculator in FOOTING_CALCULATORS]
    present = {p.calculator for p in footing_parts}
    for footing in model.footings:
        ftype = ctx.footing_types.get(footing.type)
        for calculator in FOOTING_CALCULATORS:
            covering = [
                p
                for p in footing_parts
                if p.calculator == calculator
                and ctx.footing_selected(p, footing)
                and _covers(p, footing.level)
            ]
            if len(covering) > 1:
                codes = list(dict.fromkeys(p.code for p in covering))
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FOOTING_MEASURED_TWICE",
                        message=f"Footing {footing.id} ({footing.description}) is selected "
                        f"{len(covering)} times by {calculator} item(s) {', '.join(codes)}, so "
                        "it is measured more than once.",
                        entities=[footing.id, *(f"boq:{c}" for c in codes)],
                    )
                )
            no_bed = ftype is not None and ftype.pcc_thickness_mm == 0
            expected = calculator == "footing_concrete" or calculator in present
            if not covering and expected and not (calculator == "footing_pcc" and no_bed):
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FOOTING_NOT_MEASURED",
                        message=f"Footing {footing.id} ({footing.description}) is not selected "
                        f"by any {calculator} item, so it is not measured for it.",
                        entities=[footing.id],
                    )
                )
    for part in footing_parts:
        for tag in part.tags or []:
            if tag not in used:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="TAG_SELECTS_NOTHING",
                        message=f"BOQ item {part.code} selects footing type {tag}, but no "
                        "footing of the model has that type, so it measures nothing for it.",
                        entities=[f"boq:{part.code}"],
                    )
                )
    return issues


def _frame_checks(ctx: Context, parts: list[BoqItem]) -> list[Issue]:
    """Column types not in the schedule or not used; columns, beams, slabs and lintels no item
    measures, or two items measure; lintel rules that overlap; junction rules that measure a
    junction twice or not at all."""
    model, rules = ctx.model, ctx.rules
    issues: list[Issue] = []
    unknown: dict[str, list[str]] = defaultdict(list)
    for column in model.columns:
        if column.type not in ctx.column_types:
            unknown[column.type].append(column.id)
    for tag, ids in unknown.items():
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="COLUMN_TYPE_NOT_IN_SCHEDULE",
                message=f"Column type {tag} is used by {', '.join(ids)} but is not in the column "
                "schedule. Its size is unknown, so its lines have no quantity.",
                entities=ids,
            )
        )
    used = {c.type for c in model.columns}
    for ctype in model.column_types:
        if ctype.tag not in used:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="COLUMN_TYPE_UNUSED",
                    message=f"Column type {ctype.tag} is not used by any column.",
                    entities=[ctype.tag],
                )
            )

    Selected = Callable[[BoqItem], bool]
    every: Selected = lambda part: True  # noqa: E731 - beams and slabs have no selector
    elements: dict[str, list[tuple[str, str, str, Selected]]] = {
        "column": [
            (c.id, c.level, f"column {c.id}", lambda part, c=c: ctx.column_selected(part, c))
            for c in model.columns
        ],
        "beam": [
            (b.id, b.level, f"beam {b.id} ({b.description})", every) for b in model.frame_beams
        ],
        "slab": [(s.id, s.level, f"slab {s.id} ({s.description})", every) for s in model.slabs],
        "lintel": [
            (
                op.id,
                op.level,
                f"the lintel over opening {op.id} ({op.type})",
                lambda part, op=op: part.tags is None or op.type in part.tags,
            )
            for op in model.openings
            if ctx.lintel_rule(op) is not None
        ],
    }
    # Each entity, with the calculators that measure it: the first must measure it, the others
    # only once the model has an item of theirs.
    coverage = [
        (entity, FRAME_ELEMENTS[element])
        for element, entries in elements.items()
        for entity in entries
    ]
    coverage += [
        ((st.id, st.level, f"staircase {st.id} ({st.description})", every), STAIR_CALCULATORS)
        for st in model.staircases
    ]
    coverage += [
        ((s.id, s.level, f"the edge of slab {s.id}", every), ("", "edge_formwork"))
        for s in model.slabs
        if s.edge_mm
    ]
    coverage += [
        ((a.id, a.level, f"extra-height area {a.id}", every), ("extra_height_formwork",))
        for a in model.extra_height_areas
    ]
    present = {p.calculator for p in parts}
    for (entity_id, level_id, label, selected), calculators in coverage:
        for i, calculator in enumerate(calculators):
            if not calculator:
                continue
            covering = [
                p
                for p in parts
                if p.calculator == calculator and selected(p) and _covers(p, level_id)
            ]
            if len(covering) > 1:
                codes = list(dict.fromkeys(p.code for p in covering))
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FRAME_MEASURED_TWICE",
                        message=f"{label[0].upper()}{label[1:]} is selected {len(covering)} "
                        f"times by {calculator} item(s) {', '.join(codes)}, so it is "
                        "measured more than once.",
                        entities=[entity_id, *(f"boq:{c}" for c in codes)],
                    )
                )
            if not covering and (i == 0 or calculator in present):
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="FRAME_NOT_MEASURED",
                        message=f"{label[0].upper()}{label[1:]} is not selected by any "
                        f"{calculator} item, so it is not measured for it.",
                        entities=[entity_id],
                    )
                )

    formwork = rules.formwork
    if formwork is not None:
        for area in model.extra_height_areas:
            if (
                area.prop_height_mm is not None
                and area.prop_height_mm <= formwork.extra_height_above_mm
            ):
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        code="EXTRA_HEIGHT_NOT_EXCEEDED",
                        message=f"Extra-height area {area.id} is propped {area.prop_height_mm} mm, "
                        f"not above {formwork.extra_height_above_mm} mm: nothing extra is "
                        "measured for it.",
                        entities=[area.id],
                    )
                )

    # Tags of column and lintel items that select nothing.
    column_tags = {c.type for c in model.columns}
    lintel_tags = {op.type for op in model.openings if ctx.lintel_rule(op) is not None}
    for part in parts:
        if part.calculator.startswith("column_"):
            known, what = column_tags, "column type"
        elif part.calculator.startswith("lintel_"):
            known, what = lintel_tags, "opening type with a lintel"
        else:
            continue
        for tag in part.tags or []:
            if tag not in known:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="TAG_SELECTS_NOTHING",
                        message=f"BOQ item {part.code} selects {what} {tag}, but the model has "
                        "none, so it measures nothing for it.",
                        entities=[f"boq:{part.code}"],
                    )
                )

    for tag in sorted({op.type for op in model.openings}):
        otype = ctx.types.get(tag)
        rules_for = [i for i, r in enumerate(model.lintels) if r.selects(otype, tag)]
        if len(rules_for) > 1:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="LINTEL_RULES_OVERLAP",
                    message=f"Opening type {tag} is selected by {len(rules_for)} lintel rules; "
                    "the first is used.",
                    entities=[tag],
                )
            )

    concrete_rules = rules.concrete
    if model.columns and concrete_rules is not None:
        mixed = (concrete_rules.column_height, concrete_rules.beam_depth)
        if mixed in {("storey", "below_slab"), ("to_slab_soffit", "overall")}:
            if mixed == ("storey", "below_slab"):
                columns, beams, effect = "the full storey", "below the slab", "twice"
            else:
                columns, beams, effect = "the slab soffit", "their full depth", "by no member"
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="JUNCTION_RULES_MIXED",
                    message=f"The rule set measures columns to {columns} and beams {beams}: "
                    f"the slab over each column is measured {effect}. Use storey with overall "
                    "(slabs clear between beams), or to_slab_soffit with below_slab (slabs "
                    "measured through).",
                    entities=["concrete.column_height", "concrete.beam_depth"],
                )
            )
    return issues


def check_bbs(ctx: Context, schedule: BarSchedule | None) -> list[Issue]:
    """Post-takeoff checks for bar groups: stock length without laps, double-layer mats
    without chairs, and indicative kg/m3 ratios against the member's concrete volume."""
    rules = ctx.rules.bbs
    if schedule is None or rules is None:
        return []
    issues: list[Issue] = []
    stock_m = Decimal(rules.stock_length_mm) / MM_PER_M
    for line in schedule.lines:
        if line.cutting_m is None or line.laps is None:
            continue
        pieces = line.laps + 1
        piece_m = line.cutting_m / pieces
        if piece_m > stock_m:
            tail = (
                "with no laps"
                if line.laps == 0
                else f"with {line.laps} lap(s) ({round_half_up(piece_m, 3)} m per bar)"
            )
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BAR_EXCEEDS_STOCK_LENGTH",
                    message=f"Bar group {line.group} ({line.mark}): cutting length "
                    f"{line.cutting_m} m exceeds stock length {stock_m} m {tail}.",
                    entities=[line.group, *([line.member] if line.member else [])],
                )
            )

    by_member: dict[str, list[BarGroup]] = defaultdict(list)
    for group in ctx.model.bar_groups:
        if group.member is not None:
            by_member[group.member].append(group)
    for mat_id in [f.id for f in ctx.model.footings] + [s.id for s in ctx.model.slabs]:
        groups = by_member.get(mat_id, [])
        layers = {g.layer for g in groups}
        if "bottom" in layers and "top" in layers and not any(g.shape == "chair" for g in groups):
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="MAT_NO_CHAIRS",
                    message=f"Member {mat_id} has top and bottom reinforcement layers with no "
                    "chair bars.",
                    entities=[mat_id],
                )
            )

    issues += _steel_ratio_checks(ctx, schedule, rules)
    issues += _billing_checks(ctx, schedule)
    return issues


def _billing_checks(ctx: Context, schedule: BarSchedule) -> list[Issue]:
    """Once the model has reinforcement items, the bars of each diameter at each level are
    weighed by exactly one of them: none leaves steel out of the BOQ, two count it twice."""
    parts = [
        (item.code, part)
        for item in ctx.model.boq_items
        for part in item.parts()
        if part.calculator == "reinforcement"
    ]
    if not parts:
        return []
    issues: list[Issue] = []
    for total in schedule.level_totals:
        assert total.level is not None
        codes = list(
            dict.fromkeys(
                code
                for code, part in parts
                if (part.diameters is None or total.dia_mm in part.diameters)
                and (part.levels is None or total.level in part.levels)
            )
        )
        groups = [
            ln.group
            for ln in schedule.lines
            if ln.level == total.level and ln.dia_mm == total.dia_mm
        ]
        where = f"{total.dia_mm} mm bars at level {total.level} ({total.total_m:.3f} m)"
        if not codes:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BAR_DIAMETER_NOT_BILLED",
                    message=f"{where} are weighed by no reinforcement BOQ item: add the "
                    "diameter to an item's 'diameters' (or its level to the item's 'levels').",
                    entities=groups,
                )
            )
        elif len(codes) > 1:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BAR_DIAMETER_BILLED_TWICE",
                    message=f"{where} are weighed by BOQ items {', '.join(codes)}: they are "
                    "counted in each.",
                    entities=[f"boq:{code}" for code in codes],
                )
            )
    return issues


def _steel_ratio_checks(ctx: Context, schedule: BarSchedule, rules: BbsRules) -> list[Issue]:
    model = ctx.model
    lines_by_member: dict[str, list[BbsLine]] = defaultdict(list)
    for line in schedule.lines:
        if line.member is not None:
            lines_by_member[line.member].append(line)

    concrete_by_kind = (
        ("footing", [f.id for f in model.footings], "footing_concrete", footing_concrete),
        ("column", [c.id for c in model.columns], "column_concrete", column_concrete),
        ("beam", [b.id for b in model.frame_beams], "beam_concrete", beam_concrete),
        ("slab", [s.id for s in model.slabs], "slab_concrete", slab_concrete),
        ("staircase", [st.id for st in model.staircases], "stair_concrete", stair_concrete),
    )
    issues: list[Issue] = []
    for kind, member_ids, calc_name, concrete_fn in concrete_by_kind:
        band = rules.ratio_bands_kg_m3.get(kind)
        if band is None:
            continue
        active_ids = [mid for mid in member_ids if mid in lines_by_member]
        if not active_ids:
            continue
        bar_lines = [ln for mid in active_ids for ln in lines_by_member[mid]]
        if any(
            ln.total_m is None or ln.dia_mm is None or ln.dia_mm not in rules.unit_weights_kg_m
            for ln in bar_lines
        ):
            continue
        active_set = set(active_ids)
        conc_lines = [
            cln
            for cln in concrete_fn(
                BoqItem(code="_RATIO", description="_", unit=Unit.CUM, calculator=calc_name),
                ctx,
            )
            if any(src in active_set for src in cln.sources)
        ]
        if not conc_lines or any(cln.quantity is None for cln in conc_lines):
            continue
        vol_m3 = sum((cln.quantity for cln in conc_lines if cln.quantity is not None), Decimal(0))
        if vol_m3 <= 0:
            continue
        steel_kg = sum(
            (ln.total_m * rules.unit_weights_kg_m[ln.dia_mm] for ln in bar_lines), Decimal(0)
        )
        ratio = round_half_up(steel_kg / vol_m3, 1)
        low, high = band
        if ratio < low or ratio > high:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="STEEL_RATIO_OUT_OF_BAND",
                    message=f"{kind.capitalize()} reinforcement is {ratio} kg/m3 "
                    f"({round_half_up(steel_kg, 1)} kg across {round_half_up(vol_m3, 3)} m3 "
                    f"of concrete), outside the indicative band {low} to {high} kg/m3 (confirm).",
                    entities=active_ids,
                )
            )
    return issues


def check_steel(abstract: SteelAbstract | None) -> list[Issue]:
    """The steel items' lines bill each weighed diameter as the schedule's levels weigh it
    (each level's kilograms once). Otherwise steel is left out or counted twice: one warning
    with the totals (the diameters are named by BAR_DIAMETER_NOT_BILLED / _BILLED_TWICE).
    A difference from rounding alone (each level's kilograms, each item's total) is shown on
    the Steel Abstract sheet, not reported."""
    if abstract is None:
        return []
    off = [
        row
        for row in abstract.diameters
        if row.levels_kg is not None and row.billed_kg != row.levels_kg
    ]
    if not off:
        return []
    dias = ", ".join(
        f"{row.dia_mm} mm ({row.billed_kg:.3f} kg billed, {row.levels_kg:.3f} kg weighed)"
        for row in off
    )
    return [
        Issue(
            severity=Severity.WARNING,
            code="STEEL_NOT_RECONCILED",
            message=f"The steel items bill {abstract.billed_kg:.3f} kg of steel; the bar "
            f"bending schedule weighs {abstract.bbs_kg:.3f} kg. Not billed as weighed: {dias}. "
            "See the Steel Abstract sheet.",
            entities=list(dict.fromkeys(f"boq:{code}" for row in off for code in row.items)),
        )
    ]
