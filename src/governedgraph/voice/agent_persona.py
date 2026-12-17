"""A demo persona talking to the Foundry voice agent: the persona side stays a live agent, the company side is the voice agent.

The persona agent writes what its member says and the actor voice speaks it; the voice agent hears that audio, the
governed engine behind it decides what is said, and this module only relays audio. It never composes or alters a reply.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from governedgraph.voice.agent_session import AgentReply, AgentSession
from governedgraph.voice.voice_live_bridge import validate_pcm

log = logging.getLogger("governedgraph.voice")


async def run_persona(session: AgentSession, deliver: Callable[[AgentReply], Awaitable[None]], actor, live, *,
                      play: Callable[[bytes], Awaitable[None]], thinking: Callable[[], Awaitable[None]],
                      takeover: Callable[[], bool], typed: bool = False) -> tuple[str, bool, list[float]]:
    """Run the persona's turns after the agent's opening; returns how it ended, whether the member closed, and turn times.

    A chat persona is narrated aloud but its text, not its audio, goes to the agent."""
    previous, ended_by, closed, seconds = "", "persona", False, []
    for _ in range(live.card.max_turns):
        if takeover():
            return "takeover", closed, seconds
        try:
            turn = await live.next_turn(previous)
        except Exception as error:  # noqa: BLE001 - any actor failure ends the demo, never the member journey
            # A failed actor is not a failed member journey: stop without escalating it.
            log.error("live_persona_failed", extra={"error_type": type(error).__name__,
                                                    "status": getattr(error, "status_code", None)})
            return "persona_unavailable", closed, seconds
        pcm = await actor.synthesize(turn.utterance)
        validate_pcm(pcm)
        await play(pcm)
        if turn.done and seconds:
            return ended_by, True, seconds
        await thinking()
        reply = await (session.say_text(turn.utterance) if typed else session.say(pcm))
        seconds.append(reply.seconds)
        await deliver(reply)
        previous = reply.text
        if reply.progress is not None and reply.progress.get("escalated"):
            return "escalation", closed, seconds
    return ended_by, closed, seconds
