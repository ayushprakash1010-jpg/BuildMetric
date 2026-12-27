"""An estimate of several blocks: each block measured on its own (``run_takeoff``), then each BOQ
item's block totals added up by code, in Decimal.

A block's item total is rounded as its rule set says; the estimate adds up those rounded
totals (as a measurement workbook's abstract adds up the blocks' sheets) and rounds nothing
again. The blocks can be added up only if they measure by the same rules and each item in the
same unit: otherwise the estimate says so (an ERROR issue) and its totals need review. A priced
estimate (agreement items or extra items) then has its amounts worked out (``amounts.py``).
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric import __version__
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import Severity, Status, worst_status
from buildmetric.model.estimate import Estimate
from buildmetric.model.results import (
    BlockResult,
    EstimateItem,
    EstimateResult,
    Issue,
    ItemResult,
)
from buildmetric.rules.ruleset import RuleSet
from buildmetric.takeoff.amounts import price_estimate
from buildmetric.takeoff.consumption import consume_estimate
from buildmetric.takeoff.deviation import deviate_estimate
from buildmetric.takeoff.engine import run_takeoff
from buildmetric.takeoff.running_bill import running_bill

#: Block id -> the block's building model, its rule set and the model file's SHA-256.
BlockInputs = dict[str, tuple[ProjectModel, RuleSet, str | None]]


def run_estimate(
    estimate: Estimate, inputs: BlockInputs, *, input_sha256: str | None = None
) -> EstimateResult:
    missing = [b.id for b in estimate.blocks if b.id not in inputs]
    if missing:
        raise ValueError(f"no building model given for block(s) {', '.join(missing)}")
    blocks = []
    for block in estimate.blocks:
        model, rules, sha256 = inputs[block.id]
        result = run_takeoff(model, rules, input_sha256=sha256)
        blocks.append(BlockResult(id=block.id, name=block.name, result=result))
    return combine_blocks(estimate, blocks, input_sha256=input_sha256)


def combine_blocks(
    estimate: Estimate, blocks: list[BlockResult], *, input_sha256: str | None = None
) -> EstimateResult:
    """The estimate of blocks already measured, one ``BlockResult`` per block of ``estimate``,
    in its order. The app measures each block itself and applies the block's stored human
    review to it first, so the estimate's statuses are the reviewed ones."""
    given = [b.id for b in blocks]
    wanted = [b.id for b in estimate.blocks]
    if given != wanted:
        raise ValueError(f"the blocks measured ({given}) are not the estimate's ({wanted})")
    rule_issues = _rule_set_issues(blocks)
    issues = list(rule_issues)
    items = _items(blocks, issues, rules_differ=bool(rule_issues))
    amounts = None
    deviation = bill = None
    consumption = None
    if estimate.priced:
        amounts, amount_issues = price_estimate(estimate, blocks, items)
        issues += amount_issues
        if estimate.has_deviation:
            deviation, deviation_issues = deviate_estimate(estimate, amounts)
            issues += deviation_issues
        bill, bill_issues = running_bill(estimate, amounts)
        issues += bill_issues
    if estimate.has_consumption:
        consumption, cons_issues = consume_estimate(estimate, blocks, items)
        issues += cons_issues
    return EstimateResult(
        engine_version=__version__,
        estimate=estimate,
        blocks=blocks,
        items=items,
        issues=issues,
        input_sha256=input_sha256,
        amounts=amounts,
        deviation=deviation,
        running_bill=bill,
        consumption=consumption,
    )


def rule_set_groups(blocks: list[BlockResult]) -> list[tuple[RuleSet, list[str]]]:
    """The blocks grouped by the measurement rules they use (``RuleSet.same_rules``: the same
    conventions and citations, whatever the rule set's name, status or confirmation; the amount
    rules aside, which ``amounts.py`` compares)."""
    groups: list[tuple[RuleSet, list[str]]] = []
    for block in blocks:
        rules = block.result.ruleset
        for first, ids in groups:
            if first.same_rules(rules, amounts=False):
                ids.append(block.id)
                break
        else:
            groups.append((rules, [block.id]))
    return groups


def _rule_set_issues(blocks: list[BlockResult]) -> list[Issue]:
    groups = rule_set_groups(blocks)
    if len(groups) < 2:
        return []
    described = "; ".join(f"{', '.join(ids)}: {rules.ref}" for rules, ids in groups)
    return [
        Issue(
            severity=Severity.ERROR,
            code="BLOCK_RULESETS_DIFFER",
            message=f"The blocks are measured by different rules ({described}). Their "
            "quantities do not add up to one estimate: measure every block by the same rule "
            "set. Every estimate total needs review until they do.",
            entities=[block.id for block in blocks],
        )
    ]


def _items(
    blocks: list[BlockResult], issues: list[Issue], rules_differ: bool
) -> list[EstimateItem]:
    by_code: dict[str, list[tuple[str, ItemResult]]] = {}
    for block in blocks:
        for item_result in block.result.items:
            by_code.setdefault(item_result.item.code, []).append((block.id, item_result))

    items: list[EstimateItem] = []
    for code, entries in by_code.items():
        first = entries[0][1].item
        status = worst_status(r.status for _, r in entries)
        known = [r.total for _, r in entries if r.total is not None]
        total: Decimal | None = sum(known, Decimal(0)) if known else None
        units = list(dict.fromkeys(r.item.unit for _, r in entries))
        if len(units) > 1:
            measured = ", ".join(f"{r.item.unit.value} in {bid}" for bid, r in entries)
            issues.append(
                Issue(
                    severity=Severity.ERROR,
                    code="BLOCK_ITEM_UNIT_DIFFERS",
                    message=f"BOQ item {code} is measured {measured}: quantities in different "
                    "units cannot be added up, so the item has no estimate total. Measure it in "
                    "one unit in every block.",
                    entities=[code],
                )
            )
            total = None
        others = [
            bid for bid, r in entries[1:] if _words(r.item.description) != _words(first.description)
        ]
        if others:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="BLOCK_ITEM_DESCRIPTION_DIFFERS",
                    message=f"BOQ item {code} is described otherwise in {', '.join(others)} than "
                    f"in {entries[0][0]}: check that the blocks mean the same item (the estimate "
                    "shows the first block's description).",
                    entities=[code],
                )
            )
        if len(units) > 1 or rules_differ:
            status = worst_status([status, Status.NEEDS_REVIEW])
        items.append(
            EstimateItem(
                code=code,
                description=first.description,
                unit=first.unit,
                block_totals={bid: r.total for bid, r in entries},
                total=total,
                status=status,
            )
        )
    return items


def _words(text: str) -> str:
    """A description compared word by word (spacing and line breaks aside)."""
    return " ".join(text.split())
