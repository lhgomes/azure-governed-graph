"""Foundry hosted-agent entry point for the governed conversation engine (voice_conversation_engine 1.0.0).

Run in its own image: the AgentServer SDK pins newer OpenTelemetry than the audited runtime, so it is
listed only in requirements-voice-engine.txt and imported here, never by the orchestrator or presenter.
"""
from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from azure.ai.agentserver.invocations.voice import (
    EndCall,
    InputDataPart,
    InputTextPart,
    ResponseAccepted,
    ResponseCancelled,
    ResponseCreated,
    ResponseDone,
    ResponseDropped,
    ResponseNone,
    ResponseOutputDataDone,
    ResponseOutputTextDelta,
    ResponseOutputTextDone,
    ResponseTimeout,
    Session,
    SessionDisconnected,
    SessionEnd,
    SessionReady,
    SessionRejected,
    SessionStart,
    UserBargeIn,
    UserMessage,
    UserNoInput,
    VoiceAgentServerHost,
    new_item_id,
    new_response_id,
)

from governedgraph.voice.conversation_engine import (
    EngineTransport,
    GovernedConversationEngine,
    MemberBinding,
)

ORCHESTRATOR_URL_ENV = "GOVERNEDGRAPH_ORCHESTRATOR_URL"
BINDING_ENV = "GOVERNEDGRAPH_VOICE_ENGINE_BINDING"
SIMULATION_ENV = "GOVERNEDGRAPH_VOICE_ENGINE_SIMULATION"



class SdkTransport(EngineTransport):
    def __init__(self, session: Session):
        self.session = session

    def new_response_id(self) -> str:
        return new_response_id()

    def new_item_id(self) -> str:
        return new_item_id()

    async def ready(self) -> None:
        await self.session.send(SessionReady())

    async def reject(self, code: str, *, retriable: bool) -> None:
        await self.session.send(SessionRejected(code=code, retriable=retriable))

    async def created(self, response_id, *, in_reply_to, admission_timeout_ms=None, supersede_key=None) -> None:
        await self.session.send(ResponseCreated(response_id=response_id, in_reply_to=in_reply_to,
                                                admission_timeout_ms=admission_timeout_ms,
                                                supersede_key=supersede_key))

    async def delta(self, response_id: str, item_id: str, text: str) -> None:
        await self.session.send(ResponseOutputTextDelta(response_id=response_id, item_id=item_id, delta=text))

    async def text_done(self, response_id: str, item_id: str, text: str) -> None:
        await self.session.send(ResponseOutputTextDone(response_id=response_id, item_id=item_id, text=text))

    async def data_done(self, response_id: str, item_id: str, data: dict) -> None:
        await self.session.send(ResponseOutputDataDone(response_id=response_id, item_id=item_id, data=data))

    async def done(self, response_id: str) -> None:
        await self.session.send(ResponseDone(response_id=response_id))

    async def none(self, in_reply_to: tuple[str, ...], reason: str) -> None:
        await self.session.send(ResponseNone(in_reply_to=in_reply_to, reason=reason))

    async def end_call(self, reason: str) -> None:
        await self.session.send(EndCall(reason=reason))


def _utterance(event: UserMessage) -> str | None:
    """Final transcript text only; structured data is never member input."""
    if any(isinstance(part, InputDataPart) for part in event.content):
        return None
    return "".join(part.text for part in event.content if isinstance(part, InputTextPart))


def create_app(client: httpx.AsyncClient, binding: MemberBinding | None = None,
               **host_options: Any) -> VoiceAgentServerHost:
    engine = GovernedConversationEngine(client, binding, emit_progress=binding is not None)
    app = VoiceAgentServerHost(**host_options)
    transports: dict[Session, SdkTransport] = {}

    def transport(session: Session) -> SdkTransport:
        return transports.setdefault(session, SdkTransport(session))

    @app.on_session_start
    async def session_start(session: Session, event: SessionStart) -> None:
        await engine.start(transport(session), event.protocol_version, event.caller)

    @app.on_user_message
    async def user_message(session: Session, event: UserMessage) -> None:
        await engine.message(transport(session), event.item_id, _utterance(event))

    @app.on_user_no_input
    async def user_no_input(session: Session, event: UserNoInput) -> None:
        await engine.no_input(transport(session), event.item_id, event.count)

    @app.on_user_barge_in
    async def user_barge_in(session: Session, event: UserBargeIn) -> None:
        await engine.interrupted(transport(session), event.response_id)

    @app.on_response_cancelled
    async def response_cancelled(session: Session, event: ResponseCancelled) -> None:
        await engine.interrupted(transport(session), event.response_id)

    @app.on_response_timeout
    async def response_timeout(session: Session, event: ResponseTimeout) -> None:
        await engine.interrupted(transport(session), event.response_id)

    @app.on_response_accepted
    async def response_accepted(session: Session, event: ResponseAccepted) -> None:
        await engine.accepted(transport(session), event.response_id)

    @app.on_response_dropped
    async def response_dropped(session: Session, event: ResponseDropped) -> None:
        await engine.dropped(transport(session), event.response_id)

    @app.on_session_end
    async def session_end(session: Session, event: SessionEnd) -> None:
        await engine.end(transport(session))
        transports.pop(session, None)

    @app.on_disconnect
    async def disconnected(session: Session, event: SessionDisconnected) -> None:
        await engine.end(transport(session))
        transports.pop(session, None)

    @app.shutdown_handler
    async def shutdown() -> None:
        await client.aclose()

    return app


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
    client = httpx.AsyncClient(base_url=os.environ[ORCHESTRATOR_URL_ENV].rstrip("/") + "/",
                               timeout=120, follow_redirects=False)
    create_app(client, _binding()).run()


def _binding() -> MemberBinding | None:
    """The gg-dev stand-in is selected explicitly; otherwise every session is rejected (fail closed)."""
    if os.getenv(BINDING_ENV) != "dev-issuer":
        return None
    from azure.identity.aio import DefaultAzureCredential

    from governedgraph.voice.dev_member_binding import DevIssuerMemberBinding

    return DevIssuerMemberBinding(DefaultAzureCredential(), httpx.AsyncClient(timeout=30, follow_redirects=False),
                                  simulation_id=os.getenv(SIMULATION_ENV) or None)


if __name__ == "__main__":
    main()
