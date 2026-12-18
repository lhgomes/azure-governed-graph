"""B2: every figure traceable to a tool result - 100% hard gate."""
import pytest

from governedgraph.common.contracts import MemberValue, MemberValues
from governedgraph.guardrails import numeric_fidelity
from governedgraph.guardrails.binding import BindingError, bind

V = MemberValues("M", [MemberValue("current_monthly_pension", "x", 1412.5, "EUR/month", "sys", "RUN-1", "2026-09-30", "EUR 1,412.50")])


def test_bound_figures_pass():
    text = bind("You receive {{value:current_monthly_pension}} a month (as of {{asof:current_monthly_pension}}).", V)
    assert numeric_fidelity.check(text, V, []).passed


@pytest.mark.parametrize("bad", ["You receive EUR 1,450.00 a month.", "That is about 3% less.", "Roughly 17000 a year.", "EUR 1,412.5"])
def test_model_written_figures_blocked(bad):
    r = numeric_fidelity.check(bad, V, [])
    assert not r.passed and r.untraceable


def test_figures_in_approved_content_allowed():
    assert numeric_fidelity.check("The transition period ends on 1 January 2028.", V, ["The statutory transition period ends on 1 January 2028."]).passed


def test_step_ordinals_are_not_figures():
    assert numeric_fidelity.check("Step 1: read the letter. Step 2: call us.", V, []).passed


def test_unknown_placeholder_fails_closed():
    with pytest.raises(BindingError):
        bind("{{value:someone_elses_pension}}", V)


def test_sentence_punctuation_is_not_part_of_a_figure():
    v = MemberValues("M", [MemberValue("cap", "x", 301550.0, "EUR", "sys", "RUN-1", "2026-10-01", "EUR 301,550")])
    assert numeric_fidelity.check("Your capital is EUR 301,550.", v, []).passed


APPROVED = [("The fund moves existing pension entitlements into the new contract. The statutory transition period ends on "
             "1 January 2028. A fee of EUR 25 applies, and 12% of cases need a second review.")]


def test_a_figure_the_approved_passage_writes_the_same_way_may_be_written_by_the_model():
    for text in ("The transition period ends on 1 January 2028.", "It ends in 2028.", "A fee of EUR 25 applies.",
                 "About 12% of cases need a second review.", "Step 1: read the letter."):
        assert numeric_fidelity.untraceable_literals(text, APPROVED) == [], text


@pytest.mark.parametrize("text,expected", [
    ("The transition period ends on 1 January 2031.", ["1 January 2031"]),   # an invented date
    ("It ends in 2031.", ["2031"]),
    ("A fee of EUR 250 applies.", ["EUR 250"]),
    ("You receive EUR 1,412.50 a month.", ["EUR 1,412.50 a month"]),               # a member figure written literally
    ("About 13% of cases need a review.", ["13%"]),
    ("It takes 1 month.", ["1"]),                                            # a lone digit is not the date it appears in
    ("It takes 28 days.", ["28"]),
])
def test_any_other_number_stays_blocked_even_when_approved_content_has_figures(text, expected):
    assert numeric_fidelity.untraceable_literals(text, APPROVED) == expected


def test_nothing_is_allowed_without_approved_content():
    assert numeric_fidelity.untraceable_literals("It ends on 1 January 2028.", []) == ["1 January 2028"]
    assert numeric_fidelity.untraceable_literals("No figures here, and placeholders are removed first.", []) == []


@pytest.mark.parametrize("text", [
    "That is about twenty-five percent less.",
    "You would receive roughly two thousand euros a year.",
    "It is one hundred and fifty euros.",
    "It takes three months.",
    "It takes one month.",
    "About half of your pension moves.",
    "Ongeveer vijfentwintig procent minder.",
    "U krijgt tweeduizend euro per jaar.",
    "Het gaat om honderdvijftig euro.",
    "Dat duurt drie maanden.",
    "Ongeveer de helft van uw pensioen.",
    "Het kost één euro.",
    "Een bedrag van drieëntwintig euro.",
    "Twee miljoen deelnemers.",
])
def test_spelled_quantities_are_blocked(text):
    assert numeric_fidelity.untraceable_literals(text, [])
