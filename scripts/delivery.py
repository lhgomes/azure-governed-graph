"""Explicit delivery inputs and immutable build/control-plane primitives."""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
LABEL = "ILLUSTRATIVE - synthetic data"
AGENT_ROLES = ("counsellor", "voice-compact", "fairness")
AGENT_NAMES = {
    "counsellor": "gg-counsellor",
    "voice-compact": "gg-counsellor-voice-compact",
    "fairness": "gg-fairness-explainability",
}
COMMAND_POLICY = {
    ("az", "account", "show"): (120, 3),
    ("az", "group", "list"): (120, 3),
    ("az", "group", "exists"): (120, 3),
    ("az", "deployment", "sub", "list"): (120, 3),
    ("az", "acr", "repository", "list"): (120, 3),
    ("az", "acr", "repository", "show-tags"): (120, 3),
    ("az", "acr", "repository", "show"): (120, 3),
    ("az", "containerapp", "list"): (120, 3),
    ("az", "containerapp", "env", "show"): (120, 3),
    ("az", "containerapp", "job", "list"): (120, 3),
    ("az", "containerapp", "job", "execution", "list"): (120, 3),
    ("az", "containerapp", "job", "execution", "show"): (120, 3),
    ("az", "containerapp", "job", "logs", "show"): (120, 3),
    ("az", "network", "private-endpoint-connection", "list"): (120, 3),
    ("az", "network", "private-endpoint", "list"): (120, 3),
    ("az", "network", "private-dns", "record-set", "a", "list"): (120, 3),
    ("az", "network", "private-dns", "link", "vnet", "list"): (120, 3),
    ("az", "network", "nic", "show"): (120, 3),
    ("az", "apim", "list"): (120, 3),
    ("az", "deployment", "group", "show"): (120, 3),
    ("az", "deployment", "sub", "show"): (120, 3),
    ("az", "deployment", "operation", "group", "list"): (120, 3),
    ("az", "deployment", "operation", "sub", "list"): (120, 3),
    ("az", "acr", "build"): (3600, 1),
    ("az", "deployment", "sub", "create"): (7200, 1),
    ("az", "deployment", "group", "create"): (7200, 1),
    ("az", "containerapp", "job", "start"): (120, 1),
    ("az", "network", "private-endpoint-connection", "approve"): (120, 1),
    ("azd", "env", "new"): (120, 1),
    ("azd", "env", "set"): (120, 1),
}


class DeliveryError(RuntimeError):
    pass


class CommandError(DeliveryError):
    def __init__(self, args, code, stderr=""):
        self.args_, self.code, self.stderr = list(args), code, stderr.strip()
        super().__init__(f"{args[0]} {args[1]} failed ({code}): {self.stderr[-600:]}")


class CommandTimeout(DeliveryError):
    def __init__(self, label: str, seconds: int):
        super().__init__(f"{label} timed out after {seconds}s; no result was confirmed. "
                         "Any submitted Azure operation may still be running; inspect its status before rerunning.")


