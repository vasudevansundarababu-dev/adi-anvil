"""Outbound integrations (local stubs only): Studio registry and inbox, ADI Forge. Plus the outbox dispatcher.

Base URLs come from RLGYM_STUDIO_URL / RLGYM_FORGE_URL and must be loopback: this build never talks to a real
Studio, registry or ADI Forge.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

import httpx

from anvil.rlgym.common import GymError, set_scope, sign, system_scope

log = logging.getLogger("anvil.rlgym.dispatcher")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _base(name, default):
    url = os.environ.get(name, default).rstrip("/")
    host = urlsplit(url).hostname
    if host not in LOOPBACK:
        raise RuntimeError(f"{name} must point at a local stub (loopback), not {host}")
    return url


STUB_STUDIO = "http://127.0.0.1:8211"


def studio_url():
    return _base("RLGYM_STUDIO_URL", STUB_STUDIO)


def loopback(url):
    """A recorded registry URL (where a mirrored version came from); loopback only, like the configured ones."""
    url = (url or "").rstrip("/")
    if urlsplit(url).hostname not in LOOPBACK:
        raise RuntimeError(f"registry {url!r} is not a local (loopback) registry")
    return url


def forge_url():
    return _base("RLGYM_FORGE_URL", "http://127.0.0.1:8212")


def _headers(extra=None, *, authoring=False):
    authoring_key = os.environ.get("RLGYM_AUTHORING_ANVIL_KEY") if authoring else None
    shared_key = os.environ.get("RLGYM_ANVIL_KEY", "")
    headers = {"Authorization": f"Bearer {shared_key}", **(extra or {})}
    if authoring_key:
        headers["Authorization"] = f"Bearer {authoring_key}"
    return headers


def _registry_transport_failure(method, exc):
    if isinstance(exc, httpx.TimeoutException):
        message = f"Studio registry {method} timed out ({type(exc).__name__})"
    else:
        message = f"Studio registry {method} failed ({type(exc).__name__})"
    return GymError("REGISTRY_UNAVAILABLE", message, {"cause": type(exc).__name__})


def _registry_error_body(response):
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def registry_get(path, params=None, audience=None, timeout=10, base=None, headers=None):
    """Read from a registry. `base` is the registry a mirrored version came from (its own data is read there, so the
    stub's versions keep working after the RL Gym switches to Studio); default: the registry followed now. `headers`:
    extra request headers (E-005: the viewer of an engineer-only case read)."""
    extra = {**({"X-ADI-Audience": audience} if audience else {}), **(headers or {})} or None
    root = loopback(base) if base else studio_url()
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.get(root + "/api/v1/registry" + path, params=params, headers=_headers(extra))
    except httpx.HTTPError as exc:
        raise _registry_transport_failure("read", exc) from None
    if r.status_code == 404:
        raise GymError("NOT_FOUND", "Not in the registry")
    if r.status_code == 403:
        raise GymError("FORBIDDEN", "Studio's registry refused this read")
    if r.status_code == 401:
        raise GymError(
            "REGISTRY_UNAVAILABLE", "Studio's registry rejected RL Gym's credentials (HTTP 401)"
        )
    if r.status_code >= 400:
        err = _registry_error_body(r)
        message = err.get("message")
        summary = f"Studio registry read returned HTTP {r.status_code}"
        if isinstance(message, str) and message.strip():
            summary = f"{summary}. {message}"
        raise GymError(
            "REGISTRY_UNAVAILABLE",
            summary,
            {"studio_status": r.status_code, "studio_code": err.get("code")},
        )
    return r.json()


def registry_post(path, body, headers=None, timeout=15):
    """Write to Studio's registry (E-005 "Request variant"). Studio's own refusals (e.g. 422 FAMILY_REQUIRED, 403
    OUTCOME_SME_ONLY) come back as a GymError with Studio's code and message."""
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.post(
                studio_url() + "/api/v1/registry" + path, json=body, headers=_headers(headers)
            )
    except httpx.HTTPError as exc:
        raise _registry_transport_failure("write", exc) from None
    if r.status_code >= 400:
        err = _registry_error_body(r)
        code = err.get("code") or ("FORBIDDEN" if r.status_code == 403 else "VALIDATION_FAILED")
        raise GymError(
            code
            if code in ("FORBIDDEN", "VALIDATION_FAILED", "CONFLICT", "NOT_FOUND")
            else "VALIDATION_FAILED",
            err.get("message") or f"Studio answered {r.status_code}",
            {"studio_code": err.get("code"), "issues": err.get("issues") or []},
        )
    return r.json()


def forge_package(task):
    """Fetch an exported task package from ADI Forge (or its stub) by `package_sha256`, always from the configured
    ADI Forge URL with the RL Gym's key. `package_ref` is provenance only and is never followed: it must be
    `stub://forge/…` or `forge://packages/<package_sha256>` (the same hash); anything else is refused."""
    ref = task.get("package_ref", "")
    forge_ref = f"forge://packages/{task.get('package_sha256')}"
    if not (ref.startswith("stub://forge/") or ref == forge_ref):
        raise GymError(
            "VALIDATION_FAILED",
            "package_ref must be forge://packages/<package_sha256> (or a stub://forge/ reference)",
            {"task_id": task.get("task_id")},
        )
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            r = client.get(
                f"{forge_url()}/api/v1/packages/{task['package_sha256']}",
                headers=_headers(authoring=True),
            )
    except httpx.HTTPError:
        raise GymError("FORGE_UNAVAILABLE", "ADI Forge is not answering; try again") from None
    if r.status_code != 200:
        raise GymError(
            "FORGE_UNAVAILABLE", f"ADI Forge answered {r.status_code} for {task['task_id']}"
        )
    return r.content


# contracts-e022 §0.3: every owner app serves an envelope by its hash. The RL Gym reads Studio's and Authoring's with its
# own key; the caller verifies what comes back (nothing is trusted from the transport).
CONTENT_OWNERS = {
    # The configured peer receives only its bearer. Older local pairings still share one credential.
    "studio": (studio_url, "REGISTRY_UNAVAILABLE", "Studio"),
    "authoring": (forge_url, "FORGE_UNAVAILABLE", "ADI Forge"),
}


def _content_read(
    owner,
    path,
    what,
    timeout,
    *,
    exact_sha256=None,
    signoff_sha256=None,
    revision_sha256=None,
    check_studio_link=False,
):
    """One read of an owner's API: the document, as JSON. NOT_FOUND when the
    owner has none; HASH_MISMATCH when it holds a body that no longer matches its hash; the owner's unavailability code
    when it doesn't answer (the caller then refuses, never guesses)."""
    if owner not in CONTENT_OWNERS:
        raise GymError("VALIDATION_FAILED", f"unknown content owner {owner!r}")
    root, unavailable, name = CONTENT_OWNERS[owner]
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.get(f"{root()}{path}", headers=_headers(authoring=owner == "authoring"))
    except httpx.HTTPError as exc:
        raise GymError(
            unavailable, f"{name} is not answering; try again", {"cause": type(exc).__name__}
        ) from None
    if check_studio_link and r.status_code in (401, 403):
        raise GymError(
            "FORBIDDEN",
            "Studio refused the RL Gym publication link. Check RLGYM_ANVIL_KEY, "
            "UTILITY_RLGYM_INBOUND_KEY_REF and UTILITY_RLGYM_TENANT_ID.",
        )
    if r.status_code == 404:
        raise GymError("NOT_FOUND", f"{name} has no {what}")
    if r.status_code == 409:
        # contracts-e022 §0.2: the owner re-checks what it stores; a body that no longer matches its hash is never used.
        raise GymError("HASH_MISMATCH", f"{name} holds {what} that no longer matches its hash")
    if r.status_code >= 400:
        raise GymError(unavailable, f"{name} answered {r.status_code} for {what}")
    try:
        document = r.json()
    except ValueError:
        raise GymError(
            unavailable, f"{name} answered {what} with something that isn't JSON"
        ) from None
    if exact_sha256 is not None:
        from anvil.rlgym.plugins.contract import jcs

        if (
            r.headers.get("X-ADI-Content-SHA256") != exact_sha256
            or hashlib.sha256(r.content).hexdigest() != exact_sha256
            or jcs(document).encode("utf-8") != r.content
        ):
            raise GymError(
                "HASH_MISMATCH", f"{name}'s {what} did not match its immutable canonical bytes"
            )
    if signoff_sha256 is not None and r.headers.get("X-Signoff-SHA256") != signoff_sha256:
        raise GymError("HASH_MISMATCH", "ADI Forge returned a different sign-off digest")
    if revision_sha256 is not None and r.headers.get("X-Policy-Library-SHA256") != revision_sha256:
        raise GymError("HASH_MISMATCH", "ADI Forge returned a different policy revision digest")
    return document


def _require_digest(sha256):
    if not (
        isinstance(sha256, str)
        and len(sha256) == 64
        and all(ch in "0123456789abcdef" for ch in sha256)
    ):
        raise GymError("VALIDATION_FAILED", "a content sha256 is 64 lower-case hex characters")


def content_by_hash(owner, sha256, timeout=15):
    """Read the exact content hash; the caller checks the identity in the returned envelope."""
    _require_digest(sha256)
    return _content_read(
        owner, f"/api/v1/content/by-hash/{sha256}", f"content with sha256 {sha256[:12]}", timeout
    )


_CONTENT_TYPE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def content_by_identity(owner, content_type, content_id, version, timeout=15):
    """GET {owner}/api/v1/content/{type}/{id}/versions/{version} (contracts-e022 §0.3): the envelope published under
    exactly that identity, as JSON. The id and version are path segments, encoded whole (never a path of their own)."""
    if not _CONTENT_TYPE.match(str(content_type or "")):
        raise GymError("VALIDATION_FAILED", f"not a content type: {content_type!r}")
    cid, ver = str(content_id or ""), str(version if version is not None else "")
    if not (1 <= len(cid) <= 200 and 1 <= len(ver) <= 40):
        raise GymError("VALIDATION_FAILED", "a content id is 1–200 characters and a version 1–40")
    return _content_read(
        owner,
        f"/api/v1/content/{content_type}/{quote(cid, safe='')}/versions/{quote(ver, safe='')}",
        f"{content_type} {cid} v{ver}",
        timeout,
    )


def _studio_benchmark_document(
    path,
    headers,
    *,
    params=None,
    bound_bundle=None,
    bound_values=None,
    bound_fixture=None,
    bound_simulation_epoch=None,
    exact_wire=False,
):
    """Read a Studio benchmark record and verify its canonical response digest."""
    from anvil.rlgym.plugins.contract import jcs, jcs_sha256

    try:
        with httpx.Client(timeout=15, trust_env=False) as client:
            response = client.get(f"{studio_url()}/api/v1{path}", headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise GymError(
            "REGISTRY_UNAVAILABLE",
            "Studio's registry is not answering",
            {"cause": type(exc).__name__},
        ) from None
    if response.status_code in (401, 403):
        raise GymError("FORBIDDEN", "Studio refused the benchmark document read")
    if response.status_code == 404:
        raise GymError("NOT_FOUND", "Studio has no matching benchmark document")
    if response.status_code == 409:
        raise GymError("CONFLICT", "Studio could not resolve a unique, verified benchmark document")
    if response.status_code != 200:
        raise GymError("REGISTRY_UNAVAILABLE", f"Studio answered {response.status_code}")
    try:
        document = response.json()
        actual = jcs_sha256(document)
    except (ValueError, TypeError):
        raise GymError("REGISTRY_UNAVAILABLE", "Studio answered with invalid JSON") from None
    if response.headers.get("X-ADI-Content-SHA256") != actual:
        raise GymError("HASH_MISMATCH", "Studio's benchmark document failed digest verification")
    if exact_wire and jcs(document).encode("utf-8") != response.content:
        raise GymError("HASH_MISMATCH", "Studio did not provide the exact canonical case bytes")
    if bound_bundle and response.headers.get("X-ADI-Bundle-SHA256") != bound_bundle:
        raise GymError("HASH_MISMATCH", "Studio conformance did not bind the requested bundle")
    if bound_values and response.headers.get("X-ADI-Project-Values-SHA256") != bound_values:
        raise GymError(
            "HASH_MISMATCH", "Studio conformance did not bind the requested project values"
        )
    if bound_fixture and response.headers.get("X-ADI-Fixture-Approval-SHA256") != bound_fixture:
        raise GymError("HASH_MISMATCH", "Studio conformance did not bind the fixture approval")
    if (
        bound_simulation_epoch
        and response.headers.get("X-ADI-Simulation-Epoch") != bound_simulation_epoch
    ):
        raise GymError("HASH_MISMATCH", "Studio conformance did not bind the fixture policy epoch")
    return document, actual


def _grader_headers():
    grader = os.environ.get("RLGYM_STUDIO_GRADER_KEY")
    if not grader or grader == os.environ.get("RLGYM_ANVIL_KEY"):
        raise GymError("FORBIDDEN", "A distinct Studio grader credential is required")
    return {"Authorization": f"Bearer {grader}"}


def studio_case_truth(environment_version, case_id):
    """Read truth with the grader credential. Actor credentials never authorize this path."""
    version = quote(str(environment_version), safe="")
    case = quote(case_id, safe="")
    return _studio_benchmark_document(
        f"/registry/versions/{version}/cases/{case}/truth", _grader_headers()
    )


def studio_case_manifest(release_sha256):
    _require_digest(release_sha256)
    return _studio_benchmark_document(
        f"/releases/{release_sha256}/case-manifest", _grader_headers(), exact_wire=True
    )


def studio_owner_task_binding(release_sha256, review_input_sha256, export_sha256):
    for digest in (release_sha256, review_input_sha256, export_sha256):
        _require_digest(digest)
    return _studio_benchmark_document(
        f"/releases/{release_sha256}/owner-task-binding",
        _grader_headers(),
        params={"review_input_sha256": review_input_sha256, "export_sha256": export_sha256},
        exact_wire=True,
    )


def studio_fixture_review(release_sha256):
    _require_digest(release_sha256)
    return _studio_benchmark_document(
        f"/releases/{release_sha256}/fixture-review", _grader_headers(), exact_wire=True
    )


def studio_release_case_artifact(kind, digest):
    _require_digest(digest)
    if kind not in {"planning-problems", "case-truth"}:
        raise GymError("VALIDATION_FAILED", "Unknown private case artifact kind")
    document, observed = _studio_benchmark_document(
        f"/{kind}/{digest}", _grader_headers(), exact_wire=True
    )
    if observed != digest:
        raise GymError("HASH_MISMATCH", "Studio returned a different private case artifact")
    return document


def studio_conformance(template, environment_version, *, policy_pins=None, simulation_epoch=None):
    return _studio_benchmark_document(
        "/conformance",
        _headers(),
        params={
            "template_key": template["key"],
            "template_version": str(template["version"]),
            "environment_version": str(environment_version),
            "bundle_sha256": template["bundle_sha256"],
            **(policy_pins or {}),
        },
        bound_bundle=template["bundle_sha256"],
        bound_values=(policy_pins or {}).get("project_values_sha256"),
        bound_fixture=(policy_pins or {}).get("fixture_approval_sha256"),
        bound_simulation_epoch=simulation_epoch,
    )


def studio_held_out_set(digest):
    _require_digest(digest)
    document, actual = _studio_benchmark_document(f"/held-out-sets/{digest}", _headers())
    if digest != actual:
        raise GymError("HASH_MISMATCH", "Studio returned a different held-out set")
    if (
        not isinstance(document, list)
        or not all(isinstance(case_id, str) and case_id for case_id in document)
        or document != sorted(set(document))
    ):
        raise GymError(
            "VALIDATION_FAILED", "Studio's held-out set is not a sorted list of case IDs"
        )
    return frozenset(document)


def studio_compile_get(resource, sha256, timeout=15):
    """Read an approved Studio compile resource by digest through the local service integration."""
    if resource not in ("compiled-bundles", "metric-protocols", "compiled-bundle-artifacts"):
        raise GymError("VALIDATION_FAILED", "unknown Studio compile resource")
    _require_digest(sha256)
    return _content_read("studio", f"/api/v1/{resource}/{sha256}", resource, timeout)


def studio_v4_publication(release_id, *, check_link=False):
    return _content_read(
        "studio",
        f"/api/v1/registry/v4/publications/{release_id}",
        "V4 publication",
        15,
        check_studio_link=check_link,
    )


def authoring_project_export(project_id, digest):
    _require_digest(digest)
    path = f"/api/v1/integrations/anvil/exports/projects/{quote(str(project_id), safe='')}/{digest}"
    return _content_read("authoring", path, "project export", 15, exact_sha256=digest)


def authoring_v4_exports(workspace, after):
    query = urlencode({"workspace": workspace, **({"after": after} if after else {})})
    return _content_read(
        "authoring", f"/api/v1/integrations/anvil/exports/v4?{query}", "V4 exports", 15
    )


def authoring_plan_sources(project_id, bundle_sha256, policy_pin, values_pin):
    """Resolve the exact published law/policy library and accepted project clause map."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    policy, values = policy_pin["sha256"], values_pin["sha256"]
    _require_digest(policy)
    _require_digest(values)
    revision = values_pin["revision"]
    if type(revision) is not int or revision < 1:
        raise GymError("VALIDATION_FAILED", "The approved project Values revision is invalid")
    params = urlencode({"project_id": str(project_id)})
    library = _content_read(
        "authoring",
        f"/api/v1/integrations/studio/policy-library/{policy}?{params}",
        "published analyst policy library",
        15,
        exact_sha256=policy,
    )
    project = quote(str(project_id), safe="")
    snapshot = _content_read(
        "authoring",
        f"/api/v1/integrations/studio/policy-libraries/{project}/revisions/{revision}",
        "approved analyst clause mapping",
        15,
        revision_sha256=values,
    )
    published = library.get("export") if isinstance(library, dict) else None
    if (
        not isinstance(published, dict)
        or published.get("project_id") != str(project_id)
        or published.get("library_revision") != policy_pin["revision"]
        or not isinstance(snapshot, dict)
        or snapshot.get("project_id") != str(project_id)
        or snapshot.get("revision") != revision
        or snapshot.get("bundle_sha256") != bundle_sha256
        or snapshot.get("sha256") != values
        or not isinstance(snapshot.get("values"), dict)
        or jcs_sha256(snapshot["values"]) != values
    ):
        raise GymError(
            "HASH_MISMATCH", "The analyst policy sources do not match the approved project"
        )
    return library, snapshot["values"]


def authoring_human_task_verification(project_id, digest, task_id, verification_sha256):
    _require_digest(digest)
    _require_digest(verification_sha256)
    project = quote(str(project_id), safe="")
    task = quote(str(task_id), safe="")
    return _content_read(
        "authoring",
        f"/api/v1/integrations/anvil/exports/projects/{project}/{digest}/tasks/{task}/human-verification",
        "approved human export verification",
        15,
        exact_sha256=verification_sha256,
    )


def authoring_delegated_review(digest):
    _require_digest(digest)
    path = f"/api/v1/integrations/rl-gym/delegated-review-references/{digest}"
    return _content_read("authoring", path, "delegated review reference", 15, exact_sha256=digest)


def authoring_task_reservation(digest):
    _require_digest(digest)
    path = f"/api/v1/integrations/studio/task-reservations/{digest}"
    return _content_read("authoring", path, "task reservation", 15, exact_sha256=digest)


def authoring_delegated_signoff(project_id, bundle_sha256, scope, digest):
    _require_digest(bundle_sha256)
    _require_digest(digest)
    params = urlencode(
        {
            "project_id": str(project_id),
            "bundle_sha256": bundle_sha256,
            "scope": scope,
            "sha256": digest,
        }
    )
    return _content_read(
        "authoring",
        f"/api/v1/integrations/studio/signoffs?{params}",
        "delegated sign-off",
        15,
        signoff_sha256=digest,
    )


def authoring_fixture_approval(project_id, digest):
    _require_digest(digest)
    project = quote(str(project_id), safe="")
    path = f"/api/v1/integrations/studio/g3-r-fixture-approvals/{digest}?project_id={project}"
    return _content_read("authoring", path, "isolated fixture approval", 15, exact_sha256=digest)


DESTINATIONS = {
    # topic → (destination base, path)
    "inbox_item.send": ("studio", "/api/v1/inbox-items"),
    "registry.receipt": ("studio", "/api/v1/registry/receipts"),
    "registry.usage": ("studio", "/api/v1/registry/usage"),
    "evaluator.event": ("studio", "/api/v1/rlgym-events"),
    "forge.template_qualification": (
        "forge",
        "/api/v1/integrations/anvil/templates/qualifications",
    ),
    "forge.run_review": ("forge", None),
    "forge.export_receipt": ("forge", "/api/v1/integrations/rl-gym/export-receipts"),
    "forge.v4_export_receipt": ("forge", "/api/v1/integrations/rl-gym/export-receipts"),
    "forge.setup_send_back": ("forge", "/api/v1/integrations/rl-gym/setup-send-backs"),
    "forge.pins_released": ("forge", "/api/v1/integrations/rl-gym/pins-released"),
    "studio.pins_released": ("studio", "/api/v1/registry/pins-released/rlgym"),
    "studio.version_clearance": ("studio", "/api/v1/registry/version-clearance/rlgym"),
}


class Refused(RuntimeError):
    """The receiver refused the content (4xx other than 408/429): retrying the same body cannot succeed."""


def wire_payload(topic, payload):
    """The body as the receiver's contract wants it. Inbox items: `evidence[]` is a list (REGISTRY.md: one entry per
    data-plan cell plus the plan-level fields); the RL Gym keeps the object form internally."""
    if topic != "inbox_item.send":
        return payload
    evidence = payload.get("evidence")
    if isinstance(evidence, list):
        return payload
    evidence = dict(evidence or {})
    entries = []
    if isinstance(evidence.get("cells"), list):
        entries = [{"type": "cell", **cell} for cell in evidence.pop("cells")]
    if evidence:
        entries.append({"type": "plan" if entries else "detail", **evidence})
    return {**payload, "evidence": entries}


def deliver(row):
    body = row["payload"]["data"]
    dest = row["destination"]
    topic = row["topic"]
    if topic in ("studio.pins_released", "forge.pins_released", "studio.version_clearance"):
        key = "RLGYM_STUDIO_URL" if dest == "studio" else "RLGYM_FORGE_URL"
        if not os.environ.get(key) or not os.environ.get("RLGYM_REGISTRY_WEBHOOK_SECRET"):
            raise RuntimeError("The pin release needs a configured peer and signing secret.")
        if dest == "studio" and not os.environ.get("RLGYM_ANVIL_KEY"):
            raise RuntimeError("The Studio pin release needs the RL Gym registry key.")
        if dest == "forge":
            from anvil.rlgym.projects.arrivals import require_authoring_link

            require_authoring_link()
    if body.get("_base"):
        base = loopback(
            body["_base"]
        )  # a receipt goes back to the registry that released the version
    else:
        base = studio_url() if dest in ("studio", "registry") else forge_url()
    path = body.get("_path") or DESTINATIONS.get(row["topic"], (None, None))[1]
    if not path:
        raise RuntimeError(f"no route for {row['topic']}")
    payload = wire_payload(row["topic"], {k: v for k, v in body.items() if not k.startswith("_")})
    raw = (
        json.dumps({**row["payload"], "data": payload}, sort_keys=True).encode()
        if row["topic"] == "evaluator.event"
        else json.dumps(payload).encode()
    )
    if row["topic"] == "forge.pins_released":
        from anvil.rlgym.plugins.contract import jcs

        raw = jcs(payload).encode()
    ts = str(int(time.time()))
    headers = _headers(
        {
            **(body.get("_headers") or {}),
            "Content-Type": "application/json",
            "Idempotency-Key": str(row["id"]),
            "X-ADI-Timestamp": ts,
            "X-ADI-Signature": sign(os.environ.get("RLGYM_REGISTRY_WEBHOOK_SECRET", ""), ts, raw),
        },
        authoring=(
            row["topic"] in ("forge.export_receipt", "forge.v4_export_receipt")
            and dest == "forge"
            and not body.get("_base")
            and path == DESTINATIONS["forge.export_receipt"][1]
        )
        or row["topic"] in ("forge.setup_send_back", "forge.pins_released"),
    )
    if row["topic"] == "forge.setup_send_back":
        # "Send back to Setup" (adi.rlgym.setup-send-back.v1): one id per send-back, so a retry is the same message.
        from anvil.rlgym.projects.arrivals import require_authoring_link

        require_authoring_link()
        headers["Idempotency-Key"] = payload["send_back_id"]
        headers["X-ADI-Content-SHA256"] = body["_sha256"]
    if row["topic"] == "forge.v4_export_receipt":
        from anvil.rlgym.projects.arrivals import require_authoring_link

        require_authoring_link()
        headers["Idempotency-Key"] = payload["receipt_id"]
        headers["X-ADI-Content-SHA256"] = payload["receipt_sha256"]
    with httpx.Client(timeout=10, trust_env=False) as client:
        r = client.post(base + path, content=raw, headers=headers)
    if r.status_code >= 300:
        if row["topic"] == "registry.receipt":
            try:
                message = r.json()["error"]["message"]
            except (KeyError, TypeError, ValueError):
                message = f"Studio returned HTTP {r.status_code} for the qualification receipt"
            if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
                raise Refused(message)
            raise RuntimeError(message)
        if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
            raise Refused(f"{dest} refused it ({r.status_code}): {r.text[:300]}")
        raise RuntimeError(f"{dest} answered {r.status_code}: {r.text[:200]}")
    return r.json() if r.content else {}


def dispatch_once(limit=50, topic=None):
    """Deliver pending external outbox rows in order. Each row is delivered at most once successfully; failures
    stay pending with the error recorded and are retried (Idempotency-Key = outbox id)."""
    from anvil.rlgym.catalog import inbox

    delivered = 0
    with system_scope() as c:
        rows = c.execute(
            """SELECT o.* FROM infra.outbox o WHERE published_at IS NULL AND destination <> 'internal' AND attempts < 20
               AND NOT refused AND (next_attempt_at IS NULL OR next_attempt_at <= now())
               AND topic = COALESCE(%s, topic)
               AND NOT EXISTS (SELECT 1 FROM projects.projects p WHERE p.workspace_id=o.workspace_id
                   AND p.project_id=o.payload->>'project_id' AND p.state='archived')
               ORDER BY created_at LIMIT %s FOR UPDATE OF o SKIP LOCKED""",
            (topic, limit),
        ).fetchall()
        for row in rows:
            try:
                result = deliver(row)
            except (
                Refused
            ) as exc:  # the receiver refused this body: never retried; shown as a To do card
                c.execute(
                    "UPDATE infra.outbox SET attempts=attempts+1, refused=true, last_error=%s WHERE id=%s",
                    (str(exc)[:500], row["id"]),
                )
                if row["workspace_id"]:
                    from anvil.rlgym.common import emit

                    set_scope(c, row["workspace_id"])
                    emit(
                        c,
                        row["workspace_id"],
                        "delivery.refused",
                        str(row["id"]),
                        {
                            "topic": row["topic"],
                            "key": row["key"],
                            "destination": row["destination"],
                            "error": str(exc)[:300],
                        },
                    )
                continue
            except (
                Exception
            ) as exc:  # recorded, retried later with growing waits (2 s, 4 s … up to 5 min)
                c.execute(
                    """UPDATE infra.outbox SET attempts=attempts+1, last_error=%s,
                         next_attempt_at=now() + make_interval(secs => least(300, power(2, attempts + 1)))
                       WHERE id=%s""",
                    (str(exc)[:500], row["id"]),
                )
                continue
            c.execute(
                "UPDATE infra.outbox SET published_at=now(), attempts=attempts+1, last_error=NULL WHERE id=%s",
                (row["id"],),
            )
            if row["topic"] == "forge.setup_send_back" and row["workspace_id"]:
                from anvil.rlgym.zen_grading import service as zen_grading

                set_scope(c, row["workspace_id"])
                zen_grading.keep_send_back_reply(c, row["workspace_id"], row["key"], result)
            if row["topic"] == "forge.run_review" and row["workspace_id"]:
                from anvil.rlgym.results import sme

                set_scope(c, row["workspace_id"])
                sme.sent(c, row["workspace_id"], row["payload"]["data"]["_batch_id"], result)
            if row["workspace_id"]:
                # A later delivery of the same item closes any "Delivery refused" card for it.
                from anvil.rlgym.admin import todo

                set_scope(c, row["workspace_id"])
                todo.close_items(
                    c, row["workspace_id"], None, "delivery_refused", subject=row["key"]
                )
            if row["topic"] == "inbox_item.send" and row["workspace_id"]:
                set_scope(c, row["workspace_id"])
                inbox.accepted(c, row["workspace_id"], row["payload"]["data"]["_item_id"], result)
            delivered += 1
    return delivered


_started = False


def start_dispatcher(interval=1.5):
    global _started
    if (
        _started
        or os.environ.get("RLGYM_V2", "0") != "1"
        or os.environ.get("RLGYM_DISPATCHER", "on") == "off"
    ):
        return
    _started = True

    def loop():
        from anvil.rlgym.v3.pin_release import enqueue_version_clearances

        while True:
            try:
                enqueue_version_clearances()
            except Exception as exc:
                log.warning("version clearance pass failed: %s", type(exc).__name__)
            try:
                dispatch_once()
            except Exception as exc:  # keep the loop alive; the outbox keeps the work
                log.warning("dispatch pass failed: %s", type(exc).__name__)
            time.sleep(interval)

    threading.Thread(target=loop, name="rlgym-dispatcher", daemon=True).start()
