"""The gg-dev voice agent: build the engine image, publish the hosted engine and the voice agent in one delivery run.

The engine's Foundry agent identity exists as soon as its first version is created, so the same run can read it, assign it
the issuer role (bootstrap) and let the issuer accept it (Bicep). It runs whenever the voice demo is enabled.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

from scripts.delivery import ROOT, DeliveryError, build

ENGINE, VOICE = "gg-voice-engine", "gg-voice"  # VOICE is the default agent; each voice persona gets gg-voice-<id>
PROTOCOL, PROTOCOL_VERSION = "voice_conversation_engine", "1.0.0"
POLL_SECONDS, POLL_ATTEMPTS = 10, 90
# A spoken persona line pauses between sentences; the end-of-speech silence must be longer so it stays one input.
PERSONA_SILENCE_MS = 1000


def internal_urls(foundation: dict) -> tuple[str, str]:
    """The VNet-reachable orchestrator and dev issuer endpoints, derived the way compute.bicep names them."""
    domain = foundation["voiceEngine"]["environmentDefaultDomain"]
    return (f"https://ca-gg-orchestrator-{foundation['token'][:6]}.{domain}",
            f"https://ca-gg-voice-issuer.{domain}")


def engine_image(runner, inputs, composition, foundation: dict) -> str:
    registry = foundation.get("voiceEngine", {}).get("registryName")
    layer = Path(composition.dockerfile).with_name("Dockerfile.voice-engine")
    if not registry or not (ROOT / layer).is_file():
        raise DeliveryError("the voice agent needs a foundation deployed with it and an extension Dockerfile.voice-engine")
    core = [ROOT / "src", ROOT / "requirements.txt", ROOT / "requirements-azure.txt",
            ROOT / "requirements-voice-engine.txt"]
    framework = build(runner, registry, "voice-engine", "Dockerfile.voice-engine", core, {},
                      subscription=inputs.subscription)
    data = composition.data_directory
    domain = [data / "catalogue", data / "content", data / "fairness/thresholds_v1.json", data.parent / "__init__.py",
              data / "personas", ROOT / layer.parent / "demo" / "build_simulations.py"]
    return build(runner, registry, "voice-engine", str(layer), domain, {"FRAMEWORK_RUNTIME": framework["image"]},
                 subscription=inputs.subscription)["image"]


def voice_simulations(composition) -> list[dict]:
    """The sample's demo personas that speak (voice channel), projected the way its image build does; none if it has none."""
    script = ROOT / Path(composition.dockerfile).parent / "demo" / "build_simulations.py"
    if not script.is_file():
        return []
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "simulations.json"
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT / "examples"))),
                       "GOVERNEDGRAPH_DATA_DIR": str(composition.data_directory)}
        try:
            subprocess.run([sys.executable, str(script), "--output", str(output)], check=True, capture_output=True,
                           env=environment, timeout=120)
            rows = json.loads(output.read_text(encoding="utf-8"))["simulations"]
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
            raise DeliveryError("the sample's demo personas could not be projected") from error
    return [row for row in rows if row["channel"] == "voice"]


def engine_definition(image: str, composition, foundation: dict, client_id: str, simulation_id: str | None = None):
    from azure.ai.projects.models import ContainerConfiguration, HostedAgentDefinition, ProtocolVersionRecord

    orchestrator, issuer = internal_urls(foundation)
    environment = {
        "PYTHONNOUSERSITE": "1", **composition.domain_environment, "AZURE_ENV_NAME": "gg-dev",
        "GOVERNEDGRAPH_ORCHESTRATOR_URL": orchestrator, "GOVERNEDGRAPH_VOICE_ENGINE_BINDING": "dev-issuer",
        "GOVERNEDGRAPH_ENABLE_DEV_VOICE_ENGINE_BINDING": "true",
        "VOICE_DEMO_CLIENT_ID": client_id, "VOICE_DEMO_ISSUER_URL": issuer,
        # The engine version, not the caller, decides which synthetic member a voice agent serves.
        **({"GOVERNEDGRAPH_VOICE_ENGINE_SIMULATION": simulation_id} if simulation_id else {}),
    }
    return HostedAgentDefinition(
        protocol_versions=[ProtocolVersionRecord(protocol=PROTOCOL, version=PROTOCOL_VERSION)],
        cpu="1", memory="2Gi", container_configuration=ContainerConfiguration(image=image),
        environment_variables=environment)


