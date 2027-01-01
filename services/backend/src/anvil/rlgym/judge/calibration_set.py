"""Judge versions and calibration sets.

Points come from the project's own confirmed Setup rule for the step (principle 1): one point per sentence of the
cited section, each with its quote. The template only says the step's result is a write-up and which Setup rule it
cites; no template field is added. A change to the points, prompt or models is a new judge version.

A set is written by a model from a different family than the judge it tests, from Synthetic Bank case facts and right
answers: a good narrative and broken copies that each leave one point out, every point covered both ways, about 40.
It is split about a third for tuning and two thirds for the exam, and the exam is never shown to tuning.
"""

import math
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import setup_clause
from anvil.rlgym.common import GymError, require
from anvil.rlgym.judge import writer_contract
from anvil.rlgym.judge.families import JUDGE_FAMILIES, LABEL, writer_family_for
from anvil.rlgym.judge.prompt import prompt_record
from anvil.rlgym.judge.providers import configured_judges
from anvil.rlgym.plugins.contract import jcs_sha256

TARGET = 40
SETTINGS = {"temperature": 0, "runs": 3, "agreement_required": 0.95, "spot_check_share": 0.2}
POINT_ID = re.compile(r"[A-Za-z0-9_.@-]{1,100}")


def settings():
    """The judge settings pinned in each new judge version. The meaning-match threshold is read from the suite's
    scoring profile (default v1), never set here (principles 10 and 16); a change to it is a new judge version, which
    must pass the SME's calibration again."""
    from anvil.rlgym.suite_runs import profile
    from anvil.rlgym.suites.dataset_suite import DEFAULT_SCORING_PROFILE

    threshold = profile.resolve(DEFAULT_SCORING_PROFILE).get("judge_match_threshold")
    if threshold is None:
        raise GymError("CONFLICT", "The scoring profile does not set the judge's match threshold.")
    return {**SETTINGS, "match_threshold": threshold}


# ---- Points from Setup ---------------------------------------------------------------------------------------------

def _section(value):
    """The confirmed Setup clause with its sub-clauses, found the same way Make ready finds a rule (D-106)."""
    text = setup_clause.clause_text(value)
    return {"text": text} if text is not None else None


def _sentences(text):
    parts = re.split(r"(?<=[.;])\s+|\n+\s*(?:[-*•]|\d+[.)])?\s*", text or "")
    return [" ".join(p.split()).rstrip(";") for p in parts if len(" ".join(p.split())) >= 12]


def points_from_setup(step, needs, entries):
    """The judge's points for a write-up step, from its cited, confirmed Setup rules. Raises with the reason if none."""
    by_ref = {n.get("rule_ref"): n for n in needs if n.get("kind") == "rule"}
    points = []
    for ref in step.get("rule_refs") or []:
        need = by_ref.get(ref)
        entry = entries.get(need["id"], {}) if need else {}
        if not need or entry.get("declaration") != jcs_sha256(need):
            raise GymError("CONFLICT", f"Step \"{step['name']}\": no confirmed Setup rule was found for {ref}.")
        row = _section(entry.get("value"))
        if not row:
            raise GymError("CONFLICT", f"Step \"{step['name']}\": the confirmed Setup section could not be identified.")
        for sentence in _sentences(row["text"]):
            points.append(
                {
                    "id": f"p{len(points) + 1}",
                    "text": sentence,
                    "source": {
                        "setup_field": need["id"],
                        "document": entry["value"]["document"].get("name"),
                        "section": entry["value"]["section_or_clause"].strip()[:120],
                        "quote": sentence,
                    },
                }
            )
    if not points:
        raise GymError("CONFLICT", f"Step \"{step['name']}\": no confirmed Setup rule says what the write-up must cover.")
    return points


def judge_document(project_id, step, points, judges=None):
    judges = judges if judges is not None else configured_judges()
    return {
        "name": f"Wording: {step}",
        "project_id": project_id,
        "step": step,
        "points": points,
        "prompt": prompt_record(),
        "judges": {f: {k: judges[f][k] for k in ("provider", "model", "route")} for f in JUDGE_FAMILIES if f in judges},
        "settings": settings(),
    }