class Runner:
    def __init__(self, *, evidence=None):
        self.evidence = evidence

    def run(self, args, *, check=True, env=None) -> str:
        args = list(map(str, args))
        operation = next((command for command in COMMAND_POLICY if tuple(args[:len(command)]) == command),
                         (Path(args[0]).name,))
        label = " ".join(operation)
        timeout, attempts = COMMAND_POLICY.get(operation, (120, 1))
        for attempt in range(attempts):
            record = (self.evidence.begin("commands", operation=label, attempt=attempt + 1)
                      if self.evidence is not None else None)
            print(f"Running {label} (attempt {attempt + 1}/{attempts}, timeout {timeout}s)...",
                  file=sys.stderr, flush=True)
            try:
                result = self._execute(args, env=env, label=label, timeout=timeout)
            except CommandTimeout:
                if self.evidence is not None and record is not None:
                    self.evidence.end(record, "timed_out")
                if attempt == attempts - 1:
                    raise
                delay = 2 ** (attempt + 1)
                print(f"{label} timed out; retrying read-only command in {delay}s...",
                      file=sys.stderr, flush=True)
                time.sleep(delay)
                continue
            except (OSError, KeyboardInterrupt) as error:
                if self.evidence is not None and record is not None:
                    self.evidence.end(record, "interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                                      error_type=type(error).__name__)
                raise
            if self.evidence is not None and record is not None:
                self.evidence.end(record, "succeeded" if result.returncode == 0 else "failed",
                                  exit_code=result.returncode)
            if check and result.returncode:
                raise CommandError(args, result.returncode, result.stderr)
            print(f"Finished {label} (exit {result.returncode}).", file=sys.stderr, flush=True)
            return result.stdout.strip()
        raise AssertionError("unreachable command retry state")

    @staticmethod
    def _execute(args: list[str], *, env: dict[str, str] | None, label: str,
                 timeout: int) -> subprocess.CompletedProcess[str]:
        started = time.monotonic()
        with subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, start_new_session=True) as process:
            try:
                while True:
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise CommandTimeout(label, timeout)
                    try:
                        stdout, stderr = process.communicate(timeout=min(30, remaining))
                        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
                    except subprocess.TimeoutExpired:
                        elapsed = time.monotonic() - started
                        if elapsed >= timeout:
                            raise CommandTimeout(label, timeout) from None
                        print(f"Still waiting for {label} ({elapsed:.0f}s elapsed, limit {timeout}s)...",
                              file=sys.stderr, flush=True)
            except (CommandTimeout, KeyboardInterrupt):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, prefix=".delivery-", encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def resource_group_name(seed: str) -> str:
    suffix = hashlib.sha256(UUID(seed).bytes).hexdigest()[:12]
    return f"rg-gg-dev-{suffix}"


@dataclass(frozen=True)
class Composition:
    name: str
    data_directory: Path
    release_approval: Path
    dockerfile: str
    p2_dockerfile: str
    workload_template: str
    member_values_module: str
    domain_environment: dict[str, str]

    @classmethod
    def load(cls, path: Path) -> Composition:
        path = path.resolve()
        if not path.is_relative_to(ROOT / "examples"):
            raise DeliveryError("composition must be an explicit extension under examples/")
        raw = json.loads(path.read_text())
        if set(raw) != {"name", "watermark", "data_directory", "release_approval", "dockerfile",
                        "p2_dockerfile", "member_values_module", "domain_environment", "workload_template"} or raw["watermark"] != LABEL:
            raise DeliveryError("composition contains obsolete delivery policy or unlabelled domain inputs")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", raw["name"]):
            raise DeliveryError("invalid extension name")
        directories = [(path.parent / raw[field]).resolve() for field in ("data_directory", "release_approval")]
        docker = (ROOT / raw["dockerfile"]).resolve()
        p2_docker = (ROOT / raw["p2_dockerfile"]).resolve()
        template = (ROOT / raw["workload_template"]).resolve()
        if any(not item.is_relative_to(path.parent) or not item.exists() for item in [*directories, docker, p2_docker, template]):
            raise DeliveryError("domain inputs must exist inside their extension")
        env = raw["domain_environment"]
        if set(env) != {"GOVERNEDGRAPH_DATA_DIR"}:
            raise DeliveryError("domain environment must contain only the explicit domain data directory")
        return cls(raw["name"], directories[0], directories[1], raw["dockerfile"], raw["p2_dockerfile"], raw["workload_template"],
                   raw["member_values_module"], env)


MANAGED_SUBNETS = frozenset({"container-apps", "apim", "private-endpoints"})


