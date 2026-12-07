"""Attach private, explicitly approved replay supplements after normal report authentication."""

import os
import re
import stat
from typing import Literal
from uuid import UUID

from anvil.config import ROOT
from anvil.rlgym.common import sha
from anvil.rlgym.results import reporting_receipts as receipts
from anvil.rlgym.results import step_evidence as steps
from anvil.rlgym.runs.content import task_key

ATTACHMENTS = ROOT / ".local/rlgym/reporting-attachments"
REFERENCE = "uc1-approved-provider-free-replay.v1"
FIXTURE_NOTE = "Approved provider-free replay. Promptfoo uses injected fixture labels; live judge performance is unmeasured."
DETERMINISTIC_NOTE = (
    "Approved reporting-only deterministic checks. Promptfoo live-judge results are unavailable."
)


class Attachment(receipts.Strict):
    workspace: receipts.Token
    run_id: receipts.Token
    manifest_sha256: receipts.Digest
    pass_id: receipts.Token
    steps_sha256: receipts.Digest
    verifier_pins_sha256: receipts.Digest
    mode: Literal["provider_free_fixture", "provider_free_deterministic"]


def mode(data):
    if sha(data.manifest) != data.manifest_sha256:
        return None
    if (
        data.run.get("execution_mode") == data.manifest.get("execution_mode") == "controlled_mock"
        and data.manifest.get("test_only") is True
        and data.manifest.get("synthetic") is True
        and data.manifest.get("reporting_reference") == REFERENCE
    ):
        return "provider_free_fixture"
    if (
        data.run.get("execution_mode") == data.manifest.get("execution_mode") == "live"
        and data.run.get("state") == "completed"
        and data.manifest.get("synthetic") is True
        and data.manifest.get("test_only") is not True
    ):
        return "provider_free_deterministic"
    return None


def _directory(data, *, root=ATTACHMENTS):
    workspace, run_id, pass_id = str(data.ws), data.run["id"], str(data.pass_row["id"])
    if (
        mode(data) is None
        or not re.fullmatch(r"run-[0-9]{4,}", run_id)
        or str(UUID(workspace)) != workspace
        or str(UUID(pass_id)) != pass_id
    ):
        return None
    return root / workspace / run_id / pass_id


def load(data, *, root=None):
    """Only read a local operator-installed reference, with no request-supplied path or receipt."""
    try:
        directory = _directory(data, root=ATTACHMENTS if root is None else root)
        if directory is None:
            return None, None
        # The bundle and every traversed directory must be private. Check the real path before opening any payload.
        for parent in [directory, *list(directory.parents)[:3]]:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                return None, None
        marker = receipts._read(directory / "attachment.json", Attachment)
        if (marker.workspace, marker.run_id, marker.pass_id, marker.manifest_sha256) != (
            str(data.ws),
            data.run["id"],
            str(data.pass_row["id"]),
            data.manifest_sha256,
        ):
            return None, None
        manifest = receipts._read(directory / "steps.json", steps.Manifest)
        bundle = receipts.Bundle(directory / "verifiers", marker.verifier_pins_sha256)
        if (
            marker.mode != bundle.pins.mode
            or steps.canonical_digest(manifest) != marker.steps_sha256
            or not _matches(data, manifest, bundle)
        ):
            return None, None
        return manifest, bundle
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def prepare(data, pins, *, expected_pin_sha256, root=None):
    """Create the exact private target for Bundle.record from an approved qualification process."""
    root = ATTACHMENTS if root is None else root
    directory = _directory(data, root=root)
    if (
        directory is None
        or mode(data) != pins.mode
        or receipts._digest(pins) != expected_pin_sha256
    ):
        raise ValueError("Unapproved reporting reference or pin")
    for parent in (root, directory.parent.parent, directory.parent, directory):
        parent.mkdir(mode=0o700, exist_ok=True)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Reporting attachment directory is not private")
    return receipts.Bundle.create(directory / "verifiers", pins)


def publish(data, manifest, bundle, *, expected_steps_sha256, expected_pin_sha256, root=None):
    """Publish an approved compiled manifest and server-generated receipt bundle, with the marker written last."""
    directory = _directory(data, root=ATTACHMENTS if root is None else root)
    if (
        directory is None
        or bundle.directory != directory / "verifiers"
        or steps.canonical_digest(manifest) != expected_steps_sha256
        or bundle.pin_sha256 != expected_pin_sha256
        or not _matches(data, manifest, bundle)
    ):
        raise ValueError("Reporting attachment does not match approved scope")
    receipts._write_once(directory / "steps.json", manifest)
    marker = Attachment(
        workspace=str(data.ws),
        run_id=data.run["id"],
        manifest_sha256=data.manifest_sha256,
        pass_id=str(data.pass_row["id"]),
        steps_sha256=expected_steps_sha256,
        verifier_pins_sha256=expected_pin_sha256,
        mode=bundle.pins.mode,
    )
    receipts._write_once(directory / "attachment.json", marker)


def _matches(data, manifest, bundle):
    pin = bundle.pins.baseline
    baseline = manifest.baseline
    if mode(data) != bundle.pins.mode:
        return False
    if (
        pin.workspace,
        pin.suite_id,
        pin.suite_sha256,
        pin.protocol_sha256,
        pin.task_id,
        pin.task_revision,
        pin.environment,
        pin.spec_sha256,
        pin.rubric_sha256,
    ) != (
        baseline.workspace,
        baseline.suite_id,
        baseline.suite_sha256,
        baseline.protocol_sha256,
        baseline.task_id,
        baseline.task_revision,
        baseline.environment,
        baseline.environment_spec_sha256,
        baseline.frozen_rubric_sha256,
    ):
        return False
    panel = {position.case_id for position in manifest.positions}
    if bundle.pins.mode == "provider_free_deterministic":
        content = data.manifest.get("content") or {}
        task = (content.get("tasks") or {}).get(task_key(pin.task_id, pin.task_revision)) or {}
        library = task.get("library_revision") or {}
        if str(library.get("version")) != str(baseline.library_revision):
            return False
        for case_id in panel:
            ref = ((task.get("cases") or {}).get(case_id) or {}).get("case") or {}
            if (
                ref.get("content_type") != "dataset_case"
                or str(ref.get("version")) != str(baseline.dataset_version)
                or not ref.get("id", "").startswith(f"{baseline.dataset}.")
            ):
                return False
    cases = [
        episode
        for episode in data.cases
        if episode["task_id"] == pin.task_id and episode["task_revision"] == pin.task_revision
    ]
    return (
        bool(cases)
        and panel == set(data.manifest["data_plan"]["case_ids"])
        and all(bundle._matches(data, episode) for episode in cases)
    )
