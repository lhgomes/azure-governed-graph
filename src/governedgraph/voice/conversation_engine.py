"""Governed conversation engine: a Foundry voice agent is the frontend, the governed journey stays the brain.

Voice Live owns speech recognition, turn-taking, synthesis and playback. This engine receives only final
transcripts and answers with text that the orchestrator has already fully gated (B1-B10), so no model
text is spoken that the guardrails did not check. It has no model client, tools or instructions of its own.
Transport-independent by design: `conversation_engine_host` adapts it to the Foundry AgentServer SDK.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from governedgraph.common.contracts import ContractError
from governedgraph.voice.voice_live_bridge import (
    OrchestratorChannel,
    VoiceError,
    checked_sentences,
)

PROTOCOL_VERSION = "1.0"
MAX_UTTERANCE_CHARS = 4000
MAX_REPLY_CHARS = 16000
MAX_INPUTS_PER_SESSION = 500
MAX_QUEUED_INPUTS = 16
MAX_DISCLOSURE_ATTEMPTS = 3
DISCLOSURE_ADMISSION_MS = 5000
HANDOVER_UTTERANCE = "I want a human advisor"
log = logging.getLogger("governedgraph.voice.engine")


class EngineTransport(Protocol):
    """One Bridge session's outbound side. The SDK adapter implements it; tests use a recording double."""

    def new_response_id(self) -> str: ...
    def new_item_id(self) -> str: ...
    async def ready(self) -> None: ...
    async def reject(self, code: str, *, retriable: bool) -> None: ...
    async def created(self, response_id: str, *, in_reply_to: tuple[str, ...] | None,
                      admission_timeout_ms: int | None = None, supersede_key: str | None = None) -> None: ...
    async def delta(self, response_id: str, item_id: str, text: str) -> None: ...
    async def text_done(self, response_id: str, item_id: str, text: str) -> None: ...
    async def data_done(self, response_id: str, item_id: str, data: dict) -> None: ...
    async def done(self, response_id: str) -> None: ...
    async def none(self, in_reply_to: tuple[str, ...], reason: str) -> None: ...
    async def end_call(self, reason: str) -> None: ...


@dataclass(frozen=True)
class BoundMember:
    """A verified member, bound by the authenticated channel host; the token never comes from the model.

    `refresh`, when given, renews the bearer and is awaited before every orchestrator call.
    """
    token: Callable[[], str]
    accessibility_mode: str = "standard"
    language: str | None = None
    contact_type: str = "first_contact"
    refresh: Callable[[], Awaitable[None]] | None = None


class MemberBinding(Protocol):
    """Resolves the verified member for a Bridge session, or None to fail closed (nobody is served)."""

    async def authenticate(self, caller: Mapping | None) -> BoundMember | None: ...


class UnboundMemberBinding:
    """Default: Foundry does not yet deliver an authenticated end-user credential to a conversation engine."""

    async def authenticate(self, caller: Mapping | None) -> BoundMember | None:
        return None


@dataclass
class _Session:
    transport: EngineTransport
    channel: OrchestratorChannel
    refresh: Callable[[], Awaitable[None]] | None = None
    journey_id: str = ""
    disclosure: str = ""
    disclosure_id: str | None = None
    disclosure_attempts: int = 0
    disclosed: bool = False
    handed_over: bool = False
    closed: bool = False
    seen: set[str] = field(default_factory=set)
    interrupted: set[str] = field(default_factory=set)
    inputs: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_QUEUED_INPUTS))
    worker: asyncio.Task | None = None


def _key_paths(value, prefix: str = "", depth: int = 0) -> list[str]:
    """Key names only, never values: shows where the platform puts caller context without logging any of it."""
    if not isinstance(value, Mapping) or depth > 3:
        return []
    paths = []
    for key in sorted(value, key=str)[:20]:
        path = f"{prefix}{key}"
        paths += [path, *_key_paths(value[key], path + ".", depth + 1)]
    return paths


def _stable_id(prefix: str, *parts: str) -> str:
    return prefix + hashlib.sha256(":".join(parts).encode()).hexdigest()[:32]


