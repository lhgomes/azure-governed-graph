"""Dev demo client of the Foundry voice agent: caller audio in, transcripts, spoken reply and turn evidence out.

The agent owns speech recognition, turn-taking and synthesis; the governed conversation engine behind it owns what is
said. This client never composes or alters a reply. It only relays the caller's PCM and collects what the agent returns.
"""
from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

from governedgraph.voice.voice_live_bridge import PCM_RATE, VoiceError, validate_pcm

AGENT_NAME = "gg-voice"


def agent_name(simulation_id: str | None = None) -> str:
    """The voice agent whose pinned engine version serves the demo persona's synthetic member, else the default one."""
    return f"{AGENT_NAME}-{simulation_id}" if simulation_id else AGENT_NAME
CHUNK_BYTES = PCM_RATE // 5 * 2  # 200 ms of PCM16 mono
TRAILING_SILENCE_SECONDS = 1.2
SETTLE_SECONDS = 1.5
CHUNK_PACING_SECONDS = 0.05


@dataclass
class AgentReply:
    heard: str = ""
    text: str = ""
    pcm: bytes = b""
    progress: dict | None = None
    seconds: float = 0.0
    responses: int = 0
    _parts: list[bytes] = field(default_factory=list, repr=False)


def _event(raw) -> Mapping:
    return raw if isinstance(raw, Mapping) else raw.as_dict()


class AgentSession:
    def __init__(self, connection):
        self.connection = connection

    async def listen(self, *, timeout: float, expect_inputs: int = 0) -> AgentReply:
        """Collect events until every transcribed input has been answered and the agent stays quiet."""
        reply = AgentReply()
        started = time.monotonic()
        heard = answered = 0
        deadline = started + timeout
        while True:
            settled = answered > 0 and answered >= max(heard, expect_inputs)
            wait = min(SETTLE_SECONDS, deadline - time.monotonic()) if settled else deadline - time.monotonic()
            if wait <= 0:
                raise VoiceError("the voice agent did not answer in time")
            try:
                raw = await asyncio.wait_for(self.connection.recv(), wait)
            except TimeoutError:
                if settled:
                    break
                raise VoiceError("the voice agent did not answer in time") from None
            event = _event(raw)
            kind = event.get("type", "")
            if kind == "error":
                raise VoiceError("the voice agent reported an error")
            if kind == "conversation.item.input_audio_transcription.completed":
                text = str(event.get("transcript", "")).strip()
                if text:
                    heard += 1
                    reply.heard = (reply.heard + " " + text).strip()
            elif kind == "response.output_audio.delta":
                reply._parts.append(base64.b64decode(event.get("delta", ""), validate=True))
            elif kind == "response.output_audio_transcript.done":
                reply.text = (reply.text + " " + str(event.get("transcript", "")).strip()).strip()
            elif kind == "response.invocation.delta" and isinstance(event.get("delta"), Mapping):
                reply.progress = dict(event["delta"])
            elif kind == "response.done":
                status = (event.get("response") or {}).get("status")
                if status not in (None, "completed"):
                    raise VoiceError("the voice agent response did not complete")
                answered += 1
                reply.responses += 1
        reply.pcm = b"".join(reply._parts)
        reply.seconds = time.monotonic() - started
        if reply.pcm:
            validate_pcm(reply.pcm)
        return reply

    async def opening(self, *, timeout: float = 120) -> AgentReply:
        """The engine speaks the approved AI disclosure as soon as the session is ready."""
        return await self.listen(timeout=timeout)

    async def say(self, pcm: bytes, *, timeout: float = 120) -> AgentReply:
        validate_pcm(pcm)
        padded = pcm + b"\0" * int(PCM_RATE * 2 * TRAILING_SILENCE_SECONDS)
        for offset in range(0, len(padded), CHUNK_BYTES):
            await self.connection.input_audio_buffer.append(audio=padded[offset:offset + CHUNK_BYTES])
            await asyncio.sleep(CHUNK_PACING_SECONDS)
        return await self.listen(timeout=timeout)