def check_retained_subnets(items: tuple) -> None:
    import ipaddress

    names = [item.get("name") if isinstance(item, dict) else None for item in items]
    for item in items:
        if (not isinstance(item, dict) or not {"name", "address_prefix"} <= set(item)
                or set(item) - {"name", "address_prefix", "network_security_group"}
                or any(not isinstance(field, str) for field in item.values())):
            raise DeliveryError("retained subnets need string name and address_prefix, and optionally a network_security_group")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", item["name"]) or item["name"] in MANAGED_SUBNETS:
            raise DeliveryError("retained subnet name is invalid or already managed by the template")
        if item.get("network_security_group") and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}",
                                                                   item["network_security_group"]):
            raise DeliveryError("retained subnet network security group must be a resource name")
        try:
            network = ipaddress.ip_network(item["address_prefix"], strict=True)
        except ValueError:
            raise DeliveryError("retained subnet address_prefix must be a CIDR block") from None
        if not network.subnet_of(ipaddress.ip_network("10.33.0.0/16")):
            raise DeliveryError("retained subnet must lie inside the virtual network address space")
    if len(set(names)) != len(names):
        raise DeliveryError("retained subnet names must be unique")


@dataclass(frozen=True)
class Inputs:
    subscription: str
    resource_group: str
    naming_seed: str
    on_call_email: str
    composition: str
    operator_id: str = ""
    location: str = "swedencentral"
    search_location: str = "swedencentral"
    voice_demo: bool = True
    # The Foundry agent identity of the deployed gg-voice-engine, known only after that agent exists. Both or neither;
    # absent for a standard or net-new delivery, which then changes nothing about the voice issuer.
    voice_engine_principal_id: str = ""
    voice_engine_client_id: str = ""
    environment: str = "gg-dev"
    decision_deployment: str = "decision-v1"
    # Subnets created outside the template that a redeployment must keep, as {"name", "address_prefix"} with an
    # optional "network_security_group" name in the resource group. Absent for a standard or net-new delivery.
    retained_subnets: tuple = ()

    def subnet_parameters(self) -> list:
        prefix = f"/subscriptions/{self.subscription}/resourceGroups/{self.resource_group}/providers"
        return [{"name": item["name"], "addressPrefix": item["address_prefix"],
                 "networkSecurityGroupId": f"{prefix}/Microsoft.Network/networkSecurityGroups/{item['network_security_group']}"
                 if item.get("network_security_group") else ""} for item in self.retained_subnets]

    @classmethod
    def load(cls, path: Path) -> Inputs:
        raw = json.loads(path.read_text())
        if set(raw) - set(cls.__dataclass_fields__):
            raise DeliveryError("unknown delivery input")
        if "resource_group" not in raw:
            from scripts.azd_env import load

            env_file = ROOT / ".azure" / "gg-dev" / ".env"
            saved = load(env_file=str(env_file)) if env_file.is_file() else {}
            if saved.get("AZURE_RESOURCE_GROUP"):
                for key, field in (("AZURE_SUBSCRIPTION_ID", "subscription"),
                                   ("GOVERNEDGRAPH_NAMING_SEED", "naming_seed")):
                    if saved.get(key) != raw[field]:
                        raise DeliveryError(f"saved azd environment {key} differs or is missing; "
                                            "refusing to reuse its resource group")
                raw["resource_group"] = saved["AZURE_RESOURCE_GROUP"]
            else:
                raw["resource_group"] = resource_group_name(raw["naming_seed"])
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict) -> Inputs:
        if set(raw) - set(cls.__dataclass_fields__):
            raise DeliveryError("unknown delivery input")
        value = cls(**{**raw, "retained_subnets": tuple(raw.get("retained_subnets", ()))})
        check_retained_subnets(value.retained_subnets)
        for field in ("subscription", "naming_seed"):
            UUID(getattr(value, field))
        if not isinstance(value.operator_id, str):
            raise DeliveryError("operator_id must be a UUID string or omitted")
        if value.operator_id:
            UUID(value.operator_id)
        if value.environment != "gg-dev" or value.location != "swedencentral":
            raise DeliveryError("this approved delivery targets gg-dev in swedencentral only")
        if not re.fullmatch(r"[A-Za-z0-9_().-]{1,89}[A-Za-z0-9_()-]", value.resource_group):
            raise DeliveryError("invalid resource group")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.on_call_email):
            raise DeliveryError("on-call destination required")
        if not isinstance(value.voice_demo, bool):
            raise DeliveryError("voice_demo must be a boolean")
        engine = (value.voice_engine_principal_id, value.voice_engine_client_id)
        if any(not isinstance(item, str) for item in engine) or bool(engine[0]) != bool(engine[1]):
            raise DeliveryError("voice engine principal and client IDs must both be UUID strings, or both omitted")
        if engine[0]:
            for item in engine:
                UUID(item)
            if not value.voice_demo:
                raise DeliveryError("the voice engine identity requires voice_demo")
        if not isinstance(value.decision_deployment, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,64}", value.decision_deployment
        ):
            raise DeliveryError("decision_deployment must be a non-empty Foundry deployment name")
        return value


