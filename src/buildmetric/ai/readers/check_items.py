"""The check before issue: each BOQ item against what BuildMetric measures for it, a doubt where the
measurement does not fit the description.

Sent: item numbers, units, descriptions (sums of money in them blanked), calculators, finishes,
selectors, and the quantities and line statuses the takeoff engine computed (with the project's
consent). Never a rate, an amount, or an agreement's quantity. The AI quotes the words that raise
each doubt; code checks the quote stands in the item's description and, where it can, whether
BuildMetric's own data says the same. A doubt changes nothing: a person looks at it.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway, without_prices
from buildmetric.ai.proposals import Doubt, Step
from buildmetric.ai.readers.common import (
    SN,
    SYSTEM,
    Project,
    Read,
    S,
    arr,
    enum,
    obj,
    rows,
    text_of,
)
from buildmetric.ai.tasks import CALCULATOR_GUIDE, CALCULATORS
from buildmetric.boq import normal_unit
from buildmetric.model.building import ALLOWED_UNITS

#: Items per question: each carries its description and its measurement.
BATCH = 20
#: Longest description sent (a BOQ's longest run to a page).
DESCRIPTION_CHARS = 800
_ABOUT = {
    "calculator": "another calculator measures the work described (give it in calculator)",
    "finish": "the finish measured is not the material or work described",
    "scope": "the description limits the work (to some floors, rooms or parts) and the "
    "measurement does not, or the other way round",
    "unit": "the description states a unit other than the item's",
    "quantity": "the quantity looks wrong for the work described (none where some is expected, "
    "or far too much or too little)",
}
_PROMPT = """You check a bill of quantities (BOQ) for a billing engineer before it is issued. Each
item comes with its description and unit, and with what BuildMetric measures for it: the
calculator (what each one measures is listed below), the finish key (rooms with that finish are
measured), the levels (floors) it is limited to, other selectors, and the quantity the takeoff
engine computed, by level, with how many of its measurement lines have each status.

Give a doubt only where the measurement clearly does not fit the description:
{about}
For each doubt copy the words of the description that raise it, exactly (words), and say the doubt
in one sentence (doubt). Leave out the items that fit: an empty list is a good answer. Never
compute or correct a quantity.

Calculators:
{guide}

