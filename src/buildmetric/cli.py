"""Command line interface.

buildmetric takeoff MODEL.yaml -o OUT.xlsx [--rules RULES] [--json OUT.json] [--strict]
                    [--baseline BASELINE.json] [--profile PROFILE]
buildmetric check MODEL.yaml|ESTIMATE.yaml [--rules RULES]
buildmetric estimate ESTIMATE.yaml -o OUT.xlsx [--rules RULES] [--json OUT.json] [--strict]
                    [--baseline BASELINE.json] [--profile PROFILE]
buildmetric baseline MODEL.yaml|ESTIMATE.yaml -o BASELINE.json --label LABEL [--note TEXT]
                    [--rules RULES]
buildmetric rules
buildmetric profiles
buildmetric extract DRAWING.pdf|.dxf|.dwg|.png|.jpg [--page N] [--json OUT.json] [--draft OUT.yaml]
                    [--level GF] [--scale 1:100] [--dimension-scale] [--structural | --elevation]
                    [--no-bars]
buildmetric compare MODEL.yaml|RESULT.json REFERENCE.xlsx|.csv [--sheet NAME] [--tolerance 0.5]
                    [--csv OUT.csv] [--report OUT.md] [--rules RULES] [--floor GF [--level ID]]
buildmetric serve [--data DIR] [--store local|hosted] [--host 127.0.0.1] [--port 8765] [--auth]
                  [--allowed-host NAME ...] [--no-browser]
buildmetric user add LOGIN --role owner|estimator|reviewer [--name NAME] [--password-stdin]
buildmetric user list | passwd LOGIN | role LOGIN ROLE | disable LOGIN | enable LOGIN
buildmetric user grant|revoke LOGIN (--project ID | --estimate ID)
                  (every user command takes --data DIR and --store local|hosted)
buildmetric storage init [--app-role ROLE] [--create-bucket]
buildmetric storage check
buildmetric storage migrate [--data DIR] [--yes] [--resume] [--manifest FILE]
buildmetric storage export --to DIR [--resume] [--manifest FILE]
buildmetric storage backup -o BACKUP.zip [--data DIR] [--store local|hosted] [--project ID]
buildmetric storage restore BACKUP.zip [--data DIR] [--store local|hosted] [--resume]
buildmetric storage upgrade-schemas [--data DIR] [--store local|hosted] [--dry-run]
buildmetric doctor [--data DIR] [--store local|hosted] [--json]
                  (the hosted stores: BUILDMETRIC_DATABASE_URL, BUILDMETRIC_S3_*; USER_GUIDE.md)
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import ValidationError

from buildmetric import __version__, yamlio
from buildmetric.excel import (
    list_profiles,
    load_profile,
    write_estimate_workbook,
    write_workbook,
)
from buildmetric.inputs import is_estimate_file, load_estimate, load_model
from buildmetric.model.changes import Baseline, TakeoffChanges
from buildmetric.model.enums import Severity, Status
from buildmetric.model.results import (
    EstimateAmounts,
    EstimateConsumption,
    EstimateDeviation,
    EstimateResult,
    RunningBill,
    TakeoffResult,
)
from buildmetric.rules import list_presets, load_ruleset
from buildmetric.takeoff import run_estimate, run_takeoff
from buildmetric.takeoff.changes import compare as changes_since
from buildmetric.takeoff.changes import freeze

if TYPE_CHECKING:  # the drawing package loads the PDF library: only when reading
    from buildmetric.app.hosted import HostedConfig
    from buildmetric.app.store import Store
    from buildmetric.drawing.models import DrawingExtraction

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
    take.add_argument(
        "--baseline", type=Path, help="a baseline (JSON): write the Changes sheet against it"
    )
    take.add_argument("--profile", help="workbook template profile name or YAML path")

    check = sub.add_parser(
        "check", help="validate a model (or an estimate) and print totals and issues"
    )
    check.add_argument("model", type=Path)
    check.add_argument("--rules")

    estimate = sub.add_parser(
        "estimate",
        help="measure every block of an estimate and write one workbook of all blocks",
    )
    estimate.add_argument(
        "estimate", type=Path, help="estimate YAML: its blocks and their building model files"
    )
    estimate.add_argument("-o", "--output", type=Path, required=True, help="output .xlsx path")
    estimate.add_argument(
        "--rules", help="rule-set preset name or YAML path for every block (overrides the models)"
    )
    estimate.add_argument("--json", type=Path, help="also write the full result as JSON")
    estimate.add_argument(
        "--strict",
        action="store_true",
        help="exit with code 2 if any line has missing information or any ERROR issue exists",
    )
    estimate.add_argument(
        "--baseline", type=Path, help="a baseline (JSON): write the Changes sheet against it"
    )
    estimate.add_argument("--profile", help="workbook template profile name or YAML path")

    baseline = sub.add_parser(
        "baseline",
        help="freeze the takeoff of a model (or an estimate) as a baseline to compare with later",
    )
    baseline.add_argument("model", type=Path, help="building model or estimate YAML")
    baseline.add_argument(
        "-o", "--output", type=Path, required=True, help="the baseline (.json), a new file"
    )
    baseline.add_argument("--label", required=True, help='what it is, e.g. "Tender drawings"')
    baseline.add_argument("--note", help="a remark kept with it")
    baseline.add_argument("--rules", help="rule-set preset name or YAML path")

    sub.add_parser("rules", help="list packaged rule-set presets")
    sub.add_parser("profiles", help="list packaged workbook template profiles")

    extract = sub.add_parser(
        "extract", help="read a drawing (PDF or DXF): schedule, tags, rooms, walls and scale"
    )
    extract.add_argument(
        "drawing",
        type=Path,
        help="vector/scanned PDF, DXF, DWG (with external converter), or PNG/JPEG/TIFF scan",
    )
    extract.add_argument("--page", type=int, default=1, help="page number (default 1)")
    extract.add_argument("--json", type=Path, help="write everything found as JSON")
    extract.add_argument("--draft", type=Path, help="write a draft building model (YAML)")
    extract.add_argument("--level", default="GF", help="level id for the draft (default GF)")
    extract.add_argument(
        "--scale", help="the drawing scale, when the one read is wrong: 1:100 (or 100)"
    )
    extract.add_argument(
        "--dimension-scale",
        action="store_true",
        help="DXF: take the scale from the dimension text, not the units the DXF states",
    )
    kind_group = extract.add_mutually_exclusive_group()
    kind_group.add_argument(
        "--structural",
        action="store_true",
        help="read a structural drawing: footing and column schedules, footings and columns",
    )
    kind_group.add_argument(
        "--elevation",
        action="store_true",
        help="read an elevation drawing: proposed wall heights, horizontal steps and gable peaks",
    )
    extract.add_argument(
        "--no-bars",
        action="store_true",
        help="structural: do not draft bar groups from the schedules' reinforcement",
    )

    compare = sub.add_parser(
        "compare", help="compare a takeoff with a reference abstract, item by item"
    )
    compare.add_argument("result", type=Path, help="model YAML, or a takeoff --json result")
    compare.add_argument("reference", type=Path, help=".xlsx/.csv with Item no. and Quantity")
    compare.add_argument(
        "--tolerance", default="0.5", help="percent difference counted as a match (0.5)"
    )
    compare.add_argument(
        "--sheet", help="the reference sheet to read, when several have item quantities"
    )
    compare.add_argument("--csv", type=Path, help="also write the comparison as CSV")
    compare.add_argument(
        "--report",
        type=Path,
        help="also write a Markdown report: item totals, then line by line where the reference "
        "is a measurement sheet (keep reports of real projects in benchmarks/private/)",
    )
    compare.add_argument(
        "--rules", help="rule-set preset name or YAML path, for a model YAML (overrides the model)"
    )
    compare.add_argument(
        "--floor",
        choices=["GF", "FF", "SF", "TF"],
        help="compare one floor: read only the reference lines under that floor's sub-headings",
    )
    compare.add_argument(
        "--level", help="with --floor: the model level to compare (default: the floor, e.g. GF)"
    )

    def store_option(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument(
            "--store",
            choices=["local", "hosted"],
            help="where projects are kept: the data folder (local, the default) or PostgreSQL "
            "and a bucket (hosted; also BUILDMETRIC_STORE=hosted)",
        )

    serve = sub.add_parser("serve", help="start the local web app")
    serve.add_argument("--data", type=Path, default=Path("data"), help="project folder (./data)")
    store_option(serve)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument(
        "--port", type=int, default=None, help="port to listen on (default: PORT env, else 8765)"
    )
    serve.add_argument("--no-browser", action="store_true", help="do not open a browser")
    serve.add_argument(
        "--auth",
        action="store_true",
        help="require sign-in (also BUILDMETRIC_AUTH=required); accounts: 'buildmetric user'",
    )
    serve.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="NAME",
        help="a name people open the app at (also BUILDMETRIC_ALLOWED_HOSTS=a,b); needed with "
        "--host 0.0.0.0",
    )

    user = sub.add_parser("user", help="accounts for signing in to the web app")
    user_sub = user.add_subparsers(dest="user_command", required=True)

    def user_parser(name: str, text: str, *, login: bool = True) -> argparse.ArgumentParser:
        cmd = user_sub.add_parser(name, help=text)
        if login:
            cmd.add_argument("login")
        cmd.add_argument("--data", type=Path, default=Path("data"), help="project folder (./data)")
        store_option(cmd)
        return cmd

    add = user_parser("add", "add a user (asks for the password)")
    add.add_argument("--role", required=True, choices=["owner", "estimator", "reviewer"])
    add.add_argument("--name", help="the name shown in the app (default: the login)")
    add.add_argument(
        "--password-stdin", action="store_true", help="read the password from standard input"
    )
    user_parser("list", "list the users", login=False)
    passwd = user_parser("passwd", "set a user's password (signs them out everywhere)")
    passwd.add_argument(
        "--password-stdin", action="store_true", help="read the password from standard input"
    )
    role = user_parser("role", "change a user's role")
    role.add_argument("role", choices=["owner", "estimator", "reviewer"])
    user_parser("disable", "stop a user signing in (signs them out everywhere)")
    user_parser("enable", "let a disabled user sign in again")
    for name, text in (
        ("grant", "let a user open a project or an estimate"),
        ("revoke", "stop a user opening a project or an estimate"),
    ):
        access = user_parser(name, text)
        which = access.add_mutually_exclusive_group(required=True)
        which.add_argument("--project", metavar="ID")
        which.add_argument("--estimate", metavar="ID")

    storage = sub.add_parser(
        "storage", help="the hosted stores: PostgreSQL and an S3 bucket (USER_GUIDE.md)"
    )
    storage_sub = storage.add_subparsers(dest="storage_command", required=True)
    init = storage_sub.add_parser(
        "init", help="create the database schema, or bring it up to date, as its owner"
    )
    init.add_argument(
        "--app-role",
        metavar="ROLE",
        help="the role the app signs in as (BUILDMETRIC_DATABASE_URL's user), given only what "
        "the app needs; leave it out with one role",
    )
    init.add_argument(
        "--create-bucket", action="store_true", help="create the bucket too if it is not there"
    )
    storage_sub.add_parser("check", help="check the schema, its rules and the bucket, as the app")
    migrate = storage_sub.add_parser(
        "migrate",
        help="copy a data folder into the hosted stores: shows what it would copy, copies with "
        "--yes",
    )
    migrate.add_argument("--data", type=Path, default=Path("data"), help="data folder (./data)")
    migrate.add_argument(
        "--yes", action="store_true", help="copy it, drawings included, to the hosted stores"
    )
    export = storage_sub.add_parser("export", help="copy the hosted stores into a new data folder")
    export.add_argument("--to", type=Path, required=True, help="a new or empty folder")
    for cmd in (migrate, export):
        cmd.add_argument("--resume", action="store_true", help="go on with a copy that stopped")
        cmd.add_argument(
            "--manifest",
            type=Path,
            help="the copy's record: every object's key, size and SHA-256 (default: in the data "
            "folder, migrations/)",
        )
    backup_cmd = storage_sub.add_parser(
        "backup", help="save projects, estimates, drawings and accounts into one verified ZIP file"
    )
    backup_cmd.add_argument("-o", "--out", type=Path, required=True, help="output .zip archive")
    backup_cmd.add_argument("--data", type=Path, default=Path("data"), help="data folder (./data)")
    store_option(backup_cmd)
    backup_cmd.add_argument(
        "--project", action="append", metavar="ID", help="back up only this project id (repeatable)"
    )
    backup_cmd.add_argument(
        "--estimate",
        action="append",
        metavar="ID",
        help="back up only this estimate id and its block projects (repeatable)",
    )
    restore_cmd = storage_sub.add_parser(
        "restore", help="restore a verified ZIP backup into a data folder or hosted stores"
    )
    restore_cmd.add_argument(
        "archive", type=Path, help="backup .zip file written by storage backup"
    )
    restore_cmd.add_argument("--data", type=Path, default=Path("data"), help="data folder (./data)")
    store_option(restore_cmd)
    restore_cmd.add_argument(
        "--resume", action="store_true", help="continue a restore whose objects match"
    )
    restore_cmd.add_argument(
        "--no-schema-check",
        action="store_true",
        help="skip pre-checking model/estimate schema versions in the archive",
    )
    upgrade_cmd = storage_sub.add_parser(
        "upgrade-schemas",
        help="upgrade older project/estimate stored schemas cleanly after taking snapshots",
    )
    upgrade_cmd.add_argument("--data", type=Path, default=Path("data"), help="data folder (./data)")
    store_option(upgrade_cmd)
    upgrade_cmd.add_argument(
        "--dry-run", action="store_true", help="report what needs upgrading without modifying files"
    )

    doctor = sub.add_parser(
        "doctor",
        help="check environment, store health, stored schemas, optional tools and auth config",
    )
    doctor.add_argument("--data", type=Path, default=Path("data"), help="data folder (./data)")
    store_option(doctor)
    doctor.add_argument("--json", action="store_true", help="write machine-readable JSON")

    args = parser.parse_args(argv)
    if args.command == "rules":
        for name in list_presets():
            print(name)
        return EXIT_OK
    if args.command == "profiles":
        for name in list_profiles():
            print(name)
        return EXIT_OK
    if args.command == "extract":
        return _extract(args)
    if args.command == "serve":
        return _serve(args)
    if args.command == "user":
        return _user(args)
    if args.command == "storage":
        return _storage(args)
    if args.command == "doctor":
        return _doctor(args)
    if args.command == "compare":
        return _compare(args)
    if args.command == "estimate":
        return _estimate(args.estimate, args, write=True)
    if args.command == "baseline":
        return _baseline(args)
    if args.command == "check" and is_estimate_file(args.model):
        return _estimate(args.model, args, write=False)

    try:
        model, sha256 = load_model(args.model)
        rules = load_ruleset(args.rules or model.ruleset)
        profile = load_profile(args.profile) if args.command == "takeoff" else None
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValidationError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = run_takeoff(model, rules, input_sha256=sha256)
    _print_report(result)

    if args.command == "takeoff":
        changes = None
        if args.baseline:
            try:
                changes = changes_since(_read_baseline(args.baseline), result)
            except (OSError, ValidationError, ValueError) as exc:
                print(f"error: baseline {args.baseline}: {exc}", file=sys.stderr)
                return EXIT_INPUT_ERROR
            _print_changes(changes)
        write_workbook(result, args.output, changes=changes, profile=profile)
        print(f"\nWrote {args.output}")
        if profile is not None and not profile.is_default:
            print(f"Template profile: {profile.name} ({profile.id}: {profile.status})")
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
            print(f"Wrote {args.json}")
        if args.strict and _has_blocking_problems(result):
            print("strict: missing information or errors present", file=sys.stderr)
            return EXIT_STRICT
    return EXIT_OK


def _estimate(path: Path, args: argparse.Namespace, *, write: bool) -> int:
    try:
        estimate, sha256, blocks = load_estimate(path, args.rules)
        profile = load_profile(args.profile) if write else None
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValidationError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = run_estimate(estimate, blocks, input_sha256=sha256)
    _print_estimate_report(result)
    if not write:
        return EXIT_OK
    changes = None
    if args.baseline:
        try:
            changes = changes_since(_read_baseline(args.baseline), result)
        except (OSError, ValidationError, ValueError) as exc:
            print(f"error: baseline {args.baseline}: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        _print_changes(changes)
    write_estimate_workbook(result, args.output, changes=changes, profile=profile)
    print(f"\nWrote {args.output}")
    if profile is not None and not profile.is_default:
        print(f"Template profile: {profile.name} ({profile.id}: {profile.status})")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        print(f"Wrote {args.json}")
    blocking = any(_has_blocking_problems(b.result) for b in result.blocks) or any(
        issue.severity == Severity.ERROR for issue in result.issues
    )
    if args.strict and blocking:
        print("strict: missing information or errors present", file=sys.stderr)
        return EXIT_STRICT
    return EXIT_OK


def _baseline(args: argparse.Namespace) -> int:
    """Freezes the takeoff as it is: written once, never overwritten."""
    if args.output.exists():
        print(
            f"error: {args.output} exists: a baseline is never overwritten; choose a new file",
            file=sys.stderr,
        )
        return EXIT_INPUT_ERROR
    result: TakeoffResult | EstimateResult
    try:
        if is_estimate_file(args.model):
            estimate, sha256, blocks = load_estimate(args.model, args.rules)
            result = run_estimate(estimate, blocks, input_sha256=sha256)
        else:
            model, sha256 = load_model(args.model)
            result = run_takeoff(
                model, load_ruleset(args.rules or model.ruleset), input_sha256=sha256
            )
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValidationError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    when = datetime.now().replace(microsecond=0)
    frozen = freeze(result, label=args.label, created_at=when, note=args.note)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:  # never over another file
        handle.write(frozen.model_dump_json(indent=1))
    print(
        f"Baseline '{frozen.label}': {len(frozen.items)} item(s), {len(frozen.lines)} line(s) "
        f"({sum(ln.status == Status.VERIFIED for ln in frozen.lines)} verified)"
    )
    print(f"Wrote {args.output}")
    return EXIT_OK


def _read_baseline(path: Path) -> Baseline:
    return Baseline.model_validate_json(path.read_text(encoding="utf-8"))


def _print_changes(changes: TakeoffChanges) -> None:
    c = changes.counts
    print(
        f"\nChanges since baseline '{changes.baseline_label}': {c['added']} line(s) added, "
        f"{c['removed']} removed, {c['changed']} changed, {c['status']} with another status; "
        f"{c['items_changed']} item(s) changed; {c['verifications_lapsed']} verification(s) "
        "lapsed"
    )
    for item in changes.items:
        if item.change == "unchanged":
            continue
        block = f"{item.block} " if item.block else ""
        both = item.baseline_total is not None and item.total is not None
        difference = "units differ" if both else "not measured"
        if item.difference is not None:
            difference = f"{item.difference:+}"
        before = "-" if item.baseline_total is None else item.baseline_total
        now = "-" if item.total is None else item.total
        print(f"  {block}{item.code}: {before} -> {now} {item.unit.value} ({difference})")
    for issue in changes.issues:
        print(f"  {issue.severity.value} {issue.code}: {issue.message}")


def _extract(args: argparse.Namespace) -> int:
    # Imported here so `takeoff`/`check` do not load the PDF library.
    from buildmetric.app.store import starter_model
    from buildmetric.drawing import apply_extraction, extract_drawing
    from buildmetric.drawing.draft_structure import apply_structure
    from buildmetric.drawing.scale import parse_ratio

    if args.structural:
        kind = "structural"
    elif args.elevation:
        kind = "elevation"
    else:
        kind = "architectural"

    try:
        manual = parse_ratio(args.scale) if args.scale else None
        how = f"--scale {args.scale}" if manual else ""
        if args.drawing.suffix.lower() == ".dxf":
            from buildmetric.drawing.dxf import convert_dxf

            pdf, info = convert_dxf(args.drawing.read_bytes())
            converted = args.drawing.with_suffix(".dxf.pdf")
            converted.write_bytes(pdf)
            print(f"{args.drawing.name}: DXF in {info.units}, drawn at 1:{info.ratio:g}")
            for note in info.notes:
                print(f"  ! {note}")
            ex = extract_drawing(
                converted,
                0,
                source=args.drawing.name,
                known_ratio=info.ratio if info.exact and not args.dimension_scale else None,
                known_units=info.units,
                paper_title=info.title_block,
                manual_ratio=manual,
                manual_note=how,
                kind=kind,
            )
        elif args.drawing.suffix.lower() == ".dwg":
            from buildmetric.drawing.dwg import dwg_to_pdf

            pdf, _dxf_bytes, info, conv_name = dwg_to_pdf(
                args.drawing.read_bytes(), args.drawing.name
            )
            converted = args.drawing.with_suffix(".dwg.pdf")
            converted.write_bytes(pdf)
            print(
                f"{args.drawing.name}: converted via {conv_name} -> "
                f"DXF in {info.units}, drawn at 1:{info.ratio:g}"
            )
            for note in info.notes:
                print(f"  ! {note}")
            ex = extract_drawing(
                converted,
                0,
                source=args.drawing.name,
                known_ratio=info.ratio if info.exact and not args.dimension_scale else None,
                known_units=info.units,
                paper_title=info.title_block,
                manual_ratio=manual,
                manual_note=how,
                kind=kind,
            )
        elif args.drawing.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            from buildmetric.drawing.raster import image_to_pdf

            pdf, img_fmt = image_to_pdf(args.drawing.read_bytes(), args.drawing.name)
            converted = args.drawing.with_suffix(".scan.pdf")
            converted.write_bytes(pdf)
            print(
                f"{args.drawing.name}: {img_fmt.upper()} scan wrapped as PDF (assisted raster mode)"
            )
            ex = extract_drawing(
                converted,
                0,
                source=args.drawing.name,
                manual_ratio=manual,
                manual_note=how,
                kind=kind,
            )
        else:
            ex = extract_drawing(
                args.drawing, args.page - 1, manual_ratio=manual, manual_note=how, kind=kind
            )
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    print(f"{ex.source}: page {ex.page + 1} of {ex.page_count}, {ex.text_spans} text items")
    if ex.suggested_kind != ex.kind:
        if ex.suggested_kind == "structural":
            flag = "--structural"
        elif ex.suggested_kind == "elevation":
            flag = "--elevation"
        else:
            flag = "no --structural/--elevation"
        print(f"  ! This looks like a {ex.suggested_kind} drawing: read it with {flag}.")
    if ex.kind == "structural":
        return _structural_extract(args, ex, apply_structure, starter_model)
    if ex.kind == "elevation":
        return _elevation_extract(args, ex)
    for row in ex.schedule_rows:
        kind = row.kind.value if row.kind else "?"
        sill = "?" if row.sill_mm is None else row.sill_mm
        print(f"  {row.tag:<6}{kind:<11}{row.width_mm} x {row.height_mm}  sill {sill}")
    counts = ex.tag_counts()
    print("Tags: " + ", ".join(f"{tag} x{n}" for tag, n in counts.items()))
    print(f"Room labels: {len(ex.rooms)}")
    if ex.geometry is not None:
        g = ex.geometry
        print(f"Geometry: {len(g.spaces)} spaces, {len(g.walls)} walls, {len(g.openings)} openings")
    print(f"Scale: {ex.scale.note or 'not calibrated'}")
    for issue in ex.issues:
        print(f"  ! {issue}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(ex.model_dump_json(indent=1), encoding="utf-8")
        print(f"Wrote {args.json}")
    if args.draft:
        try:
            draft = apply_extraction(starter_model(args.drawing.stem), ex, args.level, replace=True)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        args.draft.parent.mkdir(parents=True, exist_ok=True)
        args.draft.write_text(
            yamlio.dump(draft.model),
            encoding="utf-8",
        )
        for note in draft.notes:
            print(f"  - {note}")
        print(f"Wrote {args.draft} (a draft: complete it before running a takeoff)")
    return EXIT_OK


def _structural_extract(
    args: argparse.Namespace, ex: DrawingExtraction, apply_structure, starter_model
) -> int:
    for schedule in ex.structural_schedules:
        layout = " (marks across, floors down)" if schedule.transposed else ""
        print(f"{schedule.kind.capitalize()} schedule{layout}: {schedule.heading}")
        for row in schedule.footings:
            sizes = f"{row.length_mm} x {row.breadth_mm}, depth {row.depth_mm}"
            sloped = f" (D {row.total_depth_mm})" if row.total_depth_mm else ""
            print(f"  {row.tag:<6}{sizes}{sloped}")
        for row in schedule.columns:
            size = (
                f"{row.diameter_mm} dia" if row.diameter_mm else f"{row.width_mm} x {row.depth_mm}"
            )
            print(f"  {row.tag:<6}{size}{f'  ({row.levels})' if row.levels else ''}")
        for row in schedule.beams:
            slab = f", slab {row.slab_thickness_mm}" if row.slab_thickness_mm else ""
            ground = " (ground)" if row.on_ground else ""
            print(f"  {row.tag:<6}{row.width_mm} x {row.depth_mm}{slab}{ground}")
        for row in schedule.slabs:
            print(f"  {row.tag:<6}{row.thickness_mm} mm")
        for row in (*schedule.footings, *schedule.columns, *schedule.beams, *schedule.slabs):
            for bar in row.reinforcement:
                print(f"  {row.tag:<6}  bars: {bar.text}")
    if ex.structure is not None:
        st = ex.structure
        print(
            f"Structure: {len(st.footings)} footings, {len(st.columns)} columns, "
            f"{len(st.beams)} beams, {len(st.slabs)} slabs"
        )
    print(f"Scale: {ex.scale.note or 'not calibrated'}")
    for issue in ex.issues:
        print(f"  ! {issue}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(ex.model_dump_json(indent=1), encoding="utf-8")
        print(f"Wrote {args.json}")
    if args.draft:
        try:
            draft = apply_structure(
                starter_model(args.drawing.stem),
                ex,
                args.level,
                replace=True,
                bars=not args.no_bars,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        args.draft.parent.mkdir(parents=True, exist_ok=True)
        args.draft.write_text(
            yamlio.dump(draft.model),
            encoding="utf-8",
        )
        for note in draft.notes:
            print(f"  - {note}")
        print(f"Wrote {args.draft} (a draft: complete it before running a takeoff)")
    return EXIT_OK


def _elevation_extract(args: argparse.Namespace, ex: DrawingExtraction) -> int:
    el = ex.elevation
    if el is not None:
        if el.datums:
            print("Datums:")
            for d in el.datums:
                scaled = (
                    f" (scaled {d.scaled_height_mm} mm)" if d.scaled_height_mm is not None else ""
                )
                note = f" [! {'; '.join(d.notes)}]" if d.needs_review and d.notes else ""
                print(f"  {d.id:<5}{d.label:<24}{d.height_mm} mm{scaled}{note}")
        if el.uniform_height_mm is not None:
            print(
                f"Proposed uniform height: {el.uniform_height_mm} mm "
                f"(length {el.total_length_mm} mm)"
            )
        elif el.steps:
            print(f"Proposed steps ({len(el.steps)}, total {el.total_length_mm} mm):")
            for st in el.steps:
                print(f"  {st.id:<5}{st.description:<18}{st.length_mm} x {st.height_mm} mm")
        if el.gables:
            print(f"Proposed gables ({len(el.gables)}):")
            for g in el.gables:
                flag = " [review]" if g.needs_review else ""
                print(
                    f"  {g.id:<5}{g.description:<18}"
                    f"base {g.base_mm} mm, rise {g.height_mm} mm{flag}"
                )
    print(f"Scale: {ex.scale.note or 'not calibrated'}")
    for issue in ex.issues:
        print(f"  ! {issue}")
    print("Proposals only: review and apply to External faces in the web app.")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(ex.model_dump_json(indent=1), encoding="utf-8")
        print(f"Wrote {args.json}")
    return EXIT_OK


def _compare(args: argparse.Namespace) -> int:
    import csv
    from decimal import Decimal, InvalidOperation

    from buildmetric.benchmark import compare, compare_lines, markdown_report, read_reference

    try:
        tolerance = Decimal(args.tolerance)
        if args.result.suffix.lower() == ".json":
            result = TakeoffResult.model_validate_json(args.result.read_bytes())
        else:
            model, sha256 = load_model(args.result)
            rules = load_ruleset(args.rules or model.ruleset)
            result = run_takeoff(model, rules, input_sha256=sha256)
        reference = read_reference(
            args.reference.read_bytes(), args.reference.name, sheet=args.sheet, floor=args.floor
        )
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (ValidationError, ValueError, InvalidOperation, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if reference.sheet:
        print(f"Reference sheet: {reference.sheet}")
    for note in reference.notes:
        print(f"  - {note}")
    level = (args.level or args.floor) if args.floor else None
    if level is not None:
        levels = {lv for item in result.items for lv in item.level_totals}
        if levels and level not in levels:
            print(
                f"error: the model has no level '{level}' (levels: {', '.join(sorted(levels))});"
                " name it with --level",
                file=sys.stderr,
            )
            return EXIT_INPUT_ERROR
        print(f"Comparing model level {level} with the {args.floor} lines of the reference.")
    rows = compare(result, reference.rows, tolerance, level=level, unsplit=reference.unsplit)
    print(f"{'BOQ':<8}{'Unit':<6}{'Ours':>14}{'Reference':>14}{'Diff %':>9}  Verdict")
    for row in rows:
        percent = "" if row.percent is None else f"{row.percent:+.2f}"
        print(
            f"{row.code:<8}{row.unit or '':<6}{_show(row.ours):>14}{_show(row.reference):>14}"
            f"{percent:>9}  {row.verdict}"
        )
    both = [r for r in rows if r.verdict in ("match", "differs")]
    matched = sum(1 for r in both if r.verdict == "match")
    print(f"\n{matched} of {len(both)} item(s) in both are within +/-{tolerance}%.")
    units = sum(1 for r in rows if r.verdict == "unit differs")
    if units:
        print(f"{units} item(s) are in another unit in the reference; they were not compared.")
    whole = sum(1 for r in rows if r.verdict == "not split by floor")
    if whole:
        print(f"{whole} item(s) are measured for the whole building only; they were not compared.")
    if args.report:
        groups = compare_lines(result, reference.rows, level=level)
        where = (
            f"{reference.sheet} of {args.reference.name}"
            if reference.sheet
            else args.reference.name
        )
        title = f"{result.model.project.name_of_work}: takeoff against {where}"
        if args.floor:
            title += f", {args.floor} lines (model level {level})"
        notes = [
            f"Rule set {result.ruleset.ref} ({result.ruleset.status}); "
            f"engine {result.engine_version}.",
            *reference.notes,
        ]
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            markdown_report(
                title=title, rows=rows, groups=groups, notes=notes, tolerance_pct=tolerance
            ),
            encoding="utf-8",
        )
        print(f"Wrote {args.report} ({len(groups)} item(s) compared line by line)")
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "code",
                    "description",
                    "unit",
                    "ours",
                    "reference",
                    "difference",
                    "percent",
                    "verdict",
                ]
            )
            for r in rows:
                writer.writerow(
                    [
                        r.code,
                        r.description,
                        r.unit,
                        r.ours,
                        r.reference,
                        r.difference,
                        r.percent,
                        r.verdict,
                    ]
                )
        print(f"Wrote {args.csv}")
    return EXIT_OK


def _show(value: object) -> str:
    return "" if value is None else str(value)


#: What ``serve`` and ``doctor`` say when BUILDMETRIC_AUTH holds anything else.
AUTH_MODE_ERROR = "BUILDMETRIC_AUTH is 'required' or 'off'"


def _auth_mode() -> str | None:
    """BUILDMETRIC_AUTH as ``serve`` reads it: "" (unset), "off" or "required"; None otherwise."""
    mode = os.environ.get("BUILDMETRIC_AUTH", "").strip().lower()
    return mode if mode in ("", "off", "required") else None


def _serve(args: argparse.Namespace) -> int:
    import threading
    import webbrowser

    import uvicorn

    from buildmetric.app import auth, create_app
    from buildmetric.app.api import runtime_options, source_url_option

    mode = _auth_mode()
    if mode is None:
        print(f"error: {AUTH_MODE_ERROR}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    required = args.auth or mode == "required"
    if args.port is not None:
        port = args.port
    else:
        raw_port = os.environ.get("PORT", "").strip()
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError:
                print(f"error: PORT must be a port number, not {raw_port!r}", file=sys.stderr)
                return EXIT_INPUT_ERROR
        else:
            port = 8765
    if not 1 <= port <= 65535:
        print(f"error: port must be between 1 and 65535 (got {port})", file=sys.stderr)
        return EXIT_INPUT_ERROR
    try:
        max_upload_mb, demo_banner, ai_enabled = runtime_options()
        source_url_option()  # read again by create_app; refused here before anything starts
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    given = os.environ.get("BUILDMETRIC_ALLOWED_HOSTS", "")
    allowed = frozenset(n.strip() for n in [*args.allowed_host, *given.split(",")] if n.strip())
    opened = _open_store(args)
    if isinstance(opened, int):
        return opened
    store, where = opened
    accounts = auth.Accounts(store.docs)
    if required:
        try:
            bootstrapped = auth.bootstrap_owner_from_env(accounts)
        except auth.AuthError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        if bootstrapped is not None:
            print(
                f"Initial owner {bootstrapped} created (bootstrap): remove "
                f"{auth.ENV_BOOTSTRAP_OWNER}* once signed in."
            )
    problems = auth.serve_problems(
        args.host, required=required, accounts=accounts, allowed_hosts=allowed
    )
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return EXIT_INPUT_ERROR
    if not auth.is_loopback_host(args.host):
        print(
            "warning: others using BuildMetric over a network brings in PyMuPDF's GNU AGPL v3: "
            "read LICENSING.md first. Serve it over HTTPS (a proxy in front): passwords and "
            "session cookies are sent in the clear otherwise.",
            file=sys.stderr,
        )
    elif not required and accounts.users():
        print("note: sign-in is off (this computer only); start with --auth to require it")
    bare = args.host.strip("[]")
    local = auth.is_loopback_host(args.host) or bare in auth.WILDCARD_HOSTS
    shown = "localhost" if local else (f"[{bare}]" if ":" in bare else bare)
    url = f"http://{shown}:{port}/"
    print(f"BuildMetric {__version__}: {where}")
    print(f"Sign-in {'required' if required else 'off'}. Open {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    app = create_app(
        args.data,
        store=store,
        auth=required,
        hosts=auth.served_hosts(args.host, allowed),
        max_upload_mb=max_upload_mb,
        demo_banner=demo_banner,
        ai_enabled=ai_enabled,
        request_log=True,
        hosted=_hosted_mode(args.store),
    )
    uvicorn.run(
        app,
        host=args.host,
        port=port,
        log_level="warning",
        proxy_headers=True,
        # A proxy in front (HTTPS) is trusted to say the client's address and the scheme.
        forwarded_allow_ips=os.environ.get("BUILDMETRIC_TRUSTED_PROXIES", "127.0.0.1"),
    )
    return EXIT_OK


def _user(args: argparse.Namespace) -> int:
    """``buildmetric user``: accounts of the web app, kept with the projects (auth/)."""
    from buildmetric.app import auth
    from buildmetric.app.store import NotFound

    opened = _open_store(args)
    if isinstance(opened, int):
        return opened
    store, where = opened
    accounts = auth.Accounts(store.docs)
    by = "(command line)"
    command = args.user_command
    try:
        if command == "list":
            users = accounts.users()
            if not users:
                print(f"No users: {where}.")
            for u in users:
                state = "active" if u["active"] else "disabled"
                last = u["last_sign_in"] or "never signed in"
                print(f"{u['login']:<20} {u['role']:<10} {state:<9} {u['name']}  ({last})")
            return EXIT_OK
        if command == "add":
            login = auth.normal_login(args.login)
            password = _new_password(args, login)
            if password is None:
                return EXIT_INPUT_ERROR
            accounts.add_user(
                login, name=args.name or login, role=args.role, password=password, by=by
            )
            print(f"Added {login} ({args.role}).")
            if args.role != "owner":
                print(
                    "note: people other than you using BuildMetric over a network brings in "
                    "PyMuPDF's GNU AGPL v3: read LICENSING.md first."
                )
            return EXIT_OK
        login = args.login.strip().lower()
        if accounts.user(login) is None:
            raise NotFound(f"user {args.login}")
        if command == "passwd":
            password = _new_password(args, login)
            if password is None:
                return EXIT_INPUT_ERROR
            accounts.update_user(login, by=by, password=password)
            print(f"Password of {login} set; their sessions were signed out.")
        elif command == "role":
            accounts.update_user(login, by=by, role=args.role)
            print(f"{login} is now {args.role}.")
        elif command in ("disable", "enable"):
            accounts.update_user(login, by=by, active=command == "enable")
            print(f"{login} {command}d.")
        else:
            kind, rid = ("projects", args.project) if args.project else ("estimates", args.estimate)
            if kind == "projects":
                store.meta(rid)
            else:
                store.estimate_meta(rid)
            if command == "grant":
                accounts.grant(kind, rid, login, by=by)
                print(f"{login} may open {kind.removesuffix('s')} {rid}.")
            else:
                accounts.revoke(kind, rid, login, by=by)
                print(f"{login} may no longer open {kind.removesuffix('s')} {rid}.")
        return EXIT_OK
    except auth.AuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except NotFound as exc:
        print(f"error: not found: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except Exception as exc:  # the hosted stores out of reach; anything else is raised
        from buildmetric.app.hosted import store_mode

        if store_mode(args.store) != "hosted":
            raise
        return _hosted_failure(exc)


def _new_password(args: argparse.Namespace, login: str) -> str | None:
    """A new password, from standard input (one line) or typed twice without echo; never an
    argument, which other users of the computer could see."""
    from buildmetric.app import auth

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        import getpass

        password = getpass.getpass(f"New password for {login}: ")
        if getpass.getpass("Again: ") != password:
            print("error: the two passwords differ", file=sys.stderr)
            return None
    problem = auth.password_problem(login, password)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return None
    return password


def _hosted_failure(exc: Exception) -> int:
    """A hosted store that cannot be opened or reached: one line, never a password or a key.
    Any other error is BuildMetric's own and is raised."""
    from buildmetric.app import hosted

    text = str(exc) if isinstance(exc, hosted.HostedConfigError) else hosted.service_error(exc)
    if text is None:
        raise exc
    print(f"error: {text}", file=sys.stderr)
    return EXIT_INPUT_ERROR


