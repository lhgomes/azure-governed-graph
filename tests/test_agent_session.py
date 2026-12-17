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


class Recorder:
    """A reply sink that records what it is given, in order."""

    def __init__(self):
        self.calls = []

    async def begin_response(self):
        self.calls.append(("begin",))

    async def audio(self, pcm):
        self.calls.append(("audio", len(pcm)))

    async def text(self, delta):
        self.calls.append(("text", delta))

    async def transcript_done(self, transcript):
        self.calls.append(("transcript_done", transcript))

    async def progress(self, evidence):
        self.calls.append(("progress", evidence["state"]))

    async def end_response(self, completed):
        self.calls.append(("end", completed))


class Gated(Connection):
    """Withholds `after` until released, to prove what happens before the end of a reply."""

    def __init__(self, before, after):
        super().__init__(*before)
        self.after, self.gate = list(after), asyncio.Event()

    async def recv(self):
        while not self.events:
            if self.gate.is_set() and self.after:
                self.events, self.after = self.after, []
                continue
            await asyncio.sleep(0.005)
        return self.events.pop(0)


def test_audio_progress_and_text_reach_the_sink_while_the_reply_is_still_being_generated():
    created = {"type": "response.created"}
    before = [created, {"type": "response.invocation.delta", "delta": {"state": "resolved"}},
              {"type": "response.output_audio_transcript.delta", "delta": "Hello "}, audio_delta(PCM)]
    after = [audio_delta(PCM), {"type": "response.output_audio_transcript.delta", "delta": "again."},
             {"type": "response.output_audio_transcript.done", "transcript": "Hello again."},
             {"type": "response.done", "response": {"status": "completed"}}]

    async def run():
        connection, sink = Gated(before, after), Recorder()
        session = AgentSession(connection, sink)
        task = asyncio.create_task(session.opening(timeout=5))
        for _ in range(200):
            if ("audio", len(PCM)) in sink.calls:
                break
            await asyncio.sleep(0.01)
        early = list(sink.calls)
        assert not task.done()
        connection.gate.set()
        return early, sink.calls, await task
    early, calls, reply = asyncio.run(run())
    assert early == [("begin",), ("progress", "resolved"), ("text", "Hello "), ("audio", len(PCM))]
    assert calls[-3:] == [("transcript_done", "Hello again."), ("end", True)][-2:] or calls[-1] == ("end", True)
    assert [call for call in calls if call[0] == "audio"] == [("audio", len(PCM))] * 2
    assert reply.streamed and reply.pcm == b"" and reply.text == "Hello again."
    assert reply.progress == {"state": "resolved"} and 0 <= reply.first_audio_seconds < 5 and reply.responses == 1


def test_an_interrupted_streamed_reply_ends_the_sink_response_as_cancelled():
    events = [{"type": "response.created"}, audio_delta(PCM),
              {"type": "response.done", "response": {"status": "cancelled"}},
              {"type": "response.created"}, *spoken("The answer.")[:-1], {"type": "response.done", "response": {"status": "completed"}}]
    sink = Recorder()
    reply = asyncio.run(AgentSession(Connection(*events), sink).opening(timeout=2))
    assert [call for call in sink.calls if call[0] == "end"] == [("end", False), ("end", True)]
    assert reply.text == "The answer." and reply.responses == 1


class FakeDevice:
    def __init__(self):
        self.frames, self.began, self.finished, self.caption = [], 0, 0, None

    def begin_reply(self):
        self.began += 1

    async def play(self, pcm):
        self.frames.append((len(pcm), self.caption))

    async def finish_reply(self):
        self.finished += 1


def one_second(n=1):
    return b"\x01\x00" * 24000 * n


def test_the_page_sink_starts_after_a_short_piece_then_sends_whole_seconds_with_text_and_a_final_flag():
    from governedgraph.voice.agent_stream import PageAudioSink

    device, evidence = FakeDevice(), []

    async def on_progress(item):
        evidence.append(item)

    async def run():
        sink = PageAudioSink(device, on_progress)
        await sink.begin_response()
        await sink.progress({"state": "resolved"})
        await sink.text("First ")
        await sink.audio(b"\x01\x00" * 4800)   # 0.2 s: not enough to start
        assert device.frames == []
        await sink.audio(b"\x01\x00" * 4800)   # 0.4 s in total: the first piece goes out
        await sink.text("second. ")
        await sink.audio(one_second())          # a full second collected: the next piece goes out
        await sink.text("Third.")
        await sink.audio(b"\x01\x00" * 100 + b"\x02")  # an odd byte is held back, not split
        await sink.end_response(True)
        await sink.finish()
        await sink.finish()
    asyncio.run(run())
    assert evidence == [{"state": "resolved"}]
    assert [length for length, _ in device.frames] == [19200, 48000, 200]
    assert [caption["text"] for _, caption in device.frames] == ["First ", "second. ", "Third."]
    assert [caption["final_sentence"] for _, caption in device.frames] == [False, False, True]
    assert all(caption["role"] == "counsellor" and caption["acknowledgement"] is False for _, caption in device.frames)
    assert device.began == 1 and device.finished == 1  # one queued reply, waited for once


