"""ILLUSTRATIVE - synthetic data. The demo's Foundry voice agent mode, against an in-memory realtime connection."""
import asyncio
import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from governedgraph.common.contracts import ContractError
from governedgraph.voice import agent_session, presenter
from governedgraph.voice.agent_session import AgentSession
from governedgraph.voice.voice_live_bridge import VoiceError

PCM = b"\x01\x00" * 2400


def audio_delta(data=PCM):
    return {"type": "response.output_audio.delta", "delta": base64.b64encode(data).decode()}


def spoken(text, *, progress=None):
    events = [audio_delta(), {"type": "response.output_audio_transcript.done", "transcript": text}]
    if progress is not None:
        events.append({"type": "response.invocation.delta", "delta": progress})
    return [*events, {"type": "response.done", "response": {"status": "completed"}}]


def heard(text):
    return {"type": "conversation.item.input_audio_transcription.completed", "transcript": text}


class Connection:
    """Events are delivered up front, or, with `after_audio`, only once the caller's audio arrives."""

    def __init__(self, *events, after_audio=()):
        self.events, self.appended, self.after_audio = list(events), [], list(after_audio)
        self.input_audio_buffer = SimpleNamespace(append=self._append)
        self.items, self.updates, self.responses = [], [], []
        self.conversation = SimpleNamespace(item=SimpleNamespace(create=self._create))
        self.response = SimpleNamespace(create=self._respond)
        self.session = SimpleNamespace(update=self._update)

    async def _create(self, *, item):
        self.items.append(item)

    async def _respond(self):
        self.responses.append(1)
        self.events, self.after_audio = self.events + self.after_audio, []

    async def _update(self, *, session):
        self.updates.append(session)

    async def _append(self, *, audio):
        self.appended.append(audio)
        self.events, self.after_audio = self.events + self.after_audio, []

    async def recv(self):
        while not self.events:
            await asyncio.sleep(0.005)
        return self.events.pop(0)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(agent_session, "SETTLE_SECONDS", 0.01)
    monkeypatch.setattr(agent_session, "PENDING_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(agent_session, "CHUNK_PACING_SECONDS", 0)


def test_the_opening_is_the_engine_disclosure_and_nothing_is_composed_here():
    reply = asyncio.run(AgentSession(Connection(*spoken("I am an AI guide."))).opening(timeout=2))
    assert reply.text == "I am an AI guide." and reply.pcm == PCM and reply.progress is None and reply.responses == 1


def test_a_caller_turn_collects_what_was_heard_the_reply_and_the_turn_evidence():
    connection = Connection(heard("Explain my letter"), *spoken("Here is the explanation.", progress={"state": "explaining"}))
    reply = asyncio.run(AgentSession(connection).say(PCM, timeout=2))
    assert (reply.heard, reply.text, reply.progress) == ("Explain my letter", "Here is the explanation.", {"state": "explaining"})
    sent = b"".join(connection.appended)
    assert sent.startswith(PCM) and len(sent) > len(PCM) and not sent[len(PCM):].strip(b"\0")


def test_two_utterances_from_one_turn_wait_for_both_answers_in_order():
    connection = Connection(heard("Hello"), heard("Explain my letter"), *spoken("Hi."), *spoken("The explanation."))
    reply = asyncio.run(AgentSession(connection).say(PCM, timeout=2))
    assert reply.heard == "Hello Explain my letter" and reply.text == "Hi. The explanation." and reply.responses == 2
    assert reply.pcm == PCM * 2


@pytest.mark.parametrize("events", [
    [{"type": "error", "error": {"message": "do not leak"}}],
    [heard("x"), {"type": "response.done", "response": {"status": "failed"}}],
    [],
])
def test_agent_failures_are_explicit_voice_errors_never_silent(events):
    with pytest.raises(VoiceError):
        asyncio.run(AgentSession(Connection(*events)).say(PCM, timeout=0.2))


def test_agent_mode_starts_a_first_contact_with_no_script_or_selection():
    assert presenter.SessionRequest.from_dict({"mode": "agent"}).mode == "agent"
    for extra in ({"contact_type": "second_contact"}, {"script": {"opening": "x", "teach_back_answer": "y"}},
                  {"simulation_id": "p1"}, {"language": "en"}):
        with pytest.raises(ContractError):
            presenter.SessionRequest.from_dict({"mode": "agent", **extra})


def test_the_agent_name_matches_the_one_the_delivery_publishes():
    from scripts import voice_agent

    assert agent_session.AGENT_NAME == voice_agent.VOICE


class Socket:
    def __init__(self, *incoming):
        self.sent, self.audio_ids, self.incoming = [], [], list(incoming)

    async def send_json(self, body):
        self.sent.append(body)
        if body.get("kind") == "audio":
            self.audio_ids.append(body["id"])

    async def send_bytes(self, data):
        self.sent.append(("bytes", len(data)))

    async def receive_json(self):
        return {"kind": "played", "id": self.audio_ids[-1]}

    async def receive(self):
        return self.incoming.pop(0)


def test_the_demo_relays_the_microphone_to_the_agent_and_reports_the_audited_journey(monkeypatch):
    connection = Connection(*spoken("Disclosure."), after_audio=[
        heard("Explain my letter"),
        *spoken("The explanation.", progress={"state": "resolved", "strategy": "S1", "suspended": [],
                                              "journey_id": "J-1", "escalated": False})])
    opened = []

    class Realtime:
        def connect(self, **kwargs):
            opened.append(kwargs)
            outer = connection

            class Manager:
                async def __aenter__(self):
                    return outer

                async def __aexit__(self, *exc):
                    return False
            return Manager()

    class Project:
        def __init__(self, **kwargs):
            self.voice_agents = SimpleNamespace(realtime=Realtime())

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False
    selected = []

    async def select(credential, client, simulation_id):
        selected.append(simulation_id)

    monkeypatch.setattr("azure.ai.projects.aio.AIProjectClient", Project)
    monkeypatch.setattr(presenter, "select_persona", select)

    def report(request):
        rows = [{"journey_id": "J-1", "response_id": name, "numeric_fidelity_passed": True} for name in ("r1", "r2")]
        return httpx.Response(200, json={"records": rows, "delivered_response_ids": ["r1", "r2"]})
    socket = Socket({"type": "websocket.receive", "bytes": PCM},
                    {"type": "websocket.receive", "text": json.dumps({"kind": "end", "request_id": "end-1"})})

    async def run():
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(report))
        await presenter.serve_agent(socket, object(), client, "MBR-1", "token")
    asyncio.run(run())
    assert opened[0]["agent_name"] == "gg-voice" and selected == [None]
    kinds = [item["kind"] for item in socket.sent if isinstance(item, dict)]
    assert kinds.index("capture") < kinds.index("thinking") < kinds.index("progress") < kinds.index("complete")
    members = [item for item in socket.sent if isinstance(item, dict) and item.get("role") == "member"]
    assert members == [{"kind": "caption", "role": "member", "text": "Explain my letter"}]
    complete = socket.sent[-1]
    assert complete["journey_id"] == "J-1" and complete["audit_written"] is True and complete["numeric_fidelity"] is True
    assert complete["state"] == "resolved" and complete["strategy"] == "S1"


