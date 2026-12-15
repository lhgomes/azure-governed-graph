"""ILLUSTRATIVE - synthetic data. Runs only where the engine image's AgentServer SDK is installed."""
import asyncio
import json

import httpx
import pytest

pytest.importorskip("azure.ai.agentserver.invocations.voice")

from azure.ai.agentserver.invocations.voice import (
    InputDataPart,
    InputTextPart,
    UserMessage,
)
from azure.ai.agentserver.invocations.voice._codec import encode_outbound_message

from governedgraph.agents.counsellor import DISCLOSURE
from governedgraph.voice import conversation_engine_host as host
from governedgraph.voice.conversation_engine import BoundMember


class RecordingSession:
    def __init__(self):
        self.frames = []

    async def send(self, message):
        self.frames.append(json.loads(encode_outbound_message(message)))


class Binding:
    async def authenticate(self, caller):
        return BoundMember(lambda: "member-token")


def orchestrator(request):
    if request.url.path == "/journeys":
        return httpx.Response(200, json={"journey_id": "j1", "text": DISCLOSURE, "state": "S0"})
    return httpx.Response(200, json={"text": "Your letter explains the transition.", "state": "explaining",
                                     "audit_status": "committed", "journey_id": "j1"})


def test_adapter_emits_only_wire_valid_bridge_frames():
    async def run():
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(orchestrator))
        host.create_app(client, Binding())
        session = RecordingSession()
        transport = host.SdkTransport(session)
        engine = host.GovernedConversationEngine(client, Binding())
        await engine.start(transport, "1.0", None)
        created = session.frames[1]
        await engine.accepted(transport, created["response_id"])
        await engine.message(transport, "in_1", "Explain my letter")
        await engine.idle(transport)
        await engine.no_input(transport, "in_2", 1)
        await engine.message(transport, "in_3", None)
        return session.frames
    frames = asyncio.run(run())
    assert [f["type"] for f in frames][:2] == ["session.ready", "response.created"]
    assert "response.output_text.done" in [f["type"] for f in frames]
    assert [f["type"] for f in frames].count("response.none") == 2


def test_adapter_treats_structured_data_as_no_member_input():
    text = UserMessage(id="m_1", ts="2026-01-01T00:00:00.000Z", item_id="in_1",
                       content=(InputTextPart(text="hello"),))
    data = UserMessage(id="m_2", ts="2026-01-01T00:00:00.000Z", item_id="in_2",
                       content=(InputTextPart(text="hello"), InputDataPart(data={"a": 1})))
    assert host._utterance(text) == "hello"
    assert host._utterance(data) is None
