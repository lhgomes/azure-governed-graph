"""Internal dev-only token endpoint and persona hand-off. Only the runtime voice bridge and the voice engine may invoke it."""
import json
import logging
import os
import time
from dataclasses import dataclass

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from governedgraph.common import domain
from governedgraph.common.contracts import ContractError, _strict
from governedgraph.common.operational_logging import configure_operational_logging
from governedgraph.dev.issue_member_token import KeyVaultTokenSigner, issue_token
from governedgraph.voice.access import verify
from governedgraph.voice.simulations import select_simulation

configure_operational_logging()
log = logging.getLogger("governedgraph.voice")
app = FastAPI(title="ILLUSTRATIVE - synthetic dev voice issuer", docs_url=None, redoc_url=None, openapi_url=None)


@dataclass(frozen=True)
class SyntheticMemberRequest:
    member_ref: str

    def __post_init__(self):
        if not isinstance(self.member_ref, str) or self.member_ref not in domain.demo()["trace_members"]:
            raise ContractError("an allowlisted synthetic member is required")

    @classmethod
    def from_dict(cls, body: dict):
        if isinstance(body, dict) and "member_ref" not in body:
            raise ContractError("synthetic member reference required")
        return _strict(cls, body)


@app.post("/issue")
async def issue(request: Request, authorization: str = Header("")):
    verify(authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else "",
           application=True)
    if request.headers.get("transfer-encoding"):
        raise HTTPException(400, "bounded synthetic issuer payload required")
    body = await request.body()
    if len(body) > 256:
        raise HTTPException(400, "bounded synthetic issuer payload required")
    try:
        selection = SyntheticMemberRequest.from_dict(json.loads(body)) if body else SyntheticMemberRequest(
            domain.demo()["member_ref"])
    except (ContractError, json.JSONDecodeError, UnicodeDecodeError) as error:
        log.warning("voice_member_selection_rejected", extra={"error_type": type(error).__name__})
        raise HTTPException(400, "invalid synthetic member selection") from None
    from azure.core.exceptions import AzureError
    from azure.identity import ManagedIdentityCredential

    try:
        with ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"]) as credential:
            signer = KeyVaultTokenSigner(os.environ["AZURE_KEY_VAULT_URL"], "dev-member-token-signing",
                                        credential=credential)
            token = issue_token(signer, selection.member_ref, os.environ["MEMBER_TOKEN_ISSUER"], lifetime=900)
        return JSONResponse({"token": token}, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
    except (AzureError, OSError, ValueError) as error:
        log.error("voice_member_issuance_failed", extra={"error_type": type(error).__name__})
        raise HTTPException(503, "synthetic issuance unavailable") from None


@app.get("/healthz")
def health():
    return {"ok": True}


# The voice protocol gives a model-free engine no way to learn which synthetic persona it serves, so the demo server leaves
# the choice here for the engine to take at session start. The issuer runs as a single replica, so memory is enough.
SELECTION_SECONDS = 120
_selection: dict = {"persona": None, "expires": 0.0}


def _caller_role(claims: dict) -> str:
    return "engine" if claims["oid"] == os.getenv("VOICE_ENGINE_PRINCIPAL_ID") else "bridge"


def _verified(authorization: str, role: str) -> None:
    claims = verify(authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else "",
                    application=True)
    if _caller_role(claims) != role:
        log.warning("voice_caller_denied")
        raise HTTPException(403, "caller is not assigned to this dev operation")


@app.post("/select")
async def select(request: Request, authorization: str = Header("")):
    """The demo server names the synthetic persona, or none, for the next voice engine session."""
    _verified(authorization, "bridge")
    if request.headers.get("transfer-encoding"):
        raise HTTPException(400, "bounded synthetic issuer payload required")
    raw = await request.body()
    try:
        body = json.loads(raw) if 0 < len(raw) <= 256 else None
        if not isinstance(body, dict) or set(body) != {"simulation_id"}:
            raise ContractError("synthetic persona selection required")
        persona = body["simulation_id"]
        if persona is not None:
            if not isinstance(persona, str):
                raise ContractError("synthetic persona selection required")
            select_simulation(persona)
    except (ContractError, json.JSONDecodeError, UnicodeDecodeError):
        log.warning("voice_persona_selection_rejected")
        raise HTTPException(400, "invalid synthetic persona selection") from None
    _selection.update(persona=persona, expires=time.monotonic() + SELECTION_SECONDS)
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@app.post("/take")
async def take(authorization: str = Header("")):
    """The voice engine takes the pending persona once; with none pending it serves the default synthetic member."""
    _verified(authorization, "engine")
    persona = _selection["persona"] if time.monotonic() < _selection["expires"] else None
    _selection.update(persona=None, expires=0.0)
    return JSONResponse({"simulation_id": persona}, headers={"Cache-Control": "no-store"})