class Actor:
    def __init__(self):
        self.said = []

    async def synthesize(self, text):
        self.said.append(text)
        return PCM


class ScriptedLive:
    def __init__(self, *turns, max_turns=6):
        self.card, self.turns = SimpleNamespace(max_turns=max_turns), list(turns)

    async def next_turn(self, previous):
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn


async def _persona_run(connection, live, *, takeover=lambda: False):
    from governedgraph.agents.live_persona import PersonaTurn  # noqa: F401
    from governedgraph.voice.agent_persona import run_persona

    delivered, played, actor = [], [], Actor()

    async def deliver(reply):
        delivered.append(reply.text)

    async def play(pcm):
        played.append(len(pcm))

    async def thinking():
        played.append("thinking")
    session = AgentSession(connection)
    await session.opening(timeout=2)
    result = await run_persona(session, deliver, actor, live, play=play, thinking=thinking, takeover=takeover)
    return result, delivered, played, actor


def test_the_persona_speaks_to_the_voice_agent_and_the_member_closing_ends_the_session():
    from governedgraph.agents.live_persona import PersonaTurn

    connection = Connection(*spoken("Disclosure."), after_audio=spoken("The explanation.", progress={"state": "resolved"}))
    live = ScriptedLive(PersonaTurn("Explain my letter"), PersonaTurn("Thank you", done=True))
    (ended_by, closed, seconds), delivered, played, actor = asyncio.run(_persona_run(connection, live))
    assert (ended_by, closed, len(seconds)) == ("persona", True, 1)
    assert actor.said == ["Explain my letter", "Thank you"] and delivered == ["The explanation."]
    assert played == [len(PCM), "thinking", len(PCM)] and b"".join(connection.appended).startswith(PCM)


