"""The trusted link to Authoring for calibration batches: the RL Gym pushes, and reads labels back.

It uses the existing RL Gym -> Authoring export link (RLGYM_FORGE_URL with RLGYM_AUTHORING_ANVIL_KEY); no new key.
Transient failures stay pending. Prepare judge calibration can requeue refused first-label batches.
"""

import json
import logging
import os
import threading
import time

import httpx

from anvil.rlgym.common import GymError, all_workspaces, set_scope, system_scope
from anvil.rlgym.integrations import forge_url
from anvil.rlgym.judge import calibration as cal
from anvil.rlgym.plugins.contract import jcs_sha256

log = logging.getLogger(__name__)
PUSH = "/api/v1/integrations/rl-gym/calibration-batches"


def _key():
    key = os.environ.get("RLGYM_AUTHORING_ANVIL_KEY") or os.environ.get("RLGYM_ANVIL_KEY")
    if not key or not os.environ.get("RLGYM_FORGE_URL"):
        raise GymError("KEY_MISSING", "The RL Gym to Authoring link needs RLGYM_FORGE_URL and RLGYM_AUTHORING_ANVIL_KEY.")
    return key


def _client(transport=None):
    return httpx.Client(timeout=15, trust_env=False, transport=transport)


def push(c, batch, transport=None):
    """Deliver one batch. Authoring reports who it was assigned to or why it refused the request."""
    body = json.dumps(batch["request"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    headers = {
        "Authorization": f"Bearer {_key()}",
        "Content-Type": "application/json",
        "Idempotency-Key": str(batch["id"]),
        "X-ADI-Content-SHA256": jcs_sha256(batch["request"]),
    }
    try:
        with _client(transport) as client:
            r = client.post(forge_url() + PUSH, content=body, headers=headers)
    except httpx.HTTPError as error:
        c.execute("UPDATE catalog.judge_batches SET attempts=attempts+1,last_error=%s WHERE id=%s",
                  (f"Authoring unreachable: {type(error).__name__}", batch["id"]))
        return None
    if r.status_code >= 300:
        missing_second_author = batch["kind"] == "cross_check" and r.status_code == 409 and (
            "No other author is on this project" in r.text or "SECOND_AUTHOR_MISSING" in r.text
        )
        final = missing_second_author or (400 <= r.status_code < 500 and r.status_code not in (408, 409, 429))
        c.execute(
            "UPDATE catalog.judge_batches SET attempts=attempts+1,last_error=%s,state=%s WHERE id=%s",
            (f"Authoring answered {r.status_code}: {r.text[:300]}", "refused" if final else "pending", batch["id"]),
        )
        return None
    delivery = r.json()
    from psycopg.types.json import Jsonb

    c.execute("UPDATE catalog.judge_batches SET state='delivered',attempts=attempts+1,last_error=NULL,delivery=%s WHERE id=%s",
              (Jsonb(delivery), batch["id"]))
    return delivery


def read_labels(c, workspace_id, batch, transport=None):
    """Read the batch's labels back from Authoring and keep them. Returns how many were new."""
    with _client(transport) as client:
        r = client.get(f"{forge_url()}{PUSH}/{batch['id']}/labels", params={"history": "true"},
                       headers={"Authorization": f"Bearer {_key()}"})
    if r.status_code != 200:
        raise GymError("FORGE_UNAVAILABLE", f"Authoring answered {r.status_code} for the labels")
    payload = r.json()
    return cal.save_labels(c, workspace_id, batch, payload.get("revisions", payload["labels"]))


def report_approval(batch, transport=None):
    with _client(transport) as client:
        response = client.post(f"{forge_url()}{PUSH}/{batch['id']}/approval",
                               headers={"Authorization": f"Bearer {_key()}"})
    if response.status_code != 204:
        raise GymError("FORGE_UNAVAILABLE", f"Authoring answered {response.status_code} for batch approval")


def batch_approved(c, batch):
    approval = cal.latest_approval(c, batch["judge_version_id"])
    if not approval:
        return False
    pin = approval["receipt"].get(batch["judge_family"]) or {}
    if batch["kind"] == "spot_check":
        return any(label["batch_id"] == str(batch["id"]) for label in pin.get("label_revisions", ()))
    if batch["kind"] == "cross_check" and batch["created_at"] > approval["created_at"]:
        return False  # A second opinion for a revision discovered during approval handoff.
    if "set_version" in pin:
        return batch["set_version"] <= pin["set_version"]
    return batch["created_at"] <= approval["created_at"]  # Approval from before label revisions.


def requeue_refused(c, workspace_id, version_id):
    """Give the refused batches a new delivery attempt budget, using the stored requests and batch IDs."""
    c.execute(
        """UPDATE catalog.judge_batches b SET state='pending',attempts=0,last_error=NULL
           FROM catalog.judge_sets s
           WHERE b.workspace_id=%s AND s.workspace_id=b.workspace_id AND s.id=b.set_id
             AND s.judge_version_id=%s AND b.state='refused' AND b.kind<>'cross_check'""",
        (workspace_id, version_id),
    )


def tick(transport=None):
    """Deliver pending batches and read labels of delivered ones, in every workspace."""
    with system_scope() as c:
        for workspace in all_workspaces(c):
            ws = workspace["id"]
            set_scope(c, ws)
            pending = c.execute(
                """SELECT b.*, s.judge_family, s.set_version, s.judge_version_id FROM catalog.judge_batches b
                   JOIN catalog.judge_sets s ON s.id=b.set_id AND s.workspace_id=b.workspace_id
                   JOIN catalog.judge_versions v ON v.id=s.judge_version_id AND v.workspace_id=b.workspace_id
                   JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
                   WHERE b.workspace_id=%s AND b.state='pending' AND b.attempts < 20 AND p.state<>'archived'
                   ORDER BY b.created_at,b.id LIMIT 20 FOR UPDATE OF b SKIP LOCKED""",
                (ws,),
            ).fetchall()
            for batch in pending:
                if batch["kind"] != "cross_check":
                    push(c, batch, transport)
            failed_reads = set()
            first_batches = []
            for batch in c.execute(
                """SELECT b.*, s.judge_family, s.set_version, s.judge_version_id FROM catalog.judge_batches b
                   JOIN catalog.judge_sets s ON s.id=b.set_id AND s.workspace_id=b.workspace_id
                   JOIN catalog.judge_versions v ON v.id=s.judge_version_id AND v.workspace_id=b.workspace_id
                   JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
                   WHERE b.workspace_id=%s AND b.state='delivered' AND p.state<>'archived'
                     AND b.approval_reported_at IS NULL
                   ORDER BY s.judge_version_id,b.created_at,b.id""",
                (ws,),
            ).fetchall():
                cal.lock_version(c, batch["judge_version_id"])
                try:
                    approved = batch_approved(c, batch)
                    if approved:
                        report_approval(batch, transport)
                    # The final read after Authoring closes the batch catches edits made before it got the notice.
                    with c.transaction():
                        saved = read_labels(c, ws, batch, transport)
                    if approved:
                        c.execute("UPDATE catalog.judge_batches SET approval_reported_at=clock_timestamp() WHERE id=%s",
                                  (batch["id"],))
                    if batch["kind"] == "label" and (not approved or saved):
                        first_batches.append(batch)
                except (GymError, httpx.HTTPError) as error:
                    if batch["kind"] == "label":
                        failed_reads.add((batch["judge_version_id"], batch["judge_family"]))
                    log.warning("Reading calibration labels failed: %s", type(error).__name__)

            for batch in pending:
                if batch["kind"] != "cross_check" or (batch["judge_version_id"], batch["judge_family"]) in failed_reads:
                    continue
                set_row = c.execute("SELECT * FROM catalog.judge_sets WHERE id=%s", (batch["set_id"],)).fetchone()
                needed = cal.cross_check_disagreements(c, ws, set_row)
                if batch_approved(c, batch) or any(i["item_id"] not in needed for i in batch["request"]["items"]):
                    c.execute("UPDATE catalog.judge_batches SET state='withdrawn',last_error=NULL WHERE id=%s",
                              (batch["id"],))
                else:
                    push(c, batch, transport)

            for batch in first_batches:
                if (batch["judge_version_id"], batch["judge_family"]) not in failed_reads:
                    second_opinions(c, ws, batch)


def second_opinions(c, workspace_id, batch):
    """A label that differs from the narrative's designed label goes to a different author on the same project."""
    set_row = cal.sets.latest_set(c, workspace_id, batch["judge_version_id"], batch["judge_family"])
    version = c.execute("SELECT * FROM catalog.judge_versions WHERE id=%s", (batch["judge_version_id"],)).fetchone()
    request = batch["request"]
    return cal.queue_cross_check(c, workspace_id, version, set_row, request["project_id"], request["task_ids"])


_started = False


def start(interval=5.0):
    """Background delivery and read-back, like the other RL Gym workers (off with RLGYM_DISPATCHER=off)."""
    global _started
    if _started or os.environ.get("RLGYM_V2", "0") != "1" or os.environ.get("RLGYM_DISPATCHER") == "off":
        return
    if not (os.environ.get("RLGYM_AUTHORING_ANVIL_KEY") or os.environ.get("RLGYM_ANVIL_KEY")):
        return
    _started = True

    def loop():
        while True:
            try:
                tick()
            except Exception as exc:
                log.warning("Calibration link worker failed: %s", type(exc).__name__)
            time.sleep(interval)

    threading.Thread(target=loop, name="rlgym-judge-link", daemon=True).start()