def voice_definition(engine_version: str, voice: str | None = None, silence_ms: int = 500):
    from azure.ai.projects.models import (
        RealtimeAudioFormatsAudioPcm,
        VoiceAgentAudioConfig,
        VoiceAgentAudioInputConfig,
        VoiceAgentAudioOutputConfig,
        VoiceAgentDefinition,
        VoiceAgentInputTranscription,
        VoiceAgentServerVadTurnDetection,
        VoiceHostedAgentConversationEngine,
        VoiceOutputModality,
        VoiceType,
    )

    from governedgraph.common import domain

    pcm = RealtimeAudioFormatsAudioPcm(rate=24000)
    return VoiceAgentDefinition(
        conversation_engine=VoiceHostedAgentConversationEngine(name=ENGINE, version=engine_version),
        # The engine speaks the orchestrator's approved AI disclosure itself and Foundry must not persist conversations.
        store=False, output_modalities=[VoiceOutputModality.AUDIO],
        audio=VoiceAgentAudioConfig(
            input=VoiceAgentAudioInputConfig(
                format=pcm,
                turn_detection=VoiceAgentServerVadTurnDetection(
                    threshold=0.5, prefix_padding_ms=300, silence_duration_ms=silence_ms),
                transcription=VoiceAgentInputTranscription(
                    model="azure-speech", language="en-US",
                    phrase_list=list(domain.vocabulary()["speech_custom_vocabulary"]))),
            output=VoiceAgentAudioOutputConfig(
                format=pcm, voice=voice or domain.demo()["persona_voices"]["counsellor"],
                voice_type=VoiceType.AZURE_STANDARD)))


def publish_version(project, name: str, definition) -> str:
    """Reuse the newest version that already holds exactly this definition, otherwise create one."""
    from azure.core.exceptions import ResourceNotFoundError

    try:
        versions = list(project.agents.list_versions(name))
    except ResourceNotFoundError:
        versions = []
    wanted = definition.as_dict()
    for version in sorted(versions, key=lambda item: int(item.version), reverse=True):
        current = version.definition.as_dict()
        if all(current.get(key) == value for key, value in wanted.items()):
            return version.version
    return project.agents.create_version(agent_name=name, definition=definition).version


def wait_active(project, name: str, version: str, *, sleep=time.sleep) -> None:
    for _ in range(POLL_ATTEMPTS):
        status = project.agents.get_version(agent_name=name, agent_version=version).status
        status = getattr(status, "value", status)
        if status == "active":
            return
        if status in ("failed", "deleting", "deleted"):
            raise DeliveryError(f"{name} version {version} is {status}")
        sleep(POLL_SECONDS)
    raise DeliveryError(f"{name} version {version} did not become active")


def agent_identity(project, name: str, *, missing_ok: bool = False) -> dict | None:
    from azure.core.exceptions import ResourceNotFoundError

    try:
        identity = project.agents.get(name).instance_identity
    except ResourceNotFoundError:
        if missing_ok:
            return None
        raise
    principal, client = getattr(identity, "principal_id", None), getattr(identity, "client_id", None)
    try:
        UUID(str(principal))
        UUID(str(client))
    except ValueError:
        raise DeliveryError(f"Foundry returned no usable instance identity for {name}") from None
    return {"principal_id": principal, "client_id": client}


def publish(runner, inputs, composition, foundation: dict, register, *, project=None) -> tuple[dict, dict]:
    """Publish the engine and the voice agents; `register(engine_principal_id)` applies the presenter registration.

    The engine needs the presenter client ID and the registration needs the engine identity, so it is applied with
    the identity of an earlier run (if any) first, then again only if the identity changed. One engine version and one
    voice agent exist per voice persona, so the company side of each persona's conversation is a voice agent bound to
    that persona's synthetic member.
    """
    from scripts.create_agents import project_client

    from governedgraph.voice.agent_session import agent_name

    image = engine_image(runner, inputs, composition, foundation)
    personas = voice_simulations(composition)

    def run(project) -> tuple[dict, dict]:
        known = agent_identity(project, ENGINE, missing_ok=True)
        presenter = register(known["principal_id"] if known else "")
        variants = [None, *personas]
        versions = {}
        for variant in variants:
            simulation_id = variant["simulation_id"] if variant else None
            versions[simulation_id] = publish_version(project, ENGINE, engine_definition(
                image, composition, foundation, presenter["client_id"], simulation_id))
        for version in dict.fromkeys(versions.values()):
            wait_active(project, ENGINE, version)
        identity = agent_identity(project, ENGINE)
        if not known or identity["principal_id"] != known["principal_id"]:
            presenter = register(identity["principal_id"])
        voices = {}
        for variant in variants:
            simulation_id = variant["simulation_id"] if variant else None
            voice = variant["persona"].get("guide_voice") if variant else None
            name = agent_name(simulation_id)
            voices[name] = publish_version(project, name, voice_definition(
                versions[simulation_id], voice, PERSONA_SILENCE_MS if variant else 500))
        for name, version in voices.items():
            wait_active(project, name, version)
        return identity, presenter

    if project is not None:
        return run(project)
    with project_client(foundation["ai"]["projectEndpoint"], subscription=inputs.subscription) as client:
        return run(client)
