"""ILLUSTRATIVE - synthetic data. The Foundry voice agent is only a frontend; the governed journey decides."""
import asyncio
import json

import httpx

from governedgraph.agents.counsellor import DISCLOSURE
from governedgraph.voice.conversation_engine import (
    MAX_DISCLOSURE_ATTEMPTS,
    BoundMember,
    GovernedConversationEngine,
)

ANSWER = "Your letter explains the transition. It shows your official figure."


class Transport:
    def __init__(self):
        self.events = []
        self.counter = 0

    def new_response_id(self):
        self.counter += 1
        return f"r_{self.counter}"

    def new_item_id(self):
        self.counter += 1
        return f"it_{self.counter}"

    async def ready(self):
        self.events.append(("ready",))

    async def reject(self, code, *, retriable):
        self.events.append(("reject", code, retriable))

    async def created(self, response_id, *, in_reply_to, admission_timeout_ms=None, supersede_key=None):
        self.events.append(("created", response_id, in_reply_to))

    async def delta(self, response_id, item_id, text):
        self.events.append(("delta", response_id, text))

    async def text_done(self, response_id, item_id, text):
        self.events.append(("text_done", response_id, text))

    async def data_done(self, response_id, item_id, data):
        self.events.append(("data_done", response_id, data))

    async def done(self, response_id):
        self.events.append(("done", response_id))

    async def none(self, in_reply_to, reason):
        self.events.append(("none", in_reply_to, reason))

    async def end_call(self, reason):
        self.events.append(("end_call", reason))

    def kinds(self, kind):
        return [event for event in self.events if event[0] == kind]

    def spoken(self, response_id):
        return "".join(e[2] for e in self.events if e[0] == "delta" and e[1] == response_id)


class Binding:
    async def authenticate(self, caller):
        return BoundMember(lambda: "member-token")


class Orchestrator:
    def __init__(self, fail_turns=0, fail_handover=False, reply=None):
        self.requests = []
        self.fail_turns, self.fail_handover, self.reply = fail_turns, fail_handover, reply

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append((request.url.path, request.headers.get("Idempotency-Key"), body))
        if request.url.path == "/journeys":
            return httpx.Response(200, json={"journey_id": "j1", "text": DISCLOSURE, "state": "S0"})
        if body["utterance"] == "I want a human advisor":
            if self.fail_handover:
                return httpx.Response(503)
            return httpx.Response(200, json={"text": "I will connect you with an advisor.", "state": "escalated",
                                             "escalated": True, "audit_status": "committed", "journey_id": "j1"})
        if self.fail_turns:
            self.fail_turns -= 1
            return httpx.Response(503)
        return httpx.Response(200, json=self.reply or {"text": ANSWER, "state": "explaining",
                                                       "audit_status": "committed", "journey_id": "j1"})


async def session(orchestrator=None, binding=None, accept=True):
    orchestrator = orchestrator or Orchestrator()
    client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(orchestrator))
    engine = GovernedConversationEngine(client, binding or Binding())
    transport = Transport()
    await engine.start(transport, "1.0", {"channel": "phone"})
    if accept and transport.kinds("created"):
        await engine.accepted(transport, transport.kinds("created")[0][1])
    return engine, transport, orchestrator


def test_b9_engine_fails_closed_without_a_verified_member():
    async def run():
        orchestrator = Orchestrator()
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/",
                                   transport=httpx.MockTransport(orchestrator))
        transport = Transport()
        await GovernedConversationEngine(client).start(transport, "1.0", {"member_ref": "claimed-by-caller"})
        assert transport.events == [("reject", "member_binding_unavailable", False)]
        assert orchestrator.requests == []
    asyncio.run(run())


def test_art50_disclosure_is_the_orchestrator_text_and_input_waits_for_it():
    async def run():
        engine, transport, _ = await session(accept=False)
        created = transport.kinds("created")[0]
        assert created[2] is None
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        assert transport.kinds("none") == [("none", ("i1",), "disclosure_pending")]
        await engine.accepted(transport, created[1])
        assert transport.spoken(created[1]) == DISCLOSURE
        assert transport.kinds("text_done")[0][2] == DISCLOSURE
        await engine.message(transport, "i2", "Explain my letter")
        await engine.idle(transport)
        assert ANSWER in transport.spoken(transport.kinds("created")[1][1])
    asyncio.run(run())


