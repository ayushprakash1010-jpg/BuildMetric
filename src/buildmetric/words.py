"""A sum of money in words, as an Indian bill writes it: "Rupees One Lakh Twenty Thousand only"."""

from __future__ import annotations

from decimal import Decimal

_SMALL = (
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven",
    "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen",
)  # fmt: skip
_TENS = (
    "Zero", "Ten", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety",
)  # fmt: skip


def _below_hundred(n: int) -> str:
    if n < 20:
        return _SMALL[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_SMALL[ones].lower()}" if ones else "")


def _in_words(n: int) -> str:
    if n < 100:
        return _below_hundred(n)
    parts = []
    crores, n = divmod(n, 10_000_000)
    if crores:
        parts.append(f"{_in_words(crores)} Crore")
    for size, name in ((100_000, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        count, n = divmod(n, size)
        if count:
            parts.append(f"{_below_hundred(count)} {name}")
    if n:
        parts.append(_below_hundred(n))
    return " ".join(parts)


def rupees_in_words(amount: Decimal) -> str:
    """``amount``, in rupees and whole paise, in words."""
    rupees, paise = divmod(int(abs(amount) * 100), 100)
    text = f"Rupees {_in_words(rupees)}"
    if paise:
        text += f" and Paise {_in_words(paise)}"
    return f"{'Minus ' if amount < 0 else ''}{text} only"
