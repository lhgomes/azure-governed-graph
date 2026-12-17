"""gg-dev stand-in for the missing member identity provider, behind the production MemberBinding contract.

It binds a synthetic member through the internal dev issuer, authenticated with the engine's own Entra identity. The
caller context is not trusted for identity: the only thing read from it is the ID of a synthetic demo persona, and only
one from the sample's own persona list selects that persona's member (a claimed member reference is ignored; an unknown
persona ID fails closed). Without one, the default synthetic demo member is bound. It is labelled dev-only and refuses to
run elsewhere. The synthetic bearer lives only in this process's memory and is renewed before it expires.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

import httpx
import jwt

from governedgraph.common.config import settings
from governedgraph.common.contracts import ContractError
from governedgraph.voice.conversation_engine import BoundMember
from governedgraph.voice.member_issuer_client import member_bearer
from governedgraph.voice.simulations import select_simulation
from governedgraph.voice.voice_live_bridge import VoiceError

PERSONA_KEY = "simulation_id"
ENABLE_ENV = "GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING"
RENEW_BEFORE_SECONDS = 120


def persona_id(caller: Mapping | None, depth: int = 0) -> str | None:
    """The demo persona the session asks for, wherever the platform nests the structured input; None when absent."""
    if not isinstance(caller, Mapping) or depth > 3:
        return None
    value = caller.get(PERSONA_KEY)
    if isinstance(value, str) and value:
        return value
    for item in caller.values():
        found = persona_id(item, depth + 1)
        if found:
            return found
    return None


class _Bearer:
    def __init__(self, token: str):
        self.replace(token)

    def replace(self, token: str) -> None:
        # The orchestrator verifies the signature; only the expiry is read here, to renew in time.
        self.expires_at = jwt.decode(token, options={"verify_signature": False}, algorithms=["RS256"])["exp"]
        self.token = token


class DevIssuerMemberBinding:
    def __init__(self, credential, client: httpx.AsyncClient, *, clock: Callable[[], float] = time.time):
        if settings.environment_name != "gg-dev" or os.getenv(ENABLE_ENV) != "true":
            raise PermissionError("the synthetic voice engine binding is restricted to an enabled gg-dev")
        self.credential, self.client, self.clock = credential, client, clock

    async def authenticate(self, caller: Mapping | None) -> BoundMember | None:
        wanted = persona_id(caller)
        try:
            simulation = select_simulation(wanted) if wanted else None
        except ContractError as error:
            raise VoiceError("unknown synthetic persona") from error
        selection = {"member_ref": simulation.member_ref} if simulation else {}
        holder = _Bearer(await member_bearer(self.credential, self.client, **selection))

        async def refresh() -> None:
            if holder.expires_at - self.clock() < RENEW_BEFORE_SECONDS:
                holder.replace(await member_bearer(self.credential, self.client, **selection))

        if simulation is None:
            return BoundMember(lambda: holder.token, refresh=refresh)
        return BoundMember(lambda: holder.token, simulation.accessibility_mode, simulation.card().language,
                           simulation.contact_type, refresh)