def test_an_advisor_handover_by_the_agent_ends_the_persona_conversation_as_an_escalation():
    from governedgraph.agents.live_persona import PersonaTurn

    connection = Connection(*spoken("Disclosure."), after_audio=spoken("A person will help.", progress={"escalated": True}))
    live = ScriptedLive(PersonaTurn("I want a human"), PersonaTurn("never asked"))
    (ended_by, closed, _), delivered, _, _ = asyncio.run(_persona_run(connection, live))
    assert (ended_by, closed, delivered) == ("escalation", False, ["A person will help."])


def test_a_failed_persona_agent_or_a_presenter_takeover_stops_without_a_member_turn():
    from governedgraph.agents.live_persona import PersonaTurn

    (ended_by, _, seconds), delivered, _, _ = asyncio.run(
        _persona_run(Connection(*spoken("Disclosure.")), ScriptedLive(RuntimeError("down"))))
    assert (ended_by, seconds, delivered) == ("persona_unavailable", [], [])
    (ended_by, _, _), delivered, _, actor = asyncio.run(
        _persona_run(Connection(*spoken("Disclosure.")), ScriptedLive(PersonaTurn("unused")), takeover=lambda: True))
    assert (ended_by, delivered, actor.said) == ("takeover", [], [])


def test_a_typed_member_message_is_answered_like_a_transcribed_one_and_silence_can_be_lengthened():
    connection = Connection(*spoken("Disclosure."), after_audio=spoken("The explanation.", progress={"state": "resolved"}))

    async def run():
        session = AgentSession(connection)
        await session.opening(timeout=2)
        reply = await session.say_text("Explain my letter", timeout=2)
        await session.end_of_speech(1000)
        return reply
    reply = asyncio.run(run())
    assert reply.text == "The explanation." and reply.progress == {"state": "resolved"} and reply.heard == ""
    assert connection.items == [{"type": "message", "role": "user",
                                 "content": [{"type": "input_text", "text": "Explain my letter"}]}]
    assert connection.responses == [1]
    assert connection.updates[0]["audio"]["input"]["turn_detection"]["silence_duration_ms"] == 1000


def test_a_chat_persona_sends_its_text_not_its_audio_to_the_agent():
    from governedgraph.agents.live_persona import PersonaTurn

    connection = Connection(*spoken("Disclosure."), after_audio=spoken("The explanation.", progress={"state": "resolved"}))
    live = ScriptedLive(PersonaTurn("Explain my letter"), PersonaTurn("Thank you", done=True))

    async def run():
        from governedgraph.voice.agent_persona import run_persona
        session = AgentSession(connection)
        await session.opening(timeout=2)

        async def nothing(*args):
            return None

        async def deliver(reply):
            return None
        return await run_persona(session, deliver, Actor(), live, play=nothing, thinking=lambda: nothing(),
                                 takeover=lambda: False, typed=True)
    ended_by, closed, seconds = asyncio.run(run())
    assert (ended_by, closed, len(seconds)) == ("persona", True, 1)
    assert connection.appended == [] and connection.items[0]["content"][0]["text"] == "Explain my letter"