def test_art50_interrupted_disclosure_repeats_and_then_fails_closed():
    async def run():
        engine, transport, _ = await session()
        for _ in range(MAX_DISCLOSURE_ATTEMPTS - 1):
            await engine.interrupted(transport, transport.kinds("created")[-1][1])
            await engine.accepted(transport, transport.kinds("created")[-1][1])
        assert len(transport.kinds("created")) == MAX_DISCLOSURE_ATTEMPTS
        await engine.interrupted(transport, transport.kinds("created")[-1][1])
        assert transport.kinds("end_call") == [("end_call", "disclosure_not_delivered")]
        await engine.message(transport, "i1", "Explain my letter")
        assert transport.kinds("none") == []
    asyncio.run(run())


def test_b2_engine_speaks_only_gated_orchestrator_text_once_per_input():
    async def run():
        engine, transport, orchestrator = await session()
        await engine.message(transport, "i1", "Explain my letter")
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        turns = [r for r in orchestrator.requests if r[0] == "/journeys/j1/turns"]
        assert len(turns) == 1 and turns[0][2] == {"utterance": "Explain my letter"}
        assert turns[0][1].startswith("ve-")
        answer = transport.kinds("created")[1]
        assert answer[2] == ("i1",)
        assert transport.spoken(answer[1]) == ANSWER and transport.kinds("text_done")[1][2] == ANSWER
    asyncio.run(run())


def test_b2_unbound_placeholder_from_the_orchestrator_is_never_spoken():
    async def run():
        reply = {"text": "Your figure is {{value:x}}.", "state": "explaining", "audit_status": "committed"}
        engine, transport, orchestrator = await session(Orchestrator(reply=reply))
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        assert all("{{" not in e[2] for e in transport.events if e[0] in ("delta", "text_done"))
        assert any(r[2].get("utterance") == "I want a human advisor" for r in orchestrator.requests)
    asyncio.run(run())


def test_b7_engine_never_accepts_structured_or_oversized_input():
    async def run():
        engine, transport, orchestrator = await session()
        await engine.message(transport, "i1", None)
        await engine.message(transport, "i2", "x" * 4001)
        await engine.message(transport, "i3", "   ")
        await engine.idle(transport)
        assert [e[2] for e in transport.kinds("none")] == ["unsupported_input", "invalid_input", "invalid_input"]
        assert [r for r in orchestrator.requests if r[0] != "/journeys"] == []
    asyncio.run(run())


def test_b9_failed_turn_hands_over_to_a_human_and_never_goes_silent():
    async def run():
        engine, transport, _ = await session(Orchestrator(fail_turns=1))
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        assert transport.spoken(transport.kinds("created")[1][1]) == "I will connect you with an advisor."
        assert transport.kinds("end_call") == []

        engine, transport, _ = await session(Orchestrator(fail_turns=1, fail_handover=True))
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        assert transport.kinds("end_call") == [("end_call", "service_unavailable")]
    asyncio.run(run())


def test_b4_b5_engine_never_confirms_playback_or_reuses_what_was_heard():
    async def run():
        engine, transport, orchestrator = await session()
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        await engine.interrupted(transport, transport.kinds("created")[1][1])
        await engine.end(transport)
        assert all("playback_response_id" not in r[2] and "outcome" not in r[2] for r in orchestrator.requests)
    asyncio.run(run())


def test_engine_rejects_an_unknown_protocol_version():
    async def run():
        client = httpx.AsyncClient(base_url="https://orchestrator.internal/")
        transport = Transport()
        await GovernedConversationEngine(client, Binding()).start(transport, "2.0", None)
        assert transport.events == [("reject", "protocol_mismatch", False)]
    asyncio.run(run())


def _dev_environment(monkeypatch, enabled="true"):
    from governedgraph.common.config import settings

    monkeypatch.setattr(settings.__class__, "environment_name", property(lambda _: "gg-dev"))
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING", enabled)


def _synthetic_token(expires_at):
    import jwt

    return jwt.encode({"exp": expires_at}, "unused-test-key-of-sufficient-length-0123456789", algorithm="HS256")


def test_b7_dev_binding_is_restricted_to_an_enabled_gg_dev(monkeypatch):
    import pytest

    from governedgraph.common.config import settings
    from governedgraph.voice.dev_member_binding import DevIssuerMemberBinding

    monkeypatch.setattr(settings.__class__, "environment_name", property(lambda _: "production"))
    monkeypatch.setenv("GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING", "true")
    with pytest.raises(PermissionError):
        DevIssuerMemberBinding(object(), httpx.AsyncClient())
    _dev_environment(monkeypatch, "false")
    with pytest.raises(PermissionError):
        DevIssuerMemberBinding(object(), httpx.AsyncClient())


