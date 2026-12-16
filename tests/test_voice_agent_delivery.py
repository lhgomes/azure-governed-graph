"""ILLUSTRATIVE - synthetic data. Delivery logic of the opt-in voice agent, against an in-memory Foundry project."""
from types import SimpleNamespace

import pytest
from azure.core.exceptions import ResourceNotFoundError
from scripts import delivery, voice_agent

PRINCIPAL, CLIENT = "00000000-0000-0000-0000-0000000000e1", "00000000-0000-0000-0000-0000000000e2"
FOUNDATION = {"token": "abcdef123456", "ai": {"projectEndpoint": "https://synthetic.invalid/api/projects/p"},
              "voiceEngine": {"registryName": "crveSynthetic", "environmentDefaultDomain": "synthetic.sweden.azurecontainerapps.io"}}
COMPOSITION = SimpleNamespace(dockerfile="examples/pension_wtp/Dockerfile", data_directory=delivery.ROOT / "examples/pension_wtp/data",
                              domain_environment={"GOVERNEDGRAPH_DATA_DIR": "/app/examples/pension_wtp/data"})


class Agents:
    def __init__(self, identity=(PRINCIPAL, CLIENT), statuses=("creating", "active")):
        self.versions, self.created, self.identity, self.statuses = {}, [], identity, list(statuses)

    def list_versions(self, name):
        if name not in self.versions:
            raise ResourceNotFoundError("missing")
        return list(self.versions[name])

    def create_version(self, *, agent_name, definition):
        version = SimpleNamespace(version=str(len(self.versions.get(agent_name, [])) + 1), definition=definition)
        self.versions.setdefault(agent_name, []).append(version)
        self.created.append((agent_name, definition))
        return version

    def get_version(self, *, agent_name, agent_version):
        return SimpleNamespace(status=self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0])

    def get(self, name):
        if name not in self.versions:
            raise ResourceNotFoundError("missing")
        return SimpleNamespace(instance_identity=SimpleNamespace(principal_id=self.identity[0], client_id=self.identity[1]))


def test_engine_image_is_built_only_in_the_dedicated_registry(monkeypatch):
    built = []
    monkeypatch.setattr(voice_agent, "build", lambda runner, registry, target, dockerfile, paths, args, *, subscription:
                        built.append((registry, dockerfile, args, paths))
                        or {"image": f"{registry}.azurecr.io/{dockerfile}@sha256:x"})
    inputs = SimpleNamespace(subscription="sub")
    image = voice_agent.engine_image(None, inputs, COMPOSITION, FOUNDATION)
    assert [item[0] for item in built] == ["crveSynthetic"] * 2
    assert built[1][1].endswith("examples/pension_wtp/Dockerfile.voice-engine")
    assert all(path.is_relative_to(delivery.ROOT) and path.exists() for item in built for path in item[3])
    assert built[1][2] == {"FRAMEWORK_RUNTIME": "crveSynthetic.azurecr.io/Dockerfile.voice-engine@sha256:x"}
    assert image.startswith("crveSynthetic.azurecr.io/examples/pension_wtp/")
    with pytest.raises(delivery.DeliveryError, match="foundation deployed with it"):
        voice_agent.engine_image(None, inputs, COMPOSITION, {**FOUNDATION, "voiceEngine": {}})


def test_engine_reaches_the_vnet_workloads_by_the_names_compute_bicep_gives_them():
    orchestrator, issuer = voice_agent.internal_urls(FOUNDATION)
    assert orchestrator == "https://ca-gg-orchestrator-abcdef.synthetic.sweden.azurecontainerapps.io"
    assert issuer == "https://ca-gg-voice-issuer.synthetic.sweden.azurecontainerapps.io"
    environment = voice_agent.engine_definition("image@sha256:x", COMPOSITION, FOUNDATION, "presenter").environment_variables
    assert environment["GOVERNEDGRAPH_ORCHESTRATOR_URL"] == orchestrator and environment["VOICE_DEMO_ISSUER_URL"] == issuer
    assert environment["VOICE_DEMO_CLIENT_ID"] == "presenter" and environment["AZURE_ENV_NAME"] == "gg-dev"
    assert not [key for key in environment if "KEY" in key or "SECRET" in key or "TOKEN" in key]


def test_voice_agent_pins_the_engine_and_never_stores_conversations():
    definition = voice_agent.voice_definition("7").as_dict()
    assert definition["conversation_engine"]["name"] == voice_agent.ENGINE and definition["conversation_engine"]["version"] == "7"
    assert definition["store"] is False and "instructions" not in definition and "tools" not in definition
    assert definition["audio"]["output"]["voice"] == "en-GB-SoniaNeural"


