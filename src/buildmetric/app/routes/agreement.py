"""An estimate's agreement: imported from a BOQ file or started from the blocks' items, and the
Original T.S. figures. The file's figures are taken as written, never guessed; amounts are the
engine's."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from buildmetric.app.auth import need
from buildmetric.app.routes.common import preset_of
from buildmetric.app.routes.context import Context
from buildmetric.app.routes.estimates import estimate_payload, stored_estimate, valid_estimate
from buildmetric.app.store import NotFound, Store
from buildmetric.boq import BoqImport, BoqRow, read_boq
from buildmetric.model.enums import Unit
from buildmetric.model.estimate import Estimate
from buildmetric.model.results import Issue
from buildmetric.rules.ruleset import AmountRules
from buildmetric.takeoff.amounts import amount_rules_of, imported_amount


def register(app: FastAPI, ctx: Context) -> None:
    """Importing an agreement and the Original T.S., and starting one from the blocks."""
    store = ctx.store

    @app.post("/api/estimates/{eid}/boq/import", dependencies=[need("estimate.edit")])
    def import_agreement(
        eid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
        rows: Annotated[list[str] | None, Form()] = None,
        headings: Annotated[bool, Form()] = True,
        update: Annotated[bool, Form()] = False,
        apply: Annotated[bool, Form()] = False,
    ) -> dict[str, Any]:
        """Reads a BOQ workbook or CSV for the estimate's agreement: each item with its
        quantity, rate and amount as the file states them, whether it can be added (an item
        without a number or a known unit, or already in the agreement or the extra items,
        cannot), and, where the file states an amount, the engine's ROUND(qty x rate) to check
        it against. Nothing is stored unless ``apply``: then the ``rows`` chosen by key (every
        row that can be added, when none are named) are added to the agreement in the file's
        order, under their headings (``headings``), each with a review note where the file's
        figures need checking. With ``update``, a row whose number the agreement already has, in
        the same unit, updates that item's quantity and rate (and its note) in place: its
        description, heading and place are kept."""
        store.estimate_meta(eid)
        data = ctx.read_upload(file)
        filename = file.filename or "boq.xlsx"
        try:
            found = read_boq(data, filename, sheets)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        with store.changing_estimate(eid):
            estimate = stored_estimate(store, eid)
            rules, rules_note = _estimate_amount_rules(store, estimate)
            preview = _agreement_preview(estimate, found, rules, update=update)
            out: dict[str, Any] = {
                **found.model_dump(mode="json", exclude={"rows", "notes"}),
                "rows": preview,
                "notes": found.notes + ([rules_note] if rules_note else []),
                "item_decimals": rules.item_decimals if rules else None,
            }
            if not apply:
                return out
            keys = {row["key"] for row in preview}
            if rows:
                chosen = set(rows)
            else:
                default = {"new", "update"}
                chosen = {
                    row["key"] for row in preview if row["addable"] and row["state"] in default
                }
            problems = [f"row {key}: not in the file as read" for key in sorted(chosen - keys)]
            problems += [
                f"row {row['key']} ({row['code'] or 'no number'}): {row['why']}"
                for row in preview
                if row["key"] in chosen and not row["addable"]
            ]
            if not chosen:
                problems.append("no row to add")
            if problems:
                raise HTTPException(
                    422, {"message": "these rows cannot be added", "problems": problems}
                )
            added: list[dict[str, Any]] = []
            updates: dict[str, dict[str, Any]] = {}
            heading: str | None = None
            count = noted = 0
            for row in preview:
                if row["key"] not in chosen:
                    continue
                if row["review_note"]:
                    noted += 1
                if row["state"] == "update":
                    updates[row["code"]] = row
                    continue
                if headings and row["heading"] and row["heading"] != heading:
                    added.append({"heading": row["heading"]})
                heading = row["heading"]
                item = {k: row[k] for k in ("code", "description", "unit", "qty", "rate")}
                item["review_note"] = row["review_note"]
                added.append({k: v for k, v in item.items() if v is not None})
                count += 1
            raw = estimate.model_dump(mode="json", exclude_none=True)
            for target in raw.get("agreement", []):
                row = updates.get(target.get("code"))
                if row is None:
                    continue
                for key in ("qty", "rate"):  # a figure the file does not give is kept (noted)
                    if row[key] is not None:
                        target[key] = row[key]
                if row["review_note"]:
                    target["review_note"] = row["review_note"]
                else:
                    target.pop("review_note", None)
            raw["agreement"] = raw.get("agreement", []) + added
            new = valid_estimate(store, raw)
            store.save_estimate(eid, new)
            details = [f"{filename}: {count} item(s), {len(added) - count} heading(s)"]
            if updates:
                details.append(
                    f"{len(updates)} item(s) updated from the file: {', '.join(sorted(updates))}"
                )
            if noted:
                details.append(f"{noted} item(s) with a review note on the file's figures")
            store.estimate_audit(eid, "agreement imported from a BOQ file", details)
            out["imported"] = {
                "items": count,
                "headings": len(added) - count,
                "updated": len(updates),
                "review_notes": noted,
            }
            out["estimate"] = estimate_payload(store, eid)
            return out

    @app.post("/api/estimates/{eid}/agreement/seed", dependencies=[need("estimate.edit")])
    def seed_agreement(eid: str) -> dict[str, Any]:
        """Starts the agreement from the blocks: each BOQ item of the blocks' projects that
        neither the agreement nor the extra items has is added with its code, description and
        unit as the first block that has it gives them, and no quantity or rate (missing, never
        0, until a person enters the agreement's figures)."""
        store.estimate_meta(eid)
        with store.changing_estimate(eid):
            estimate = stored_estimate(store, eid)
            have = {row.code for row in estimate.agreement if row.code is not None}
            have |= {item.code for item in estimate.extra_items}
            found: dict[str, dict[str, Any]] = {}
            skipped: list[str] = []
            for block in estimate.blocks:
                try:
                    model = store.model(block.project or "")
                except NotFound:
                    skipped.append(f"block {block.id}: project not found")
                    continue
                for item in model.get("boq_items") or []:
                    code = item.get("code")
                    code = str(code).strip() if code is not None else ""
                    if not code or code in have:
                        continue
                    description = " ".join(str(item.get("description") or "").split())
                    unit = item.get("unit")
                    if not description or unit not in {u.value for u in Unit}:
                        skipped.append(f"{code} in block {block.id}: no description or unit")
                        continue
                    first = found.setdefault(code, {"description": description, "unit": unit})
                    if first["unit"] != unit:
                        first["unit_differs"] = True
            added = []
            for code, item in found.items():
                if item.get("unit_differs"):
                    skipped.append(f"{code}: the blocks measure it in different units")
                    continue
                added.append(
                    {"code": code, "description": item["description"], "unit": item["unit"]}
                )
            if added:
                raw = estimate.model_dump(mode="json", exclude_none=True)
                raw["agreement"] = raw.get("agreement", []) + added
                store.save_estimate(eid, valid_estimate(store, raw))
                store.estimate_audit(
                    eid,
                    "agreement started from the blocks' BOQ items",
                    [f"{len(added)} item(s) without quantity or rate", *skipped][:30],
                )
            return {
                "added": [row["code"] for row in added],
                "skipped": skipped,
                "estimate": estimate_payload(store, eid),
            }

    @app.post("/api/estimates/{eid}/original/import", dependencies=[need("estimate.edit")])
    def import_original(
        eid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
        rows: Annotated[list[str] | None, Form()] = None,
        apply: Annotated[bool, Form()] = False,
    ) -> dict[str, Any]:
        """Reads Original T.S. quantities, rates and amounts for agreement items (ignoring
        agreement, work-done or revised columns when present). Updates existing ``original``
        entries in place on apply."""
        store.estimate_meta(eid)
        data = ctx.read_upload(file)
        filename = file.filename or "original_ts.xlsx"
        try:
            found = read_boq(data, filename, sheets, mode="original")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        with store.changing_estimate(eid):
            estimate = stored_estimate(store, eid)
            rules, rules_note = _estimate_amount_rules(store, estimate)
            preview = _original_preview(estimate, found, rules)
            out: dict[str, Any] = {
                **found.model_dump(mode="json", exclude={"rows", "notes"}),
                "rows": preview,
                "notes": found.notes + ([rules_note] if rules_note else []),
                "item_decimals": rules.item_decimals if rules else None,
            }
            if not apply:
                return out
            keys = {row["key"] for row in preview}
            chosen = set(rows) if rows else {row["key"] for row in preview if row["addable"]}
            problems = [f"row {key}: not in the file as read" for key in sorted(chosen - keys)]
            problems += [
                f"row {row['key']} ({row['code'] or 'no number'}): {row['why']}"
                for row in preview
                if row["key"] in chosen and not row["addable"]
            ]
            chosen_rows = [row for row in preview if row["key"] in chosen and row["addable"]]
            seen_codes: set[str] = set()
            for row in chosen_rows:
                if row["code"] in seen_codes:
                    problems.append(f"item {row['code']}: chosen twice in the import")
                seen_codes.add(row["code"])
            if not chosen:
                problems.append("no row to import")
            if problems:
                raise HTTPException(
                    422, {"message": "these rows cannot be imported", "problems": problems}
                )
            raw = estimate.model_dump(mode="json", exclude_none=True)
            by_code = {item["code"]: dict(item) for item in raw.get("original", [])}
            order = [item["code"] for item in raw.get("original", [])]
            count = updated = noted = 0
            for row in chosen_rows:
                code = row["code"]
                if code in by_code:
                    updated += 1
                    entry = by_code[code]
                else:
                    count += 1
                    entry = {"code": code}
                    order.append(code)
                for key in ("qty", "rate"):
                    if row[key] is not None:
                        entry[key] = row[key]
                if row["review_note"]:
                    entry["remark"] = row["review_note"]
                    noted += 1
                by_code[code] = entry
            raw["original"] = [by_code[code] for code in order]
            new = valid_estimate(store, raw)
            store.save_estimate(eid, new)
            details = [f"{filename}: {count} added, {updated} updated"]
            if noted:
                details.append(f"{noted} item(s) with a note on the file's figures")
            store.estimate_audit(eid, "original T.S. imported from a BOQ file", details)
            out["imported"] = {"items": count, "updated": updated, "review_notes": noted}
            out["estimate"] = estimate_payload(store, eid)
            return out


# -- helpers --------------------------------------------------------------------------------------


def _estimate_amount_rules(
    store: Store, estimate: Estimate
) -> tuple[AmountRules | None, str | None]:
    """The amount rules of the estimate's blocks (their projects' rule sets), to check an
    imported amount as the engine will price it; None, with a note saying why, when they cannot
    be read or the blocks have none or differ."""
    rule_sets = []
    for block in estimate.blocks:
        try:
            rules, _ = store.ruleset(block.project or "", preset_of(store, block.project or ""))
        except (NotFound, HTTPException):
            return None, (
                f"The file's amounts were not checked: the rule set of block {block.id} cannot "
                "be read."
            )
        rule_sets.append((block.id, rules))
    issues: list[Issue] = []
    rules, _ = amount_rules_of(rule_sets, issues)
    if rules is None:
        return None, f"The file's amounts were not checked: {issues[0].message}"
    return rules, None


def _agreement_preview(
    estimate: Estimate, found: BoqImport, rules: AmountRules | None, *, update: bool = False
) -> list[dict[str, Any]]:
    """Each BOQ row read, as it would be added to the agreement (or, with ``update``, update the
    agreement's item of its number): whether it can be, why not, the engine's amount for its
    quantity and rate, and its review note."""
    agreement = {row.code: row for row in estimate.agreement if row.code is not None}
    extra = {item.code for item in estimate.extra_items}
    out = []
    for row in found.rows:
        state, why = "new", None
        current = agreement.get(row.code) if row.code else None
        negative = [
            f"the file's {name} {value} is negative: an agreement {name} is 0 or more"
            for name, value in (("quantity", row.qty), ("rate", row.rate))
            if value is not None and value < 0
        ]
        if not row.code:
            state, why = "no_code", "no item number: add the item by hand"
        elif row.unit is None:
            state, why = "unit_unknown", "no unit in the file: add the item by hand"
            if row.unit_text:
                why = f"unit '{row.unit_text}' is not one the estimate knows"
        elif negative:
            state, why = "negative", "; ".join(negative)
        elif current is not None and not update:
            state, why = "in_agreement", "already in the agreement"
        elif current is not None and current.unit is not None and current.unit != row.unit:
            state = "unit_differs"
            why = f"unit {row.unit} in the file, {current.unit.value} in the agreement: not updated"
        elif current is not None and row.clash:
            state, why = "clash", "the file gives this number twice: update the item by hand"
        elif current is not None:
            state = "update"
        elif row.code in extra:
            state, why = "extra_item", "an extra item of the estimate"
        elif row.clash:
            state = "clash"  # can be added, but not with the other row of this number
        computed = None
        if rules is not None and row.qty is not None and row.rate is not None:
            computed = imported_amount(row.qty, row.rate, rules)
        kept = []
        if state == "update":
            assert current is not None
            kept = [
                f"the file gives no {name}: the agreement's {value} is kept"
                for name, value, new in (
                    ("quantity", current.qty, row.qty),
                    ("rate", current.rate, row.rate),
                )
                if new is None and value is not None
            ]
        out.append(
            {
                "key": f"{row.sheet}!{row.row}" if row.sheet else str(row.row),
                **row.model_dump(mode="json"),
                "state": state,
                "addable": why is None,
                "why": why,
                "current_qty": _text(current.qty) if current is not None else None,
                "current_rate": _text(current.rate) if current is not None else None,
                "computed_amount": None if computed is None else str(computed),
                "amount_differs": computed is not None
                and row.amount is not None
                and computed != row.amount,
                "review_note": _import_note(row, computed, rules, kept),
            }
        )
    return out


def _original_preview(
    estimate: Estimate, found: BoqImport, rules: AmountRules | None
) -> list[dict[str, Any]]:
    agreement = {row.code: row for row in estimate.agreement if row.code is not None}
    existing = {o.code: o for o in estimate.original}
    out = []
    for row in found.rows:
        state, why = "new", None
        current = existing.get(row.code) if row.code else None
        negative = [
            f"the file's {name} {value} is negative: Original T.S. {name} must be 0 or more"
            for name, value in (("quantity", row.qty), ("rate", row.rate))
            if value is not None and value < 0
        ]
        agr = agreement.get(row.code) if row.code else None
        if not row.code:
            state, why = "no_code", "no item number"
        elif negative:
            state, why = "negative", "; ".join(negative)
        elif agr is None:
            state, why = "not_in_agreement", "not in the agreement"
        elif row.unit is not None and agr.unit is not None and row.unit != agr.unit:
            state, why = (
                "unit_differs",
                f"unit {row.unit} in the file, {agr.unit.value} in the agreement",
            )
        elif current is not None:
            state = "update"
        elif row.clash:
            state = "clash"
        computed = None
        if rules is not None and row.qty is not None and row.rate is not None:
            computed = imported_amount(row.qty, row.rate, rules)
        kept = []
        if current is not None:
            kept = [
                f"the file gives no {name}: existing {value} is kept"
                for name, value, new in (
                    ("quantity", current.qty, row.qty),
                    ("rate", current.rate, row.rate),
                )
                if new is None and value is not None
            ]
        out.append(
            {
                "key": f"{row.sheet}!{row.row}" if row.sheet else str(row.row),
                **row.model_dump(mode="json"),
                "state": state,
                "addable": why is None,
                "why": why,
                "current_qty": _text(current.qty) if current is not None else None,
                "current_rate": _text(current.rate) if current is not None else None,
                "computed_amount": None if computed is None else str(computed),
                "amount_differs": computed is not None
                and row.amount is not None
                and computed != row.amount,
                "review_note": _import_note(row, computed, rules, kept),
            }
        )
    return out


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _import_note(
    row: BoqRow,
    computed: Decimal | None,
    rules: AmountRules | None,
    kept: tuple[str, ...] | list[str] = (),
) -> str | None:
    """What a person should check in an imported row's figures; None when nothing."""
    parts = list(kept)
    differs = computed is not None and row.amount is not None and computed != row.amount
    if rules is not None and differs:
        parts.append(
            f"the file's amount {row.amount} is not ROUND({row.qty} x {row.rate}, "
            f"{rules.item_decimals}) = {computed}, as the estimate prices it: check the quantity "
            "and the rate"
        )
    for key, name in (("qty", "quantity"), ("rate", "rate"), ("amount", "amount")):
        text = getattr(row, f"{key}_text")
        if text:
            parts.append(f"the file's {name} '{text}' is not a number")
    if row.amount is not None and (row.qty is None or row.rate is None):
        parts.append(f"the file's amount {row.amount} could not be checked")
    if not parts:
        return None
    where = f"sheet {row.sheet}, row {row.row}" if row.sheet else f"row {row.row}"
    return f"Imported from {where}: {'; '.join(parts)}."