Items (one JSON object a line):
{items}"""
_SCHEMA = obj(doubts=arr(obj(item=S, about=enum(*_ABOUT), words=S, doubt=S, calculator=SN)))
_SENDS = (
    "their item numbers, units and descriptions, the calculators, finishes and selectors that "
    "measure them, and the quantities and line statuses BuildMetric computed (no rates or amounts)"
)
#: A unit stated in a description, after "per" or "in".
_UNIT_WORDS = re.compile(r"\b(?:per|in)\s+((?:[a-z]+\.?\s?){1,3})", re.IGNORECASE)


def steps(project: Project) -> list[Step]:
    measured = project.measured()
    if measured.problems:
        return [
            Step(
                id="check_items",
                kind="check_items",
                title="BOQ items against what measures them",
                message=(
                    f"The takeoff cannot run yet ({len(measured.problems)} problem(s) in the "
                    "model): the items are checked against their measurement once it can."
                ),
            )
        ]
    if not measured.items:
        return []
    return [
        Step(
            id="check_items",
            kind="check_items",
            title=f"BOQ items against what measures them ({len(measured.items)})",
            questions=-(-len(measured.items) // BATCH),
            sends=_SENDS,
        )
    ]


def read(step: Step, project: Project, gateway: Gateway) -> Read:
    measured = project.measured()
    if measured.problems:
        return Read(message=step.message or "The takeoff cannot run yet.")
    model = project.model()
    by_code = {str(i["code"]): i for i in measured.items}
    out = Read()
    aside: list[str] = []
    for start in range(0, len(measured.items), BATCH):
        batch = measured.items[start : start + BATCH]
        prompt = _PROMPT.format(
            about="\n".join(f"- {k}: {v}" for k, v in _ABOUT.items()),
            guide=CALCULATOR_GUIDE,
            items="\n".join(json.dumps(_sent(i), ensure_ascii=False) for i in batch),
        )
        answer = gateway.ask(Question("check_items", (prompt,), _SCHEMA, system=SYSTEM)).answer
        asked = {str(i["code"]) for i in batch}
        for raw in rows(answer, "doubts"):
            found = _doubt(raw, by_code, asked, model)
            if isinstance(found, str):
                aside.append(found)
            elif found is not None:
                out.doubts.append(found)
    out.message = f"{len(out.doubts)} doubt(s) about {len(measured.items)} item(s)."
    if aside:
        out.message += f" Set aside by BuildMetric's checks: {'; '.join(aside[:10])}."
    return out


def _sent(item: dict[str, Any]) -> dict[str, Any]:
    """What one item is sent as: no rate, no amount."""
    description = without_prices(str(item["description"]))[:DESCRIPTION_CHARS]
    out = {
        "item": item["code"],
        "unit": item["unit"],
        "description": description,
        "calculator": item["calculator"],
        "finish": item.get("finish"),
        "levels": item.get("levels") or "all",
        "selects": item.get("selects") or {},
        "also": item.get("also") or [],
        "quantity": item["quantity"],
        "by_level": item.get("by_level") or {},
        "lines": item.get("lines") or {},
    }
    return {k: v for k, v in out.items() if v not in (None, [], {})}


def _phrase(text: str) -> str:
    return " ".join(checks.words(text))


def _doubt(
    raw: dict[str, Any],
    by_code: dict[str, dict[str, Any]],
    asked: set[str],
    model: dict[str, Any],
) -> Doubt | str | None:
    """The doubt, checked; or why BuildMetric sets it aside (a text)."""
    code = text_of(raw.get("item"), 40)
    if code not in asked:
        return f"a doubt about item {code}, which it was not asked about"
    item = by_code[code]
    about = raw.get("about")
    words = text_of(raw.get("words"), 300)
    doubt = text_of(raw.get("doubt"), 300)
    if about not in _ABOUT or not doubt:
        return None
    description = str(item["description"])
    # It quotes what it was sent: the description, its sums of money blanked.
    quoted = (_phrase(description), _phrase(without_prices(description)))
    if not words or not any(_phrase(words) in text for text in quoted):
        return f"item {code}: the words it quotes are not in its description"
    found = checks.Findings()
    basis: dict[str, Any] = {
        "item": code,
        "description": hashlib.sha256(description.encode("utf-8")).hexdigest()[:16],
        "unit": item["unit"],
        "calculator": item["calculator"],
        "finish": item.get("finish"),
        "levels": item.get("levels"),
    }
    if about == "calculator":
        other = text_of(raw.get("calculator"), 40)
        if other not in CALCULATORS:
            return f"item {code}: it names no calculator BuildMetric has"
        if other == item["calculator"] or other in (item.get("also") or []):
            return f"item {code}: it suggests a calculator that measures the item already"
        named = checks.calculators_by_words(description, item["unit"])
        if other in named:
            found.agree.append(f"The item's own words point to {other} too.")
        elif item["calculator"] in named:
            found.plain.append(
                f"BuildMetric's own word check finds {item['calculator']}, as measured now, fits "
                "its words."
            )
        if item["unit"] not in {u.value for u in ALLOWED_UNITS[other]}:
            found.plain.append(f"Its unit {item['unit']} does not suit {other}.")
        basis["suggests"] = other
    elif about == "finish":
        _finish(item, words, model, found)
    elif about == "scope":
        _scope(item, words, model, found)
    elif about == "unit":
        stated = _unit_in(words)
        if stated and stated != item["unit"]:
            found.agree.append(f"The words state {stated}; the item's unit is {item['unit']}.")
    else:
        found.plain.append(
            "Only the AI says so: the quantity is the takeoff engine's, from the model. Look at "
            "its lines."
        )
        basis["quantity"] = item["quantity"]
    verdict = "checked" if found.agree else "read_once"
    return Doubt(
        about="item",
        text=f"Item {code}: {doubt}",
        verdict=verdict,
        reasons=[f'Its words: "{words}"', *found.agree, *found.plain],
        items=[code],
        basis={**basis, "about": about},
    )


def _finish(
    item: dict[str, Any], words: str, model: dict[str, Any], found: checks.Findings
) -> None:
    """Agrees where the words name another finish key that rooms of the model have."""
    calculator = item["calculator"]
    keys = {
        str(f)
        for room in model.get("rooms") or []
        for c, f in (room.get("finishes") or {}).items()
        if c == calculator and f
    }
    said = _phrase(words).split()
    for key in sorted(keys - {item.get("finish")}):
        if all(part in said for part in _phrase(key.replace("_", " ")).split()):
            found.agree.append(
                f"The words name the finish '{key}', which rooms of the model have; the item "
                f"measures '{item.get('finish')}'."
            )
            return


def _scope(item: dict[str, Any], words: str, model: dict[str, Any], found: checks.Findings) -> None:
    """Agrees where the words name a level the item does not keep to."""
    said = f" {_phrase(words)} "
    limited = item.get("levels")
    for level in model.get("levels") or []:
        names = {str(level.get("id") or ""), str(level.get("name") or "")} - {""}
        if not any(f" {_phrase(n)} " in said for n in names if _phrase(n)):
            continue
        if limited is None:
            found.agree.append(
                f"The words name level {level['id']}; the item measures every level."
            )
        elif level.get("id") not in limited:
            found.agree.append(
                f"The words name level {level['id']}; the item measures {', '.join(limited)}."
            )
        return


def _unit_in(words: str) -> str | None:
    for match in _UNIT_WORDS.finditer(words):
        parts = match.group(1).split()
        for n in range(len(parts), 0, -1):
            unit = normal_unit(" ".join(parts[:n]))
            if unit:
                return unit
    return None
