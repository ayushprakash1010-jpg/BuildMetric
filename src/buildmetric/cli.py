"""Command line interface.

buildmetric takeoff MODEL.yaml -o OUT.xlsx [--rules RULES] [--json OUT.json] [--strict]
buildmetric check MODEL.yaml [--rules RULES]
buildmetric rules
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from buildmetric import __version__
from buildmetric.excel import write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.enums import Severity, Status
from buildmetric.model.results import TakeoffResult
from buildmetric.rules import list_presets, load_ruleset
from buildmetric.takeoff import run_takeoff

EXIT_OK, EXIT_INPUT_ERROR, EXIT_STRICT = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    _tolerant_console()
    parser = argparse.ArgumentParser(
        prog="buildmetric", description="Deterministic quantity takeoff to measurement sheets."
    )
    parser.add_argument("--version", action="version", version=f"buildmetric {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    take = sub.add_parser("takeoff", help="compute quantities and write the Excel workbook")
    take.add_argument("model", type=Path, help="building model YAML")
    take.add_argument("-o", "--output", type=Path, required=True, help="output .xlsx path")
    take.add_argument("--rules", help="rule-set preset name or YAML path (overrides the model)")
    take.add_argument("--json", type=Path, help="also write the full result as JSON")
    take.add_argument(
        "--strict",
        action="store_true",
        help="exit with code 2 if any line has missing information or any ERROR issue exists",
    )

    check = sub.add_parser("check", help="validate a model and print totals and issues")
    check.add_argument("model", type=Path)
    check.add_argument("--rules")

    sub.add_parser("rules", help="list packaged rule-set presets")

    args = parser.parse_args(argv)
    if args.command == "rules":
        for name in list_presets():
            print(name)
        return EXIT_OK

    try:
        model, sha256 = load_model(args.model)
        rules = load_ruleset(args.rules or model.ruleset)
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValidationError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = run_takeoff(model, rules, input_sha256=sha256)
    _print_report(result)

    if args.command == "takeoff":
        write_workbook(result, args.output)
        print(f"\nWrote {args.output}")
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
            print(f"Wrote {args.json}")
        if args.strict and _has_blocking_problems(result):
            print("strict: missing information or errors present", file=sys.stderr)
            return EXIT_STRICT
    return EXIT_OK


def _tolerant_console() -> None:
    # Redirected output on Windows uses a legacy code page: print "?" for a character it lacks
    # (e.g. "₹" in a description) instead of crashing. Files are always written as UTF-8.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def _has_blocking_problems(result: TakeoffResult) -> bool:
    missing = any(ln.status == Status.MISSING_INFO for ln in result.all_lines())
    errors = any(issue.severity == Severity.ERROR for issue in result.issues)
    return missing or errors


def _print_report(result: TakeoffResult) -> None:
    print(f"BuildMetric {result.engine_version} - {result.model.project.name_of_work}")
    print(f"Rule set: {result.ruleset.ref} ({result.ruleset.status})\n")
    print(f"{'BOQ':<8}{'Unit':<6}{'Quantity':>14}  {'Status':<14}Description")
    for item_result in result.items:
        item = item_result.item
        description = (
            item.description if len(item.description) <= 50 else item.description[:47] + "..."
        )
        print(
            f"{item.code:<8}{item.unit.value:<6}{item_result.total:>14}  "
            f"{item_result.status.value:<14}{description}"
        )
    counts = {s: sum(1 for i in result.issues if i.severity == s) for s in Severity}
    print(
        f"\nIssues: {counts[Severity.ERROR]} error(s), {counts[Severity.WARNING]} warning(s), "
        f"{counts[Severity.INFO]} info"
    )
    for issue in result.issues:
        if issue.severity != Severity.INFO:
            print(f"  {issue.severity.value:<8}{issue.code}: {issue.message}")


if __name__ == "__main__":
    raise SystemExit(main())
