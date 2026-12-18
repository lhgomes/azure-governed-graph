"""Numeric-fidelity evaluator (B2) - HARD GATE at 100%.

Every figure in a member-facing response must be traceable to a
get_member_values result (display string or as-of date) or appear verbatim in
retrieved APPROVED content. Anything else blocks the response.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from governedgraph.guardrails.number_words import spelled_quantities

from governedgraph.common.contracts import MemberValues

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
FIGURE = re.compile(
    rf"(?:EUR|€)\s?\d(?:[\d.,]*\d)?(?:\s(?:a|per)\s(?:year|month))?"   # currency
    rf"|\d{{1,2}}\s(?:{MONTHS})\s\d{{4}}"                          # long dates
    rf"|\d{{4}}-\d{{2}}-\d{{2}}"                                    # ISO dates
    rf"|\d(?:[\d.,]*\d)?\s?%"                                              # percentages
    rf"|\d{{1,3}}(?:[.,]\d{{3}})+(?:[.,]\d+)?"                      # grouped numbers
    rf"|\d+[.,]\d+"                                                 # decimals
    rf"|\b\d{{3,}}\b"                                               # bare numbers >= 100
)
ORDINAL = re.compile(r"\b(?:Step|step|Stap|stap)\s\d\b")
ORDINAL_WORD = re.compile(
    r"\b(?:step\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)"
    r"|stap\s+(?:een|twee|drie|vier|vijf|zes|zeven|acht|negen|tien))\b",
    re.IGNORECASE,
)
# Every number a draft writes literally: a figure as above, otherwise any other run of digits.
LITERAL = re.compile(FIGURE.pattern + r"|\d+(?:[.,]\d+)*")
DATE_YEAR = re.compile(rf"\d{{1,2}}\s(?:{MONTHS})\s(\d{{4}})|(\d{{4}})-\d{{2}}-\d{{2}}")


@dataclass(frozen=True)
class FidelityResult:
    passed: bool
    figures: list[str]
    untraceable: list[str]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("€", "EUR ")).strip()


def untraceable_literals(text: str, approved_texts: list[str]) -> list[str]:
    """The numbers a model draft writes itself that no approved passage writes the same way: none means it may continue.

    A literal number is allowed only as a whole figure (a date, an amount, a percentage, a plain number) that appears verbatim
    in the approved content retrieved for the turn, or as the year of a date such an approved passage gives. A digit that only
    appears inside a longer approved figure, a number from the model's own knowledge, and any member figure all stay blocked:
    member values reach an answer only as placeholders that code binds."""
    corpus = _norm(" ".join(approved_texts))
    known = {_norm(m.group(0)) for m in LITERAL.finditer(corpus)}
    known |= {year for m in DATE_YEAR.finditer(corpus) for year in m.groups() if year}
    known |= {_norm(quantity) for quantity in spelled_quantities(corpus)}
    clean = ORDINAL_WORD.sub(" ", ORDINAL.sub(" ", text))
    bad = [m.group(0).strip() for m in LITERAL.finditer(clean) if _norm(m.group(0)) not in known]
    for quantity in spelled_quantities(clean):
        if _norm(quantity) not in known:
            if not re.search(rf"\b{re.escape(_norm(quantity))}\b", " ".join(approved_texts), re.I):
                bad.append(quantity)
    return list(dict.fromkeys(bad))


def check(response: str, values: MemberValues | None, approved_texts: list[str]) -> FidelityResult:
    text = ORDINAL_WORD.sub(" ", ORDINAL.sub(" ", response))
    allowed: list[str] = []
    if values:
        for v in values.values:
            allowed += [_norm(v.display), v.as_of]
    corpus = _norm(" ".join(approved_texts))
    figures = [m.group(0).strip() for m in FIGURE.finditer(text)]
    for quantity in spelled_quantities(text):
        lower = quantity.lower()
        scale_words = ("hundred", "hundreds", "thousand", "thousands", "million", "millions", "billion", "billions",
                       "honderd", "honderden", "duizend", "duizenden", "miljoen", "miljoenen", "miljard", "miljarden")
        contains_scale = any(re.search(rf"\b{re.escape(word)}\b", lower) for word in scale_words)
        around = text[max(0, text.lower().find(lower) - 20):text.lower().find(lower) + len(lower) + 20].lower()
        currency_or_percent = bool(re.search(r"\b(?:percent|per cent|procent|euros?|euro)\b", around))
        if contains_scale or currency_or_percent:
            figures.append(quantity)
    bad = []
    for fig in figures:
        nf = _norm(fig)
        if any(nf == a or nf.startswith(a + " ") for a in allowed):
            continue
        if nf in corpus:
            continue
        bad.append(fig)
    return FidelityResult(passed=not bad, figures=figures, untraceable=bad)
