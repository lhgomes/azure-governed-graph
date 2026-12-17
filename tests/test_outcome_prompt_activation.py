"""Closed synthetic outcome prompt validation; execute on Azure-hosted CI only."""
import json
from types import SimpleNamespace

import httpx
import pytest

from governedgraph.agents import decision_model
from governedgraph.agents.counsellor import TurnResult
from governedgraph.agents.tools import Trace
from governedgraph.common import domain
from governedgraph.common.config import DATA_DIR
from governedgraph.common.contracts import ContractError, OutcomeOffer
from governedgraph.explainability.store import system_record
from governedgraph.orchestrator.service import OrchestratorService
from governedgraph.orchestrator.state_machine import Event, Journey, State
from governedgraph.orchestrator.store import JourneyRecord


LETTER_QUESTION = "Can you explain the invaren letter in English please?"
GENERAL_QUESTION = ("I don't have the letter with me. Can you please explain what the invaren letter is about "
                    "in general, in English? I really want to understand it better.")
LETTER_REDIRECT = ("I do not have your personal letter here, so please share the sentence or section you want "
                   "explained, leaving out personal details. Your personal transition letter contains your own "
                   "amounts and dates, which are not available to this guide. If a sentence in the letter is unclear, "
                   "you can ask for it to be explained in general terms, or ask a human advisor.")
GENERAL_ANSWER = ("The invaren letter is sent to you at least a month before your pension is converted to the new "
                  "rules. It explains what changes, when the change happens, what it is expected to mean for your "
                  "pension, and where you can ask questions. About six months after the conversion, you receive a new "
                  "overview showing how much pension you have, roughly what you can expect later, and how this has "
                  "changed. Your personal transition letter contains your own amounts and dates, but those personal "
                  "details are not available to this guide.")


@pytest.fixture
def answer_quality(monkeypatch):
    model = SimpleNamespace(calls=[], choice="ANSWERED", probability=0.99)
    monkeypatch.setattr(decision_model, "_decision_endpoint", lambda: ("https://synthetic.example", "decision-v1"))

    def send(_tools, _endpoint, body, _call):
        model.calls.append(body)
        if model.choice is None:
            raise httpx.ReadTimeout("Decision request timed out")
        return {
            "model": "microsoft-decision-1.1",
            "usage": {"input_tokens": 12, "output_tokens": 1},
            "answers": {"answer_quality": {
                "type": "choice", "choice": model.choice, "probabilities": {model.choice: model.probability},
            }},
        }

    monkeypatch.setattr(decision_model, "_send", send)
    return model


def _synthetic_outcome_context():
    journey = Journey("J-outcome-prompt", "MBR-synthetic", channel="chat")
    journey.fire(Event.DISCLOSED_AND_AUTHENTICATED)
    journey.fire(Event.INTENT_IN_SCOPE)
    previous = len(journey.events)
    audit = system_record(journey, "a" * 32, "explanation")
    journey.fire(Event.NO_TEACH_BACK)
    journey.record_response(audit.response_id, previous)
    counsellor = SimpleNamespace(tools=SimpleNamespace(trace=Trace(audit_record=audit), journey=journey), journey=journey)
    result = TurnResult(GENERAL_ANSWER, State.RESOLVED.value, audit_status="committed")
    return counsellor, result, JourneyRecord(journey)


def test_host_outcome_wording_is_closed_and_localized():
    vocabulary = domain.vocabulary()
    assert vocabulary["version"] == "1.6"
    assert set(vocabulary["outcome_check"]) == set(vocabulary["response_languages"]) == {"en", "nl"}
    assert vocabulary["outcome_check_approval_ref"] is None
    for language, wording in vocabulary["outcome_check"].items():
        offer = OutcomeOffer("a" * 32, language, vocabulary["version"], **wording)
        assert offer.question == wording["question"]
        assert offer.yes != offer.no
        with pytest.raises(ContractError):
            OutcomeOffer("a" * 32, language, vocabulary["version"], **{**wording, "no": wording["yes"]})
        with pytest.raises(ContractError):
            OutcomeOffer("a" * 32, language, "1.1", **wording)


def test_synthetic_dev_activation_is_required(monkeypatch, answer_quality):
    counsellor, result, record = _synthetic_outcome_context()
    engine = object.__new__(OrchestratorService)
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-prod")
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")
    assert engine._offer_outcome(counsellor, result, record, GENERAL_QUESTION) is None
    assert not record.journey.events[-1].outcome_offered
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-dev")
    monkeypatch.delenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK")
    assert engine._offer_outcome(counsellor, result, record, GENERAL_QUESTION) is None
    assert not answer_quality.calls
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")
    offered = engine._offer_outcome(counsellor, result, record, GENERAL_QUESTION)
    assert offered is not None
    assert offered.response_id == "a" * 32
    assert result.text.endswith(offered.question)
    assert record.journey.events[-1].outcome_offered
    assert record.journey.events[-1].outcome_version == "1.6"


