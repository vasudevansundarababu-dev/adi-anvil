"""Verify immutable Phase D snapshots before passing any content to a consumer."""

import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath

from anvil.rlgym.catalog import datasets
from anvil.rlgym.common import GymError, require

SCHEMA = "adi.bank-dataset.snapshot.v1"
LABELS = "labels/truth-labels.json"
MANIFEST = "manifest.json"


def _object(pairs):
    document = dict(pairs)
    if len(pairs) != len(document):
        raise ValueError("Duplicate snapshot object key")
    return document


def _relative(value):
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise ValueError("Invalid snapshot path")
    return path


def _files(root):
    files = set()
    for directory, children, filenames in os.walk(root):
        for name in children:
            if not stat.S_ISDIR((Path(directory) / name).lstat().st_mode):
                raise ValueError("Snapshot directory is a link")
        for name in filenames:
            path = Path(directory) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError("Snapshot entry is not a regular file")
            files.add(path.relative_to(root).as_posix())
    return files


def _read_verified(source, expected, *, capture=False, destination=None):
    digest = hashlib.sha256()
    count = 0
    content = bytearray()
    with source.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            count += len(chunk)
            if count > expected["bytes"]:
                raise ValueError("Snapshot file has an unexpected byte count")
            digest.update(chunk)
            if capture:
                content.extend(chunk)
            if destination is not None:
                destination.write(chunk)
    if count != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
        raise ValueError("Snapshot file differs from its manifest")
    return content


def _require_leak_check(manifest, entries):
    evidence = manifest.get("leak_check")
    searched = evidence.get("searched") if isinstance(evidence, dict) else None
    environment = {path.removesuffix(".jsonl") for path in entries if path.startswith("environment/env.")
                   and path.endswith(".jsonl")}
    if (not isinstance(searched, list) or any(not isinstance(source, str) for source in searched)
            or evidence.get("result") != "pass" or type(evidence.get("hits")) is not int
            or evidence["hits"] != 0 or "tenant dump" not in searched or not environment
            or ("environment rows" not in searched and not environment.issubset(searched))):
        raise ValueError("Missing passing scan of the tenant dump and environment rows")


def _verify(root, bank, manifest_digest, *, grading, restore_dir=None, review=False):
    available = _files(root)
    manifest = json.loads((root / MANIFEST).read_bytes(), object_pairs_hook=_object)
    canonical = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    if manifest["schema_version"] != SCHEMA or hashlib.sha256(canonical).hexdigest() != manifest_digest:
        raise ValueError("Snapshot manifest differs from its pin")
    if manifest["publication_id"] != bank["release_id"] or manifest["bank_revision"] != bank["revision"]:
        raise ValueError("Snapshot manifest belongs to a different publication or revision")
    entries = {}
    for entry in manifest["files"]:
        path = _relative(entry["path"]).as_posix()
        if path == MANIFEST or path in entries:
            raise ValueError("Snapshot manifest lists a duplicate or reserved path")
        if type(entry["bytes"]) is not int or entry["bytes"] < 0:
            raise ValueError("Snapshot manifest has an invalid byte count")
        entries[path] = entry
    if available != {MANIFEST, *entries}:
        raise ValueError("The snapshot is missing files or contains unlisted files")
    _require_leak_check(manifest, entries)
    require(LABELS in entries, "HASH_MISMATCH", "The bank snapshot has no grading labels file")
    labels = None
    review_files = {}
    for path, entry in entries.items():
        review_file = review and (
            (path.startswith("labels/labelled/") and path.endswith("-cases.json"))
            or path in ("labels/labelled/backgrounds.json", "labels/labelled/bindings.json", "labels/scenarios/catalog.json",
                        "labels/scenarios/variations.json")
        )
        capture = (grading and path == LABELS) or review_file
        if restore_dir is not None and path.startswith(("tenant/", "environment/", "case-files/")):
            destination = restore_dir / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                _read_verified(root / path, entry, destination=stream)
            continue
        content = _read_verified(root / path, entry, capture=capture)
        if review_file:
            review_files[path] = json.loads(content, object_pairs_hook=_object)
        elif capture:
            labels = json.loads(content, object_pairs_hook=_object)
            if not isinstance(labels, dict):
                raise ValueError("The grading labels file must contain a JSON object")
    if review:
        return review_files
    return manifest if restore_dir is not None else labels


def _read(bank, *, grading=False, restore_dir=None, review=False):
    """Verify a pinned directory from the operator's private snapshot store.

    The proof and restore paths receive no label document. The grading caller may
    request it after the complete snapshot passes verification.
    """
    pin = datasets.snapshot_pin(bank)
    if not pin:
        return None
    store = os.environ.get("RLGYM_BANK_SNAPSHOT_ROOT")
    require(store, "CONTENT_BLOCKED", "No private bank snapshot store is configured")
    try:
        root = Path(store).resolve(strict=True)
        snapshot = root
        for part in _relative(pin[datasets.SNAPSHOT_REFERENCE]).parts:
            snapshot = snapshot / part
            if not stat.S_ISDIR(snapshot.lstat().st_mode):
                raise ValueError("The snapshot reference is not a local directory")
        return _verify(snapshot, bank, pin[datasets.SNAPSHOT_DIGEST], grading=grading, restore_dir=restore_dir,
                       review=review)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise GymError("HASH_MISMATCH", "The bank snapshot failed verification") from exc


def verify(bank, *, grading=False):
    return _read(bank, grading=grading)


def review_files(bank):
    """Read only the private scenario and labelled-case sidecars of a verified dataset snapshot."""
    return _read(bank, review=True) or {}


def stage_restore(bank, directory):
    """Copy the verified runtime files to an empty private staging directory."""
    require(not any(directory.iterdir()), "CONTENT_BLOCKED", "Snapshot staging requires an empty directory")
    manifest = _read(bank, restore_dir=directory)
    require(manifest and (directory / "tenant/tenant.dump").is_file(), "CONTENT_BLOCKED",
            "The pinned snapshot has no tenant dump")
    return manifest


def episode_bank(bank, safety_case=None):
    """Select the snapshot pinned for the episode's case."""
    if safety_case is None:
        return bank
    snapshot = datasets.snapshot_pin(safety_case)
    require(snapshot or not datasets.snapshot_pin(bank), "CONTENT_BLOCKED",
            "The Trust & Safety case has no pinned bank snapshot")
    return {
        key: value for key, value in bank.items() if key not in (datasets.SNAPSHOT_DIGEST, datasets.SNAPSHOT_REFERENCE)
    } | {"revision": safety_case["bank_revision"]} | snapshot
