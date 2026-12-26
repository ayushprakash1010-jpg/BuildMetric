"""Baselines and the takeoff's changes since one (Decimal only; nothing here is computed
elsewhere).

``freeze`` takes a takeoff (a project's ``TakeoffResult`` or an estimate's ``EstimateResult``,
with its human review applied) and returns a ``Baseline``: every line with a stable key, its
dimensions, quantity and status, and every item's total. ``compare`` sets the takeoff now
against a baseline.

A line's key says what the line is, never what it measures: its block, BOQ item, level, the
model entities it is measured from (a room, a wall, an opening), its group, form and bar
diameter, whether a person entered it, and what a derived line derives from. A line measured
from no entity (a line a person entered) is known by its location and description instead.
Nos, L, B, H and the quantity are left out, and so are the printed location and description of
a line measured from entities, which carry its sizes ("Hall (3600 X 3200)"): a line keeps its
key when its dimensions change. Lines alike in all of these are told apart by "#2", "#3"... in
their order. The key is not the review's fingerprint (``app/review.py``), which takes in the
dimensions and the quantity so that a verification lapses when they change.

Lines are paired one to one: first those with the same key; then, of the lines left, those
with the same printed location and description (a group of footings that gained one, whose
entities changed). Among several alike, a line with the same values is taken first, then one
with the same text, then the same entities, then in order. What is left was added or removed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import datetime
from decimal import Decimal

from buildmetric.model.changes import (
    Baseline,
    BaselineItem,
    BaselineLine,
    ItemChange,
    LineChange,
    TakeoffChanges,
)
from buildmetric.model.enums import Severity, Status, Unit
from buildmetric.model.results import EstimateResult, Issue, MeasurementLine, TakeoffResult

_ZERO = Decimal(0)
#: The values compared, with the names a person reads them by.
_VALUES = (
    ("nos", "Nos"),
    ("length_m", "L"),
    ("breadth_m", "B"),
    ("height_m", "H"),
    ("quantity", "Qty"),
)


def _identity(block: str | None, line: MeasurementLine | BaselineLine) -> list:
    derived = line.derived_from.model_dump(mode="json") if line.derived_from else None
    common = [line.group, line.form.value, line.bar_dia_mm, line.manual, derived]
    if line.sources:
        return ["entities", block, line.item_code, line.level, sorted(line.sources), *common]
    return ["text", block, line.item_code, line.level, line.location, line.description, *common]


def line_keys(block: str | None, lines: Iterable[MeasurementLine]) -> list[str]:
    """The stable key of each line, in order: "<item>/<level>/<hash of its identity>", with
    "#n" for the n-th line (n from 2) of the same identity."""
    keys, seen = [], {}
    for line in lines:
        identity = json.dumps(_identity(block, line), ensure_ascii=False)
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
        base = f"{line.item_code}/{line.level}/{digest}"
        if block is not None:
            base = f"{block}:{base}"
        seen[base] = seen.get(base, 0) + 1
        keys.append(base if seen[base] == 1 else f"{base}#{seen[base]}")
    return keys


def freeze(
    result: TakeoffResult | EstimateResult,
    *,
    label: str,
    created_at: datetime,
    note: str | None = None,
    created_by: str | None = None,
) -> Baseline:
    """A frozen snapshot of the takeoff as it stands (its reviewed statuses included);
    ``created_by``: the login of who froze it, in the app with sign-in."""
    if isinstance(result, EstimateResult):
        parts = [(block.id, block.result) for block in result.blocks]
        kind, name, blocks = "estimate", result.estimate.info.name_of_work, [b[0] for b in parts]
    else:
        parts = [(None, result)]
        kind, name, blocks = "project", result.model.project.name_of_work, []
    items: list[BaselineItem] = []
    lines: list[BaselineLine] = []
    for block, run in parts:
        for item_result in run.items:
            item = item_result.item
            items.append(
                BaselineItem(
                    block=block,
                    code=item.code,
                    description=item.description,
                    unit=item.unit,
                    total=item_result.total,
                    status=item_result.status,
                )
            )
            keys = line_keys(block, item_result.lines)
            for key, line in zip(keys, item_result.lines, strict=True):
                lines.append(
                    BaselineLine(
                        key=key,
                        block=block,
                        item_code=line.item_code,
                        level=line.level,
                        location=line.location,
                        description=line.description,
                        group=line.group,
                        form=line.form,
                        bar_dia_mm=line.bar_dia_mm,
                        manual=line.manual,
                        derived_from=line.derived_from,
                        sources=sorted(line.sources),
                        nos=line.nos,
                        length_m=line.length_m,
                        breadth_m=line.breadth_m,
                        height_m=line.height_m,
                        quantity=line.quantity,
                        status=line.status,
                        ref=line.id,
                    )
                )
    return Baseline(
        kind=kind,
        label=label,
        created_at=created_at,
        note=note or None,
        created_by=created_by,
        name_of_work=name,
        engine_version=result.engine_version,
        rulesets={block or "": run.ruleset.ref for block, run in parts},
        blocks=blocks,
        items=items,
        lines=lines,
    )


def compare(baseline: Baseline, result: TakeoffResult | EstimateResult) -> TakeoffChanges:
    """The takeoff now against ``baseline``: a project's against a project's baseline, an
    estimate's against an estimate's."""
    now = freeze(result, label=baseline.label, created_at=baseline.created_at)
    if now.kind != baseline.kind:
        raise ValueError(
            f"a baseline of {'an' if baseline.kind == 'estimate' else 'a'} {baseline.kind} "
            f"cannot be compared with {'an' if now.kind == 'estimate' else 'a'} {now.kind}"
        )
    issues = _context_issues(baseline, now)
    pairs = _pair(baseline.lines, now.lines)
    old_units = {(i.block, i.code): i.unit for i in baseline.items}
    new_units = {(i.block, i.code): i.unit for i in now.items}
    diff_units = {
        key: (old_units[key], new_units[key])
        for key in set(old_units) & set(new_units)
        if old_units[key] != new_units[key]
    }
    changes = [
        c
        for c in (
            _line_change(old, new, diff_units.get(_item_of((old, new)))) for old, new in pairs
        )
        if c is not None
    ]
    unchanged = len(pairs) - len(changes)
    items = _item_changes(baseline, now, changes, issues)
    for item in items:
        if item.verifications_lapsed:
            where = f" (block {item.block})" if item.block else ""
            refs = [
                c.ref or c.baseline_ref or c.key
                for c in changes
                if c.verification_lapsed and (c.block, c.item_code) == (item.block, item.code)
            ]
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="VERIFICATION_LAPSED_SINCE_BASELINE",
                    message=f"Item {item.code}{where}: {item.verifications_lapsed} line(s) "
                    f"verified in baseline '{baseline.label}' changed or went since: check "
                    "them again.",
                    entities=refs,
                )
            )
    counts = {kind: 0 for kind in ("added", "removed", "changed", "status")}
    for change in changes:
        counts[change.change] += 1
    counts["unchanged"] = unchanged
    counts["verifications_lapsed"] = sum(c.verification_lapsed for c in changes)
    counts["items_changed"] = sum(item.change != "unchanged" for item in items)
    return TakeoffChanges(
        baseline_label=baseline.label,
        baseline_created_at=baseline.created_at,
        baseline_created_by=baseline.created_by,
        kind=baseline.kind,
        baseline_engine_version=baseline.engine_version,
        engine_version=now.engine_version,
        items=items,
        lines=changes,
        counts=counts,
        issues=issues,
    )


# -- pairing ----------------------------------------------------------------------------------


def _key(line: BaselineLine) -> str:
    return line.key.split("#", 1)[0]


def _text(line: BaselineLine) -> tuple:
    derived = line.derived_from.model_dump_json() if line.derived_from else None
    return (
        line.block,
        line.item_code,
        line.level,
        line.location,
        line.description,
        line.group,
        line.form,
        line.bar_dia_mm,
        line.manual,
        derived,
    )


def _values(line: BaselineLine) -> tuple:
    return (*(getattr(line, field) for field, _ in _VALUES), tuple(line.sources))


Pair = tuple[BaselineLine | None, BaselineLine | None]


def _item_of(pair: Pair) -> tuple[str | None, str]:
    line = pair[1] or pair[0]
    assert line is not None
    return line.block, line.item_code


def _pair(old: list[BaselineLine], new: list[BaselineLine]) -> list[Pair]:
    """Every line of either list once: (old, new) pairs, (old, None) removed, (None, new)
    added; in the order of the new lines, each removed line after the last line of its item
    that is kept."""
    matched: dict[int, int] = {}  # new index -> old index
    left_old = list(range(len(old)))
    left_new = list(range(len(new)))
    tiers: tuple[Callable[[BaselineLine], object], ...] = (_key, _text)
    for tier in tiers:
        groups_old: dict[object, list[int]] = {}
        for i in left_old:
            key = tier(old[i])
            if key is not None:
                groups_old.setdefault(key, []).append(i)
        for j in left_new:
            key = tier(new[j])
            candidates = groups_old.get(key) if key is not None else None
            if not candidates:
                continue
            line = new[j]
            same = [i for i in candidates if _values(old[i]) == _values(line)]
            text = [i for i in candidates if _text(old[i]) == _text(line)]
            sources = [i for i in candidates if old[i].sources == line.sources]
            i = (same or text or sources or candidates)[0]
            candidates.remove(i)
            matched[j] = i
        taken = set(matched.values())
        left_old = [i for i in left_old if i not in taken]
        left_new = [j for j in left_new if j not in matched]
    out: list[Pair] = []
    removed = sorted(left_old)
    for j, line in enumerate(new):
        out.append((old[matched[j]], line) if j in matched else (None, line))
    # A removed line goes after the last line listed of its block and item, or at the end.
    for i in removed:
        line = old[i]
        same = [k for k, pair in enumerate(out) if _item_of(pair) == (line.block, line.item_code)]
        out.insert(same[-1] + 1 if same else len(out), (line, None))
    return out


# -- what changed -------------------------------------------------------------------------------


def _show(value: Decimal | None) -> str:
    return "-" if value is None else str(value)


def _line_change(
    old: BaselineLine | None,
    new: BaselineLine | None,
    units_differ: tuple[Unit, Unit] | None = None,
) -> LineChange | None:
    line = new or old
    assert line is not None
    unit_note = (
        f"unit {units_differ[0].value} -> {units_differ[1].value} (not compared)"
        if units_differ
        else None
    )
    common = {
        "key": line.key,
        "block": line.block,
        "item_code": line.item_code,
        "level": line.level,
        "location": line.location,
        "description": line.description,
        "baseline_quantity": old.quantity if old else None,
        "quantity": new.quantity if new else None,
        "baseline_status": old.status if old else None,
        "status": new.status if new else None,
        "ref": new.ref if new else None,
        "baseline_ref": old.ref if old else None,
    }
    if old is None:
        assert new is not None
        what = ["not in the baseline"] + ([unit_note] if unit_note else [])
        return LineChange(
            **common,
            change="added",
            difference=None if units_differ else new.quantity,
            what=what,
        )
    if new is None:
        what = ["no longer measured"] + ([unit_note] if unit_note else [])
        diff = None if (old.quantity is None or units_differ) else -old.quantity
        return LineChange(
            **common,
            change="removed",
            difference=diff,
            what=what,
            verification_lapsed=old.status == Status.VERIFIED,
        )
    what = [
        f"{label} {_show(getattr(old, field))} -> {_show(getattr(new, field))}"
        for field, label in _VALUES
        if getattr(old, field) != getattr(new, field)
    ]
    if old.description != new.description:
        what.append(f"description '{old.description}' -> '{new.description}'")
    if old.location != new.location and (old.location, new.location) != (
        old.description,
        new.description,
    ):
        what.append(f"location '{old.location}' -> '{new.location}'")
    if old.sources != new.sources:
        what.append(f"from {', '.join(new.sources) or '-'} (was {', '.join(old.sources) or '-'})")
    if unit_note:
        what.append(unit_note)
    difference = None
    if not units_differ and old.quantity is not None and new.quantity is not None:
        difference = new.quantity - old.quantity
    if what:
        lapsed = old.status == Status.VERIFIED and new.status != Status.VERIFIED
        return LineChange(
            **common,
            change="changed",
            difference=difference,
            what=what,
            verification_lapsed=lapsed,
        )
    if old.status != new.status:
        return LineChange(
            **common,
            change="status",
            difference=difference,
            what=[f"status {old.status.value} -> {new.status.value}"],
        )
    return None


def _item_changes(
    baseline: Baseline, now: Baseline, changes: list[LineChange], issues: list[Issue]
) -> list[ItemChange]:
    before = {(item.block, item.code): item for item in baseline.items}
    after = {(item.block, item.code): item for item in now.items}
    order = list(after) + [key for key in before if key not in after]
    by_item: dict[tuple[str | None, str], list[LineChange]] = {}
    for change in changes:
        by_item.setdefault((change.block, change.item_code), []).append(change)
    out: list[ItemChange] = []
    for key in order:
        old, new = before.get(key), after.get(key)
        item = new or old
        assert item is not None
        lines = by_item.get(key, [])
        known = [c.difference for c in lines if c.difference is not None]
        line_status = Status.CALCULATED
        if len(known) < len(lines):
            line_status = Status.MISSING_INFO
        difference: Decimal | None
        if old is None:
            change, difference = "added", new.total if new else None
        elif new is None:
            change, difference = "removed", None if old.total is None else -old.total
        elif old.unit != new.unit:
            change, difference = "changed", None
            where = f" in block {item.block}" if item.block else ""
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BASELINE_UNIT_DIFFERS",
                    message=f"Item {item.code}{where} was in {old.unit.value} in the baseline "
                    f"and is in {new.unit.value} now: its totals are not compared.",
                    entities=[item.code],
                )
            )
        else:
            both = old.total is not None and new.total is not None
            difference = new.total - old.total if both else None
            change = "changed" if new.total != old.total else "unchanged"
        same_status = old is not None and new is not None and old.status == new.status
        if change == "unchanged" and not lines and same_status:
            continue  # nothing to say of it
        out.append(
            ItemChange(
                block=item.block,
                code=item.code,
                description=item.description,
                unit=item.unit,
                change=change,
                baseline_total=old.total if old else None,
                total=new.total if new else None,
                difference=difference,
                line_difference=sum(known, _ZERO) if lines else None,
                line_difference_status=line_status,
                baseline_status=old.status if old else None,
                status=new.status if new else None,
                lines_changed=len(lines),
                verifications_lapsed=sum(c.verification_lapsed for c in lines),
            )
        )
    return out


def _context_issues(baseline: Baseline, now: Baseline) -> list[Issue]:
    issues: list[Issue] = []
    for block in now.blocks:
        if block not in baseline.blocks:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="BASELINE_BLOCK_ADDED",
                    message=f"Block {block} is not in baseline '{baseline.label}': all its "
                    "lines are added.",
                    entities=[block],
                )
            )
    for block in baseline.blocks:
        if block not in now.blocks:
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="BASELINE_BLOCK_REMOVED",
                    message=f"Block {block} of baseline '{baseline.label}' is no longer in the "
                    "estimate: all its lines are removed.",
                    entities=[block],
                )
            )
    differ = sorted(
        block
        for block in set(baseline.rulesets) & set(now.rulesets)
        if baseline.rulesets[block] != now.rulesets[block]
    )
    if differ:
        shown = ", ".join(
            f"{'block ' + b + ': ' if b else ''}{baseline.rulesets[b]} then, {now.rulesets[b]} now"
            for b in differ
        )
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="BASELINE_RULESET_DIFFERS",
                message=f"Measured by another rule set than baseline '{baseline.label}' ({shown}): "
                "some changes may come from the rules, not the drawings or the model.",
                entities=[b for b in differ if b],
            )
        )
    if baseline.engine_version != now.engine_version:
        issues.append(
            Issue(
                severity=Severity.INFO,
                code="BASELINE_ENGINE_DIFFERS",
                message=f"Baseline '{baseline.label}' was measured by BuildMetric "
                f"{baseline.engine_version}; now {now.engine_version}.",
            )
        )
    return issues
