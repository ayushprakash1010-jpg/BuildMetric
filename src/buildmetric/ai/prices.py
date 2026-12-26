"""What a price looks like, on a page and in a text. Rates, amounts and priced sheets never go to
the AI service: ``looks_priced`` holds a page back, ``without_prices`` blanks a text
(``ai/gateway.py`` does the second for every text it sends, whoever asks).

Both prefer holding back too much to sending a price. What they must leave alone is what ordinary
drawings and descriptions say: notes that name a rate or a cost without a figure, totals of doors,
areas and weights, sizes, mixes and spacings, and RS, which is a rolling shutter's tag too.
"""

from __future__ import annotations

import re

#: What stands in place of a sum of money.
BLANK = "(price)"


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# -- sums of money in a text -----------------------------------------------------------------------

#: At most 20 digits and commas: a drawing's text is not ours, and an endless run of them must not
#: be tried from every digit on.
_NUM = r"(?>\d(?:[\d,]{0,18}\d)?(?:\.\d{1,9})?)"
#: A figure, or a range of two ("950 to 1,250").
_SUM = rf"{_NUM}(?:\s*(?:-|–|—|\bto\b)\s*{_NUM})?"
_LAKHS = r"(?:lakhs?|lacs?|crores?)\b"
_UNIT = (
    r"(?:(?:sq|cu)\.?\s*(?:mtrs?|mts?|met(?:re|er)s?|m|ft|feet)|sqmt?|sq?ft|cum|cft|m[23²³]"
    r"|running\s+(?:met(?:re|er)|foot|m)|r\.?\s?mt?|rft|met(?:re|er)s?|mtrs?|m|ft|kgs?|quintals?"
    r"|qn?tls?|tonnes?|tons?|mt|nos?|numbers?|each|pieces?|pcs?|sets?|pairs?|lit(?:re|er)s?|ltrs?"
    r"|bags?|box(?:es)?|rolls?|points?|hours?|days?|months?|trips?|jobs?|l\.?s|units?|items?"
    r"|doors?|windows?|km)(?![\w²³])"
)
#: "per sqm", "/cum", "per 100 kg".
_PER = rf"\s*(?:/|\bper\b)\s*(?:\d+\s*)?{_UNIT}"
#: What follows a figure that is a size, a weight, a mix or a count, not a price.
_MEASURE = (
    r"\s*(?:(?:mm|cm|km|m|mtrs?|met(?:re|er)s?|ft|feet|inch(?:es)?|microns?|sq|cu|sqmt?|sq?ft|cum"
    r"|cft|rmt|rft|kgs?|gms?|gsm|g|mt|tonnes?|tons?|quintals?|lit(?:re|er)s?|ltrs?|ml|nos?|coats?"
    r"|layers?|bags?|hours?|hrs?|days?|months?|years?|st|nd|rd|th|per\s?cent|mpa)\b"
    r"|%|[\"'°]|[x×]\s*\d|:\s*\d)"
)
_WORDS = _words(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty thirty forty fourty fifty sixty seventy eighty "
    "ninety hundred thousand lakh lakhs lac lacs crore crores and paise paisa only"
)
_MONEY_WORD = r"(?:rates?|prices?|costs?|costing|m\.?r\.?p|amounts?|amounting|amt|charges?)\b"
#: What may stand between such a word and its figure ("price of tiles 950", "rate per sqm: 950"),
#: and what may not: a book, a year or an item number follows ("rate as per DSR 2023").
_BETWEEN = (
    rf"(?:[ \t:=@()./–-]+(?:per\s+{_UNIT}|(?!(?:per|items?|nos?|clause|cl|is|dsr|sor|csr|dar|year"
    r"|table|para|page|sheet|note|price|index)\b)[a-z]+))"
)
_AFTER_MARK = rf"\s*{_SUM}(?!\s*(?:mm\b|[x×]\s*\d))(?:\s*{_LAKHS})?(?:\s*/-(?!\s*\d))?"


