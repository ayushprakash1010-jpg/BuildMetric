"""Human review of measurement lines.

A reviewer checks a line against the drawing and marks it verified. The decision is stored with
a fingerprint of everything the line says (location, Nos, L, B, H, quantity, sources); when any
input changes, the line computes differently, the fingerprint no longer matches and the line is
no longer shown as verified. The notes the line had are kept with the decision: a doubt that comes
later (a review note on what the line was measured from) changes no quantity and no fingerprint,
but nobody has looked at it, so the verification does not cover the line until it is checked again.
This module is the only place a VERIFIED status is applied, and only from a stored human decision:
no code decides that a line is right.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from buildmetric.model.enums import LineForm, Status, worst_status
from buildmetric.model.results import BlockResult, MeasurementLine, TakeoffResult

#: Lines in these statuses can be verified; lines without a quantity cannot.
VERIFIABLE = frozenset({Status.CALCULATED, Status.NEEDS_REVIEW})


def fingerprint(line: MeasurementLine) -> str:
    content = [
        line.item_code,
        line.level,
        line.location,
        line.description,
        str(line.nos),
        str(line.length_m),
        str(line.breadth_m),
        str(line.height_m),
        str(line.quantity),
        sorted(line.sources),
    ]
    # What else a line can say (M5); added only when it says it, so the fingerprints of lines
    # verified before these existed stay as they were.
    if line.form != LineForm.PRODUCT:
        content.append(line.form.value)
    if line.frustum is not None:
        content.append(line.frustum.model_dump(mode="json"))
    if line.slant is not None:
        content.append(line.slant.model_dump(mode="json"))
    if line.derived_from is not None:
        content.append(line.derived_from.model_dump(mode="json"))
    return hashlib.sha256(json.dumps(content).encode("utf-8")).hexdigest()[:24]


def apply_review(result: TakeoffResult, review: dict[str, Any]) -> tuple[TakeoffResult, int]:
    """Marks the lines a human verified. Returns the result and the number of verifications
    that no longer hold: no line matches them (their inputs changed since), or the line has a
    doubt that was not there when it was checked. Such a line says so in its notes."""
    verified: dict[str, Any] = review.get("verified", {})
    matched: set[str] = set()
    doubted: set[str] = set()
    for item in result.items:
        for line in item.lines:
            mark = fingerprint(line)
            if mark in verified and line.status in VERIFIABLE and line.quantity is not None:
                if _new_doubt(line, verified[mark]):
                    line.notes = [*line.notes, _checked_before(verified[mark])]
                    doubted.add(mark)
                    continue
                # The one place VERIFIED is applied: a human recorded this exact line.
                line.status = Status.VERIFIED
                matched.add(mark)
        if item.lines:
            item.status = worst_status(ln.status for ln in item.lines)
    return result, len((set(verified) - matched) | doubted)


def _new_doubt(line: MeasurementLine, seen: dict[str, Any]) -> bool:
    """Whether the line needs review for something the person who verified it was not shown. A
    verification stored before notes were kept with it does not say what was seen: it covers a
    line without doubts only."""
    if line.status != Status.NEEDS_REVIEW:
        return False
    if seen.get("status") != Status.NEEDS_REVIEW.value:
        return True
    return not set(line.notes) <= set(seen.get("notes") or [])


def _checked_before(seen: dict[str, Any]) -> str:
    when = str(seen.get("time") or "")[:10] or "earlier"
    without = "before it had all these notes"
    if "notes" not in seen:
        without = "with no record of the notes it had then"
    return f"Verified {when}, {without}: check the line again."


def apply_block_reviews(
    blocks: list[BlockResult], reviews: dict[str, dict[str, Any]]
) -> list[BlockResult]:
    """Each block of an estimate with its project's stored review applied (``apply_review``;
    ``reviews``: block id -> that review), and the number of its verifications that lapsed.
    The estimate is then combined from these, so its statuses are the reviewed ones."""
    reviewed = []
    for block in blocks:
        result, lapsed = apply_review(block.result, reviews.get(block.id, {}))
        reviewed.append(block.model_copy(update={"result": result, "verifications_lapsed": lapsed}))
    return reviewed


def record(
    review: dict[str, Any],
    lines: list[MeasurementLine],
    *,
    verified: bool,
    note: str = "",
    by: str | None = None,
) -> list[str]:
    """Adds or removes human verifications (``by``: the login of the person, when signed in;
    the fingerprint does not include it), each with the status and the notes the line had.
    Returns what was done, for the audit log."""
    store = review.setdefault("verified", {})
    done = []
    shown: dict[str, list[MeasurementLine]] = {}  # lines that say the same share one entry
    for line in lines:
        shown.setdefault(fingerprint(line), []).append(line)
    for line in lines:
        mark = fingerprint(line)
        label = f"{line.item_code} {line.level} {line.description or line.location}"
        if verified:
            if line.status not in VERIFIABLE or line.quantity is None:
                continue
            store[mark] = {
                "time": datetime.now(UTC).replace(microsecond=0).isoformat(),
                "line": label,
                "quantity": str(line.quantity),
                "note": note,
                "status": worst_status(ln.status for ln in shown[mark]).value,
                "notes": list(dict.fromkeys(n for ln in shown[mark] for n in ln.notes)),
            }
            if by is not None:
                store[mark]["by"] = by
            done.append(f"verified {label} = {line.quantity}")
        elif store.pop(mark, None) is not None:
            done.append(f"unverified {label}")
    return done
