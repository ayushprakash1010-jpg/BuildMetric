"""What a workbook says about itself before it is issued, counted from the takeoff alone: its
lines with a quantity not verified by a reviewer, those needing review or missing information,
its errors and its rule sets. A workbook with any of them open is a DRAFT, in its printed page
header and at the top of its Summary. Code never calls a workbook verified or ready to issue:
without a draft mark the Summary states the facts (how many lines a reviewer verified, and who
confirmed the rule set) and nothing more.

The app's check before issue (``app/checker.py``) knows more than a workbook can (drawings not
applied, proposals undecided); this counts only what the workbook's own figures carry.
"""

from __future__ import annotations

from dataclasses import dataclass

from buildmetric.model.enums import Severity, Status
from buildmetric.model.results import EstimateResult, ItemResult, TakeoffResult
from buildmetric.rules.ruleset import RuleSet

#: Lines that have no quantity of their own and are left out of their item's total.
_MISSING = (Status.MISSING_INFO, Status.UNSUPPORTED)
#: XlsxWriter's limit on a header's text, control codes included.
_HEADER_MAX = 255
_HEADER_CODES = '&C&"-,Bold"'


@dataclass(frozen=True)
class Readiness:
    lines: int
    #: Lines with a quantity (MISSING_INFO and UNSUPPORTED lines have none).
    measured: int
    #: Lines with a quantity that a reviewer verified (``Status.VERIFIED``, set only by
    #: ``app/review.py`` from a person's verification).
    verified: int
    review: int
    #: Lines without a quantity, but for those that only say their item is not measured yet.
    missing: int
    #: BOQ items nobody has said yet how to measure (``calculator: not_measured``).
    unmeasured: int
    errors: int
    #: Priced items of an estimate with an open point of their own (an agreement row's review
    #: note not cleared, its agreement figures not settled); 0 for a project.
    priced: int
    #: Each rule set once, in order: (ref, status, confirmed by, confirmed on).
    rules: tuple[tuple[str, str, str | None, str | None], ...]

    @property
    def unverified(self) -> int:
        return self.measured - self.verified

    @property
    def unconfirmed(self) -> tuple[tuple[str, str, str | None, str | None], ...]:
        return tuple(r for r in self.rules if r[1] != "CONFIRMED")

    @property
    def draft(self) -> bool:
        return bool(
            self.measured == 0
            or self.unverified
            or self.review
            or self.missing
            or self.unmeasured
            or self.errors
            or self.priced
            or self.unconfirmed
        )

    def open_points(self, *, short: bool = False) -> list[str]:
        """What keeps the workbook a draft, most important first."""
        points = []
        if self.measured == 0:
            points.append("no line has a quantity")
        elif self.unverified:
            points.append(f"{self.unverified} of {self.measured} line(s) not verified")
        if self.unmeasured:
            points.append(f"{self.unmeasured} BOQ item(s) not measured")
        if self.missing:
            points.append(f"{self.missing} line(s) missing information")
        if self.review:
            points.append(f"{self.review} line(s) need review")
        if self.errors:
            points.append(f"{self.errors} error(s)")
        if self.priced:
            points.append(f"{self.priced} priced item(s) to settle")
        if len(self.rules) == 1 and self.unconfirmed:
            ref, status, _, _ = self.rules[0]
            points.append(f"rule set {status}" if short else f"rule set {ref} {status}")
        elif self.unconfirmed:
            points.append(f"{len(self.unconfirmed)} of {len(self.rules)} rule sets not confirmed")
        return points

    def header(self) -> str | None:
        """The page header of every sheet of a draft (XlsxWriter's codes, centred and bold);
        None when the workbook is not a draft."""
        if not self.draft:
            return None
        # Counts and statuses only (no name), so it stays well within Excel's limit; "&" would
        # be a header code, and is written "&&".
        text = "DRAFT: " + " · ".join(self.open_points(short=True))
        return (_HEADER_CODES + text.replace("&", "&&"))[:_HEADER_MAX]

    def summary(self) -> str:
        """The Summary's readiness line."""
        if self.draft:
            return "DRAFT, not ready to issue: " + " · ".join(self.open_points())
        rules = " · ".join(
            f"rule set {ref} CONFIRMED by {by} on {on}" for ref, _, by, on in self.rules
        )
        return (
            f"{self.verified} of {self.measured} line(s) verified by a reviewer · {rules} · "
            "no line needs review or misses information · no error"
        )

    def to_do(self) -> str | None:
        """What is left to do before issue (None when the workbook is not a draft)."""
        if not self.draft:
            return None
        steps = []
        if self.unmeasured:
            steps.append("measure every BOQ item")
        if self.missing or self.measured == 0:
            steps.append("complete the missing information")
        if self.review:
            steps.append("settle the lines needing review")
        if self.errors:
            steps.append("fix the errors (Review sheet)")
        if self.priced:
            steps.append("settle the priced items")
        if self.unverified:
            steps.append("have a reviewer verify every line")
        if self.unconfirmed:
            steps.append("have the engineer-in-charge confirm the rule set")
        return "Before issue: " + ", ".join(steps) + "; then export again."


def _rule(rules: RuleSet) -> tuple[str, str, str | None, str | None]:
    on = rules.confirmed_on.isoformat() if rules.confirmed_on else None
    return (rules.ref, str(rules.status), rules.confirmed_by, on)


def _count(items: list[ItemResult], errors: int, priced: int, rules: list[RuleSet]) -> Readiness:
    lines = [line for item in items for line in item.lines]
    measured = [ln for ln in lines if ln.quantity is not None]
    pending = sum(1 for item in items if item.item.calculator == "not_measured")
    return Readiness(
        lines=len(lines),
        measured=len(measured),
        verified=sum(1 for ln in measured if ln.status == Status.VERIFIED),
        review=sum(1 for ln in lines if ln.status == Status.NEEDS_REVIEW),
        missing=sum(1 for ln in lines if ln.status in _MISSING) - pending,
        unmeasured=pending,
        errors=errors,
        priced=priced,
        rules=tuple(dict.fromkeys(_rule(r) for r in rules)),
    )


def takeoff_readiness(result: TakeoffResult) -> Readiness:
    errors = sum(1 for issue in result.issues if issue.severity == Severity.ERROR)
    return _count(result.items, errors, 0, [result.ruleset])


def estimate_readiness(result: EstimateResult) -> Readiness:
    items = [item for block in result.blocks for item in block.result.items]
    errors = sum(1 for _, issue in result.all_issues() if issue.severity == Severity.ERROR)
    priced = 0
    if result.amounts is not None:
        amounts = result.amounts
        rows = [
            *(amounts.agreement.lines if amounts.agreement else []),
            *(amounts.extra.lines if amounts.extra else []),
        ]
        # A row's own open points: its review note, its agreement figures. What it measures is
        # counted with the lines, and a missing rate or unit is an ERROR issue already.
        settled = (None, Status.CALCULATED, Status.VERIFIED)
        priced = sum(1 for row in rows if row.review_note or row.agreement_status not in settled)
    return _count(items, errors, priced, [block.result.ruleset for block in result.blocks])
