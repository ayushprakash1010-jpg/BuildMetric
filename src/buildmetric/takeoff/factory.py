"""Construction of measurement lines: the single place where a line quantity is computed."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from buildmetric.model.building import BoqItem, DerivedLine, ExtraLine, Room
from buildmetric.model.enums import NO_QUANTITY, LineForm, Status
from buildmetric.model.results import DerivedFrom, FrustumTerms, MeasurementLine, SlantTerms
from buildmetric.units import frustum_dims, line_quantity, mm_to_m, slant_length


class LineFactory:
    """``places``: decimal places of each line's quantity; None leaves lines unrounded (the rule
    set rounds the item totals instead)."""

    def __init__(self, item: BoqItem, places: int | None) -> None:
        self.item = item
        self.places = places

    def line(
        self,
        *,
        level: str,
        location: str,
        description: str,
        nos: Decimal | int,
        length_mm: int | None = None,
        breadth_mm: int | None = None,
        height_mm: int | None = None,
        status: Status = Status.CALCULATED,
        sources: Iterable[str] = (),
        rule_refs: Iterable[str] = (),
        notes: Iterable[str] = (),
        form: LineForm = LineForm.PRODUCT,
        top_mm: tuple[int, int] | None = None,
        group: str | None = None,
        slant_mm: tuple[int, int] | None = None,
        half_height: bool = False,
    ) -> MeasurementLine:
        """A line of the given form (see ``LineForm``). A frustum is ``length_mm`` x
        ``breadth_mm`` at the bottom, ``top_mm`` (length, breadth) at the top and ``height_mm``
        high; its L, B and H are A1 + A2, sqrt(A1 x A2) and h / 3. ``slant_mm`` (run, rise)
        gives an inclined L = sqrt(run^2 + rise^2) in place of ``length_mm``; ``half_height``
        halves H (a step's riser / 2)."""
        nos_d = Decimal(nos)
        dims: list[Decimal | None] = [
            None if v is None else mm_to_m(v) for v in (length_mm, breadth_mm, height_mm)
        ]
        frustum: FrustumTerms | None = None
        if form == LineForm.FRUSTUM:
            if None in (length_mm, breadth_mm, height_mm) or top_mm is None:
                raise ValueError("a frustum line needs both ends and its height")
            frustum = FrustumTerms(
                bottom_length_m=dims[0],
                bottom_breadth_m=dims[1],
                top_length_m=mm_to_m(top_mm[0]),
                top_breadth_m=mm_to_m(top_mm[1]),
                height_m=dims[2],
            )
            dims = list(frustum_dims(*frustum.areas_and_height))
        elif top_mm is not None:
            raise ValueError("only a frustum line has a top")
        slant: SlantTerms | None = None
        if slant_mm is not None:
            if length_mm is not None:
                raise ValueError("an inclined line takes its L from its run and rise")
            slant = SlantTerms(run_m=mm_to_m(slant_mm[0]), rise_m=mm_to_m(slant_mm[1]))
            dims[0] = slant_length(*slant.terms)
        if half_height and dims[2] is not None:
            dims[2] = dims[2] / 2  # exact: a decimal halved terminates
        quantity = (
            None
            if status in NO_QUANTITY
            else line_quantity(
                nos_d,
                dims,
                self.places,
                form,
                frustum.areas_and_height if frustum else None,
                slant.terms if slant else None,
            )
        )
        return MeasurementLine(
            item_code=self.item.code,
            level=level,
            location=location,
            description=description,
            nos=nos_d,
            length_m=dims[0],
            breadth_m=dims[1],
            height_m=dims[2],
            quantity=quantity,
            status=status,
            sources=list(sources),
            rule_refs=list(rule_refs),
            notes=list(notes),
            form=form,
            frustum=frustum,
            slant=slant,
            group=group,
        )

    def extra(self, extra: ExtraLine, *, level: str, location: str, source: str) -> MeasurementLine:
        top = None
        if extra.top_length_mm and extra.top_breadth_mm:  # a frustum (ExtraLine checks)
            top = (extra.top_length_mm, extra.top_breadth_mm)
        line = self.line(
            level=level,
            location=location,
            description=extra.description,
            nos=extra.nos,
            length_mm=extra.length_mm,
            breadth_mm=extra.breadth_mm,
            height_mm=extra.height_mm,
            sources=[source],
            notes=[extra.note] if extra.note else [],
            form=extra.form,
            top_mm=top,
            group=getattr(extra, "group", None),
        )
        line.manual = True
        return line

    def derived(
        self,
        derived: DerivedLine,
        *,
        value: Decimal | None,
        status: Status = Status.CALCULATED,
        notes: Iterable[str] = (),
    ) -> MeasurementLine:
        """A line whose L is ``value``, the total it is derived from (None: not available), and
        whose B is the derived line's thickness where it changes the unit (m2 x m = m3)."""
        nos = derived.factor
        if value is None and status not in NO_QUANTITY:
            raise ValueError("a derived line without a value must say why (MISSING_INFO)")
        breadth = None if derived.thickness_mm is None else mm_to_m(derived.thickness_mm)
        quantity = (
            None if status in NO_QUANTITY else line_quantity(nos, [value, breadth], self.places)
        )
        return MeasurementLine(
            item_code=self.item.code,
            level=derived.level,
            location=derived.description,
            description=derived.description,
            nos=nos,
            length_m=value,
            breadth_m=breadth,
            quantity=quantity,
            status=status,
            sources=[f"boq:{derived.from_item}"],
            notes=[*notes, *([derived.note] if derived.note else [])],
            derived_from=DerivedFrom(item=derived.from_item, group=derived.from_group),
            group=derived.group,
        )

    def same(self, line: MeasurementLine, source: str) -> MeasurementLine:
        """A line of item ``source`` measured again under this item (``same_as``): the same
        dimensions, status, entities and notes; its quantity worked out again from them, at this
        item's places."""
        copy = line.model_copy(deep=True)
        copy.id = ""
        copy.item_code = self.item.code
        if copy.quantity is not None:
            copy.quantity = line_quantity(
                copy.nos,
                (copy.length_m, copy.breadth_m, copy.height_m),
                self.places,
                copy.form,
                None if copy.frustum is None else copy.frustum.areas_and_height,
                None if copy.slant is None else copy.slant.terms,
            )
        note = f"As item {source}."
        if note not in copy.notes:
            copy.notes.append(note)
        return copy

    def weight(
        self,
        *,
        level: str,
        description: str,
        dia_mm: int,
        value: Decimal | None,
        status: Status = Status.CALCULATED,
        sources: Iterable[str] = (),
        rule_refs: Iterable[str] = (),
        notes: Iterable[str] = (),
    ) -> MeasurementLine:
        """A reinforcement line: 1 x L, L the weight (kg or tonnes, the item's unit) of the
        bars of one diameter at one level on the bar bending schedule; None: not weighed."""
        if value is None and status not in NO_QUANTITY:
            raise ValueError("a weight line without a value must say why (MISSING_INFO)")
        nos = Decimal(1)
        quantity = None if status in NO_QUANTITY else line_quantity(nos, [value], self.places)
        return MeasurementLine(
            item_code=self.item.code,
            level=level,
            location=description,
            description=description,
            nos=nos,
            length_m=value,
            quantity=quantity,
            status=status,
            sources=list(sources),
            rule_refs=list(rule_refs),
            notes=list(notes),
            bar_dia_mm=dia_mm,
        )


def overlap_mm(a_low: int, a_high: int, b_low: int, b_high: int) -> int:
    """Length of the overlap of two vertical ranges (e.g. an opening and a finish zone)."""
    return max(0, min(a_high, b_high) - max(a_low, b_low))


def perimeter_segments(room: Room) -> list[tuple[int, int]]:
    """(multiplier, length_mm) pairs covering one room's wall faces."""
    if room.wall_lengths_mm:
        return [(1, length) for length in room.wall_lengths_mm]
    return [(2, room.length_mm), (2, room.breadth_mm)]


def room_extra_lines(
    factory: LineFactory, room: Room, calculator: str, level_id: str
) -> list[MeasurementLine]:
    return [
        factory.extra(x, level=level_id, location=room.description, source=room.id)
        for x in room.extra_lines.get(calculator, [])
    ]


def room_cutout_lines(factory: LineFactory, room: Room, level_id: str) -> list[MeasurementLine]:
    """Deductions for the parts of L x B that are not floor (see ``Room.cutouts``)."""
    return [
        factory.line(
            level=level_id,
            location=room.description,
            description=f"Deduct {c.description} ({c.length_mm} X {c.breadth_mm})",
            nos=-(c.count * room.count),
            length_mm=c.length_mm,
            breadth_mm=c.breadth_mm,
            sources=[room.id],
        )
        for c in room.cutouts
    ]
