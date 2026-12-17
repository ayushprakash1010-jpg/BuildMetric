"""Fakes for the AI tests: nothing here reaches a network.

``FakeClient`` answers by task and records every question; ``synthetic_plan`` is the floor plan of
``drawing_builder`` with a few names and tags left out, as an SHX plot or a careless draughtsman
leaves them. All values invented.
"""

from pathlib import Path

import pymupdf

from buildmetric.ai.client import Reply, Usage
from tests import drawing_builder


class FakeClient:
    """Answers each task with ``answers[task]``: a value, a function of the question, or an
    exception to raise; a list gives one after another."""

    name = "fake-model"

    def __init__(self, **answers):
        self.answers = answers
        self.questions = []

    def ask(self, question, *, stop=None, log=None):
        self.questions.append(question)
        if question.task not in self.answers:
            raise AssertionError(f"unexpected AI request: {question.task}")
        answer = self.answers[question.task]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if callable(answer) and not isinstance(answer, type):
            answer = answer(question)
        usage = Usage(prompt_tokens=100, output_tokens=10, seconds=0.1, requests=1)
        if isinstance(answer, Exception):
            if log:
                log(503, 0.1, None)
            raise answer
        if log:
            log(200, 0.1, usage)
        return Reply(answer, usage)

    def sent(self, task=None):
        """Every text sent (of one task), joined."""
        return "\n".join(
            part
            for q in self.questions
            if task in (None, q.task)
            for part in q.parts
            if isinstance(part, str)
        )

    def asked(self, task):
        return sum(1 for q in self.questions if q.task == task)


def synthetic_plan(path: Path, monkeypatch, *, texts=(), pages: int = 1) -> Path:
    """The floor plan without these: the TOILET's name and size (an empty space, S5); the STORE's
    size, its name now PANTRY, which the reader does not take for a room label (S7); the tag D3
    of the 750 mm door (O7); the tag W1 of a 1500 mm window (O12). ``texts``: (x, y, text, size)
    written on the first page."""
    rooms = []
    for names, size, centre in drawing_builder.FLOOR_ROOMS:
        if names == ["TOILET"]:
            names, size = [], ""
        elif names == ["STORE"]:
            names, size = ["PANTRY"], ""
        rooms.append((names, size, centre))
    openings = [
        ("" if i in (3, 11) else tag, gap, at)
        for i, (tag, gap, at) in enumerate(drawing_builder.FLOOR_OPENINGS)
    ]
    with monkeypatch.context() as patch:
        patch.setattr(drawing_builder, "FLOOR_ROOMS", rooms)
        patch.setattr(drawing_builder, "FLOOR_OPENINGS", openings)
        drawing_builder.build_floor_plan(path, pages=pages)
    if texts:
        write_on(path, texts)
    return path


def write_on(path: Path, texts, page: int = 0) -> None:
    doc = pymupdf.open(path)
    for x, y, text, size in texts:
        doc[page].insert_text((x, y), text, fontsize=size)
    data = doc.tobytes()
    doc.close()
    path.write_bytes(data)


def page_of(path: Path, texts) -> Path:
    """A one-page PDF with only these texts on it."""
    doc = pymupdf.open()
    doc.new_page(width=1190, height=842)
    path.write_bytes(doc.tobytes())
    doc.close()
    write_on(path, texts)
    return path


def plan_answer(spaces=(), openings=()):
    """An answer about a plan: (label, name[, is_room]) and (label, kind, tag)."""
    return {
        "spaces": [
            {
                "id": s[0],
                "is_room": s[2] if len(s) > 2 else True,
                "name": s[1],
                "name_en": s[1],
                "size": None,
                "unsure": False,
            }
            for s in spaces
        ],
        "openings": [{"id": i, "kind": k, "tag": t, "unsure": False} for i, k, t in openings],
    }
