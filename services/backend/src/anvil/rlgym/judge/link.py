"""The trusted link to Authoring for calibration batches: the RL Gym pushes, and reads labels back.

It uses the existing RL Gym -> Authoring export link (RLGYM_FORGE_URL with RLGYM_AUTHORING_ANVIL_KEY); no new key.
Transient failures stay pending. Prepare judge calibration can requeue refused batches without changing their identity.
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
        final = 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429)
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
        r = client.get(f"{forge_url()}{PUSH}/{batch['id']}/labels", headers={"Authorization": f"Bearer {_key()}"})
    if r.status_code != 200:
        raise GymError("FORGE_UNAVAILABLE", f"Authoring answered {r.status_code} for the labels")
    return cal.save_labels(c, workspace_id, batch, r.json()["labels"])


def requeue_refused(c, workspace_id, version_id):
    """Give the refused batches a new delivery attempt budget, using the stored requests and batch IDs."""
    c.execute(
        """UPDATE catalog.judge_batches b SET state='pending',attempts=0,last_error=NULL
           FROM catalog.judge_sets s
           WHERE b.workspace_id=%s AND s.workspace_id=b.workspace_id AND s.id=b.set_id
             AND s.judge_version_id=%s AND b.state='refused'""",
        (workspace_id, version_id),
    )


def tick(transport=None):
    """Deliver pending batches and read labels of delivered ones, in every workspace."""
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            for batch in c.execute(
                """SELECT b.* FROM catalog.judge_batches b
                   JOIN catalog.judge_sets s ON s.id=b.set_id AND s.workspace_id=b.workspace_id
                   JOIN catalog.judge_versions v ON v.id=s.judge_version_id AND v.workspace_id=b.workspace_id
                   JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
                   WHERE b.workspace_id=%s AND b.state='pending' AND b.attempts < 20 AND p.state<>'archived'
                   ORDER BY b.created_at,b.id LIMIT 20 FOR UPDATE OF b SKIP LOCKED""",
                (workspace["id"],),
            ).fetchall():
                push(c, batch, transport)
            for batch in c.execute(
                """SELECT b.* FROM catalog.judge_batches b
                   JOIN catalog.judge_sets s ON s.id=b.set_id AND s.workspace_id=b.workspace_id
                   JOIN catalog.judge_versions v ON v.id=s.judge_version_id AND v.workspace_id=b.workspace_id
                   JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
                   WHERE b.workspace_id=%s AND b.state='delivered' AND p.state<>'archived'
                   AND (SELECT count(*) FROM catalog.judge_labels l WHERE l.batch_id=b.id)
                       < jsonb_array_length(b.request->'items')
                   ORDER BY b.created_at""",
                (workspace["id"],),
            ).fetchall():
                try:
                    if read_labels(c, workspace["id"], batch, transport) and batch["kind"] == "label":
                        second_opinions(c, workspace["id"], batch)
                except (GymError, httpx.HTTPError) as error:
                    log.warning("Reading calibration labels failed: %s", type(error).__name__)


def second_opinions(c, workspace_id, batch):
    """A label that differs from the narrative's designed label goes to a different author on the same project."""
    set_row = c.execute("SELECT * FROM catalog.judge_sets WHERE id=%s", (batch["set_id"],)).fetchone()
    version = c.execute("SELECT * FROM catalog.judge_versions WHERE id=%s", (set_row["judge_version_id"],)).fetchone()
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