def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(text, re.IGNORECASE | re.MULTILINE)


_SLASH_DASH = _pattern(rf"(?<![\w.]){_SUM}\s*/-(?!\s*\d)")
_IN_WORDS = _pattern(rf"\bRupees(?:[\s-]+(?:{'|'.join(sorted(_WORDS))})\b)+")
#: In this order: a sum with its mark first, then figures known by the words around them.
_SUMS = (
    _pattern(
        rf"(?:\bRs(?:\.|[\s:=(]+)|\b(?:INR|USD|Rupees?)\b[\s.:=]*|[₹$€£]|रु\.?|रुपये){_AFTER_MARK}"
    ),
    # "Rs950" and "Rs60/-", but not RS1, a rolling shutter.
    _pattern(rf"\bRs(?=\d{{3}}|\d{{1,2}}(?:[,.]\d|\s*/-|{_PER})){_AFTER_MARK}"),
    _pattern(rf"(?<![\w.]){_SUM}\s*(?:rupees?\b|INR\b|₹|रुपये|{_LAKHS}(?!\s*lit))"),
    # Two figures before RS may count rolling shutters.
    _pattern(rf"(?<![\w.])(?=\d{{3}}|\d{{1,2}}[,.]\d){_NUM}\s*Rs\b\.?(?!\s*\d)"),
    _SLASH_DASH,
    _IN_WORDS,
)
#: "basic price of tiles 950": the figure alone is blanked.
_NAMED = _pattern(
    rf"(?!(?<=\()price\))\b({_MONEY_WORD}{_BETWEEN}{{0,4}}?[ \t:=@()./–-]+){_SUM}(?!{_MEASURE})"
)
#: "950 per sqm", "@ 950/cum"; not "1:6 per cum" (a mix) nor "600 x 600 per sqm" (a size).
_EACH = _pattern(rf"(?<!\w)(?<!\d[:./,])(?<![x×]\s)(?<!\bM\s){_SUM}(?={_PER})")
#: "tiles @ 950" with nothing after it, unless bars or fixings are spaced so.
_AT = _pattern(rf"(@\s*){_NUM}(?=\s*(?:only\b|[;,)\"]|\.(?!\d)|$))")
_SPACED = re.compile(
    r"[Øøφ#]|\b(?:dia|bars?|rods?|tor|stirrups?|ties|rings?|links?|spac\w*|centres?|centers?"
    r"|hold\s*fasts?|studs?|anchors?|bolts?|battens?|rafters?|purlins?)\b",
    re.IGNORECASE,
)


def _at(match: re.Match[str]) -> str:
    line = match.string.rfind("\n", 0, match.start()) + 1
    before = match.string[max(line, match.start() - 60) : match.start()]
    return match.group(0) if _SPACED.search(before) else f"{match.group(1)}{BLANK}"


def without_prices(text: str) -> str:
    """The text with sums of money blanked: "@ Rs. 450/-" says "@ (price)", "450 per sqm" says
    "(price) per sqm". Blanking twice changes nothing more."""
    for pattern in _SUMS:
        text = pattern.sub(BLANK, text)
    text = _NAMED.sub(rf"\g<1>{BLANK}", text)
    text = _EACH.sub(BLANK, text)
    return _AT.sub(_at, text)


# -- priced pages ----------------------------------------------------------------------------------

