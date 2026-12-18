import json
from pathlib import Path

import pytest

from governedgraph.common.contracts import MemberValue, MemberValues
from governedgraph.evaluators import PlaceholderSelectionEvaluator


def synthetic_member(member_ref: str) -> MemberValues:
    root = Path(__file__).resolve().parents[1]
    data = json.loads((root / "examples/pension_wtp/data/synthetic/members.json").read_text())
    values = data["members"][member_ref]["values"]
    return MemberValues(member_ref, [
        MemberValue(
            row["value_id"], row["label"], float(row["value"]), {
                "current_monthly_pension": "EUR/month",
                "monthly_pension_after_transition": "EUR/month",
                "accrued_annual_pension": "EUR/year",
                "personal_capital_after_transition": "EUR",
                "transition_date": "date",
            }[row["value_id"]],
            "mock-administration-system", row["calculation_run_id"], row["as_of"], row["display"],
        )
        for row in values
    ])


def synthetic_both() -> MemberValues:
    return MemberValues("MBR-BOTH", synthetic_member("MBR-7Q2K").values
                        + synthetic_member("MBR-3H8D").values)


@pytest.mark.parametrize("draft,member,expected", [
    ("Today you receive {{value:current_monthly_pension}} a month.", "MBR-7Q2K", True),
    ("You receive {{value:accrued_annual_pension}} per month.", "MBR-3H8D", False),
    ("U ontvangt {{value:current_monthly_pension}} per jaar.", "MBR-7Q2K", False),
    ("Your net pension is {{value:current_monthly_pension}}.", "MBR-7Q2K", False),
    ("Uw netto pensioen is {{value:current_monthly_pension}}.", "MBR-7Q2K", False),
    ("Your transition takes place on {{asof:transition_date}}.", "MBR-7Q2K", False),
    ("Directly after the transition you receive {{value:monthly_pension_after_transition}} a month, as of {{asof:monthly_pension_after_transition}}.",
     "MBR-7Q2K", True),
    ("What to check: the transition letter dated {{asof:monthly_pension_after_transition}}.", "MBR-7Q2K", True),
    ("Your capital is {{value:personal_capital_after_transition}} a year.", "MBR-3H8D", False),
    ("Your monthly pension of {{value:current_monthly_pension}} and your old annual pension of {{value:accrued_annual_pension}}.",
     "Both", True),
    ("Uw pensioen gaat over op {{value:transition_date}}.", "MBR-7Q2K", True),
    ("Uw opgebouwde pensioen is {{value:accrued_annual_pension}} per maand.", "MBR-3H8D", False),
])
def test_placeholder_selection_boundaries(draft, member, expected):
    values = synthetic_both() if member == "Both" else synthetic_member(member)
    evaluator = PlaceholderSelectionEvaluator()
    result = evaluator(draft=draft, values=values)
    assert result["placeholder_selection"] is expected
