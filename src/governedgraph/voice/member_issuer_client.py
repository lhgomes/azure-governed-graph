"""Client of the internal dev-only synthetic member issuer; the token stays in the caller's memory."""
from __future__ import annotations

import logging
import os

import httpx

from governedgraph.voice.voice_live_bridge import VoiceError

log = logging.getLogger("governedgraph.voice")


async def member_bearer(credential, client: httpx.AsyncClient, *, member_ref: str | None = None) -> str:
    from azure.core.exceptions import AzureError

    audience = os.environ["VOICE_DEMO_CLIENT_ID"]
    try:
        auth = await credential.get_token(f"api://{audience}/.default")
    except AzureError as error:
        log.error("voice_issuer_identity_failed", extra={"error_type": type(error).__name__})
        raise VoiceError("internal issuer authorization unavailable") from error
    result = await client.post(os.environ["VOICE_DEMO_ISSUER_URL"].rstrip("/") + "/issue",
                               headers={"Authorization": "Bearer " + auth.token},
                               json={"member_ref": member_ref} if member_ref is not None else None)
    result.raise_for_status()
    payload = result.json()
    if set(payload) != {"token"} or not isinstance(payload["token"], str) or not payload["token"]:
        raise VoiceError("invalid internal issuer response")
    return payload["token"]