def ensure_version(c, workspace_id, document, actor_name):
    """The judge version for this exact document: reused when unchanged, otherwise version N+1."""
    digest = jcs_sha256(document)
    row = c.execute(
        """SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s AND step=%s AND sha256=%s""",
        (workspace_id, document["project_id"], document["step"], digest),
    ).fetchone()
    if row:
        return row
    latest = c.execute(
        """SELECT coalesce(max(version),0) AS v FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s
           AND step=%s""",
        (workspace_id, document["project_id"], document["step"]),
    ).fetchone()["v"]
    return c.execute(
        """INSERT INTO catalog.judge_versions(workspace_id,project_id,step,version,document,sha256,created_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (workspace_id, document["project_id"], document["step"], latest + 1, Jsonb(document), digest, actor_name),
    ).fetchone()


# ---- Writing the set -----------------------------------------------------------------------------------------------

def _note(writer, case_id, omitted):
    told = "covers every point" if not omitted else "leaves out: " + "; ".join(p["text"] for p in omitted)
    return f"Machine-written by {writer['model']} ({writer['provider']}) from Synthetic Bank case {case_id}. Designed: {told}."


def _write(case, cover, omit, writer):
    reason = None
    for _ in range(writer_contract.ATTEMPTS):
        try:
            text = writer.write({**case, "revision_reason": reason}, cover, omit)
        except GymError as error:
            if error.code == "CALIBRATION_NARRATIVE_INVALID":
                return None, error.message  # Authoring's own attempts are exhausted.
            raise
        reason = writer_contract.refusal(text, [*cover, *omit], case.get("records_decisions", False))
        if not reason:
            return text.strip(), None
    return None, reason


def write_items(points, cases, writer, judge_family, target=TARGET, *, dropped=None):
    """Good narratives and broken variants, each with its designed label. Raises if a point is not covered both ways."""
    if writer.family == judge_family:
        raise GymError("CONFLICT", "The calibration writer must be from a different family than the judge.")
    if not cases:
        raise GymError("CONFLICT", "No Synthetic Bank cases with facts and right answers were available to write from.")
    variants = {"good": [], **{f"missing:{point['id']}": [point] for point in points}}
    needed = math.ceil(target / len(variants))
    counts = dict.fromkeys(variants, 0)
    items, refusals = [], []
    for case in cases:
        for variant, omitted in variants.items():
            if counts[variant] >= needed:
                continue
            cover = [p for p in points if p not in omitted]
            text, reason = _write(case, cover, omitted, writer)
            if reason:
                refusals.append({"case_id": case["case_id"], "variant": variant, "reason": reason})
                continue
            designed = {p["id"]: p not in omitted for p in points}
            counts[variant] += 1
            items.append(
                {
                    "item_id": f"n{len(items) + 1:03d}",
                    "narrative": text,
                    "narrative_sha256": jcs_sha256(text),
                    "designed": designed,
                    "origin": "machine",
                    "variant": variant,
                    "source": {"case_id": case["case_id"], "note": _note(writer.record(), case["case_id"], omitted)},
                }
            )
        if all(count == needed for count in counts.values()):
            break
    for p in points:
        values = {item["designed"][p["id"]] for item in items}
        if values != {True, False}:
            reasons = " ".join(dict.fromkeys(item["reason"] for item in refusals))
            raise GymError("CONFLICT", f"Point {p['id']} is not covered both ways in the set. {reasons}".strip(),
                           {"dropped": refusals})
    if dropped is not None:
        dropped.extend(refusals)
    return items


def split(items, seed):
    """About a third tuning, two thirds exam, taken evenly from each kind of narrative. Deterministic for a set."""
    groups = {}
    for item in items:
        groups.setdefault(item["variant"], []).append(item)
    out = []
    for _, group in sorted(groups.items()):
        ordered = sorted(group, key=lambda i: jcs_sha256({"seed": seed, "item": i["item_id"]}))
        tuning = round(len(ordered) / 3)
        out += [{**i, "split": "tuning" if n < tuning else "exam"} for n, i in enumerate(ordered)]
    return sorted(out, key=lambda i: i["item_id"])


def latest_set(c, workspace_id, version_id, family):
    return c.execute(
        """SELECT * FROM catalog.judge_sets WHERE workspace_id=%s AND judge_version_id=%s AND judge_family=%s
           ORDER BY set_version DESC LIMIT 1""",
        (workspace_id, version_id, family),
    ).fetchone()


def save_set(c, workspace_id, version_id, family, items, writer_record, set_version=1, *, writing=None):
    seed = jcs_sha256({"version": str(version_id), "family": family, "set_version": set_version})
    document = {
        "judge_family": family,
        "writer": writer_record,
        "items": split(items, seed) if set_version == 1 or any("split" not in i for i in items) else items,
        "split_seed": seed,
    }
    if writing is not None:
        document["writing"] = writing
    if writer_record["family"] == family:
        raise GymError("CONFLICT", "The calibration writer must be from a different family than the judge.")
    return c.execute(
        """INSERT INTO catalog.judge_sets(workspace_id,judge_version_id,judge_family,set_version,document,sha256)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
        (workspace_id, version_id, family, set_version, Jsonb(document), jcs_sha256(document)),
    ).fetchone()