def _hosted_mode(given: str | None) -> bool:
    """Whether ``serve`` keeps the projects on hosted stores (``--store`` or the environment)."""
    from buildmetric.app import hosted

    return hosted.store_mode(given) == "hosted"


def _open_store(args: argparse.Namespace) -> tuple[Store, str] | int:
    """The project store of ``serve`` and ``user`` and where it is (the data folder, or the
    hosted stores with ``--store hosted`` or ``BUILDMETRIC_STORE=hosted``), or an exit code."""
    from buildmetric.app import hosted

    try:
        return hosted.open_store(args.data, args.store)
    except Exception as exc:
        return _hosted_failure(exc)


def _storage(args: argparse.Namespace) -> int:
    """``buildmetric storage``: the hosted stores set up, checked, and copied to and from a
    data folder (``app/transfer.py``)."""
    from buildmetric.app import hosted

    try:
        if args.storage_command == "init":
            done = hosted.init_stores(app_role=args.app_role, create_bucket=args.create_bucket)
            for line in done:
                print(line)
            return EXIT_OK
        if args.storage_command in ("backup", "restore", "upgrade-schemas"):
            return _backup_or_upgrade(args)
        config = hosted.HostedConfig.from_env()
        print(f"Hosted stores: {config.describe()}")
        if args.storage_command == "check":
            found, problems = hosted.check_stores(config)
            for line in found:
                print(f"  ok: {line}" if not line.startswith("note:") else f"  {line}")
            for problem in problems:
                print(f"error: {problem}", file=sys.stderr)
            return EXIT_INPUT_ERROR if problems else EXIT_OK
        return _copy_store(args, config)
    except Exception as exc:
        return _hosted_failure(exc)


