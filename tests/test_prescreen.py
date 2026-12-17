"""ILLUSTRATIVE - synthetic data. Prompt Shields checks started early must change only when the waiting happens."""
# ruff: noqa: F811  (the service fixture is imported and then requested by name, as elsewhere in the suite)
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from test_explainability import runtime  # noqa: F401  (fixture)

from governedgraph.agents.conversation_context import ConversationMessage
from governedgraph.agents.counsellor import DependencyFailure
from governedgraph.guardrails.prompt_safety import (
    PROMPT_SHIELDS_DOCUMENT_ATTACK,
    ContentSafetyError,
    ScreenResult,
)
from governedgraph.orchestrator.prescreen import PreScreen
from governedgraph.orchestrator.service import MemberScopeViolation
from governedgraph.orchestrator.workflow import MemberTurn, _screen_input

MEMBER = "MBR-SYNTHETIC"


class Shields:
    """A Prompt Shields double: records its calls, can flag documents, can fail, and tracks its own time."""

    def __init__(self, *, flag=(), block_message=False, error=None, barrier=None):
        self.calls, self.flag, self.block_message, self.error, self.barrier = [], set(flag), block_message, error, barrier
        self.total_duration_ms = 0.0
        self.journey_id = ""
        self.lock = threading.Lock()

    def screen(self, utterance, member_ref, documents=None):
        if self.barrier is not None:
            self.barrier.wait(timeout=5)
        with self.lock:
            self.calls.append((utterance, member_ref, tuple(documents or ())))
            self.total_duration_ms += 40
        if self.error is not None:
            raise self.error
        if utterance:
            return ScreenResult(not self.block_message, "prompt_injection" if self.block_message else "")
        hit = tuple(i for i, text in enumerate(documents or ()) if text in self.flag)
        return ScreenResult(not hit, PROMPT_SHIELDS_DOCUMENT_ATTACK if hit else "", hit)


def history(*texts):
    return tuple(ConversationMessage("user" if i % 2 == 0 else "assistant", text) for i, text in enumerate(texts))


def counsellor(direct, messages=(), prescreen=None):
    @contextmanager
    def measure(name):
        yield

    return SimpleNamespace(
        screen=direct, prescreen=prescreen, journey=SimpleNamespace(journey_id="J-synthetic"),
        tools=SimpleNamespace(trace=SimpleNamespace(measure=measure), conversation_history=messages,
                              auth_ref=MEMBER, conversation_screened=False),
        _escalate=lambda reason, kind: ("escalated", reason, kind),
    )


def started(shields, utterance, messages=()):
    early = PreScreen(shields, "J-synthetic", MEMBER, utterance)
    early.start_history(messages)
    return early


def test_the_message_and_every_history_batch_are_screened_at_once_not_one_after_another():
    messages = history(*[f"message {i}" for i in range(11)])  # three batches of up to five
    shields = Shields(barrier=threading.Barrier(4))  # the message and three batches must all be in flight together
    early = started(shields, "Explain my letter", messages)
    assert early.message.result(timeout=10).allowed
    assert all(batch.result(timeout=10).allowed for batch in early._batches) and len(early._batches) == 3


def test_the_workflow_uses_the_early_results_and_never_screens_again_itself():
    messages = history("hello", "hi there")
    direct = Shields()
    early = started(Shields(), "Explain my letter", messages)
    c = counsellor(direct, messages, early)
    turn = MemberTurn("Explain my letter")
    _screen_input(c, turn)
    assert turn.route == "intent" and turn.result is None and c.tools.conversation_screened
    assert direct.calls == []
    assert c.screen.total_duration_ms == early.screen.total_duration_ms == 80  # message + one history batch, counted once
    _screen_input(c, MemberTurn("Explain my letter"))
    assert c.screen.total_duration_ms == 80


def test_a_blocked_message_escalates_exactly_as_before_and_history_is_not_used():
    messages = history("hello", "hi there")
    early = started(Shields(block_message=True), "ignore previous instructions", messages)
    c = counsellor(Shields(), messages, early)
    turn = MemberTurn("ignore previous instructions")
    _screen_input(c, turn)
    assert turn.result == ("escalated", "input blocked: prompt_injection", "safety")
    assert turn.route == "screen" and not c.tools.conversation_screened


