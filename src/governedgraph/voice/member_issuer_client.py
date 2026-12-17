"""Client of the internal dev-only synthetic member issuer; the token stays in the caller's memory."""
from __future__ import annotations

import logging
import os

import httpx

from governedgraph.voice.voice_live_bridge import VoiceError

log = logging.getLogger("governedgraph.voice")


async def _authorization(credential) -> dict:
    from azure.core.exceptions import AzureError

    audience = os.environ["VOICE_DEMO_CLIENT_ID"]
    try:
        auth = await credential.get_token(f"api://{audience}/.default")
    except AzureError as error:
        log.error("voice_issuer_identity_failed", extra={"error_type": type(error).__name__})
        raise VoiceError("internal issuer authorization unavailable") from error
    return {"Authorization": "Bearer " + auth.token}


def _issuer(path: str) -> str:
    return os.environ["VOICE_DEMO_ISSUER_URL"].rstrip("/") + path


async def member_bearer(credential, client: httpx.AsyncClient, *, member_ref: str | None = None) -> str:
    result = await client.post(_issuer("/issue"), headers=await _authorization(credential),
                               json={"member_ref": member_ref} if member_ref is not None else None)
    result.raise_for_status()
    payload = result.json()
    if set(payload) != {"token"} or not isinstance(payload["token"], str) or not payload["token"]:
        raise VoiceError("invalid internal issuer response")
    return payload["token"]


async def select_persona(credential, client: httpx.AsyncClient, simulation_id: str | None) -> None:
    """The demo server names the synthetic persona (or none) that the next voice engine session serves."""
    result = await client.post(_issuer("/select"), headers=await _authorization(credential),
                               json={"simulation_id": simulation_id})
    result.raise_for_status()


async def take_persona(credential, client: httpx.AsyncClient) -> str | None:
    """The voice engine takes the persona the demo server named, once; None means the default synthetic member."""
    result = await client.post(_issuer("/take"), headers=await _authorization(credential))
    result.raise_for_status()
    payload = result.json()
    persona = payload.get("simulation_id") if isinstance(payload, dict) and set(payload) == {"simulation_id"} else False
    if persona is not None and not isinstance(persona, str):
        raise VoiceError("invalid internal issuer response")
    return persona