def test_b7_dev_binding_ignores_the_caller_and_renews_the_bearer_before_it_expires(monkeypatch):
    from governedgraph.voice import dev_member_binding

    _dev_environment(monkeypatch)
    now = [1000.0]
    issued = []

    async def bearer(credential, client, **kwargs):
        assert kwargs == {}
        issued.append(_synthetic_token(int(now[0]) + 900))
        return issued[-1]

    monkeypatch.setattr(dev_member_binding, "member_bearer", bearer)

    async def run():
        binding = dev_member_binding.DevIssuerMemberBinding(object(), httpx.AsyncClient(), clock=lambda: now[0])
        member = await binding.authenticate({"member_ref": "MBR-claimed-by-caller"})
        first = member.token()
        await member.refresh()
        assert member.token() == first and len(issued) == 1
        now[0] += 800
        await member.refresh()
        assert len(issued) == 2 and member.token() == issued[1] != first
    asyncio.run(run())


def test_engine_renews_the_member_bearer_before_each_orchestrator_call():
    async def run():
        renewals = []

        class Renewing:
            async def authenticate(self, caller):
                async def refresh():
                    renewals.append(1)
                return BoundMember(lambda: "member-token", refresh=refresh)

        engine, transport, _ = await session(binding=Renewing())
        await engine.message(transport, "i1", "Explain my letter")
        await engine.idle(transport)
        assert len(renewals) == 1
    asyncio.run(run())


def test_inputs_arriving_during_a_turn_are_answered_in_order_never_declined_out_of_order():
    async def run():
        release = asyncio.Event()
        engine, transport, _ = await session(Orchestrator())
        first_turn = engine._sessions[id(transport)].channel.turn

        async def held(journey_id, text, request_id):
            if text == "Hello!":
                await release.wait()
            return await first_turn(journey_id, text, request_id)
        engine._sessions[id(transport)].channel.turn = held
        await engine.message(transport, "i1", "Hello!")
        await engine.message(transport, "i2", "Explain my letter")
        await asyncio.sleep(0)
        assert transport.kinds("none") == []
        release.set()
        await engine.idle(transport)
        answers = [event[2] for event in transport.kinds("created")[1:]]
        assert answers == [("i1",), ("i2",)] and transport.kinds("none") == []
    asyncio.run(run())


def test_progress_evidence_is_emitted_only_when_asked_and_never_repeats_the_reply_text():
    async def run():
        for emit in (False, True):
            client = httpx.AsyncClient(base_url="https://orchestrator.internal/", transport=httpx.MockTransport(Orchestrator()))
            engine = GovernedConversationEngine(client, Binding(), emit_progress=emit)
            transport = Transport()
            await engine.start(transport, "1.0", None)
            await engine.accepted(transport, transport.kinds("created")[0][1])
            await engine.message(transport, "i1", "Explain my letter")
            await engine.idle(transport)
            data = transport.kinds("data_done")
            assert bool(data) is emit
            if emit:
                assert data[0][2]["state"] == "explaining" and ANSWER not in json.dumps(data[0][2])
                assert [e[0] for e in transport.events[-3:]] == ["text_done", "data_done", "done"]
    asyncio.run(run())


def test_b7_dev_binding_takes_only_a_known_synthetic_persona_from_the_caller_never_a_claimed_member(monkeypatch,
                                                                                                  sample_simulations):
    import pytest

    from governedgraph.voice import dev_member_binding
    from governedgraph.voice.dev_member_binding import persona_id
    from governedgraph.voice.simulations import select_simulation
    from governedgraph.voice.voice_live_bridge import VoiceError

    _dev_environment(monkeypatch)
    wanted = select_simulation("kees-return")
    requested = []

    async def bearer(credential, client, **kwargs):
        requested.append(kwargs)
        return _synthetic_token(4102444800)

    monkeypatch.setattr(dev_member_binding, "member_bearer", bearer)
    assert persona_id({"structured_inputs": {"simulation_id": "kees-return"}}) == "kees-return"
    assert persona_id({"a": {"b": {"c": {"d": {"simulation_id": "too-deep"}}}}}) is None and persona_id(None) is None

    async def run():
        binding = dev_member_binding.DevIssuerMemberBinding(object(), httpx.AsyncClient())
        member = await binding.authenticate({"member_ref": "MBR-claimed-by-caller",
                                             "inputs": {"simulation_id": "kees-return"}})
        assert requested == [{"member_ref": wanted.member_ref}]
        assert (member.accessibility_mode, member.contact_type, member.language) == (
            wanted.accessibility_mode, wanted.contact_type, wanted.card().language)
        with pytest.raises(VoiceError):
            await binding.authenticate({"simulation_id": "not-a-persona"})
        assert len(requested) == 1
        _, _, orchestrator = await session(binding=binding)
        started = [body for path, _, body in orchestrator.requests if path == "/journeys"]
        assert started == [{"channel": "voice", "accessibility_mode": "standard"}]
    asyncio.run(run())