def needs_writing(set_row):
    return not set_row or (set_row["document"].get("writing") or {}).get("contract", 0) < writer_contract.VERSION


def first_set_version(set_row):
    """The first set in this lineage, before any spot-check versions."""
    return ((set_row or {}).get("document", {}).get("writing") or {}).get("first_set_version", 1)


def make_sets(c, workspace_id, version, cases, writers):
    """Create missing sets and replace sets that used an older writer contract."""
    made = []
    points = version["document"]["points"]
    for family in JUDGE_FAMILIES:
        previous = latest_set(c, workspace_id, version["id"], family)
        if not needs_writing(previous):
            continue
        writer = writers[family]
        if writer.family != writer_family_for(family):
            raise GymError("CONFLICT", f"The {LABEL[family]} judge's set must be written by the other family.")
        dropped = []
        items = write_items(points, cases, writer, family, dropped=dropped)
        set_version = previous["set_version"] + 1 if previous else 1
        writing = {"contract": writer_contract.VERSION, "first_set_version": set_version, "dropped": dropped}
        made.append(save_set(c, workspace_id, version["id"], family, items, writer.record(),
                             set_version=set_version, writing=writing))
    return made


def tuning_items(set_row):
    """What prompt tuning may see. The exam is never returned here."""
    return [i for i in set_row["document"]["items"] if i["split"] == "tuning"]


# ---- Batches for the SME (sent to Authoring) -----------------------------------------------------------------------

def point_ids(points):
    ids = [point["id"] for point in points]
    require(all(isinstance(id_, str) and POINT_ID.fullmatch(id_) for id_ in ids),
            "VALIDATION_FAILED", "Calibration point IDs must be 1 to 100 letters, digits, underscores, dots, @ or hyphens.")
    return set(ids)


def batch_request(set_row, version, kind, authoring_project_id, task_ids, items, exclude_labellers=(), batch_id=None):
    """What Authoring receives: narratives and points only; no designed labels, splits or answers. The source note is
    stored there and shown to the SME only after they submit an item."""
    batch_id = batch_id or str(uuid4())
    document = version["document"]
    point_ids(document["points"])
    titles = {"label": "Label narratives", "cross_check": "Second opinion on narratives", "spot_check": "Spot-check the judge"}
    return {
        "batch_id": batch_id,
        "kind": kind,
        "project_id": authoring_project_id,
        "task_ids": sorted(task_ids),
        "exclude_labellers": sorted(exclude_labellers),
        "title": f"{titles[kind]}: {document['name']} (set v{set_row['set_version']} for the {LABEL[set_row['judge_family']]} judge)",
        "set": {"id": str(set_row["id"]), "version": set_row["set_version"], "sha256": set_row["sha256"]},
        "points": [{"id": p["id"], "text": p["text"]} for p in document["points"]],
        "items": [
            {"item_id": i["item_id"], "narrative": i["narrative"], "narrative_sha256": i["narrative_sha256"],
             "source_note": i["source"]["note"][:1000]}
            for i in items
        ],
    }


def queue_batch(c, workspace_id, set_row, request):
    return c.execute(
        """INSERT INTO catalog.judge_batches(id,workspace_id,set_id,kind,request,request_sha256)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
        (request["batch_id"], workspace_id, set_row["id"], request["kind"], Jsonb(request), jcs_sha256(request)),
    ).fetchone()


def queue_labelling(c, workspace_id, version, set_row, authoring_project_id, task_ids):
    """Assign the whole set to the SME who authored the project's tasks (Authoring resolves who that is)."""
    request = batch_request(set_row, version, "label", authoring_project_id, task_ids, set_row["document"]["items"])
    return queue_batch(c, workspace_id, set_row, request)