def test_a_demo_persona_is_served_by_the_one_guide_voice_agent_and_the_journey_is_audited(monkeypatch, sample_simulations):
    from contextlib import asynccontextmanager

    from governedgraph.agents.live_persona import PersonaTurn
    from governedgraph.voice.simulations import select_simulation

    simulation = select_simulation("annelies")
    connection = Connection(*spoken("Disclosure."), after_audio=spoken(
        "The explanation.", progress={"state": "resolved", "strategy": "S1", "suspended": [], "journey_id": "J-1",
                                      "escalated": False}))
    opened, voices, selected = [], [], []

    class Realtime:
        def connect(self, **kwargs):
            opened.append(kwargs)

            class Manager:
                async def __aenter__(self):
                    return connection

                async def __aexit__(self, *exc):
                    return False
            return Manager()

    class Project:
        def __init__(self, **kwargs):
            self.voice_agents = SimpleNamespace(realtime=Realtime())

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def speech(endpoint, voice, *, credential):
        voices.append(voice)
        yield Actor()
    monkeypatch.setattr("azure.ai.projects.aio.AIProjectClient", Project)
    async def select(credential, client, simulation_id):
        selected.append(simulation_id)

    monkeypatch.setattr(presenter, "open_speech", speech)
    monkeypatch.setattr(presenter, "select_persona", select)
    monkeypatch.setenv("AZURE_VOICE_LIVE_ENDPOINT", "https://voice.invalid")
    live = ScriptedLive(PersonaTurn("Explain my letter"), PersonaTurn("Thank you", done=True))
    live.card = simulation.card()

    def report(request):
        rows = [{"journey_id": "J-1", "response_id": name, "numeric_fidelity_passed": True} for name in ("r1", "r2")]
        return httpx.Response(200, json={"records": rows, "delivered_response_ids": ["r1", "r2"]})
    socket = Socket()

    async def run():
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(report))
        await presenter.serve_agent(socket, object(), client, simulation.member_ref, "token", simulation=simulation, live=live)
    asyncio.run(run())
    assert opened[0]["agent_name"] == "gg-voice" and "structured_inputs" not in opened[0]
    assert selected == ["annelies"]
    assert voices == [simulation.card().voice]
    assert connection.updates[0]["audio"]["input"]["turn_detection"]["silence_duration_ms"] == 1000
    kinds = [item["kind"] for item in socket.sent if isinstance(item, dict)]
    assert kinds.index("progress") < kinds.index("session_ended") < kinds.index("complete")
    spoken_by = [(item["role"], item["text"]) for item in socket.sent if isinstance(item, dict) and item["kind"] == "audio"]
    assert spoken_by == [("counsellor", "Disclosure."), ("persona", "Explain my letter"),
                         ("counsellor", "The explanation."), ("persona", "Thank you")]
    complete = socket.sent[-1]
    assert complete["session_ended"] is True and complete["ended_by"] == "persona"
    assert complete["audit_written"] is True and complete["numeric_fidelity"] is True


def test_an_interrupted_answer_is_dropped_and_an_input_that_never_gets_one_does_not_hang():
    created = {"type": "response.created"}
    cancelled = {"type": "response.done", "response": {"status": "cancelled"}}
    connection = Connection(heard("Good afternoon."), heard("Explain my letter"), created, audio_delta(b"\x07\x00" * 10),
                            {"type": "response.output_audio_transcript.done", "transcript": "cut off"}, cancelled,
                            created, *spoken("The explanation."))
    reply = asyncio.run(AgentSession(connection).say(PCM, timeout=2))
    assert reply.text == "The explanation." and reply.pcm == PCM and reply.responses == 1
    assert reply.heard == "Good afternoon. Explain my letter"
