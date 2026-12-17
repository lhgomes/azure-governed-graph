"""Prompt Shields checks started early, while the journey and the customer's context load.

The workflow's first step still decides: it takes these results before the intent agent or any model sees the message, so
nothing is used before it has been screened and a failed or blocked check fails closed exactly as a direct call does. Only the
waiting moves: the current message is screened while the state loads, and the retained history (one call per batch) is screened
in parallel as soon as it is loaded instead of one batch after another.
"""
from __future__ import annotations

import contextvars
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor

from governedgraph.agents.conversation_context import screening_batches

_POOL = ThreadPoolExecutor(max_workers=32, thread_name_prefix="prescreen")


def _submit(fn, *args) -> Future:
    future = _POOL.submit(contextvars.copy_context().run, fn, *args)
    # A check nobody consumed (a duplicate request, a closed journey) must not leave an unobserved exception behind.
    future.add_done_callback(lambda done: done.cancelled() or done.exception())
    return future


class PreScreen:
    def __init__(self, screen, journey_id: str, member_ref: str, utterance: str):
        self.screen, self.member_ref, self.utterance = screen, member_ref, utterance
        self.screen.journey_id = journey_id
        self.message: Future = _submit(screen.screen, utterance, member_ref)
        self._documents: list[list[str]] = []
        self._batches: list[Future] = []
        self._accounted = False

    def start_history(self, messages: Sequence) -> None:
        """Screen every history batch at once, with the same documents the workflow would send one after another.

        History the workflow would not screen at all (a message over the Prompt Shields limit) starts nothing here; the
        workflow handles that case itself."""
        from governedgraph.guardrails.prompt_safety import ContentSafetyError

        try:
            batches = list(screening_batches(tuple(messages)))
        except ContentSafetyError:
            return
        self._documents = [list(documents) for documents in batches]
        self._batches = [_submit(self.screen.screen, "", self.member_ref, documents) for documents in batches]

    def message_for(self, utterance: str) -> Future | None:
        return self.message if utterance == self.utterance else None

    def history_batch(self, index: int, documents: list[str]) -> Future | None:
        """The early result for one batch, only if it screened exactly these documents."""
        if index < len(self._batches) and self._documents[index] == list(documents):
            return self._batches[index]
        return None

    def account(self, counsellor_screen) -> None:
        """Count the time spent in Prompt Shields once, as if the workflow had made the calls itself."""
        if not self._accounted:
            self._accounted = True
            counsellor_screen.total_duration_ms += self.screen.total_duration_ms