def _backup_or_upgrade(args: argparse.Namespace) -> int:
    from buildmetric.app import backup, hosted

    mode = hosted.store_mode(args.store)
    cmd = args.storage_command
    if cmd == "backup":
        if mode == "local" and not args.data.is_dir():
            print(f"error: there is no data folder {args.data.resolve()}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        opened = _open_store(args)
        if isinstance(opened, int):
            return opened
        store, where = opened
        folder = args.data if mode == "local" else None
        try:
            report = backup.create_backup(
                store.docs,
                store.blobs,
                args.out,
                folder=folder,
                source=where,
                project_ids=args.project,
                estimate_ids=args.estimate,
            )
        except backup.BackupError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        scope = "selective" if report.partial else "full"
        print(
            f"Wrote {scope} backup {report.archive.resolve()} "
            f"({report.objects} object(s), {report.total_bytes:,} bytes; "
            f"{report.projects} project(s), {report.estimates} estimate(s), "
            f"{report.users} user(s), {report.drawings} drawing(s))"
        )
        print(f"Archive SHA-256: {report.archive_sha256}")
        for path, why in report.skipped:
            print(f"  skipped: {path}: {why}")
        return EXIT_OK

    if cmd == "restore":
        opened = _open_store(args)
        if isinstance(opened, int):
            return opened
        store, where = opened
        try:
            report = backup.restore_backup(
                args.archive,
                store.docs,
                store.blobs,
                resume=args.resume,
                verify_schemas=not args.no_schema_check,
            )
        except backup.BackupError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        print(
            f"Restored {report.restored} object(s)"
            + (f", {report.already} already present" if report.already else "")
            + f" into {where}."
        )
        for note in report.schema_notes:
            print(f"  schema note: {note}")
        for problem in report.problems:
            print(f"error: {problem}", file=sys.stderr)
        return EXIT_INPUT_ERROR if report.problems else EXIT_OK

    opened = _open_store(args)
    if isinstance(opened, int):
        return opened
    store, where = opened
    try:
        rows = store.upgrade_schemas(dry_run=args.dry_run)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    print(f"Schemas ({where}): {len(rows)} record(s) checked")
    for row in rows:
        extra = f" — {'; '.join(row['notes'])}" if row["notes"] else ""
        print(
            f"  {row['kind']:<8} {row['id']}  {row['version']} -> {row['target']}"
            f"  {row['status']}{extra}"
        )
    return EXIT_OK


def _doctor(args: argparse.Namespace) -> int:
    """Self-diagnostics for local or hosted setup: runtime, stores, schemas, tools, and auth."""
    import importlib
    import json
    import platform
    import shutil

    from buildmetric.app import auth, hosted
    from buildmetric.app.api import runtime_options, source_url_option
    from buildmetric.drawing import dwg, ocr

    problems: list[str] = []
    notes: list[str] = []
    deps: dict[str, str] = {}
    for mod in ("pymupdf", "ezdxf", "shapely", "openpyxl", "xlsxwriter", "pydantic", "yaml"):
        try:
            loaded = importlib.import_module(mod)
            deps[mod] = str(getattr(loaded, "__version__", "installed"))
        except Exception as exc:
            deps[mod] = f"missing ({exc})"
            problems.append(f"core package {mod} unavailable: {exc}")
    for opt in ("pg8000", "boto3"):
        try:
            loaded = importlib.import_module(opt)
            deps[opt] = str(getattr(loaded, "__version__", "installed"))
        except ImportError:
            deps[opt] = "not installed"

    reader = ocr.find_reader()
    converter = dwg.find_converter()
    soffice = shutil.which("soffice")
    tools = {
        "tesseract": reader.name if reader is not None else None,
        "dwg_converter": converter.name if converter is not None else None,
        "libreoffice": soffice,
    }
    if reader is None:
        notes.append("Tesseract OCR not found (optional: only needed for raster/scanned crop OCR)")
    if converter is None:
        notes.append(
            "No external DWG converter (ODA File Converter or LibreDWG dwg2dxf) found "
            "(optional: only needed for .dwg uploads)"
        )
    if soffice is None:
        notes.append(
            "LibreOffice (soffice) not found (optional: only needed for headless workbook recalc)"
        )

    presets = list_presets()
    profiles = list_profiles()
    if not presets:
        problems.append("no rule presets found")
    if not profiles:
        problems.append("no workbook profiles found")

    mode = hosted.store_mode(args.store)
    store_desc = f"local ({args.data.resolve()})" if mode == "local" else "hosted"
    schema_rows: list[dict[str, Any]] = []
    if mode == "local":
        try:
            args.data.mkdir(parents=True, exist_ok=True)
            probe = args.data / ".doctor-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            problems.append(f"data folder {args.data.resolve()} is not writable: {exc}")
        opened = _open_store(args)
        if not isinstance(opened, int):
            store, store_desc = opened
            schema_rows = store.check_schemas()
    else:
        try:
            cfg = hosted.HostedConfig.from_env()
            store_desc = cfg.describe()
            found, h_problems = hosted.check_stores(cfg)
            notes.extend(found)
            problems.extend(h_problems)
            if not h_problems:
                store = hosted.hosted_store(cfg)
                schema_rows = store.check_schemas()
        except Exception as exc:
            msg = hosted.service_error(exc) or str(exc)
            problems.append(msg)

    for row in schema_rows:
        if row["status"] == "error":
            problems.append(f"{row['kind']} {row['id']}: {'; '.join(row['notes'])}")
        elif row["status"] == "needs_upgrade":
            notes.append(
                f"{row['kind']} {row['id']} uses older schema {row['version']}: "
                "run `buildmetric storage upgrade-schemas`"
            )

    for check in (runtime_options, source_url_option):
        try:
            check()
        except ValueError as exc:
            problems.append(str(exc))

    auth_mode = _auth_mode()
    if auth_mode is None:
        problems.append(AUTH_MODE_ERROR)
    elif auth_mode == "required":
        opened = _open_store(args)
        if not isinstance(opened, int):
            store, _ = opened
            allowed_raw = [
                h.strip()
                for h in os.environ.get("BUILDMETRIC_ALLOWED_HOSTS", "").split(",")
                if h.strip()
            ]
            problems.extend(
                auth.serve_problems(
                    os.environ.get("BUILDMETRIC_HOST", "127.0.0.1"),
                    required=True,
                    accounts=auth.Accounts(store.docs),
                    allowed_hosts=frozenset(allowed_raw),
                )
            )

    payload = {
        "version": __version__,
        "python": platform.python_version(),
        "os": platform.platform(),
        "store_mode": mode,
        "store": store_desc,
        "dependencies": deps,
        "presets": presets,
        "profiles": profiles,
        "optional_tools": tools,
        "schemas": schema_rows,
        "notes": notes,
        "problems": problems,
        "ok": not problems,
    }
    if args.json:
        print(json.dumps(payload, indent=1, ensure_ascii=False))
    else:
        print(f"BuildMetric {__version__} (Python {payload['python']}, {platform.system()})")
        print(f"Store ({mode}): {store_desc}")
        print(f"Presets: {', '.join(presets)} | Profiles: {', '.join(profiles)}")
        print(
            f"Optional tools: tesseract={tools['tesseract'] or 'none'}, "
            f"dwg={tools['dwg_converter'] or 'none'}, "
            f"libreoffice={tools['libreoffice'] or 'none'}"
        )
        print(f"Schemas checked: {len(schema_rows)}")
        for note in notes:
            print(f"  note: {note}")
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        if not problems:
            print("Doctor: ok")
    return EXIT_INPUT_ERROR if problems else EXIT_OK


def _copy_store(args: argparse.Namespace, config: HostedConfig) -> int:
    """``storage migrate`` (a data folder to the hosted stores) or ``storage export`` (back)."""
    from buildmetric.app import hosted, transfer
    from buildmetric.app.objects import LocalObjects

    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    hosted_stores = hosted.hosted_store(config)
    if args.storage_command == "migrate":
        folder: Path = args.data
        if not folder.is_dir():
            print(f"error: there is no data folder {folder.resolve()}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        local = LocalObjects(folder)
        source, target = (local, local), (hosted_stores.docs, hosted_stores.blobs)
        the_plan = transfer.plan(local, local, folder)
        source_text, target_text = f"data folder {folder.resolve()}", config.describe()
        verb = "migrate"
    else:
        folder = args.to
        if folder.exists() and (not folder.is_dir() or any(folder.iterdir())) and not args.resume:
            print(
                f"error: {folder.resolve()} is not empty: export only into a new or empty folder",
                file=sys.stderr,
            )
            return EXIT_INPUT_ERROR
        local = LocalObjects(folder)
        source, target = (hosted_stores.docs, hosted_stores.blobs), (local, local)
        the_plan = transfer.plan(*source)
        source_text, target_text = config.describe(), f"data folder {folder.resolve()}"
        verb = "export"
    print(f"From {source_text}")
    print(f"To   {target_text}")
    for line in the_plan.summary():
        print(f"  {line}")
    if verb == "migrate" and not args.yes:
        print(
            "Nothing copied. Stop the app on this folder, then run again with --yes to copy it, "
            "drawings included, to the hosted stores (read LICENSING.md: client drawings stay on "
            "this computer unless the client has agreed)."
        )
        return EXIT_OK
    total = len(the_plan.items)
    step = max(1, total // 10)

    def progress(n: int, of: int) -> None:
        if n % step == 0 or n == of:
            print(f"  copied {n} of {of}", file=sys.stderr)

    try:
        report = transfer.copy(the_plan, source, target, resume=args.resume, progress=progress)
    except transfer.TransferError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    problems = transfer.verify(report.manifest, target)
    manifest = args.manifest or folder / "migrations" / f"{stamp}-{verb}.json"
    transfer.write_manifest(
        manifest,
        source=source_text,
        target=target_text,
        the_plan=the_plan,
        report=report,
        problems=problems,
    )
    print(
        f"Copied {report.copied} object(s)"
        + (f", {report.already} already there" if report.already else "")
        + f"; every object read back and checked (size and SHA-256). Record: {manifest.resolve()}"
    )
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return EXIT_INPUT_ERROR if problems else EXIT_OK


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
        total = "not measured" if item_result.total is None else item_result.total
        print(
            f"{item.code:<8}{item.unit.value:<6}{total:>14}  "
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


def _print_estimate_report(result: EstimateResult) -> None:
    print(f"BuildMetric {result.engine_version} - {result.estimate.info.name_of_work}")
    for block in result.blocks:
        r = block.result
        counts = {s: sum(1 for i in r.issues if i.severity == s) for s in Severity}
        print(
            f"Block {block.id} ({block.name}): rule set {r.ruleset.ref} ({r.ruleset.status}), "
            f"{len(r.items)} items, {sum(1 for _ in r.all_lines())} lines, "
            f"{counts[Severity.ERROR]} error(s), {counts[Severity.WARNING]} warning(s)"
        )
    ids = "".join(f"{block.id[:12]:>14}" for block in result.blocks)
    print(f"\n{'BOQ':<8}{'Unit':<6}{ids}{'Total':>14}  Status")
    for item in result.items:
        found = [item.block_totals.get(b.id) for b in result.blocks]
        cells = "".join(f"{'-' if total is None else str(total):>14}" for total in found)
        total = str(item.total)
        if item.total is None:
            total = "UNITS DIFFER" if item.measured else "not measured"
        print(f"{item.code:<8}{item.unit.value:<6}{cells}{total:>14}  {item.status.value}")
    if result.amounts is not None:
        _print_amounts(result.amounts)
    if result.deviation is not None:
        _print_deviation(result.deviation)
    if result.running_bill is not None:
        _print_running_bill(result.running_bill)
    if result.consumption is not None:
        _print_consumption(result.consumption)
    counts = {s: sum(1 for i in result.issues if i.severity == s) for s in Severity}
    print(
        f"\nEstimate issues: {counts[Severity.ERROR]} error(s), "
        f"{counts[Severity.WARNING]} warning(s), {counts[Severity.INFO]} info "
        "(each block's own are in its Review rows)"
    )
    for issue in result.issues:
        if issue.severity != Severity.INFO:
            print(f"  {issue.severity.value:<8}{issue.code}: {issue.message}")


def _print_amounts(amounts: EstimateAmounts) -> None:
    """The amounts as the engine gives them (the CLI computes none)."""

    def money(value: object) -> str:
        return "-" if value is None else str(value)

    rules = amounts.rules
    if rules is None:
        print("\nAmounts: no amount rules in the blocks' rule sets: no amount is worked out")
    else:
        print(
            f"\nAmounts ({amounts.ruleset_ref}: items to {rules.item_decimals} decimals, "
            f"charges to {rules.charge_decimals}, grand totals to {rules.total_decimals})"
        )
    for section in (amounts.agreement, amounts.extra):
        if section is None:
            continue
        name = "Agreement items" if section.kind == "agreement" else "Extra items"
        print(f"  {name}: {len(section.lines)}")
        if section.kind == "agreement":
            print(f"    agreement total {money(section.agreement_total):>16}")
        print(f"    measured total  {money(section.measured_total):>16}")
        for charge in section.charges:
            label = f"{charge.charge.name} {charge.charge.percent}% ({charge.charge.base})"
            if section.kind == "agreement":
                print(
                    f"    {label}: agreement {money(charge.agreement)}, measured "
                    f"{money(charge.measured)}"
                )
            else:
                print(f"    {label}: {money(charge.measured)}")
    if amounts.unpriced:
        print(f"  Measured with no rate: {', '.join(line.code for line in amounts.unpriced)}")
    if amounts.agreement is not None:
        status = amounts.agreement_grand_status.value if amounts.agreement_grand_status else ""
        print(f"  Value of the agreement  {money(amounts.agreement_grand_total):>16}  {status}")
    print(
        f"  Measured work priced    {money(amounts.measured_grand_total):>16}  "
        f"{amounts.measured_grand_status.value}"
    )


def _print_deviation(dev: EstimateDeviation) -> None:
    """Progress and comparative deviation figures as the engine gives them."""

    def money(value: object) -> str:
        return "-" if value is None else str(value)

    print(
        f"\nDeviation & Progress (latest bill: {dev.latest_bill or 'none'}; "
        f"status: {dev.status.value})"
    )
    if dev.original_total is not None:
        print(f"  Original T.S. total     {money(dev.original_total):>16}")
    if dev.agreement_total is not None:
        print(f"  Agreement total         {money(dev.agreement_total):>16}")
    print(f"  Work done total         {money(dev.done_total):>16}")
    print(f"  To be done total        {money(dev.to_be_done_total):>16}")
    if dev.saving_total is not None:
        print(f"  Saving vs Agreement     {money(dev.saving_total):>16}")
        print(f"  Excess vs Agreement     {money(dev.excess_total):>16}")
    print(f"  Revised estimate total  {money(dev.revised_total):>16}")
    if dev.executed_vs_original is not None:
        pct = (
            f" ({dev.executed_vs_original_pct}%)"
            if dev.executed_vs_original_pct is not None
            else ""
        )
        print(f"  Executed vs Original    {money(dev.executed_vs_original):>16}{pct}")
    if dev.revised_vs_original is not None:
        pct = (
            f" ({dev.revised_vs_original_pct}%)" if dev.revised_vs_original_pct is not None else ""
        )
        print(f"  Revised vs Original     {money(dev.revised_vs_original):>16}{pct}")
    if dev.revised_vs_agreement is not None:
        pct = (
            f" ({dev.revised_vs_agreement_pct}%)"
            if dev.revised_vs_agreement_pct is not None
            else ""
        )
        print(f"  Revised vs Agreement    {money(dev.revised_vs_agreement):>16}{pct}")


def _print_running_bill(bill: RunningBill) -> None:
    """The latest running account bill as the engine gives it (CPWA Form 26)."""

    def money(value: object) -> str:
        return "not known" if value is None else str(value)

    memo = bill.memorandum
    print(f"\nRunning account bill {bill.bill} (status: {bill.status.value})")
    for label, value in (
        ("Value of work to date (A)", bill.value_to_date),
        ("Since the previous bill (F)", bill.value_since),
        ("Up-to-date payment (K)", memo.up_to_date_payment),
        ("Paid already", memo.paid_before),
        ("Recovered in this bill", memo.other),
        ("Creditable to this work", memo.this_work),
        ("Now to be paid", memo.net),
    ):
        print(f"  {label:<28}{money(value):>16}")


def _print_consumption(cons: EstimateConsumption) -> None:
    """Material totals as the engine gives them."""
    print(f"\nMaterials Consumption (status: {cons.status.value})")
    for mt in cons.materials:
        val = "-" if mt.total is None else str(mt.total)
        extra = (
            f"  ({mt.display_total} {mt.display_unit})"
            if mt.display_total is not None and mt.display_unit
            else ""
        )
        print(f"  {mt.name:<22} {val:>14} {mt.unit:<10}{extra}  {mt.status.value}")


if __name__ == "__main__":
    raise SystemExit(main())
