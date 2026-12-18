"""Standard-library recognition of spelled member-facing quantities (B2)."""

from __future__ import annotations

import re

QUANTITY_WORDS = (
    "percent",
    "per cent",
    "%",
    "euro",
    "euros",
    "year",
    "years",
    "month",
    "months",
    "week",
    "weeks",
    "day",
    "days",
    "times",
)
DUTCH_QUANTITY_WORDS = ("procent", "euro", "honderd", "duizend", "miljoen", "miljard")

EN_CARDINALS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
)
EN_SCALES = ("hundred", "hundreds", "thousand", "thousands", "million", "millions", "billion", "billions")
NL_CARDINALS = (
    "nul",
    "een",
    "één",
    "twee",
    "drie",
    "vier",
    "vijf",
    "zes",
    "zeven",
    "acht",
    "negen",
    "tien",
    "elf",
    "twaalf",
    "dertien",
    "veertien",
    "vijftien",
    "zestien",
    "zeventien",
    "achttien",
    "negentien",
    "twintig",
    "dertig",
    "veertig",
    "vijftig",
    "zestig",
    "zeventig",
    "tachtig",
    "negentig",
)
NL_SCALES = ("honderd", "honderden", "duizend", "duizenden", "miljoen", "miljoenen", "miljard", "miljarden")


def _whole(pattern: str, text: str) -> list[re.Match[str]]:
    return list(re.finditer(pattern, text, flags=re.IGNORECASE))


def spelled_quantities(text: str) -> list[str]:
    """Return whole-word English/Dutch quantities, compounds and quantity fractions."""
    found: list[str] = []

    fraction_patterns = (
        r"\b(?:a\s+)?half\b",
        r"\b(?:de\s+)?half\b",
        r"\b(?:half of|de helft van)\b",
        r"\btwee\s+derde\b",
        r"\b(?:een|one)\s+(?:third|kwart|quarter)\b",
        r"\b(?:one|two|three|four|five|six|seven|eight|nine)\s+(?:half|third|fourth|quarter)\b",
    )
    for pattern in fraction_patterns:
        found.extend(m.group(0).strip() for m in _whole(pattern, text))

    dutch_compounds = (
        (
            r"\b(?:eenentwintig|tweeëntwintig|drieëntwintig|vierentwintig|vijfentwintig|"
            r"zesentwintig|zevenentwintig|achtentwintig|negenentwintig)\b"
        ),
        r"\b(?:honderdvijftig|honderd(?:een|twee|drie|vier|vijf|zes|zeven|acht|negen))\b",
        r"\b(?:twee|drie|vier|vijf|zes|zeven|acht|negen)(?:duizend|miljoen|miljard)\b",
    )
    for pattern in dutch_compounds:
        found.extend(m.group(0) for m in _whole(pattern, text))

    en_cardinal = "|".join(re.escape(word) for word in EN_CARDINALS)
    en_scale = "|".join(re.escape(word) for word in EN_SCALES)
    en_compound = rf"\b(?:{en_cardinal})(?:[\s-]+(?:and[\s-]+)?(?:{en_cardinal}|{en_scale}))*(?:[\s-]+{en_scale})?\b"
    for match in _whole(en_compound, text):
        phrase = match.group(0)
        words = re.findall(r"[A-Za-z]+", phrase.lower())
        if words == ["one"]:
            next_word = text[match.end() : match.end() + 40].lower()
            if not re.match(r"\s+(percent|per cent|%|euros?|years?|months?|weeks?|days?|times)\b", next_word):
                continue
        if words and (set(words) & set(EN_SCALES) or len(words) >= 2):
            found.append(phrase)

    nl_cardinal = "|".join(re.escape(word) for word in NL_CARDINALS)
    nl_scale = "|".join(re.escape(word) for word in NL_SCALES)
    en_quantity = rf"\b(?:{en_cardinal})(?:[\s-]+(?:{en_cardinal}|{en_scale}))?\s+(?:percent|per cent|euros?|years?|months?|weeks?|days?|times)\b"
    found.extend(m.group(0).strip() for m in _whole(en_quantity, text))
    nl_quantity = rf"\b(?:{nl_cardinal})(?:[\s-]+(?:{nl_cardinal}|{nl_scale}))?\s+(?:procent|euro|jaar|jaren|maand|maanden|week|weken|dag|dagen)\b"
    found.extend(m.group(0).strip() for m in _whole(nl_quantity, text))
    nl_compound = rf"\b(?:{nl_cardinal})(?:[\s-]+(?:{nl_cardinal}|{nl_scale}|[a-zà-ÿ]+[a-zà-ÿ]*))*\b"
    for match in _whole(nl_compound, text):
        phrase = match.group(0)
        words = re.findall(r"[A-Za-zÀ-ÿ]+", phrase.lower())
        if words == ["een"] and "één" not in phrase.lower():
            after = text[match.end() : match.end() + 40].lower()
            if not re.match(r"\s+(procent|euro|honderd|duizend|miljoen|miljard)\b", after):
                continue
        if set(words) & set(NL_SCALES) or len(words) >= 2:
            found.append(phrase)

    for word in EN_SCALES:
        found.extend(m.group(0) for m in _whole(rf"\b{re.escape(word)}\b", text))
    for word in NL_SCALES:
        found.extend(m.group(0) for m in _whole(rf"\b{re.escape(word)}\b", text))
    return list(dict.fromkeys(found))
