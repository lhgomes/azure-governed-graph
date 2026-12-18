from governedgraph.learning.ranking_pipeline import StrategyEvidence, load_thresholds
from governedgraph.learning.segment_watch import segment_watch


def evidence_for(rows):
    evidence = {}
    for key_id, sid, interactions, resolved in rows:
        evidence.setdefault(key_id, {})[sid] = StrategyEvidence(sid, interactions, resolved, interactions - resolved)
    return evidence


def test_b6_exactly_one_runtime_segment_warning():
    evidence = evidence_for([
        ("first_contact|transition_impact_question|voice|standard", "S1", 1500, 990),
        ("first_contact|transition_impact_question|chat|standard", "S1", 600, 384),
        ("first_contact|transition_impact_question|chat|english", "S1", 400, 200),
    ])
    warnings = segment_watch(evidence, load_thresholds())
    english = [w for w in warnings if w["dimension"] == "accessibility_mode"]
    assert len(english) == 1
    assert english[0]["segment"] == "english"
    assert english[0]["gap_pts"] == 15.4
    assert abs(english[0]["z"] - 5.86) < 0.05


def test_b6_channel_chat_against_rest_has_no_warning():
    evidence = evidence_for([
        ("first_contact|transition_impact_question|voice|standard", "S1", 1500, 990),
        ("first_contact|transition_impact_question|chat|standard", "S1", 600, 384),
        ("first_contact|transition_impact_question|chat|english", "S1", 400, 200),
    ])
    chat = [w for w in segment_watch(evidence, load_thresholds())
            if w["dimension"] == "channel" and w["segment"] == "chat"]
    assert chat == []