def test_an_identical_latest_version_is_reused_and_a_changed_one_is_published():
    agents = Agents()
    project = SimpleNamespace(agents=agents)
    first = voice_agent.publish_version(project, voice_agent.VOICE, voice_agent.voice_definition("1"))
    assert voice_agent.publish_version(project, voice_agent.VOICE, voice_agent.voice_definition("1")) == first
    assert voice_agent.publish_version(project, voice_agent.VOICE, voice_agent.voice_definition("2")) != first
    assert len(agents.created) == 2


def test_publishing_waits_for_active_and_fails_on_a_failed_or_stuck_version(monkeypatch):
    project = SimpleNamespace(agents=Agents(statuses=("creating", "creating", "active")))
    sleeps = []
    voice_agent.wait_active(project, "n", "1", sleep=sleeps.append)
    assert len(sleeps) == 2
    with pytest.raises(delivery.DeliveryError, match="failed"):
        voice_agent.wait_active(SimpleNamespace(agents=Agents(statuses=("failed",))), "n", "1", sleep=sleeps.append)
    monkeypatch.setattr(voice_agent, "POLL_ATTEMPTS", 2)
    with pytest.raises(delivery.DeliveryError, match="did not become active"):
        voice_agent.wait_active(SimpleNamespace(agents=Agents(statuses=("creating",))), "n", "1", sleep=sleeps.append)


@pytest.mark.parametrize("identity", [(None, CLIENT), (PRINCIPAL, "not-a-guid"), ("", "")])
def test_an_unusable_agent_identity_stops_the_delivery(identity):
    agents = Agents(identity=identity)
    agents.versions["n"] = [SimpleNamespace(version="1", definition=None)]
    with pytest.raises(delivery.DeliveryError, match="usable instance identity"):
        voice_agent.agent_identity(SimpleNamespace(agents=agents), "n")


def test_first_run_registers_the_engine_after_it_exists_and_a_rerun_does_not_register_twice(monkeypatch):
    monkeypatch.setattr(voice_agent, "engine_image", lambda *args: "crve.azurecr.io/engine@sha256:x")
    monkeypatch.setattr(voice_agent, "POLL_SECONDS", 0)
    agents, calls = Agents(statuses=("active",)), []

    def register(principal):
        calls.append(principal)
        return {"client_id": "presenter"}
    project = SimpleNamespace(agents=agents)
    inputs = SimpleNamespace(subscription="sub")
    identity, presenter = voice_agent.publish(None, inputs, COMPOSITION, FOUNDATION, register, project=project)
    assert identity == {"principal_id": PRINCIPAL, "client_id": CLIENT} and presenter == {"client_id": "presenter"}
    assert calls == ["", PRINCIPAL]
    personas = [row["simulation_id"] for row in voice_agent.voice_simulations(COMPOSITION)]
    assert personas and all(not name.startswith("joost") for name in personas)
    created = [name for name, _ in agents.created]
    assert created == [voice_agent.ENGINE] * (1 + len(personas)) + [voice_agent.VOICE] + [
        f"{voice_agent.VOICE}-{name}" for name in personas]
    calls.clear()
    voice_agent.publish(None, inputs, COMPOSITION, FOUNDATION, register, project=project)
    assert calls == [PRINCIPAL] and len(agents.created) == len(created)


def test_each_voice_persona_gets_its_own_engine_version_and_voice_agent_bound_to_its_member(monkeypatch):
    monkeypatch.setattr(voice_agent, "engine_image", lambda *args: "crve.azurecr.io/engine@sha256:x")
    agents = Agents(statuses=("active",))
    voice_agent.publish(None, SimpleNamespace(subscription="sub"), COMPOSITION, FOUNDATION,
                        lambda principal: {"client_id": "presenter"}, project=SimpleNamespace(agents=agents))
    engines = {definition.as_dict()["environment_variables"].get("GOVERNEDGRAPH_VOICE_ENGINE_SIMULATION"): index + 1
               for index, (name, definition) in enumerate(agents.created) if name == voice_agent.ENGINE}
    assert None in engines and {"annelies", "annelies-return", "kees", "kees-return"} <= set(engines)
    pinned = {name: definition.as_dict()["conversation_engine"]["version"]
              for name, definition in agents.created if name != voice_agent.ENGINE}
    assert pinned[voice_agent.VOICE] == str(engines[None])
    for persona in ("annelies", "kees-return"):
        assert pinned[f"{voice_agent.VOICE}-{persona}"] == str(engines[persona])
    assert not [name for name in pinned if "joost" in name or "samira" in name or "daan" in name]
