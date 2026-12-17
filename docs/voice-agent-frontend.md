# Foundry voice agent as the frontend

Status: **implemented, unit-tested and deployed on a development environment with synthetic data; not production-validated.**
Members cannot be served in production until the engine can receive a verified end-user identity from the platform; the
development environment uses the stand-in described under [Member binding](#member-binding). Latency against the old Voice mode
is reported in [Old model against new model: latency](voice-agent-latency.md).

## Design

A Foundry voice agent (`kind: voice`) owns the audio: speech recognition, turn-taking, interruption, synthesis and
telephony. Its `conversation_engine` is a hosted agent, the [governed conversation engine](../src/governedgraph/voice/conversation_engine.py),
which has no model, tools or instructions. Per turn it forwards the final transcript to the existing orchestrator and
returns only the text the orchestrator has already fully gated.

```text
caller audio -> Voice Live (ASR, turn detection) -> governed conversation engine
    -> orchestrator turn endpoint (all guardrails, audit, ranking) -> checked text
    -> Voice Live (TTS) -> caller audio
```

The guardrails are not re-implemented or exposed as tools. A voice model that called them through MCP, A2A or a toolbox
would still write and speak the final answer, so B2 (numeric fidelity), guidance-not-advice and B3 could not be
enforced before speech, and a late safety signal cannot retract spoken audio. The engine route keeps the existing
"nothing is spoken until the whole answer is checked" property.

| Boundary | How the engine keeps it |
|---|---|
| B1, B2, B3, B6, B10 | Speaks only `VoiceReply.text` from the orchestrator; unbound `{{` placeholders are rejected. |
| B4, B5 | Never reads `heard_text`, never calls playback confirmation or outcome recording, never logs utterances. |
| B7 | Closed `from_dict` contracts; structured (data) input is never treated as member input. |
| B9 | A failed turn triggers the orchestrator's handover turn; if that fails the call ends rather than going silent. |
| Art. 50 | The orchestrator's disclosure is spoken first as a proactive response; input is declined until it is delivered and a barge-in repeats it, then fails closed after 3 attempts. |

Tests: [test_voice_conversation_engine.py](../tests/test_voice_conversation_engine.py) (SDK-free) and
[test_voice_conversation_engine_host.py](../tests/test_voice_conversation_engine_host.py), which runs only where the
AgentServer SDK is installed and validates every frame against the SDK wire codec.

## Packaging

| File | Purpose |
|---|---|
| [conversation_engine_host.py](../src/governedgraph/voice/conversation_engine_host.py) | Adapter to the AgentServer SDK. |
| [requirements-voice-engine.txt](../requirements-voice-engine.txt) | SDK pins, kept out of every other image. |
| [Dockerfile.voice-engine](../Dockerfile.voice-engine), [sample layer](../examples/pension_wtp/Dockerfile.voice-engine) | Framework image and domain layer. |
| [voice_agent.py](../scripts/voice_agent.py) | Delivery: image, hosted engine, identity and voice agent publication. |
| [voice-engine-registry.bicep](../infra/modules/voice-engine-registry.bicep) | Dedicated registry and its single pull assignment. |

The existing browser presenter and Voice Live speech path are unchanged.

## Member binding

`MemberBinding.authenticate` must return a verified member bearer or `None`. The default returns `None`, so every
session is rejected with `member_binding_unavailable`. This is deliberate: the engine never trusts a member claimed by
the caller context.

### gg-dev stand-in

Until the platform delivers a verified end-user identity to the engine, [dev_member_binding.py](../src/governedgraph/voice/dev_member_binding.py)
stands in for the missing member identity provider behind the same contract. It is dev-only and refuses to start unless
`AZURE_ENV_NAME=gg-dev` and `GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING=true`.

- It does not trust the caller context for identity: it binds the default synthetic demo member, or the demo persona that
  the demo server left with the issuer (see "Demo personas"). A claimed member reference is ignored.
- The engine authenticates to the dev issuer with its own Entra identity (the hosted agent identity, through
  the hosted-agent token service) and holds the 15-minute bearer only in memory, renewing it before expiry.
- The issuer accepts a second application caller, set through `VOICE_ENGINE_PRINCIPAL_ID` and `VOICE_ENGINE_CLIENT_ID`. Both
  must be set, and the presenter and issuer permissions stay separate.
- It is selected by `GOVERNEDGRAPH_VOICE_ENGINE_BINDING=dev-issuer`; removing that setting fails closed again.

### One delivery run

Every delivery that enables `voice_demo` (the default) publishes the voice agent and its engine; there is no separate flag
and no manual step:

1. **Foundation.** `deployVoiceAgent` adds a delegated `foundry-agents` subnet (10.33.8.0/27, /27 being the supported
   minimum), creates the Foundry account with `networkInjections` on it, and adds a private endpoint with the three
   `privatelink` DNS zones so injected agents reach the account privately (public inbound access stays enabled for the
   delivery machine). It also creates a dedicated registry `crve<token>` whose only role assignment is `AcrPull` for the
   Foundry project identity; the shared registry is never opened to Foundry.
2. **Images.** The engine image is built into that dedicated registry (framework layer, then the extension layer).
3. **Identities.** Bootstrap registers the presenter, publishes the hosted engine `gg-voice-engine` (protocol
   `voice_conversation_engine` 1.0.0) with the VNet-reachable orchestrator and issuer URLs, waits until it is active, reads its
   `instance_identity`, registers that principal for the issuer role, and publishes the voice agent `gg-voice`, pinned to
   that engine version, with `store: false`. A rerun reuses identical versions and registers again only if the identity changed.
4. **Workloads.** Bicep sets `VOICE_ENGINE_PRINCIPAL_ID` and `VOICE_ENGINE_CLIENT_ID` on `ca-gg-voice-issuer`.

Network injection can only be chosen when a Foundry account is created, so this is for a new target (`--new`). The agent's
Entra identity gets no role on any Azure resource.

**Verified before delivery** (Microsoft Learn as of 2026-12-16 and the repo):

- Injection with platform-managed data resources, no bring-your-own Storage, Search or Cosmos DB, is a supported
  configuration ([networking options](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/networking-options),
  sample template `11-private-network-basic-vnet`); an older Q&A answer saying otherwise is superseded.
- Sweden Central supports voice-based agents and private VNet
  ([regions](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/limits-quotas-regions)).
- `azure-ai-projects` 2.12.0 (pinned; the voice article needs 2.11.0 or later) lists `voice_conversation_engine` as an
  endpoint protocol and exposes `instance_identity` with `principal_id` and `client_id`.
- Agent identity tokens carry the identity's application ID in `azp`/`appid` and `idtyp=app`
  ([token claims](https://learn.microsoft.com/en-us/entra/agent-id/agent-token-claims)), which is what the issuer checks.

### Trying it in the demo page

The demo page has a **Voice agent** button next to Voice and Chat. It opens a session to `gg-voice` from the orchestrator,
with the page's microphone and speaker in between: the opening is the engine's approved AI disclosure, each push-to-talk
recording is relayed to the agent, and the agent's transcript, spoken answer and turn evidence (state, strategy, suspended
strategies, arm, audit status, outcome offer) fill the same conversation and progress panels. The orchestrator's runtime identity
already holds Foundry User on the account, so no new role is needed. The Voice button and the chat keep their existing
implementation, which does not go through the voice agent. In this mode "Talk to a person" asks you to say the request
aloud, and answer feedback is not offered. The member is the default synthetic member.

### Demo personas

Every demo persona, voice or chat, keeps its customer side as a traditional agent: the live persona agent writes what the
member says. The company side is always the one guide voice agent, `gg-voice`. A voice persona's lines are spoken by the
actor voice and sent to the agent as audio; a chat persona's lines are narrated the same way but sent as typed text. The
guide's answer comes back as audio and transcript either way, and **Take over as the member** continues on the same agent
session (speaking for voice personas, typing for chat personas).

The persona's member cannot travel through the voice protocol: structured inputs set at
connect are accepted but not forwarded to a hosted conversation engine (the engine's session start carries no caller
fields), the realtime client cannot send an application data item (`input_data` is rejected; only text, audio and image),
and the client's own session ID is not visible to the engine. So the persona is handed over through the gg-dev member
issuer: before it connects, the demo server (its runtime identity) records the persona, or none, with `POST /select`; at
session start the engine (its own identity) takes it with `POST /take`. The record is single use and expires after 120 s,
the issuer accepts only personas from the sample's own list, each identity may call only its own operation, and the issuer
runs as one replica. The member, channel, accessibility mode, contact type and language are then the persona's own, exactly
as before. A claimed member reference in the session is ignored, and an unknown persona fails closed. The limit is one demo
session at a time, which is what the page allows.

Voice personas wait 1000 ms of silence instead of 500 ms before a line counts as finished, set for their session only with
`session.update`, because synthetic speech pauses between sentences for longer than the default and a line would otherwise
split into several inputs.

The engine exports its own telemetry to Application Insights, where local authentication is off, so its identity holds
Monitoring Metrics Publisher on that one component (assigned in `voice-demo.bicep`, because the identity exists only after the
engine is published).

With `azure-ai-projects` 2.12.0 the client is `AIProjectClient(..., allow_preview=True).voice_agents.realtime` (2.9.0 had it
under `beta`, and 2.12.0 has no `beta.voice_agents.realtime`). Without `allow_preview` the handshake lacks the
`Foundry-Features: VoiceAgents=V1Preview` opt-in and is refused with 403. Speaking while the disclosure is still playing
interrupts it, and the engine then repeats the disclosure before answering, so wait for it to finish.