def reply_progress(reply) -> dict:
    """The closed, figure-free turn evidence the dev demo shows; the reply text is never repeated in it."""
    return {"state": reply.state, "strategy": reply.strategy_id, "suspended": reply.suspended, "ranked": reply.ranked,
            "snapshot_id": reply.snapshot_id, "audit_status": reply.audit_status, "request_id": reply.request_id,
            "arm": reply.arm, "journey_id": reply.journey_id, "workflow_steps": reply.workflow_steps,
            "composition_source": reply.composition_source, "turn_trace": reply.turn_trace,
            "escalated": reply.escalated,
            **({"response_id": reply.response_id} if reply.response_id is not None else {}),
            **({"outcome_offer": reply.outcome_offer} if reply.outcome_offer is not None else {}),
            **({"learning_feedback": reply.learning_feedback} if reply.learning_feedback is not None else {})}


class GovernedConversationEngine:
    def __init__(self, client: httpx.AsyncClient, binding: MemberBinding | None = None, *, emit_progress: bool = False):
        self.client = client
        self.emit_progress = emit_progress
        self.binding = binding or UnboundMemberBinding()
        self._sessions: dict[int, _Session] = {}

    def _active(self, transport: EngineTransport) -> _Session | None:
        session = self._sessions.get(id(transport))
        return session if session is not None and not session.closed else None

    async def start(self, transport: EngineTransport, protocol_version: str, caller: Mapping | None) -> None:
        log.info("voice_engine_session_start caller_keys=%s", _key_paths(caller))
        if protocol_version != PROTOCOL_VERSION:
            await transport.reject("protocol_mismatch", retriable=False)
            return
        try:
            member = await self.binding.authenticate(caller)
        except (VoiceError, httpx.HTTPError, OSError, TimeoutError):
            await transport.reject("member_binding_failed", retriable=True)
            return
        if member is None:
            log.error("voice_engine_member_unbound")
            await transport.reject("member_binding_unavailable", retriable=False)
            return
        session = _Session(transport, OrchestratorChannel(self.client, member.token), member.refresh)
        try:
            started = await session.channel.start(
                member.accessibility_mode, channel="voice",
                **({"contact_type": member.contact_type} if member.contact_type != "first_contact" else {}),
                **({"language": member.language} if member.language else {}))
        except (VoiceError, httpx.HTTPError, ContractError, OSError, TimeoutError):
            log.error("voice_engine_journey_start_failed")
            await transport.reject("journey_unavailable", retriable=True)
            return
        session.journey_id, session.disclosure = started.journey_id, started.text
        self._sessions[id(transport)] = session
        await transport.ready()
        await self._offer_disclosure(session)

    async def _offer_disclosure(self, session: _Session) -> None:
        """The orchestrator's approved AI disclosure is the first thing said; input is declined until it is out."""
        session.disclosed = False
        session.disclosure_attempts += 1
        if session.disclosure_attempts > MAX_DISCLOSURE_ATTEMPTS:
            log.error("voice_engine_disclosure_not_delivered", extra={"journey_id": session.journey_id})
            await self._close(session, "disclosure_not_delivered")
            return
        session.disclosure_id = session.transport.new_response_id()
        await session.transport.created(session.disclosure_id, in_reply_to=None,
                                        admission_timeout_ms=DISCLOSURE_ADMISSION_MS,
                                        supersede_key="ai-disclosure")

    async def accepted(self, transport: EngineTransport, response_id: str) -> None:
        session = self._active(transport)
        if session is None or response_id != session.disclosure_id:
            return
        await self._send_text(session, response_id, session.disclosure)
        if response_id not in session.interrupted:
            session.disclosed = True

    async def dropped(self, transport: EngineTransport, response_id: str) -> None:
        session = self._active(transport)
        if session is not None and response_id == session.disclosure_id:
            await self._offer_disclosure(session)

    async def interrupted(self, transport: EngineTransport, response_id: str) -> None:
        """Barge-in, cancellation or timeout. Nothing heard is replayed, logged or learned from (B4)."""
        session = self._active(transport)
        if session is None:
            return
        session.interrupted.add(response_id)
        log.info("voice_engine_response_interrupted", extra={"journey_id": session.journey_id})
        if response_id == session.disclosure_id:
            await self._offer_disclosure(session)

    async def message(self, transport: EngineTransport, item_id: str, text: str | None) -> None:
        """Queue the input. Replies and declines must answer the oldest unanswered input, so one worker takes them in order."""
        session = self._active(transport)
        if session is None or item_id in session.seen:
            return
        if len(session.seen) >= MAX_INPUTS_PER_SESSION or session.inputs.full():
            await self._close(session, "session_input_limit")
            return
        session.seen.add(item_id)
        session.inputs.put_nowait((item_id, text))
        if session.worker is None:
            # Return promptly so barge-in and cancellation events can still be received.
            session.worker = asyncio.create_task(self._work(session))

    async def _work(self, session: _Session) -> None:
        while not session.closed:
            item_id, text = await session.inputs.get()
            try:
                reason = (
                    "unsupported_input" if text is None
                    else "invalid_input" if not text.strip() or len(text) > MAX_UTTERANCE_CHARS
                    else "disclosure_pending" if not session.disclosed
                    else None
                )
                if reason is not None:
                    await session.transport.none((item_id,), reason)
                else:
                    await self._turn(session, item_id, text)
            finally:
                session.inputs.task_done()

    async def no_input(self, transport: EngineTransport, item_id: str, count: int) -> None:
        session = self._active(transport)
        if session is None or item_id in session.seen:
            return
        session.seen.add(item_id)
        if count >= 3:
            await self._close(session, "no_input")
        else:
            await transport.none((item_id,), "no_input")

    async def _turn(self, session: _Session, item_id: str, text: str) -> None:
        try:
            await self._renew(session)
            reply = await session.channel.turn(session.journey_id, text, _stable_id("ve-", session.journey_id, item_id))
            if reply.journey_id not in (None, session.journey_id) or len(reply.text) > MAX_REPLY_CHARS:
                raise ContractError("voice response journey or size mismatch")
            if reply.duplicate:
                await session.transport.none((item_id,), "duplicate_turn")
                return
            await self._speak(session, item_id, reply.text, reply_progress(reply) if self.emit_progress else None)
        except asyncio.CancelledError:
            raise
        except (VoiceError, httpx.HTTPError, ContractError, ValueError, OSError, TimeoutError):
            log.error("voice_engine_turn_failed", extra={"journey_id": session.journey_id})
            await self._handover(session, item_id)

    @staticmethod
    async def _renew(session: _Session) -> None:
        if session.refresh is not None:
            await session.refresh()

    async def _handover(self, session: _Session, item_id: str) -> None:
        """B9: a failed turn must never leave the member without a human route."""
        if session.handed_over:
            await self._close(session, "service_unavailable")
            return
        session.handed_over = True
        try:
            await self._renew(session)
            result = await session.channel.turn(session.journey_id, HANDOVER_UTTERANCE,
                                                _stable_id("ve-handover-", session.journey_id))
            if not result.escalated or result.duplicate:
                raise VoiceError("handover was not confirmed")
            await self._speak(session, item_id, result.text)
        except (VoiceError, httpx.HTTPError, ContractError, ValueError, OSError, TimeoutError):
            log.error("voice_engine_handover_failed", extra={"journey_id": session.journey_id})
            await self._close(session, "service_unavailable")

    async def _speak(self, session: _Session, item_id: str, text: str, progress: dict | None = None) -> None:
        """Speak only complete, already gated text; sentences are partitioned, never rewritten."""
        response_id = session.transport.new_response_id()
        await session.transport.created(response_id, in_reply_to=(item_id,))
        await self._send_text(session, response_id, text, progress)

    async def _send_text(self, session: _Session, response_id: str, text: str,
                         progress: dict | None = None) -> None:
        output_id = session.transport.new_item_id()
        for sentence in checked_sentences(text):
            if response_id in session.interrupted or session.closed:
                return
            await session.transport.delta(response_id, output_id, sentence)
        if response_id not in session.interrupted and not session.closed:
            await session.transport.text_done(response_id, output_id, text)
            if progress is not None:
                await session.transport.data_done(response_id, session.transport.new_item_id(), progress)
            await session.transport.done(response_id)

    async def _close(self, session: _Session, reason: str) -> None:
        if session.closed:
            return
        session.closed = True
        self._sessions.pop(id(session.transport), None)
        await session.transport.end_call(reason)

    async def idle(self, transport: EngineTransport) -> None:
        """Wait until every queued input has been answered."""
        session = self._sessions.get(id(transport))
        if session is not None and session.worker is not None:
            await session.inputs.join()

    async def end(self, transport: EngineTransport) -> None:
        session = self._sessions.pop(id(transport), None)
        if session is None:
            return
        session.closed = True
        if session.worker is not None and not session.worker.done():
            session.worker.cancel()
            await asyncio.gather(session.worker, return_exceptions=True)
