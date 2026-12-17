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
from typing import Protocol

from governedgraph.voice.voice_live_bridge import PCM_RATE, VoiceError, validate_pcm

AGENT_NAME = "gg-voice"


CHUNK_BYTES = PCM_RATE // 5 * 2  # 200 ms of PCM16 mono
TRAILING_SILENCE_SECONDS = 1.2
SETTLE_SECONDS = 1.5
# An input can be declined or interrupted by the next one, and then no answer ever comes; wait this long, then move on.
PENDING_GRACE_SECONDS = 10.0
CHUNK_PACING_SECONDS = 0.05


class ReplySink(Protocol):
    """Receives a reply while it is still being generated, so it can be played without waiting for the end."""

    async def begin_response(self) -> None: ...
    async def audio(self, pcm: bytes) -> None: ...
    async def text(self, delta: str) -> None: ...
    async def transcript_done(self, transcript: str) -> None: ...
    async def progress(self, evidence: dict) -> None: ...
    async def end_response(self, completed: bool) -> None: ...


@dataclass
class AgentReply:
    heard: str = ""
    text: str = ""
    pcm: bytes = b""
    progress: dict | None = None
    seconds: float = 0.0
    responses: int = 0
    streamed: bool = False  # the audio went to a sink as it arrived, so `pcm` is empty
    first_audio_seconds: float | None = None
    _parts: list[bytes] = field(default_factory=list, repr=False)


def _event(raw) -> Mapping:
    return raw if isinstance(raw, Mapping) else raw.as_dict()


class AgentSession:
    def __init__(self, connection, sink: ReplySink | None = None):
        self.connection = connection
        self.sink = sink
        self._events: asyncio.Queue = asyncio.Queue()
        self._reader: asyncio.Task | None = None

    async def _read(self) -> None:
        """Keep reading while the caller is idle: an unread WebSocket is never answered to the agent's keep-alives."""
        try:
            while True:
                self._events.put_nowait(await self.connection.recv())
        except Exception as error:  # noqa: BLE001 - surfaced to the next listener as a connection failure
            self._events.put_nowait(error)

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)

    async def listen(self, *, timeout: float, expect_inputs: int = 0) -> AgentReply:
        """Collect events until every transcribed input has been answered and the agent stays quiet."""
        if self._reader is None:
            self._reader = asyncio.create_task(self._read())
        reply = AgentReply()
        started = time.monotonic()
        heard = answered = open_responses = 0
        audio: list[bytes] = []
        words: list[str] = []
        deadline = started + timeout
        while True:
            settled = answered > 0 and open_responses <= 0
            quiet = SETTLE_SECONDS if answered >= max(heard, expect_inputs) else PENDING_GRACE_SECONDS
            wait = min(quiet, deadline - time.monotonic()) if settled else deadline - time.monotonic()
            if wait <= 0:
                raise VoiceError("the voice agent did not answer in time")
            try:
                raw = await asyncio.wait_for(self._events.get(), wait)
            except TimeoutError:
                if settled:
                    break
                raise VoiceError("the voice agent did not answer in time") from None
            if isinstance(raw, BaseException):
                raise VoiceError("the voice agent connection ended") from raw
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
                data = base64.b64decode(event.get("delta", ""), validate=True)
                if self.sink is not None:
                    if reply.first_audio_seconds is None:
                        reply.first_audio_seconds = time.monotonic() - started
                    reply.streamed = True
                    await self.sink.audio(data)
                else:
                    audio.append(data)
            elif kind == "response.output_audio_transcript.delta" and self.sink is not None:
                await self.sink.text(str(event.get("delta", "")))
            elif kind == "response.output_audio_transcript.done":
                words.append(str(event.get("transcript", "")).strip())
                if self.sink is not None:
                    await self.sink.transcript_done(str(event.get("transcript", "")))
            elif kind == "response.invocation.delta" and isinstance(event.get("delta"), Mapping):
                reply.progress = dict(event["delta"])
                if self.sink is not None:
                    await self.sink.progress(reply.progress)
            elif kind == "response.created":
                open_responses += 1
                audio, words = [], []
                if self.sink is not None:
                    await self.sink.begin_response()
            elif kind == "response.done":
                open_responses -= 1
                status = (event.get("response") or {}).get("status")
                if status == "cancelled":
                    # The next utterance interrupted it: what was cut off is neither played nor reported. Audio a sink
                    # already played stays played, as with a speaker who is cut off.
                    audio, words = [], []
                    if self.sink is not None:
                        await self.sink.end_response(False)
                    continue
                if status not in (None, "completed"):
                    raise VoiceError("the voice agent response did not complete")
                if self.sink is not None:
                    await self.sink.end_response(True)
                reply._parts.extend(audio)
                reply.text = " ".join(part for part in (reply.text, *words) if part)
                audio, words = [], []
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

    async def end_of_speech(self, silence_ms: int) -> None:
        """Wait longer before treating speech as finished: synthetic speech pauses between sentences."""
        await self.connection.session.update(session={"type": "realtime", "audio": {"input": {"turn_detection": {
            "type": "server_vad", "threshold": 0.5, "prefix_padding_ms": 300, "silence_duration_ms": silence_ms}}}})

    async def say_text(self, text: str, *, timeout: float = 120) -> AgentReply:
        """A typed member message, for chat: the engine answers it exactly like a transcribed one."""
        await self.connection.conversation.item.create(item={
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]})
        await self.connection.response.create()
        return await self.listen(timeout=timeout, expect_inputs=1)

    async def say(self, pcm: bytes, *, timeout: float = 120) -> AgentReply:
        validate_pcm(pcm)
        padded = pcm + b"\0" * int(PCM_RATE * 2 * TRAILING_SILENCE_SECONDS)
        for offset in range(0, len(padded), CHUNK_BYTES):
            await self.connection.input_audio_buffer.append(audio=padded[offset:offset + CHUNK_BYTES])
            await asyncio.sleep(CHUNK_PACING_SECONDS)
        return await self.listen(timeout=timeout)
