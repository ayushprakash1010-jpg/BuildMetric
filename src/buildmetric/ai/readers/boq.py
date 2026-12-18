"""What measures each BOQ item that has no calculator yet. Item numbers, units and descriptions
are sent; never a quantity, a rate or an amount."""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import Project, Read, remembered
from buildmetric.ai.tasks import BATCH, suggest_boq_mapping


def _open_items(project: Project) -> list[dict[str, Any]]:
    """Items without a calculator, but those the consultant memory proposes one for."""
    known = remembered(project, "boq")
    return [
        {k: i.get(k) for k in ("code", "unit", "description")}
        for i in project.model().get("boq_items") or []
        if i.get("code")
        and i.get("description")
        and not i.get("calculator")
        and str(i["code"]) not in known
    ]


def steps(project: Project) -> list[Step]:
    items = _open_items(project)
    if not items:
        return []
    known = len(remembered(project, "boq"))
    return [
        Step(
            id="boq",
            kind="boq",
            title=f"BOQ items without a calculator ({len(items)})"
            + (f"; {known} more proposed by the consultant memory, not asked" if known else ""),
            questions=-(-len(items) // BATCH),
            sends="their item numbers, units and descriptions (no quantities, rates or amounts)",
        )
    ]


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    items = _open_items(project)
    out = Read()
    if not items:
        out.message = "Every BOQ item has a calculator now."
        return out
    waiting = {str(i["code"]): i for i in items}
    elsewhere = []
    for s in suggest_boq_mapping(gateway, items):
        item = waiting.pop(s.code)
        description = str(item["description"])
        found = checks.check_item(s.calculator, description, item.get("unit"))
        if s.calculator is None:
            if not found.against:
                elsewhere.append(s.code)
                continue
            out.proposals.append(
                Proposal(
                    kind="advice",
                    text=f"Item {s.code}: the AI says BuildMetric does not measure it.",
                    verdict="conflict",
                    reasons=[*found.against, *([s.reason] if s.reason else [])],
                    targets=[s.code],
                )
            )
            continue
        found.against += s.notes
        verdict, reasons = checks.settle(found)
        parts = [f"finish {s.finish}" if s.finish else None, s.material, *(s.kinds or [])]
        parts += [f"{t} mm" for t in s.thickness_mm or []]
        detail = ", ".join(p for p in parts if p)
        value = s.model_dump(
            include={"code", "calculator", "finish", "material", "thickness_mm", "kinds"}
        )
        out.proposals.append(
            Proposal(
                kind="boq_item",
                text=f"Item {s.code}: {s.calculator}" + (f" ({detail})" if detail else ""),
                value={**value, "description": description},
                verdict=verdict,
                reasons=list(dict.fromkeys([*reasons, *([s.reason] if s.reason else [])])),
                targets=[s.code],
            )
        )
    if elsewhere:
        out.proposals.append(
            Proposal(
                kind="advice",
                text=f"Not measured by BuildMetric, says the AI: item(s) {', '.join(elsewhere)}.",
                reasons=["Measure them with extra lines, or take them off the BOQ tab."],
                targets=elsewhere,
            )
        )
    out.unread = [f"Item {code}: the AI gave no answer." for code in waiting]
    return out