def voice_engine_registration(inputs) -> dict:
    """Workload parameters naming the voice engine identity; empty unless one was supplied."""
    principal, client = (getattr(inputs, name, "") for name in ("voice_engine_principal_id", "voice_engine_client_id"))
    return {"voiceEnginePrincipalId": principal, "voiceEngineClientId": client} if principal and client else {}


def parameters(data: dict) -> dict:
    return {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
            "contentVersion": "1.0.0.0", "parameters": {key: {"value": value} for key, value in data.items()}}


def provision(runner, inputs: Inputs, template: str, values: dict, *, group: bool = False) -> dict:
    evidence = getattr(runner, "evidence", None)
    record = None
    scope = ["group", "create", "--resource-group", inputs.resource_group] if group else [
        "sub", "create", "--location", inputs.location]
    name = "gg-" + Path(template).stem
    if not group:
        name += "-" + hashlib.sha256(inputs.resource_group.casefold().encode()).hexdigest()[:12]
    path = ROOT / ".run/delivery-parameters" / (Path(template).stem + ".json")
    if evidence is not None:
        prefix = name[:40]

        def facts(number: int) -> dict:
            return {"name": f"{prefix}-{evidence.run_id}-{number:02d}", "scope": "group" if group else "subscription",
                    "source_template": template, "submission_attempted": False,
                    "parameters_file": str(evidence.directory / f"{number:02d}-parameters.json")}

        ordinal, record = evidence.begin_numbered("deployments", facts)
        name, path = record["name"], Path(record["parameters_file"])
    save_json(path, parameters(values))
    submitted_template = template
    if evidence is not None and record is not None:
        compiled = json.loads(runner.run(["az", "bicep", "build", "--file", template, "--stdout"]))
        submitted_template = str(evidence.directory / f"{ordinal:02d}-template.json")
        save_json(Path(submitted_template), compiled)
        record.update(template_file=submitted_template,
                      template_sha256=hashlib.sha256(Path(submitted_template).read_bytes()).hexdigest(),
                      parameters_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        evidence.write()
    command = [
        "az", "deployment", *scope, "--subscription", inputs.subscription,
        "--name", name, "--template-file", submitted_template,
        "--parameters", "@" + str(path), "--only-show-errors", "-o", "json",
    ]
    for attempt in range(4):
        try:
            if evidence is not None and record is not None:
                record.update(submission_attempted=True, attempt=attempt + 1)
                evidence.write()
            result = json.loads(runner.run(command))
            break
        except CommandError as error:
            image_pull_propagation = ("InvalidParameterValueInContainerTemplate" in error.stderr
                                      and "unable to pull image using Managed identity" in error.stderr)
            foundry_account_busy = (
                template == "infra/main.bicep"
                and "RequestConflict" in error.stderr
                and re.search(
                    r"Another operation is being performed on the parent resource "
                    r"['\"]?/subscriptions/[^/]+/resourceGroups/[^/]+/providers/"
                    r"Microsoft\.CognitiveServices/accounts/[^/'\"\s]+['\"]?\.",
                    error.stderr, re.IGNORECASE,
                )
            )
            if attempt == 3 or not (image_pull_propagation or foundry_account_busy):
                if evidence is not None and record is not None:
                    evidence.end(record, "failed", error_type=type(error).__name__)
                    evidence.deployment_state(runner, inputs, record, group=group)
                raise
            reason = ("a concurrent Foundry account operation to finish" if foundry_account_busy
                      else "managed-identity image pull propagation")
            print(f"Waiting for {reason} ({attempt + 1}/3)...", flush=True)
            time.sleep(30 * 2 ** attempt)
        except (CommandTimeout, KeyboardInterrupt) as error:
            if evidence is not None and record is not None:
                evidence.end(record, "outcome_unconfirmed", error_type=type(error).__name__)
                if isinstance(error, CommandTimeout):
                    evidence.deployment_state(runner, inputs, record, group=group)
            raise
    if evidence is not None and record is not None:
        properties = result["properties"]
        evidence.end(record, properties["provisioningState"], id=result.get("id"),
                     correlation_id=properties.get("correlationId"), template_hash=properties.get("templateHash"),
                     timestamp=properties.get("timestamp"))
    if result["properties"]["provisioningState"] != "Succeeded":
        if evidence is not None and record is not None:
            evidence.deployment_state(runner, inputs, record, group=group)
        raise DeliveryError(f"{template} did not succeed")
    return {key: value["value"] for key, value in result["properties"]["outputs"].items()}


def source_digest(paths: list[Path], metadata: dict) -> str:
    digest = hashlib.sha256(json.dumps(metadata, sort_keys=True).encode())
    files = {file for path in paths for file in (path.rglob("*") if path.is_dir() else [path])
             if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc"}
    for path in sorted(files):
        digest.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def environment_values(inputs: Inputs, composition: Composition) -> dict:
    return {
        "AZURE_ENV_NAME": inputs.environment, "AZURE_SUBSCRIPTION_ID": inputs.subscription,
        "AZURE_LOCATION": inputs.location, "AZURE_SEARCH_LOCATION": inputs.search_location,
        "AZURE_RESOURCE_GROUP": inputs.resource_group, "GOVERNEDGRAPH_NAMING_SEED": inputs.naming_seed,
        "AZURE_PRINCIPAL_ID": inputs.operator_id, "GOVERNEDGRAPH_ON_CALL_EMAIL": inputs.on_call_email,
        "GOVERNEDGRAPH_SAMPLE": composition.name, "GOVERNEDGRAPH_DATA_DIR": str(composition.data_directory),
    }


def run_together(tasks: dict) -> dict:
    """Run independent steps side by side; the first failure in listed order is raised after all settle.

    Nothing is cancelled when one step fails: a started Azure operation is left to finish, never abandoned midway."""
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {name: pool.submit(task) for name, task in tasks.items()}
    return {name: future.result() for name, future in futures.items()}


build_together = run_together


def build(runner, registry: str, target: str, dockerfile: str, paths: list[Path], args: dict, *,
          subscription: str) -> dict:
    source = source_digest(paths + [ROOT / dockerfile, ROOT / ".dockerignore"], {"target": target, "args": args})
    repository = "governedgraph/" + ("framework-" if Path(dockerfile).parent == Path(".") else "extension-") + target
    tag = repository + ":" + source
    scope = ["--subscription", subscription]
    repositories = json.loads(runner.run(["az", "acr", "repository", "list", *scope, "-n", registry, "-o", "json"]))
    if not isinstance(repositories, list) or any(not isinstance(item, str) for item in repositories):
        raise DeliveryError("registry repository observation is malformed")
    tags = json.loads(runner.run(["az", "acr", "repository", "show-tags", *scope, "-n", registry,
                                 "--repository", repository, "-o", "json"])) if repository in repositories else []
    if not isinstance(tags, list) or any(not isinstance(item, str) for item in tags):
        raise DeliveryError("registry tag observation is malformed")
    if source not in tags:
        print(f"Building {repository}...", flush=True)
        runner.run(["az", "acr", "build", *scope, "-r", registry, "-f", dockerfile, "--target", target, "-t", tag,
                    *[part for key, value in args.items() for part in ("--build-arg", f"{key}={value}")],
                    "--build-arg", f"SOURCE_SHA={source}", "."])
    else:
        print(f"Reusing {repository}...", flush=True)
    existing = runner.run(["az", "acr", "repository", "show", *scope, "-n", registry, "--image", tag,
                           "--query", "digest", "-o", "tsv"])
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", existing):
        raise DeliveryError(f"immutable {target} image digest missing")
    return {"image": f"{registry}.azurecr.io/{repository}@{existing}", "source_sha256": source,
            "target": target, "dockerfile": dockerfile, "bases": args}


def run_job(runner, inputs: Inputs, name: str, *, sleep=time.sleep) -> str:
    base = ["--subscription", inputs.subscription, "-g", inputs.resource_group, "-n", name]
    history = json.loads(runner.run(["az", "containerapp", "job", "execution", "list", *base, "-o", "json"]))
    active = []
    for item in history:
        status = item.get("properties", {}).get("status")
        if status in {"Pending", "Running", "Processing"}:
            active.append(item["name"])
        elif status not in {"Succeeded", "Failed", "Stopped", "Canceled", "Cancelled"}:
            raise DeliveryError("bootstrap has unknown execution metadata; inspect it before retrying")
    if len(active) > 1:
        raise DeliveryError("bootstrap has multiple active executions; no replacement started")
    execution = active[0] if active else runner.run(
        ["az", "containerapp", "job", "start", *base, "--query", "name", "-o", "tsv"])
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", execution):
        raise DeliveryError("bootstrap execution ID missing")
    evidence = getattr(runner, "evidence", None)
    record = evidence.begin("jobs", name=name, execution_id=execution) if evidence is not None else None
    failures = 0
    for _ in range(120):
        try:
            status = runner.run(["az", "containerapp", "job", "execution", "show", *base,
                                 "--job-execution-name", execution, "--query", "properties.status", "-o", "tsv"])
        except CommandError:
            # A crashed CLI read says nothing about the execution; poll again without starting a replacement.
            failures += 1
            if failures > 3:
                raise
            sleep(10)
            continue
        failures = 0
        if status == "Succeeded":
            if evidence is not None and record is not None:
                evidence.end(record, status)
            return execution
        if status not in {"Pending", "Running", "Processing"}:
            if evidence is not None and record is not None:
                evidence.end(record, status)
            raise DeliveryError(f"bootstrap {name}/{execution} ended with {status!r}; no replacement execution started")
        sleep(10)
    if evidence is not None and record is not None:
        evidence.end(record, "outcome_unconfirmed")
    raise DeliveryError(f"bootstrap {name}/{execution} exceeded bounded wait; inspect it before retrying")


def public_result(runner, inputs: Inputs, job: str, execution: str) -> dict:
    for _ in range(12):
        logs = runner.run(["az", "containerapp", "job", "logs", "show", "--subscription", inputs.subscription,
                          "-g", inputs.resource_group, "-n", job, "--execution", execution,
                          "--container", "bootstrap", "--format", "text", "--tail", "50"])
        matches = re.findall(r"GG_BOOTSTRAP=(\{[^\n]+\})", logs)
        if len(matches) == 1:
            return json.loads(matches[0])
        time.sleep(5)
    raise DeliveryError("bootstrap public receipt unavailable; never infer successful initialization")