def test_the_page_sink_uses_the_final_transcript_only_when_no_text_arrived_piece_by_piece():
    from governedgraph.voice.agent_stream import PageAudioSink

    async def play(deltas):
        device = FakeDevice()
        sink = PageAudioSink(device, lambda item: asyncio.sleep(0))
        await sink.begin_response()
        for delta in deltas:
            await sink.text(delta)
        await sink.transcript_done("Full transcript.")
        await sink.audio(one_second())
        await sink.end_response(True)
        return [caption["text"] for _, caption in device.frames]
    assert asyncio.run(play([])) == ["Full transcript."]
    assert asyncio.run(play(["Piece ", "by piece."])) == ["Piece by piece."]


def test_text_that_arrives_after_the_last_sound_still_travels_in_a_final_frame():
    from governedgraph.voice.agent_stream import PageAudioSink

    device = FakeDevice()

    async def run():
        sink = PageAudioSink(device, lambda item: asyncio.sleep(0))
        await sink.begin_response()
        await sink.audio(b"\x01\x00" * 9600)  # exactly the first piece
        await sink.text("All of it.")
        await sink.end_response(True)
    asyncio.run(run())
    assert [(length, caption["text"], caption["final_sentence"]) for length, caption in device.frames] == [
        (19200, "", False), (2, "All of it.", True)]


def test_an_interrupted_response_drops_what_was_not_yet_sent_and_the_next_one_starts_clean():
    from governedgraph.voice.agent_stream import PageAudioSink

    device = FakeDevice()

    async def run():
        sink = PageAudioSink(device, lambda item: asyncio.sleep(0))
        await sink.begin_response()
        await sink.audio(b"\x01\x00" * 100)
        await sink.text("never sent")
        await sink.end_response(False)
        await sink.begin_response()
        await sink.text("Fresh.")
        await sink.audio(b"\x01\x00" * 100)
        await sink.end_response(True)
    asyncio.run(run())
    assert [(length, caption["text"]) for length, caption in device.frames] == [(200, "Fresh.")]


def test_the_demo_plays_the_first_audio_before_the_agent_has_finished_the_answer(monkeypatch):
    """The relay must not hold the answer back: the first frame reaches the page while the agent is still talking."""
    created = {"type": "response.created"}
    opening = [created, *spoken("Disclosure.")[:-1], {"type": "response.done", "response": {"status": "completed"}}]
    answer_start = [heard("Explain my letter"), created,
                    {"type": "response.output_audio_transcript.delta", "delta": "The explanation "},
                    audio_delta(one_second())]
    answer_end = [{"type": "response.output_audio_transcript.delta", "delta": "continues."}, audio_delta(one_second()),
                  {"type": "response.output_audio_transcript.done", "transcript": "The explanation continues."},
                  {"type": "response.done", "response": {"status": "completed"}}]
    state = {}

    class Streaming(Gated):
        async def _append(self, *, audio):
            self.appended.append(audio)
            if not state.get("released"):
                state["released"] = True
                self.events += answer_start
    connection = Streaming(opening, answer_end)
    connection.after_audio = []

    class Realtime:
        def connect(self, **kwargs):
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

    async def select(credential, client, simulation_id):
        return None
    monkeypatch.setattr("azure.ai.projects.aio.AIProjectClient", Project)
    monkeypatch.setattr(presenter, "select_persona", select)

    class StreamSocket(Socket):
        async def send_bytes(self, data):
            await super().send_bytes(data)
            frames = [item for item in self.sent if isinstance(item, tuple)]
            answer_frames = [item for item in self.sent if isinstance(item, dict) and item.get("text") == "The explanation "]
            if answer_frames and not connection.gate.is_set():
                # The first piece of the answer is on its way to the page; only now does the agent finish.
                state["first_answer_frame_before_done"] = True
                connection.gate.set()
            return frames

        async def receive_json(self):
            # Like the page: every frame is acknowledged once, in the order it was sent.
            self.acked = getattr(self, "acked", 0) + 1
            return {"kind": "played", "id": self.audio_ids[self.acked - 1]}

    socket = StreamSocket({"type": "websocket.receive", "bytes": PCM},
                          {"type": "websocket.receive", "text": json.dumps({"kind": "end", "request_id": "end-1"})})

    def report(request):
        return httpx.Response(200, json={"records": [], "delivered_response_ids": []})

    async def run():
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(report))
        await presenter.serve_agent(socket, object(), client, "MBR-1", "token")
    asyncio.run(asyncio.wait_for(run(), 20))
    assert state.get("first_answer_frame_before_done") is True
    texts = [item["text"] for item in socket.sent if isinstance(item, dict) and item.get("role") == "counsellor"]
    assert texts[-2:] == ["The explanation ", "continues."]
    complete = socket.sent[-1]
    assert complete["kind"] == "complete" and len(complete["metrics"]["first_audio_seconds"]) == 1
    assert len(complete["metrics"]["opening_first_audio_seconds"]) == 1
