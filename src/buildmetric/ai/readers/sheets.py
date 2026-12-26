"""The pages of a PDF set that are not in the project yet: what each one shows."""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import page_picture
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import (
    SN,
    SYSTEM,
    B,
    Project,
    Read,
    S,
    arr,
    enum,
    obj,
    priced,
    rows,
    text_of,
)
from buildmetric.drawing.pdf import read_page

#: Sheets shown in one question, and pages of one file asked about in a run.
PER_QUESTION = 8
MAX_PAGES = 40
#: What a sheet can show, and how the app reads it (None: nothing on it that it reads).
_READ_AS: dict[str, str | None] = {
    "floor_plan": "architectural",
    "roof_plan": "architectural",
    "door_window_schedule": "architectural",
    "structural": "structural",
    "elevation": "elevation",
    "section": None,
    "site_plan": None,
    "detail": None,
    "cover_or_list": None,
    "quantity_table": None,
    "other": None,
}
_PROMPT = (
    "Each picture is one sheet of a drawing set; its id is written before it. For each sheet give: "
    "what it shows (kind); drawing_no and title as printed in its title block (null if not "
    "printed); level = the floors shown, in English (null if none)."
)
_SCHEMA = obj(
    sheets=arr(obj(id=S, kind=enum(*_READ_AS), drawing_no=SN, title=SN, level=SN, unsure=B))
)


def _missing(project: Project) -> list[tuple[dict[str, Any], list[int]]]:
    """Each PDF of several pages, with its pages (0-based) that no drawing shows."""
    files: dict[str, list[dict[str, Any]]] = {}
    for entry in project.drawings():
        if entry.get("format") in (None, "pdf"):
            files.setdefault(entry.get("file", entry["id"]), []).append(entry)
    out = []
    for owner, entries in files.items():
        first = next((e for e in entries if e["id"] == owner), entries[0])
        have = {e.get("page", 0) for e in entries}
        left = [n for n in range(int(first.get("pages") or 1)) if n not in have]
        if left:
            out.append((first, left))
    return out


def steps(project: Project) -> list[Step]:
    out = []
    for entry, left in _missing(project):
        asked = left[:MAX_PAGES]
        out.append(
            Step(
                id=f"sheets:{entry['id']}",
                kind="sheets",
                title=f"Other pages of {entry['filename']}",
                drawing=entry["id"],
                questions=-(-len(asked) // PER_QUESTION),
                sends=f"a picture of each of {len(asked)} page(s), title blocks included",
            )
        )
    return out


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    found = next((m for m in _missing(project) if m[0]["id"] == step.drawing), None)
    if found is None:
        return Read(message="Every page of the file is in the project.")
    entry, left = found
    out = Read()
    if len(left) > MAX_PAGES:
        rest = ", ".join(str(n + 1) for n in left[MAX_PAGES:])
        out.unread.append(f"Not asked about (at most {MAX_PAGES} pages a run): pages {rest}.")
    texts: dict[int, list[str]] = {}
    nothing = 0
    with project.file(entry["id"]) as path:
        for n in left[:MAX_PAGES]:
            content = read_page(path, n)
            if priced(content):
                out.unread.append(f"Page {n + 1}: not sent, it shows rates, prices or amounts.")
            elif not content.spans or (content.images and not content.segments):
                # A scan, or text drawn as lines: it could be a priced sheet, and nobody looked.
                out.unread.append(
                    f"Page {n + 1}: not sent, it has no text to check for prices. Look at it, and "
                    "add it on the Drawings tab if it is a drawing."
                )
            else:
                texts[n] = [s.text for s in content.spans]
        pages = list(texts)
        for i in range(0, len(pages), PER_QUESTION):
            batch = pages[i : i + PER_QUESTION]
            parts: list[Any] = [_PROMPT]
            for n in batch:
                parts += [f"Sheet P{n + 1}:", page_picture(path, n)]
            answer = gateway.ask(Question("sheets", tuple(parts), _SCHEMA, system=SYSTEM)).answer
            waiting = {f"P{n + 1}": n for n in batch}
            for raw in rows(answer, "sheets"):
                label = str(raw.get("id", "")).replace("Sheet", "").strip(" :.")
                page = waiting.pop(label, None)
                if page is None:
                    continue
                proposal = _proposal(raw, page, texts[page], entry)
                if proposal is None:
                    nothing += 1
                else:
                    out.proposals.append(proposal)
            out.unread += [f"Page {n + 1}: the AI gave no answer." for n in waiting.values()]
    out.message = f"{len(pages)} page(s) looked at"
    if nothing:
        out.message += f"; {nothing} show nothing BuildMetric reads (sections, details, lists)"
    out.message += "."
    return out


def _proposal(
    raw: dict[str, Any], page: int, texts: list[str], entry: dict[str, Any]
) -> Proposal | None:
    kind = str(raw.get("kind"))
    read_as = _READ_AS.get(kind)
    if read_as is None:
        return None
    found = checks.Findings()
    here = {w for t in texts for w in checks.words(t)}
    named = [t for t in (text_of(raw.get("title")), text_of(raw.get("drawing_no"), 40)) if t]
    level = text_of(raw.get("level"), 60)
    for what in named if here else []:
        if set(checks.words(what)) <= here:
            found.agree.append(f"The page's own text says {what}.")
        else:
            found.plain.append(f"{what} is not in the page's own text.")
    if raw.get("unsure"):
        found.plain.append("The AI marked it unsure.")
    verdict, reasons = checks.settle(found)
    shown = " · ".join([kind.replace("_", " "), *([level] if level else []), *named])
    return Proposal(
        kind="sheet",
        text=f"Page {page + 1}: {shown}. Add it to the drawings",
        value={"page": page, "kind": read_as},
        verdict=verdict,
        reasons=reasons,
        drawing=entry["id"],
        page=page,
        revision=int(entry.get("revision", 1)),
    )