@pytest.mark.parametrize("question,text,choice,probability", [
    (LETTER_QUESTION, LETTER_REDIRECT, "NOT_ANSWERED", 0.99),
    (LETTER_QUESTION, "Please share the part you want explained. Which sentence would you like help with?",
     "NOT_ANSWERED", 0.99),
    (GENERAL_QUESTION, "The letter tells you where you can ask questions.", "PARTIALLY_ANSWERED", 0.99),
    (GENERAL_QUESTION, GENERAL_ANSWER + " Would you like me to explain the timing?", "AWAITING_REPLY", 0.99),
    (GENERAL_QUESTION, GENERAL_ANSWER, "ANSWERED", 0.6),
    (GENERAL_QUESTION, GENERAL_ANSWER, "INVALID_VERDICT", 0.99),
    (GENERAL_QUESTION, GENERAL_ANSWER, None, 0.0),
])
def test_b5_feedback_requires_a_confident_answer_without_a_pending_reply(
        monkeypatch, answer_quality, question, text, choice, probability):
    counsellor, result, record = _synthetic_outcome_context()
    result.text = text
    answer_quality.choice, answer_quality.probability = choice, probability
    engine = object.__new__(OrchestratorService)
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-dev")
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")

    assert engine._offer_outcome(counsellor, result, record, question) is None
    assert result.text == text
    assert result.audit_status == "committed" and not result.escalated
    assert not record.journey.events[-1].outcome_offered
    request, = answer_quality.calls
    assert json.loads(request["state"]) == {"customer_question": question, "agent_response": text}


@pytest.mark.parametrize("bad_wording", [
    {"en": {"question": "Did this answer 123?", "yes": "Yes", "no": "No", "skip": "Skip"}},
    {"en": {"question": "Did this answer your question?", "yes": "Yes", "no": "Yes", "skip": "Skip"}},
    {"en": {"question": "Did this answer your question?", "yes": "Yes", "no": "No", "skip": ""}},
])
def test_malformed_feedback_vocabularies_fail_closed(tmp_path, bad_wording):
    vocabulary = json.loads((DATA_DIR / "catalogue" / "vocabulary_v1.json").read_text())
    vocabulary["outcome_check"].update(bad_wording)
    path = tmp_path / "catalogue"
    path.mkdir()
    (path / "vocabulary_v1.json").write_text(json.dumps(vocabulary))
    with pytest.raises(domain.DomainPackError):
        domain.vocabulary(tmp_path)


def _confirmed_teach_back_context(channel="chat"):
    journey = Journey("J-outcome-bridge", "MBR-synthetic", channel=channel)
    journey.fire(Event.DISCLOSED_AND_AUTHENTICATED)
    journey.fire(Event.INTENT_IN_SCOPE)
    previous = len(journey.events)
    journey.fire(Event.RESPONSE_DELIVERED)
    journey.record_response("b" * 32, previous)
    journey.fire(Event.TEACH_BACK_PASSED)
    journey.record_response("c" * 32, len(journey.events) - 1)
    explanation = SimpleNamespace(response_id="b" * 32, response_kind="explanation")
    confirmation = SimpleNamespace(response_id="c" * 32, response_kind="acknowledgment")
    trace = SimpleNamespace(audit_record=confirmation, values=None, content_texts=[])
    counsellor = SimpleNamespace(tools=SimpleNamespace(trace=trace, auth_ref="x"), journey=journey, step_up_verified=True)
    result = SimpleNamespace(state=State.RESOLVED.value, escalated=False, audit_status="committed",
                             text="Thank you. If anything else comes to mind, you can ask a person at any time.", fidelity=None)
    return counsellor, result, JourneyRecord(journey), explanation


def test_b5_the_check_after_a_confirmed_teach_back_names_the_explanation_it_is_about(monkeypatch, answer_quality):
    counsellor, result, record, explanation = _confirmed_teach_back_context()
    engine = object.__new__(OrchestratorService)
    engine._explanation = lambda *_: explanation
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-dev")
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")
    offer = engine._offer_outcome(counsellor, result, record, "It tells me what changes under the new rules.")
    assert not answer_quality.calls  # The teach-back verdict pertains to the earlier explanation.
    assert offer is not None
    assert offer.response_id == "b" * 32  # the check belongs to the explanation, not the thank-you
    assert result.text.endswith(f"A quick question about my earlier explanation. {offer.question}")
    assert result.text.count("A quick question") == 1
    from dataclasses import asdict

    from governedgraph.voice.voice_live_bridge import VoiceReply

    VoiceReply(text=result.text, state=result.state, outcome_offer=asdict(offer), response_id="b" * 32,
               journey_id="J-outcome-bridge", strategy_id="S5", audit_status="committed")  # the spoken-reply contract needs the text to end with the approved question


@pytest.mark.parametrize("reply", [
    GENERAL_ANSWER,
    'Under "What changes?" the letter explains the conversion to the new rules, what it may mean for your '
    "pension, when it happens, and where to ask for help.",
])
def test_b5_a_check_on_an_ordinary_answer_gets_no_bridge(monkeypatch, answer_quality, reply):
    counsellor, result, record = _synthetic_outcome_context()
    result.text = reply
    engine = object.__new__(OrchestratorService)
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-dev")
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")
    offer = engine._offer_outcome(counsellor, result, record, GENERAL_QUESTION)
    assert offer is not None
    assert result.text == f"{reply}\n\n{offer.question}"
    request, = answer_quality.calls
    assert json.loads(request["state"]) == {"customer_question": GENERAL_QUESTION, "agent_response": reply}
    assert result.model_rounds == 1


def test_b2_the_feedback_judge_does_not_receive_figures(monkeypatch, answer_quality):
    counsellor, result, record = _synthetic_outcome_context()
    result.text = "Your transition takes effect on 1 January 2027."
    counsellor.tools.trace.content_texts = [result.text]
    engine = object.__new__(OrchestratorService)
    monkeypatch.setenv("AZURE_ENV_NAME", "gg-dev")
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_OUTCOME_CHECK", "true")

    offer = engine._offer_outcome(counsellor, result, record, "Does my transition start on 1 January 2027?")
    assert offer is not None
    assert result.text.startswith("Your transition takes effect on 1 January 2027.")
    request, = answer_quality.calls
    assert json.loads(request["state"]) == {
        "customer_question": "Does my transition start on [number] January [number]?",
        "agent_response": "Your transition takes effect on [number] January [number].",
    }
