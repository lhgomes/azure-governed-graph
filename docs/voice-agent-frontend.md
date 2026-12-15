# Foundry voice agent as the frontend

Status: **implemented in code and unit-tested; not deployed and not evaluated live.** Nothing here has run against
Foundry. It cannot serve members until the identity gap below is closed.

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
| [voice-agent/azure.yaml](../voice-agent/azure.yaml) | Engine and voice agent declarations; the engine uses a prebuilt image. |

The existing browser presenter and Voice Live speech path are unchanged.

## Member binding

`MemberBinding.authenticate` must return a verified member bearer or `None`. The default returns `None`, so every
session is rejected with `member_binding_unavailable`. This is deliberate: the engine never trusts a member claimed by
the caller context.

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
7. **Private connectivity (unverified).** Confirm a hosted agent can reach an internal-ingress orchestrator through
   VNet integration, and that `voice_conversation_engine` is available in swedencentral.
8. **Maturity.** The SDK classes are marked experimental and part of the feature is preview.
