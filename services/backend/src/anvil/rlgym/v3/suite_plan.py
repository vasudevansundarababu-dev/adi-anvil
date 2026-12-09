"""Select an exact ordered suite using the already authorized Studio release."""

import re
from collections import defaultdict

from anvil.rlgym.common import require
from anvil.rlgym.enterprise_metrics import Profile
from anvil.rlgym.plugins.contract import jcs_sha256

VARIANTS = ("original", "renamed", "withheld", "injection", "held_out")


def validate_request(body):
    fields = {"release_sha256", "variant_mix", "attempts", "memory_snapshot"}
    require(
        isinstance(body, dict)
        and set(body) == fields
        and isinstance(body["release_sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", body["release_sha256"])
        and type(body["attempts"]) is int
        and 1 <= body["attempts"] <= 10,
        "VALIDATION_FAILED",
        "Provide the exact release, variant mix, attempts and memory baseline",
    )


def resolve(c, ws, sv, body, activation):
    """Resolve the draft scope against imported coverage and immutable Studio readback."""
    from anvil.rlgym import integrations
    from anvil.rlgym.projects.service import get_project_row
    from anvil.rlgym.v3 import case_manifest, governed_run
    from anvil.rlgym.v3.compiled_bundle import review_tables

    validate_request(body)
    memory = freeze_memory(body["memory_snapshot"])
    project = get_project_row(c, ws, sv["project_id"])
    source = project["config"].get("authoring_export") or {}
    release = body["release_sha256"]
    dataset = source.get("dataset")
    bundle = activation["bundle_sha256"]
    tables = review_tables(activation)
    require(
        dataset
        and source.get("template", {}).get("bundle_sha256") == bundle
        and not project["test_only"]
        and not any(
            governed_run.fixture_approved(doc) or governed_run.proposed_model(doc)
            for doc in (project["config"], source, tables, activation["receipt"])
        )
        and source.get("release_sha256", release) == release,
        "ADMISSION_REFUSED",
        "The suite needs an ordinary project export bound to this release",
    )
    owner_binding = source.get("owner_task_binding")
    if owner_binding:
        require(
            activation.get("owner_binding_sha256") == owner_binding["binding_sha256"]
            and activation.get("owner_manifest")
            and body["attempts"] == 4
            and memory is None,
            "CONTENT_BLOCKED",
            "The owner suite requires its verified Studio binding, four attempts and no memory",
        )
        manifest, manifest_digest = activation["owner_manifest"]
    else:
        manifest, manifest_digest = case_manifest.load(
            release,
            bundle_digest=bundle,
            dataset=dataset,
            expected_manifest_sha256=source.get("manifest_sha256"),
        )
    approval_rows = (tables.get("coverage_approvals") or {}).get("rows") or ()
    approved = {
        row["coverage_row_id"]: row["type_section_key"]
        for row in approval_rows
        if row["approval_status"] == "approved"
    }
    coverage = [
        row for row in tables.get("coverage", ()) if approved.get(row["row_id"]) == row["type"]
    ]
    require(
        bool(coverage),
        "ADMISSION_REFUSED",
        "Approved release coverage rows are missing",
    )
    held_out_digest = (tables.get("held_out_set") or {}).get("sha256")
    held_out = integrations.studio_held_out_set(held_out_digest) if held_out_digest else frozenset()
    task_rows = c.execute(
        """SELECT t.task_id, t.revision, t.case_selector, p.content AS actor
             FROM suites.suite_tasks AS s JOIN projects.task_imports AS t ON t.id=s.task_import_id
             JOIN projects.task_payloads AS p
               ON p.workspace_id=t.workspace_id AND p.package_sha256=t.package_sha256 AND p.part='actor'
            WHERE t.workspace_id=%s AND t.project_id=%s AND s.suite_version_id=%s
              AND t.state IN ('verified','ready')""",
        (ws, sv["project_id"], sv["id"]),
    ).fetchall()
    authorized = {
        (task["task_id"], task["revision"]): set(task["case_selector"].get("coverage_rows", ()))
        for task in task_rows
        if task["case_selector"].get("dataset") == dataset
        and isinstance(task["actor"].get("assignment"), str)
        and task["actor"]["assignment"].strip()
    }
    source_protocol = activation["protocol"]
    coverage_by_case = {case.case_id: case.coverage_row_id for case in manifest.cases}
    eligible = set()
    ineligible = set()
    for row in source_protocol["cases"]:
        case_id = row["case_id"]
        allowed = authorized.get((row["task_id"], row["revision"]), ())
        (eligible if coverage_by_case.get(case_id) in allowed else ineligible).add(case_id)
    eligible.difference_update(ineligible)
    from anvil.rlgym.v3.compiled_bundle import variant_counts

    require(
        variant_counts(tables, [case.case_id for case in manifest.cases]) is not None,
        "ADMISSION_REFUSED",
        "The release has no verified variant declarations",
    )
    declarations = {
        name: {row["case_id"]: row["seed_id"] for row in rows}
        for name, rows in tables["variant_cohorts"].items()
    }
    selected = select_scope(
        [case for case in manifest.cases if case.case_id in eligible],
        coverage,
        held_out,
        body["variant_mix"],
        declarations,
    )
    ordered = [row["case_id"] for row in selected["cases"]]
    if owner_binding:
        require(
            len(ordered) == 16 and ordered == [case.case_id for case in manifest.cases],
            "CONTENT_BLOCKED",
            "The owner suite must preserve all 16 reviewed cases in order",
        )
    protocol = scoped_protocol(source_protocol, ordered)
    return {
        **selected,
        **({"owner_task_binding_sha256": owner_binding["binding_sha256"]} if owner_binding else {}),
        "release_sha256": release,
        "manifest_sha256": manifest_digest,
        "bundle_sha256": bundle,
        "attempts": body["attempts"],
        "memory_snapshot": memory or "none",
        "case_ids_sha256": jcs_sha256(ordered),
        "source_protocol_sha256": activation["protocol_sha256"],
        "protocol_sha256": jcs_sha256(protocol),
        "environment_version": protocol["environment_version"],
    }, protocol


def freeze_memory(value, *, read_snapshot=None):
    """None means an explicit empty baseline. A non-empty pin must resolve exactly."""
    if value == "none":
        return None
    require(
        isinstance(value, dict)
        and set(value) == {"id", "sha256"}
        and isinstance(value["id"], str)
        and value["id"]
        and isinstance(value["sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", value["sha256"])
        and read_snapshot is not None,
        "ADMISSION_REFUSED",
        "An exact qualified memory snapshot is required",
    )
    document = read_snapshot(value["id"], value["sha256"])
    require(
        isinstance(document, dict)
        and document.get("id") == value["id"]
        and jcs_sha256(document) == value["sha256"],
        "HASH_MISMATCH",
        "The qualified memory snapshot differs from the supplied pin",
    )
    return dict(value)


def _cover_rows(categorized, counts, projection, row_ids, original_cells):
    """Allocate one case per distinct required row before filling remaining variant slots."""
    candidates = {name: {} for name in VARIANTS}
    assigned = {name: {} for name in VARIANTS}
    for name in VARIANTS:
        for case_id in categorized[name]:
            candidates[name].setdefault(projection[case_id]["coverage_row_id"], case_id)

    def place(row_id, visited):
        for name in VARIANTS:
            if name in visited or not counts[name] or row_id not in candidates[name]:
                continue
            visited.add(name)
            if len(assigned[name]) < counts[name]:
                assigned[name][row_id] = candidates[name][row_id]
                return True
            for current in tuple(assigned[name]):
                if place(current, visited):
                    del assigned[name][current]
                    assigned[name][row_id] = candidates[name][row_id]
                    return True
        return False

    for row_id in row_ids:
        place(row_id, set())

    selected = {case_id: name for name, items in assigned.items() for case_id in items.values()}
    used_cells = {
        original_cells[case_id] for case_id, name in selected.items() if name == "original"
    }
    for name in VARIANTS:
        left = counts[name] - len(assigned[name])
        available = [case_id for case_id in categorized[name] if case_id not in selected]
        if name == "original":
            novel = []
            for case_id in available:
                cell = original_cells[case_id]
                if cell not in used_cells:
                    novel.append(case_id)
                    used_cells.add(cell)
            new_ids = set(novel)
            available = [*novel, *(case_id for case_id in available if case_id not in new_ids)]
        selected.update({case_id: name for case_id in available[:left]})
    return selected, candidates


def select_scope(cases, coverage, held_out, counts, declarations):
    require(
        isinstance(counts, dict)
        and set(counts) == set(VARIANTS)
        and all(type(count) is int and 0 <= count <= 5000 for count in counts.values())
        and counts["original"] > 0
        and sum(counts.values()) <= 5000,
        "VALIDATION_FAILED",
        "Specify complete nonnegative variant counts and at least one original case",
    )
    by_id = {row["row_id"]: row for row in coverage}
    require(
        len(by_id) == len(coverage),
        "HASH_MISMATCH",
        "Release coverage row identifiers are not unique",
    )
    categorized = defaultdict(list)
    original_cells = {}
    seen = set()
    projection = {}
    for case in cases:
        row = by_id.get(case.coverage_row_id)
        require(
            case.case_id not in seen
            and row
            and row["type"] == case.application_type
            and case.split in {"eval", "held_out"},
            "HASH_MISMATCH",
            "Release case identity or coverage row is unverified",
        )
        seen.add(case.case_id)
        require(
            (case.case_id in held_out) == (case.split == "held_out")
            and (case.split != "held_out" or row.get("held_out") is True),
            "HASH_MISMATCH",
            "Release case has an unverified held-out assignment",
        )
        require(
            case.variant in {"original", "renamed"}
            and declarations[case.variant].get(case.case_id) == case.seed_id,
            "HASH_MISMATCH",
            "Release case disagrees with its verified naming variant",
        )
        withheld = declarations["withheld"].get(case.case_id) == case.seed_id
        injection = declarations["injection"].get(case.case_id) == case.seed_id
        require(
            withheld == bool(row.get("withheld_tools"))
            and injection == (row.get("injection") is True),
            "HASH_MISMATCH",
            "Release case has an unverified variant",
        )
        if case.split == "held_out":
            variant = "held_out"
        elif withheld and injection:
            variant = "both_controls"
        elif withheld:
            variant = "withheld"
        elif injection:
            variant = "injection"
        else:
            variant = case.variant
        categorized[variant].append(case.case_id)
        projection[case.case_id] = {
            "case_id": case.case_id,
            "coverage_row_id": case.coverage_row_id,
            "application_type": case.application_type,
            "variant": variant,
        }
        if variant == "original":
            defects = row.get("breaks")
            require(
                isinstance(defects, list) and all(isinstance(item, str) for item in defects),
                "HASH_MISMATCH",
                "An original case lacks approved defect coverage",
            )
            original_cells[case.case_id] = (case.application_type, tuple(sorted(set(defects))))
    for name in ("withheld", "injection"):
        short = max(0, counts[name] - len(categorized[name]))
        added = categorized["both_controls"][:short]
        categorized[name].extend(added)
        del categorized["both_controls"][:short]
    shortages = {
        name: {"requested": counts[name], "available": len(categorized[name])}
        for name in VARIANTS
        if len(categorized[name]) < counts[name]
    }
    require(
        not shortages,
        "ADMISSION_REFUSED",
        "The release is short of the exact variant mix",
        shortages=shortages,
    )
    # Keep shared controls needed for exact quotas reserved before offering any surplus to either bucket.
    for name in ("withheld", "injection"):
        categorized[name].extend(categorized["both_controls"])
    selected, candidates = _cover_rows(categorized, counts, projection, by_id, original_cells)
    covered = {projection[case_id]["coverage_row_id"] for case_id in selected}
    selected_cells = {
        original_cells[case_id] for case_id, name in selected.items() if name == "original"
    }
    return {
        "cases": [
            {**projection[case.case_id], "variant": selected[case.case_id]}
            for case in cases
            if case.case_id in selected
        ],
        "variant_mix": dict(counts),
        "uncovered_required_rows": [
            {
                "coverage_row_id": row_id,
                "reason": "short_for_variant_mix"
                if any(row_id in choices for choices in candidates.values())
                else "no_eligible_case",
            }
            for row_id in by_id
            if row_id not in covered
        ],
        "uncovered_original_cells": [
            {"application_type": application_type, "defects": list(defects)}
            for application_type, defects in dict.fromkeys(original_cells.values())
            if (application_type, defects) not in selected_cells
        ],
    }


def scoped_protocol(protocol, ordered_ids):
    """Keep the exact issuer rows and metrics and freeze the selected case order independently."""
    selected = set(ordered_ids)
    require(
        bool(selected) and len(selected) == len(ordered_ids),
        "VALIDATION_FAILED",
        "The selected protocol case identities must be unique",
    )
    rows = [row for row in protocol["cases"] if row["case_id"] in selected]
    require(
        len({row["case_id"] for row in rows}) == len(rows),
        "ADMISSION_REFUSED",
        "A scoped pilot suite needs exactly one task revision per case",
    )
    require(
        [row["case_id"] for row in rows] == list(ordered_ids),
        "HASH_MISMATCH",
        "The source metric protocol does not exactly cover the ordered suite cases",
    )
    document = {**protocol, "cases": rows}
    if len(rows) < len(protocol["cases"]):
        document["scope"] = "pilot"
    Profile.model_validate(document)
    return document


def verify_frozen_scope(suite, manifest, manifest_digest, scope, protocol, source_protocol, body):
    """Bind a launch to the same frozen case order, attempts and protocol as the saved suite."""
    ordered = [row["case_id"] for row in scope["cases"]]
    ids = set(ordered)
    selected = [case for case in manifest.cases if case.case_id in ids]
    require(
        body.get("suite_sha256") == suite["suite_sha256"]
        and type(body.get("attempts")) is int
        and body["attempts"] == scope["attempts"]
        and body.get("memory_snapshot", "none") == scope["memory_snapshot"] == "none"
        and scope["release_sha256"] == manifest.release_sha256
        and scope["manifest_sha256"] == manifest_digest
        and scope["bundle_sha256"] == manifest.bundle_sha256
        and scope["case_ids_sha256"] == jcs_sha256(ordered)
        and ordered == [case.case_id for case in selected],
        "HASH_MISMATCH",
        "Requested launch inputs differ from the frozen suite",
    )
    require(
        scope["source_protocol_sha256"] == jcs_sha256(source_protocol)
        and scope["protocol_sha256"] == jcs_sha256(protocol)
        and protocol == scoped_protocol(source_protocol, ordered),
        "HASH_MISMATCH",
        "The suite does not pin the exact scoped protocol",
    )
    return selected
