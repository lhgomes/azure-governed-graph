# Foundry voice agent as the frontend

Status: **implemented in code and unit-tested; not deployed and not evaluated live.** Nothing here has run against
Foundry. Members cannot be served in production until the identity gap below is closed; gg-dev uses the stand-in
described under [Member binding](#member-binding).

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

Until Foundry delivers a verified end-user identity (gap 1), [dev_member_binding.py](../src/governedgraph/voice/dev_member_binding.py)
stands in for the missing member identity provider behind the same contract. It is dev-only and refuses to start unless
`AZURE_ENV_NAME=gg-dev` and `GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING=true`.

- It ignores the caller context and binds the single synthetic demo member, so a caller cannot choose a member.
- The engine authenticates to the existing internal dev issuer with its own Entra identity (the hosted agent identity, through
  the hosted-agent token service) and holds the 15-minute bearer only in memory, renewing it before expiry.
- The issuer accepts a second application caller, set through `VOICE_ENGINE_PRINCIPAL_ID` and `VOICE_ENGINE_CLIENT_ID`. Both
  must be set, and the presenter and issuer permissions stay separate.
- It is selected by `GOVERNEDGRAPH_VOICE_ENGINE_BINDING=dev-issuer`; removing that setting fails closed again.

### One delivery run

`voice_agent: true` in the private delivery inputs (it needs `voice_demo`) makes one run do everything, with no manual step:

1. **Foundation.** `deployVoiceAgent` adds a delegated `foundry-agents` subnet (/27), creates the Foundry account with
   `networkInjections` on it, and creates a dedicated registry `crve<token>` whose only role assignment is `AcrPull` for the
   project's identity. The shared registry is never opened to Foundry.
2. **Images.** The engine image is built into that dedicated registry (framework layer, then the extension layer).
3. **Identities.** Bootstrap registers the presenter, publishes the hosted engine `gg-voice-engine` (protocol
   `voice_conversation_engine` 1.0.0) with the internal orchestrator and issuer URLs, waits until it is active, reads its
   `instance_identity`, registers that principal for the issuer role, and publishes the voice agent `gg-voice`, pinned to
   that engine version, with `store: false`. A rerun reuses identical versions and registers again only if the identity changed.
4. **Workloads.** Bicep sets `VOICE_ENGINE_PRINCIPAL_ID` and `VOICE_ENGINE_CLIENT_ID` on `ca-gg-voice-issuer`.

Network injection can only be chosen when a Foundry account is created, so use `voice_agent` with a new target
(`--new`). Without the input, a standard delivery sends the same parameters, issuer environment and Entra assignments, and
keeps the same fingerprint. The agent's Entra identity gets no role on any Azure resource.

**Unverified, because nothing has been deployed:** that injection alone, without the standard setup's bring-your-own Storage,
Search and Cosmos DB, is enough for hosted agents; that `azure-ai-projects` 2.9.0 (the repo pin; the voice-agent article asks
for 2.11.0 or later) serializes these definitions as the service expects; that the service accepts the engine protocol string;
that the engine reaches the internal workloads through the private endpoint's DNS zone; that the agent identity's tokens
carry the client ID in `azp`; that the deploying identity may join the agent subnet; and the 10.33.8.0/27 range being free.

## Gaps to raise with the Foundry product group

Verified against `azure-ai-agentserver-invocations` 1.3.0b1 and Microsoft Learn on 2026-12-15 unless marked unverified.

1. **No authenticated end-user identity for the engine (blocking).** `session.start` carries an optional `caller`
   mapping, but the SDK rejects credential-like fields in it, and the documentation does not say who populates it or
   how a verified end-user token can be delegated. Ask for a platform-verified end-user identity or a short-lived
   on-behalf-of token delivered at `session.start`.
2. **No playback-complete event.** Only `user.barge_in` and `response.cancelled` (with `heard_text`) exist. We cannot
   prove the disclosure finished or that an answer was heard, so playback confirmation, answer-feedback and learning
   stay off on this channel.
3. **No engine-owned greeting.** The agent `greeting` is static per version, but the disclosure varies by contact
   type. We use a proactive response and decline input meanwhile. Ask for a dynamic greeting or a way to hold input
   capture until the engine allows it.
4. **No non-interruptible response.** The Art. 50 disclosure can be barged in on; we repeat it. Ask for a
   protected response flag.
5. **Interim speech for engine-backed agents.** The approved "I'm checking your official figures now" acknowledgement
   (1 s target) has no supported equivalent; `interim_response` is documented for model-backed agents only.
6. **Content-free tracing and storage (unverified).** Confirm that `store: false` and voice-pipeline tracing capture no
   transcripts, and ask for a redaction control.
7. **Private connectivity.** Outbound virtual network injection must be chosen when the Foundry account is created, so an
   existing account cannot reach internal-only workloads and an existing deployment must be recreated. Ask for injection
   on an existing account. Region availability of `voice_conversation_engine` in swedencentral is still unverified.
8. **Maturity.** The SDK classes are marked experimental and part of the feature is preview.
