"""Plays the voice agent's reply in the demo page while it is still being generated.

The agent produces speech faster than it is spoken, so waiting for the whole answer delays the first sound by the length of the
answer. This sink sends the audio on in small pieces, the first after a few hundred milliseconds, and the page plays them
back to back. Nothing here writes or alters a word: it only relays audio, the transcript text and the closed turn evidence.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from governedgraph.voice.voice_live_bridge import PCM_RATE

BYTES_PER_SECOND = PCM_RATE * 2
FIRST_CHUNK_BYTES = BYTES_PER_SECOND * 4 // 10  # 0.4 s: start the sound early
NEXT_CHUNK_BYTES = BYTES_PER_SECOND  # 1 s afterwards: fewer frames, no audible gaps
SILENT_SAMPLE = b"\0\0"


class PageAudioSink:
    def __init__(self, audio, on_progress: Callable[[dict], Awaitable[None]]):
        self.audio_device, self.on_progress = audio, on_progress
        self._pcm = bytearray()
        self._text = ""
        self._saw_deltas = False
        self._frames = 0
        self._playing = False

    async def begin_response(self) -> None:
        self._pcm.clear()
        self._text = ""
        self._saw_deltas = False
        self._frames = 0

    async def audio(self, pcm: bytes) -> None:
        self._pcm += pcm
        if len(self._pcm) >= (FIRST_CHUNK_BYTES if self._frames == 0 else NEXT_CHUNK_BYTES):
            await self._flush(final=False)

    async def text(self, delta: str) -> None:
        self._saw_deltas = True
        self._text += delta

    async def transcript_done(self, transcript: str) -> None:
        """The full transcript is only needed when no text arrived piece by piece."""
        if not self._saw_deltas:
            self._text += transcript

    async def progress(self, evidence: dict) -> None:
        await self.on_progress(evidence)

    async def end_response(self, completed: bool) -> None:
        if completed:
            await self._flush(final=True)
        else:
            self._pcm.clear()
            self._text = ""

    async def finish(self) -> None:
        """Wait until the page has played everything that was sent."""
        if self._playing:
            self._playing = False
            await self.audio_device.finish_reply()

    async def _flush(self, *, final: bool) -> None:
        usable = len(self._pcm) // 2 * 2  # whole samples only; a split sample waits for the next piece
        pcm = bytes(self._pcm[:usable])
        del self._pcm[:usable]
        if not pcm and not (final and self._text):
            return
        if not pcm:
            pcm = SILENT_SAMPLE  # text that arrived after the last sound still needs a frame to travel in
        if not self._playing:
            self.audio_device.begin_reply()
            self._playing = True
        self.audio_device.caption = {"role": "counsellor", "text": self._text, "final_sentence": final,
                                     "acknowledgement": False}
        self._text = ""
        self._frames += 1
        await self.audio_device.play(pcm)