_RATE = re.compile(r"\bRATES?\b", re.IGNORECASE)
_AMOUNT = re.compile(r"\bAMOUNT\b|\bAMT\b", re.IGNORECASE)
#: Sums shown on a page. "RS 1" and "RS 3000 X 2400" are rolling shutters, "+450/-150" a level.
_SHOWN = (
    _pattern(
        rf"(?:\bRs\.[ \t]*|\bRs[ \t]*(?=\d{{3}}|\d{{1,2}}(?:[,.]\d|\s*/-|{_PER}))|₹\s*"
        rf"|\b(?:INR|Rupees)\b[ \t.:]*|रु\.?[ \t]*){_SUM}(?!\s*(?:mm\b|[x×]\s*\d))"
    ),
    _SLASH_DASH,
    _IN_WORDS,
    _pattern(rf"\b{_MONEY_WORD}{_BETWEEN}{{0,4}}?[ \t:=@()./–-]+{_SUM}(?={_PER})"),
)
_CELLS = re.compile(r"[\n|\t]|\s{2,}")
_BREAKS = re.compile(r"[\s/\\()\[\]{}.,:;=\-–—*&+'\"_]+")

#: A heading that says its column (or its table) holds prices.
_PRICE = _words(
    "RATE RATES AMOUNT AMOUNTS AMT PRICE PRICES COST COSTS COSTING MRP दर दरें राशि मूल्य लागत कीमत"
)
_RUPEE = _words("INR RUPEES ₹ रु रू रुपये रूपये रुपए")
_QTY = _words("QTY QUANTITY QUANTITIES QNTY")
_IN_UNITS = _words(
    "IN PER UNIT TOTAL VALUE LAKH LAKHS LAC LACS CRORE CRORES SQM CUM RMT KG MT SFT SQFT CFT RFT "
    "QTL प्रति इकाई कुल में लाख करोड़"
)
#: The other words such a heading is made of.
_BESIDE = (
    _words(
        "GRAND SUB BASIC ESTIMATED EST APPROX GROSS NET OF AS AND FIGURES WORDS QUOTED AGREEMENT "
        "AGMT SCHEDULE SOR DSR CSR MARKET TENDER TENDERED CONTRACT CONTRACTOR PROJECT EXCL INCL "
        "GST TAX TAXES ABSTRACT LABOUR MATERIAL MATERIALS SUPPLY INSTALLATION FIXING ERECTION "
        "ITEM WORK WORKS CONSTRUCTION NO NOS EACH M ORIGINAL REVISED SANCTIONED RS अनुमानित"
    )
    | _RUPEE
    | _QTY
    | _IN_UNITS
)
_COLUMNS = _PRICE | _RUPEE | _QTY | _IN_UNITS | {"RS"}


def _price_heading(cell: str) -> bool:
    """Whether a text of a page is the heading of a price ("RATE (RS)", "ABSTRACT OF COST",
    "Rs./Sqm"), or a line of headings with one in it ("QTY UNIT RATE TOTAL")."""
    words = [w for w in _BREAKS.split(cell.upper()) if w and not w.isdigit()]
    if not words:
        return False
    if all(w in _PRICE or w in _BESIDE for w in words):
        # "AT NO EXTRA / COST.": the last line of a sentence, not a heading.
        ends = cell.rstrip().endswith(".") and words[-1] in _PRICE - {"AMT"}
        if any(w in _PRICE for w in words) and not ends:
            return True
        if any(w in _RUPEE for w in words) or ("RS" in words and _IN_UNITS & set(words)):
            return True
    run: list[str] = []
    for word in [*words, ""]:
        if word in _COLUMNS:
            run.append(word)
            continue
        found = [w for w in run if w in _PRICE]
        if found:
            after = run[run.index(found[0]) :]
            if len(set(found)) > 1 or "TOTAL" in after or set(run) & (_QTY | _RUPEE | {"RS"}):
                return True
        run = []
    return False


def looks_priced(text: str) -> bool:
    """A page that shows prices, never sent: a heading of a rate, price, cost or amount, a sum of
    money, or a rate and an amount named anywhere on it. ``text``: the page's texts, one a line."""
    if _RATE.search(text) and _AMOUNT.search(text):
        return True
    if any(pattern.search(text) for pattern in _SHOWN):
        return True
    return any(_price_heading(cell) for cell in _CELLS.split(text))
