"""Private provider-free reporting receipts, bound to the exact sealed attempt."""

import json
import os
import stat
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins import contract, runner
from anvil.rlgym.scoring import kinds

Token = Annotated[
    str, StringConstraints(min_length=1, max_length=170, pattern=r"^[a-zA-Z0-9_.:@-]+$")
]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
State = Literal["pass", "fail", "blocked", "unexercised", "not_applicable"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Baseline(Strict):
    workspace: Token
    suite_id: Token
    suite_sha256: Digest
    protocol_sha256: Digest
    task_id: Token
    task_revision: Annotated[int, Field(gt=0)]
    rubric_sha256: Digest
    environment: Token
    spec_sha256: Digest
    seed_sha256: Digest


class Pin(Strict):
    case_id: Token
    step_id: Token
    diagnostic_id: Token
    block_id: Token
    plugin_id: Literal["gorules-zen", "promptfoo"]
    plugin_version: Token
    image_sha256: Digest
    plugin_manifest_sha256: Digest
    rule_sha256: Digest
    config_sha256: Digest
    artifact_sha256: Digest
    input_contract: Token
    input_contract_sha256: Digest
    intended_judge: Literal["gpt-6.2-sol"] | None = None
    fixture_provider: Literal["mock-judge"] | None = None

    @model_validator(mode="after")
    def judge(self):
        if (self.intended_judge, self.fixture_provider) != (
            ("gpt-6.2-sol", "mock-judge") if self.plugin_id == "promptfoo" else (None, None)
        ):
            raise ValueError("Promptfoo requires separate intended-judge and fixture-provider pins")
        return self


class PinManifest(Strict):
    schema_id: Literal[
        "rlgym.disposable-reporting-pins.v1", "rlgym.deterministic-reporting-pins.v1"
    ]
    mode: Literal["provider_free_fixture", "provider_free_deterministic"]
    baseline: Baseline
    pins: Annotated[list[Pin], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def unique_pins(self):
        if len({(p.case_id, p.diagnostic_id, p.block_id) for p in self.pins}) != len(self.pins):
            raise ValueError("Duplicate reporting pin")
        if self.mode == "provider_free_deterministic":
            if self.schema_id != "rlgym.deterministic-reporting-pins.v1" or any(
                p.plugin_id != "gorules-zen" for p in self.pins
            ):
                raise ValueError(
                    "Real-run reporting pins permit only the approved deterministic engine"
                )
        elif self.schema_id != "rlgym.disposable-reporting-pins.v1":
            raise ValueError("Fixture pins require their own schema")
        return self


class Attempt(Strict):
    workspace: Token
    run_id: Token
    manifest_sha256: Digest
    pass_id: Token
    episode_id: Token
    case_id: Token
    attempt: Annotated[int, Field(gt=0)]
    episode_try: Annotated[int, Field(gt=0)]
    studio_episode_id: Token
    reset_generation: Annotated[int, Field(ge=0)]
    sealed_sha256: Digest
    studio_sealed_sha256: Digest


class Receipt(Strict):
    schema_id: Literal["rlgym.disposable-reporting-receipt.v1"]
    attempt: Attempt
    pin_manifest_sha256: Digest
    pin: Pin
    status: State
    evidence_sequences: Annotated[list[Annotated[int, Field(gt=0)]], Field(max_length=100)]
    shown_evidence_sha256: Digest
    inputs_sha256: Digest
    result_sha256: Digest
    provider_mode: Literal["deterministic", "injected_fixture", "not_invoked"]

    @model_validator(mode="after")
    def validate_status(self):
        if self.attempt.case_id != self.pin.case_id or len(set(self.evidence_sequences)) != len(
            self.evidence_sequences
        ):
            raise ValueError("Mismatched case or duplicate evidence sequence")
        expected_mode = "injected_fixture" if self.pin.plugin_id == "promptfoo" else "deterministic"
        if self.provider_mode != expected_mode and not (
            self.provider_mode == "not_invoked"
            and self.status in ("blocked", "unexercised", "not_applicable")
            and not self.evidence_sequences
        ):
            raise ValueError("Receipt provider mode does not match plugin")
        if self.status in ("pass", "fail") and not self.evidence_sequences:
            raise ValueError("An assessed receipt needs sealed evidence")
        return self


def _digest(model):
    return contract.jcs_sha256(model.model_dump(mode="json"))


def _present_target(job, settings):
    value = job.get("evidence")
    target = settings.get("target")
    if not isinstance(target, str):
        return False
    for part in target.split("."):
        if not isinstance(value, dict) or part not in value:
            return False
        value = value[part]
    return isinstance(value, str) and bool(value.strip())


def _no_duplicate_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated reporting JSON field")
    return result


def _read(path, cls):
    # The paths live under an owner-only disposable workspace and are never routed from a request.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Reporting file is not private")
        payload = source.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("Reporting file exceeds the fixture size limit")
    value = json.loads(payload, object_pairs_hook=_no_duplicate_fields)
    result = cls.model_validate(value)
    return result


def _write_once(path, value):
    payload = value.model_dump_json() + "\n"
    with NamedTemporaryFile(mode="w", dir=path.parent) as temp:
        temp.write(payload)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, path)
        except FileExistsError:
            if _read(path, type(value)) != value:
                raise ValueError("Conflicting reporting payload for the same identity") from None


def _attempt(data, episode):
    if (
        episode.get("kind") != "case"
        or episode.get("state") != "scored"
        or str(episode.get("workspace_id")) != str(data.ws)
        or episode.get("run_id") != data.run["id"]
    ):
        return None, {}
    if not episode.get("bundle_ref") or not episode.get("sealed_sha256"):
        return None, {}
    try:
        bundle = data.bundle(episode)  # Data uses the existing hash-checked sealed-store resolver.
    except (GymError, OSError, ValueError):
        return None, {}
    if (
        not bundle
        or bundle.get("episode_id") != episode["id"]
        or bundle.get("manifest_sha256") != data.manifest_sha256
        or bundle.get("try") != episode.get("tries")
    ):
        return None, {}
    ev = kinds.evidence_of(bundle)
    reset = kinds._trace_reset(ev)
    if not reset:
        return None, {}
    attempt = Attempt(
        workspace=str(data.ws),
        run_id=data.run["id"],
        manifest_sha256=data.manifest_sha256,
        pass_id=str(data.pass_row["id"]),
        episode_id=episode["id"],
        case_id=episode["case_id"],
        attempt=episode["attempt"],
        episode_try=bundle["try"],
        studio_episode_id=reset["episode_id"],
        reset_generation=reset["reset_generation"],
        sealed_sha256=episode["sealed_sha256"],
        studio_sealed_sha256=ev["studio_trace_seal"]["sealed_sha256"],
    )
    log = bundle.get(kinds.SEALED_CALL_LOG) or []
    duplicate_sequences = {
        n
        for n, count in Counter(
            item["sequence"]
            for item in log
            if isinstance(item, dict) and type(item.get("sequence")) is int
        ).items()
        if count > 1
    }
    sealed = kinds._sealed_log(bundle)
    events = [item for item in ev["events"] if item.get("tool")]
    shown = kinds._shown_replies(bundle, len(events))
    if shown is None:
        return attempt, {}
    observed = {}
    for event, (visible_text, cut) in zip(events, shown, strict=True):
        seq = event["observation"].get("sequence")
        synced = sealed.get(seq) or {}
        output = event["observation"].get("output")
        read = kinds._read_of(synced)
        if (
            type(seq) is int
            and seq > 0
            and seq not in duplicate_sequences
            and seq not in observed
            and synced.get("operation_id") == event["tool"]
            and kinds._same_reset(event, reset)
            and (synced.get("episode_id"), synced.get("reset_generation"))
            == (reset["episode_id"], reset["reset_generation"])
            and synced.get("arguments_sha256") == contract.jcs_sha256(event["args"])
            and synced.get("output_sha256") == contract.jcs_sha256(output)
            and event["ok"]
            and not kinds._denied_in(output, read)
            and not kinds._flag("truncated", read, output)
            and visible_text
            and not cut
        ):
            observed[seq] = visible_text
    duplicates = Counter(event["observation"].get("sequence") for event in events)
    return attempt, {
        seq: observation for seq, observation in observed.items() if duplicates[seq] == 1
    }


def eligible_inputs(data, episode):
    """Only complete same-attempt observations may enter a reporting job."""
    return _attempt(data, episode)


class Bundle:
    """Explicit opt-in from a trusted offline process after the normal report lookup."""

    def __init__(self, directory: Path, expected_pin_sha256: str):
        self.directory = directory
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Reporting workspace is not private")
        self.pins = _read(directory / "pins.json", PinManifest)
        self.pin_sha256 = _digest(self.pins)
        if self.pin_sha256 != expected_pin_sha256:
            raise ValueError("Stale reporting pin manifest")

    @classmethod
    def create(cls, directory, pins):
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Reporting workspace is not private")
        _write_once(directory / "pins.json", pins)
        return cls(directory, _digest(pins))

    def _path(self, attempt, pin):
        key = contract.jcs_sha256(
            {
                "attempt": attempt.model_dump(),
                "pins": self.pin_sha256,
                "diagnostic": pin.diagnostic_id,
                "block": pin.block_id,
            }
        )
        return self.directory / f"{key}.json"

    def _matches(self, data, episode):
        pin = self.pins.baseline
        if self.pins.mode == "provider_free_deterministic":
            if (
                data.run.get("execution_mode") != "live"
                or data.manifest.get("execution_mode") != "live"
                or data.manifest.get("test_only") is True
                or data.run.get("state") != "completed"
            ):
                return False
        elif (
            data.run.get("execution_mode") == "live"
            or data.manifest.get("execution_mode") == "live"
        ):
            return False
        if str(data.ws) != pin.workspace or str(episode.get("workspace_id")) != pin.workspace:
            return False
        if (episode.get("task_id"), episode.get("task_revision")) != (
            pin.task_id,
            pin.task_revision,
        ):
            return False
        manifest = data.manifest
        suite, env = manifest.get("suite", {}), manifest.get("environment", {})
        task = next(
            (
                t
                for t in manifest["tasks"]
                if (t["task_id"], t["revision"]) == (pin.task_id, pin.task_revision)
            ),
            {},
        )
        return (
            suite.get("id") == pin.suite_id
            and suite.get("suite_sha256") == pin.suite_sha256
            and contract.jcs_sha256(manifest.get("enterprise_metrics")) == pin.protocol_sha256
            and (task.get("scoring") or {}).get("rule_sha256") == pin.rubric_sha256
            and (env.get("version_id"), env.get("spec_sha256"), env.get("seed_sha256"))
            == (pin.environment, pin.spec_sha256, pin.seed_sha256)
        )

    def record(
        self,
        data,
        episode,
        pin,
        plugin,
        derive,
        sequences,
        *,
        artifact,
        input_contract,
        invoke=None,
    ):
        """Build a verifier job via the trusted input-contract adapter over exact shown observations."""
        if self.pins.mode == "provider_free_deterministic" and invoke is not None:
            raise ValueError("Real-run reporting requires the registered network-disabled runner")
        if pin not in self.pins.pins or not self._matches(data, episode):
            raise ValueError("Reporting scope mismatch")
        if (
            contract.jcs_sha256(artifact),
            contract.jcs_sha256(input_contract),
            input_contract.get("version"),
        ) != (pin.artifact_sha256, pin.input_contract_sha256, pin.input_contract):
            raise ValueError("Reporting artifact or protected input contract mismatch")
        attempt, shown = _attempt(data, episode)
        if (
            not attempt
            or pin.case_id != attempt.case_id
            or len(sequences) != len(set(sequences))
            or not set(sequences) <= shown.keys()
        ):
            raise ValueError("Missing same-attempt evidence")
        sequences = sorted(sequences)
        selected = {str(seq): shown[seq] for seq in sequences}
        evidence_sha = contract.jcs_sha256(selected)
        job = derive(pin, attempt, MappingProxyType(selected))
        if (job.get("schema"), job.get("run_id"), job.get("episode_id")) != (
            contract.JOB,
            attempt.run_id,
            attempt.episode_id,
        ):
            raise ValueError("Reporting job identity mismatch")
        (block,) = job["blocks"]
        settings = block["settings"]
        if (block["id"], block["criterion_id"]) != (pin.block_id, pin.diagnostic_id):
            raise ValueError("Reporting block mismatch")
        if (
            (plugin["id"], plugin["version"], plugin["image"])
            != (pin.plugin_id, pin.plugin_version, f"sha256:{pin.image_sha256}")
            or plugin["calls_model"]
            or contract.jcs_sha256(plugin) != pin.plugin_manifest_sha256
            or contract.jcs_sha256(settings) != pin.config_sha256
        ):
            raise ValueError("Reporting configuration mismatch")
        if pin.plugin_id == "promptfoo":
            rules = settings.get("rubric")
            if settings.get("judge") != "mock-judge" or set(job.get("judge_answers", {})) != {
                pin.block_id
            }:
                raise ValueError("Promptfoo requires an injected fixture answer")
        else:
            rules = job.get("files", {}).get(pin.rule_sha256)
        if rules is None or contract.jcs_sha256(rules) != pin.rule_sha256:
            raise ValueError("Mismatched reporting rubric or rule")
        if contract.schema_errors(plugin["settings_schema"], settings):
            raise ValueError("Invalid reporting plugin settings")
        if pin.plugin_id == "promptfoo" and not _present_target(job, settings):
            return self.record_unassessed(data, episode, pin, "blocked")
        identity_path = self._path(attempt, pin)
        input_sha = contract.jcs_sha256(job)
        try:
            existing = _read(identity_path, Receipt)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            if (
                existing.attempt,
                existing.pin,
                existing.pin_manifest_sha256,
                existing.evidence_sequences,
                existing.shown_evidence_sha256,
                existing.inputs_sha256,
            ) != (attempt, pin, self.pin_sha256, sequences, evidence_sha, input_sha):
                raise ValueError("Conflicting reporting payload for the same identity")
            return existing
        result = runner.run(plugin, job, invoke=invoke)
        (line,) = result["results"]
        receipt = Receipt(
            schema_id="rlgym.disposable-reporting-receipt.v1",
            attempt=attempt,
            pin=pin,
            pin_manifest_sha256=self.pin_sha256,
            status=line["verdict"],
            evidence_sequences=sequences,
            shown_evidence_sha256=evidence_sha,
            inputs_sha256=input_sha,
            result_sha256=contract.jcs_sha256(result),
            provider_mode="injected_fixture" if pin.plugin_id == "promptfoo" else "deterministic",
        )
        _write_once(identity_path, receipt)
        return receipt

    def record_unassessed(
        self, data, episode, pin, status: Literal["blocked", "unexercised", "not_applicable"]
    ):
        """Record a trusted caller's applicability decision without invoking a plug-in."""
        if (
            status not in ("blocked", "unexercised", "not_applicable")
            or pin not in self.pins.pins
            or not self._matches(data, episode)
        ):
            raise ValueError("Unassessed reporting scope mismatch")
        attempt, _ = _attempt(data, episode)
        if not attempt or attempt.case_id != pin.case_id:
            raise ValueError("Missing matching sealed attempt")
        payload = {"pre_invocation_status": status}
        receipt = Receipt(
            schema_id="rlgym.disposable-reporting-receipt.v1",
            attempt=attempt,
            pin=pin,
            pin_manifest_sha256=self.pin_sha256,
            status=status,
            evidence_sequences=[],
            shown_evidence_sha256=contract.jcs_sha256({}),
            inputs_sha256=contract.jcs_sha256(payload),
            result_sha256=contract.jcs_sha256(payload),
            provider_mode="not_invoked",
        )
        _write_once(self._path(attempt, pin), receipt)
        return receipt

    def project(self, data, episode):
        if not self._matches(data, episode):
            return []
        attempt, shown = _attempt(data, episode)
        rows = []
        for pin in self.pins.pins:
            if pin.case_id != episode["case_id"]:
                continue
            row = {
                "step_id": pin.step_id,
                "diagnostic_id": pin.diagnostic_id,
                "block_id": pin.block_id,
                "status": "unavailable",
                "assessed": 0,
            }
            if attempt:
                try:
                    receipt = _read(self._path(attempt, pin), Receipt)
                except (OSError, ValueError):
                    receipt = None
                if (
                    receipt
                    and receipt.attempt == attempt
                    and receipt.pin == pin
                    and receipt.pin_manifest_sha256 == self.pin_sha256
                    and set(receipt.evidence_sequences) <= shown.keys()
                    and receipt.shown_evidence_sha256
                    == contract.jcs_sha256(
                        {str(seq): shown[seq] for seq in receipt.evidence_sequences}
                    )
                ):
                    assessed = int(receipt.status in ("pass", "fail"))
                    digest = _digest(receipt)
                    row.update(
                        status=receipt.status,
                        assessed=assessed,
                        receipt_sha256=digest,
                        provider_mode=receipt.provider_mode,
                    )
                    if receipt.evidence_sequences:
                        row.update(
                            evidence_sequences=receipt.evidence_sequences,
                            evidence_href=f"/gym/runs/{quote(attempt.run_id)}/episodes/{quote(attempt.episode_id)}"
                            f"?from=report&reporting_receipt={digest}",
                        )
            rows.append(row)
        return rows
