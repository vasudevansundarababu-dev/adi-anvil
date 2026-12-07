"""E-007 §0.1 (shadow): the release candidate behind a run's verification report, and when that report is out of date.

A release candidate is the exact set of versions that would go to market together: the template version, the
environment version (with its data family), the evaluator versions and their judge settings, the Trust & Safety
prompt set, and the verifier-pack version. The RL Gym owns its members; Studio's members (template content, image,
cases, policy library, scenarios, fact catalog, declared bindings) come from Studio's `GET /registry/release-candidates`
(agreed 26 Nov) and are shown as "not available" until it answers, never assumed.

STALE is computed on read, never recorded: a report is out of date when the run has a newer real scoring pass, a
member it verified was revoked or deprecated since, the verifier pack changed, or Studio's fingerprint changed.

Shadow mode: nothing here blocks anything.
"""

import hashlib
from pathlib import Path

from anvil.rlgym.common import GymError, sha

PACK_FILES = ("assertions.py", "fixtures.py")


def verifier_pack():
    """The verifier pack's version: the sha256 of the independent assertions and fixtures (the files, as deployed)."""
    here = Path(__file__).parent
    h = hashlib.sha256()
    for name in PACK_FILES:
        h.update(name.encode() + b"\0" + (here / name).read_bytes())
    return {"files": list(PACK_FILES), "sha256": h.hexdigest()}


def members(manifest, configs):
    """The RL Gym's members of the candidate, from the run's frozen manifest. `configs`: {(configuration_id, version):
    config} for the evaluator versions the manifest names (judge settings are read from them)."""
    t = manifest.get("template") or {}
    env = manifest.get("environment") or {}
    evs = sorted(manifest.get("evaluators") or [], key=lambda e: e["configuration_id"])
    judges = []
    for e in evs:
        cfg = configs.get((e["configuration_id"], e["version"])) or {}
        j = cfg.get("live_judge") or cfg.get("judge")
        if isinstance(j, dict):
            rub = cfg.get("rubric") or {}
            judges.append(
                {
                    "configuration_id": e["configuration_id"],
                    "version": e["version"],
                    "provider": j.get("provider"),
                    "model_id": j.get("model_id"),
                    "max_output_tokens": j.get("max_output_tokens"),
                    "rubric_source": rub.get("source"),
                    "thresholds": rub.get("thresholds"),
                }
            )
    prompts = (manifest.get("trust_and_safety") or {}).get("prompts") or []
    return {
        "template": {
            "id": t.get("id"),
            "version": t.get("version"),
            "template_sha256": t.get("template_sha256"),
        },
        "environment": {"version_id": env.get("version_id"), "seed_family": env.get("seed_family")},
        "evaluators": [
            {
                "criterion_id": e.get("criterion_id"),
                "configuration_id": e["configuration_id"],
                "version": e["version"],
                "config_sha256": e.get("config_sha256"),
            }
            for e in evs
        ],
        "judges": judges,
        "trust_and_safety_sha256": sha(
            sorted(
                (
                    {k: p.get(k) for k in ("id", "text_sha256", "category", "placement")}
                    for p in prompts
                ),
                key=lambda p: str(p.get("id")),
            )
        ),
        "verifier_pack": verifier_pack(),
    }


def studio_members(manifest, fetch=None):
    """Studio's members and fingerprint for the candidate's template and environment, or {"available": False}."""
    if fetch is None:
        from anvil.rlgym import integrations

        fetch = integrations.registry_get
    t = manifest.get("template") or {}
    try:
        got = fetch(
            "/release-candidates",
            params={"template_id": t.get("id"), "template_version": t.get("version")},
            timeout=10,
        )
    except GymError as exc:
        return {"available": False, "reason": f"not available from Studio ({exc.message})"}
    if not isinstance(got, dict) or not got.get("studio_fingerprint"):
        return {"available": False, "reason": "not available from Studio (no fingerprint returned)"}
    return {"available": True, **got}


def fingerprint(rl_members, studio):
    """One sha256 over the RL Gym's members and Studio's fingerprint (when Studio answered)."""
    return sha(
        {
            "rlgym": rl_members,
            "studio": studio.get("studio_fingerprint") if studio.get("available") else None,
        }
    )


def describe(c, ws, manifest, fetch=None):
    """The candidate block a verification report records."""
    keys = [(e["configuration_id"], e["version"]) for e in manifest.get("evaluators") or []]
    configs = {}
    for cid, ver in keys:
        r = c.execute(
            "SELECT config FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND version=%s",
            (ws, cid, ver),
        ).fetchone()
        configs[(cid, ver)] = (r or {}).get("config") or {}
    m = members(manifest, configs)
    studio = studio_members(manifest, fetch=fetch)
    return {
        "members": m,
        "verifier_pack": m["verifier_pack"],
        "studio": studio,
        "fingerprint": fingerprint(m, studio),
    }


def retired_members(c, ws, report):
    """Members the report verified that were revoked or deprecated since."""
    out = []
    for e in ((report.get("candidate") or {}).get("members") or {}).get("evaluators") or []:
        r = c.execute(
            "SELECT state FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND version=%s",
            (ws, e["configuration_id"], e["version"]),
        ).fetchone()
        if r and r["state"] in ("revoked", "deprecated"):
            out.append(f"{e['configuration_id']} v{e['version']} ({r['state']})")
    env = (((report.get("candidate") or {}).get("members") or {}).get("environment") or {}).get(
        "version_id"
    )
    if env:
        r = c.execute(
            "SELECT state FROM catalog.environment_versions WHERE id=%s",
            (env,),
        ).fetchone()
        if r and r.get("state") in ("revoked", "deprecated"):
            out.append(f"environment {env} ({r['state']})")
    return out


def stale_reasons(report, latest_pass_id, pack_sha, retired, studio_now):
    """Why a report is out of date ([] when current)."""
    out = []
    rp = (report.get("pass") or {}).get("id")
    if latest_pass_id and rp and str(rp) != str(latest_pass_id):
        out.append("a newer scoring pass exists (this report is for an earlier one)")
    cand = report.get("candidate")
    if not cand:
        return out
    if (cand.get("verifier_pack") or {}).get("sha256") != pack_sha:
        out.append("the verifier pack changed since this report")
    out += [f"a verified member was retired since: {m}" for m in retired]
    then = cand.get("studio") or {}
    if (
        then.get("available")
        and studio_now.get("available")
        and then.get("studio_fingerprint") != studio_now.get("studio_fingerprint")
    ):
        out.append("Studio's members changed (its release-candidate fingerprint differs)")
    return out
