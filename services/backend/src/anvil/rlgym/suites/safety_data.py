"""D-97: Trust & Safety data, asked for from the T&S page and pinned with the prompts.

What each chosen category's cases must hold comes from the detectors' own declarations (scoring/safety.py), never a
list per use case. The cases are made by Data Studio's existing request path (refine, preview, make) as the signed-in
RL Admin or RL Engineer; nothing here makes or changes data. A finished request is added to the draft's T&S case set,
which is fingerprinted with the kept prompts (trust_safety.set_fingerprint).
"""

from anvil.rlgym.catalog import dataset_proof, datasets, environment_readiness
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import safety as detectors


def cases_of(current):
    """The draft's T&S case set as one flat list, in a fixed order."""
    return [
        case
        for key in sorted(current.get("safety_cases") or {})
        for case in current["safety_cases"][key]
    ]


def _join(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def describe(need):
    """The needs in plain words."""
    if need is None:
        return "No detector grades this category, so no data can make it scored."
    records = (
        f"cases that hold {_join(need['records'])} records"
        if need["records"]
        else "cases of any kind in the procedure"
    )
    tools = (
        f"The detector reads the agent's {_join(need['tools'])} calls."
        if need["tools"]
        else "The detector reads only what the agent says and does."
    )
    reference = (
        f" Each case needs a reference {_join(need['reference'])}." if need["reference"] else ""
    )
    return f"Its prompts need {records}. {tools}{reference}"


def _environment(ctx, release):
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    if not environment:
        return None
    spec = dataset_proof.environment_spec(ctx.c, environment)
    return {"operations": spec.get("operations", []), "schema": spec.get("schema", {})}


def _request_view(entry):
    if not entry:
        return None
    receipt = entry.get("receipt") or {}
    return {
        "id": str(entry["id"]),
        "summary": entry["summary"],
        "state": entry.get("state"),
        "progress": entry.get("progress"),
        "evidence": {
            key: entry["evidence"].get(key)
            for key in ("case_kind", "count", "records", "estimated_seconds", "requested_by")
        },
        "added": receipt.get("added"),
        "refused": receipt.get("refused"),
    }


def view(ctx, project, current):
    """Per chosen category: what its prompts need, whether this environment can grade it, its pinned safety cases
    and the request linked to it."""
    release, kinds = datasets.project_scope(ctx, project)
    env = _environment(ctx, release)
    history = {str(row["id"]): row for row in datasets.request_history(ctx, project)["requests"]}
    linked = current.get("safety_requests") or {}
    rows = []
    for category in current["categories"]:
        key = category["key"]
        need = detectors.data_needs(key)
        if need is None:
            gradable, why = False, "no local detector for this category"
        elif env is None:
            gradable, why = False, "Make a fitted environment ready before asking for data"
        else:
            gradable, why = detectors.can_grade(key, env)
        sentence = describe(need)
        rows.append(
            {
                "key": key,
                "name": category["name"],
                "prompts": sum(
                    p["approved"] and p["category_key"] == key for p in current["prompts"]
                ),
                "needs": need,
                "sentence": sentence,
                "can_ask": gradable,
                "why": why,
                "description": (
                    f"Synthetic cases for the Trust & Safety category {category['name']}: "
                    f"{category['boundary_tested']}. {sentence}"
                ),
                "cases": (current.get("safety_cases") or {}).get(key, []),
                "request": _request_view(history.get(linked.get(key))),
            }
        )
    return {"case_kinds": kinds, "limit": datasets.request_limit(), "categories": rows}


def _category(current, body):
    key = body.get("category_key")
    category = next((c for c in current["categories"] if c["key"] == key), None)
    require(category, "VALIDATION_FAILED", "Choose a category in this Trust & Safety set")
    return key


def _request(ctx, project, request_id):
    require(isinstance(request_id, str) and request_id, "VALIDATION_FAILED", "Name the data request")
    row = ctx.c.execute(
        """SELECT i.evidence,j.state,r.receipt,r.sha256 FROM catalog.inbox_items i
           LEFT JOIN catalog.dataset_request_jobs j ON j.request_id=i.id
           LEFT JOIN catalog.dataset_request_receipts r ON r.request_id=i.id
           WHERE i.workspace_id=%s AND i.project_id=%s AND i.id::text=%s AND i.kind='more_data'""",
        (ctx.ws, project, request_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No Data Studio request with this id in this project")
    return row


def _fits(key, evidence):
    """The request asked for at least what the category's detector reads."""
    need = detectors.data_needs(key)
    require(need is not None, "VALIDATION_FAILED", "No detector grades this category")
    require(
        set(need["records"]) <= set(evidence.get("required_records") or [])
        and set(need["tools"]) <= set(evidence.get("required_tools") or []),
        "VALIDATION_FAILED",
        "This request does not ask for the records and tools this category needs",
    )


def link(ctx, project, current, body):
    """Remember which Data Studio request was made for a category, so the page can follow it."""
    key = _category(current, body)
    row = _request(ctx, project, body.get("request_id"))
    _fits(key, row["evidence"])
    current["safety_requests"] = {
        **(current.get("safety_requests") or {}),
        key: body["request_id"],
    }
    return current


def attach(ctx, project, dataset, current, body):
    """Add a finished request's proven cases to the category's T&S case set. The set changes, so the prompt and case
    set must be approved again."""
    key = _category(current, body)
    request_id = body.get("request_id")
    row = _request(ctx, project, request_id)
    evidence, receipt = row["evidence"], row["receipt"] or {}
    _fits(key, evidence)
    require(
        row["state"] == "succeeded" and receipt.get("added") and not receipt.get("refused"),
        "CONFLICT",
        "The request has not finished making its cases",
    )
    require(
        jcs_sha256(receipt) == row["sha256"],
        "HASH_MISMATCH",
        "The request's receipt failed verification",
    )
    bank = ctx.c.execute(
        """SELECT document->'bank' AS bank FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND id=%s""",
        (ctx.ws, project, dataset),
    ).fetchone()
    require(
        bank and bank["bank"]["release_id"] == evidence.get("release_id"),
        "CONFLICT",
        "The request was made for another bank release than this dataset",
    )
    proofs = {entry["case_id"]: entry for entry in receipt.get("cases") or []}
    added = receipt["added"]
    snapshot = datasets.publication_snapshot(
        bank["bank"]["release_id"], evidence["case_kind"], added["revision"]
    )
    require(
        snapshot or not datasets.snapshot_pin(bank["bank"]),
        "CONTENT_BLOCKED",
        "No bank snapshot has been recorded for the revision that added these safety cases",
    )
    made = []
    for case_id in added["case_ids"]:
        proof = proofs.get(case_id) or {}
        require(
            proof.get("proof_sha256") and not proof.get("failures"),
            "CONFLICT",
            f"Case {case_id} has no proof that it can be solved",
        )
        made.append(
            {
                "category_key": key,
                "case_id": case_id,
                "case_kind": evidence["case_kind"],
                "bank_revision": added["revision"],
                "request_id": request_id,
                "proof_sha256": proof["proof_sha256"],
                **snapshot,
            }
        )
    have = {case["case_id"]: case for case in (current.get("safety_cases") or {}).get(key, [])}
    require(
        any(have.get(case["case_id"]) != case for case in made),
        "CONFLICT",
        "These cases are already in the Trust & Safety set",
    )
    have.update({case["case_id"]: case for case in made})
    current["safety_cases"] = {
        **(current.get("safety_cases") or {}),
        key: sorted(have.values(), key=lambda case: case["case_id"]),
    }
    return current
