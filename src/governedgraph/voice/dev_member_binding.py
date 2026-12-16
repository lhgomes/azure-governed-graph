"""gg-dev stand-in for the missing member identity provider, behind the production MemberBinding contract.

The caller context is deliberately ignored: this binds one synthetic member through the internal dev issuer,
authenticated with the engine's own Entra identity. The member is fixed by the engine version the voice agent pins
(the default demo member, or the demo persona named in that version's environment), never by anything a caller sends. It is labelled dev-only and refuses to run
elsewhere. The synthetic bearer lives only in this process's memory and is renewed before it expires.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

import httpx
import jwt

from governedgraph.common.config import settings
from governedgraph.voice.conversation_engine import BoundMember
from governedgraph.voice.member_issuer_client import member_bearer
from governedgraph.voice.simulations import select_simulation

ENABLE_ENV = "GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING"
RENEW_BEFORE_SECONDS = 120


class _Bearer:
    def __init__(self, token: str):
        self.replace(token)

    def replace(self, token: str) -> None:
        # The orchestrator verifies the signature; only the expiry is read here, to renew in time.
        self.expires_at = jwt.decode(token, options={"verify_signature": False}, algorithms=["RS256"])["exp"]
        self.token = token


class DevIssuerMemberBinding:
    def __init__(self, credential, client: httpx.AsyncClient, *, simulation_id: str | None = None,
                 clock: Callable[[], float] = time.time):
        if settings.environment_name != "gg-dev" or os.getenv(ENABLE_ENV) != "true":
            raise PermissionError("the synthetic voice engine binding is restricted to an enabled gg-dev")
        self.credential, self.client, self.clock = credential, client, clock
        self.simulation = select_simulation(simulation_id) if simulation_id else None

    async def authenticate(self, caller: Mapping | None) -> BoundMember | None:
        selection = {"member_ref": self.simulation.member_ref} if self.simulation else {}
        holder = _Bearer(await member_bearer(self.credential, self.client, **selection))

        async def refresh() -> None:
            if holder.expires_at - self.clock() < RENEW_BEFORE_SECONDS:
                holder.replace(await member_bearer(self.credential, self.client, **selection))

        if self.simulation is None:
            return BoundMember(lambda: holder.token, refresh=refresh)
        return BoundMember(lambda: holder.token, self.simulation.accessibility_mode, self.simulation.card().language,
                           self.simulation.contact_type, refresh)