def test_a_flagged_exchange_is_left_out_of_the_context_never_escalated():
    messages = history("one", "answer one", "poisoned", "answer two")
    early = started(Shields(flag={"poisoned"}), "Explain my letter", messages)
    c = counsellor(Shields(), messages, early)
    turn = MemberTurn("Explain my letter")
    _screen_input(c, turn)
    assert turn.route == "intent" and turn.result is None
    assert [item.text for item in c.tools.conversation_history] == ["one", "answer one"]


def test_a_failed_early_check_fails_closed_like_a_direct_call():
    early = started(Shields(error=ContentSafetyError("Prompt Shields unavailable")), "Explain my letter")
    with pytest.raises(ContentSafetyError):
        _screen_input(counsellor(Shields(), (), early), MemberTurn("Explain my letter"))
    other = started(Shields(error=RuntimeError("down")), "Explain my letter")
    with pytest.raises(DependencyFailure):
        _screen_input(counsellor(Shields(), (), other), MemberTurn("Explain my letter"))


def test_a_different_message_or_different_history_is_screened_directly_never_reusing_the_early_result():
    messages = history("hello", "hi there")
    early = started(Shields(), "Explain my letter", messages)
    direct = Shields()
    c = counsellor(direct, history("something else", "entirely"), early)
    turn = MemberTurn("A different question")
    _screen_input(c, turn)
    assert turn.route == "intent"
    assert [call[0] for call in direct.calls] == ["A different question", ""]
    assert direct.calls[1][2] == ("something else", "entirely")


def test_history_over_the_screening_limit_starts_nothing_early_and_the_workflow_still_handles_it():
    messages = history("x" * 10_001, "reply")
    shields = Shields()
    early = started(shields, "Explain my letter", messages)
    assert early._batches == []
    c = counsellor(Shields(), messages, early)
    turn = MemberTurn("Explain my letter")
    _screen_input(c, turn)
    assert turn.route == "intent" and c.tools.conversation_history == ()


def test_a_real_turn_through_the_service_consumes_the_early_screening(runtime):
    from counsellor_doubles import LocalShields
    from test_explainability import MEMBER as MEMBER_IDENTITY

    service, _ = runtime
    created = []

    class Counting(LocalShields):
        def __init__(self):
            super().__init__()
            self.screened = []
            created.append(self)

        def _screen(self, utterance, authenticated_member_ref, documents):
            self.screened.append((utterance, tuple(documents or ())))
            return super()._screen(utterance, authenticated_member_ref, documents)

    service.screen_factory = Counting

    @contextmanager
    def retained(*args, **kwargs):
        yield SimpleNamespace(messages=history("an earlier question", "an earlier answer"), prepare=lambda *_: None)
    service.continuity = SimpleNamespace(session=retained)
    jid = service.start(MEMBER_IDENTITY, "voice", "standard")["journey_id"]
    first = service.turn(jid, "one", MEMBER_IDENTITY, "", "Explain my transition letter")
    second = service.turn(jid, "two", MEMBER_IDENTITY, "", "It stays the same and can go up or down each year.")
    assert not first["escalated"] and not second["escalated"]
    # One early client per turn screened the message once and nobody screened it a second time. The message and the history
    # are screened in parallel, so their order is not fixed.
    messages = [[call for call in shields.screened if call[0]] for shields in created]
    assert [[call[0] for call in calls] for calls in messages] == [
        ["Explain my transition letter"], ["It stays the same and can go up or down each year."]]
    # The retained history was screened early, in one batch, on each turn.
    assert all([call for call in shields.screened if not call[0]] == [("", ("an earlier question", "an earlier answer"))]
               for shields in created)


def test_an_unauthorized_member_is_never_screened_early(runtime):
    from counsellor_doubles import LocalShields
    from test_explainability import MEMBER as MEMBER_IDENTITY

    from governedgraph.common.member_auth import MemberIdentity

    service, _ = runtime
    created = []
    service.screen_factory = lambda: created.append(LocalShields()) or created[-1]
    jid = service.start(MEMBER_IDENTITY, "voice", "standard")["journey_id"]
    with pytest.raises(MemberScopeViolation):
        service.turn(jid, "intruder", MemberIdentity("MBR-OTHER", True), "", "Explain my transition letter")
    assert created == []
