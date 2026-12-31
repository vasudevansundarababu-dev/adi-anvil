"""Provision one isolated Fineract copy from a verified bank snapshot."""

import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from anvil.rlgym.catalog import bank_snapshot, registry
from anvil.rlgym.common import require
from anvil.rlgym.runs import images, openenv

_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
_POSTGREST_IMAGE = "sha256:ffef8afee67c1496cf617f21720073295ea5cf8809e8b9b9c1adbb58853f68fe"
_SATELLITES = {
    "compliance": (
        "authority_request", "exemption", "information_sharing_314b", "monitoring_scenario", "prior_filing",
        "risk_rating_history", "screening_run", "watchlist_entry",
    ),
    "payments": ("payment_message",),
    "reference": ("calendar_day", "country"),
}
_DOCUMENT_PREFIXES = ("tenant/content/documents/", "tenant/content/clients/", "tenant/content/savings/")


def _docker(args, *, source=None, output=None, timeout=120):
    executable = images.docker()
    require(executable, "CONTENT_BLOCKED", "Docker is required for isolated bank tenants")
    result = subprocess.run(
        [executable, *args], stdin=source, stdout=output or subprocess.PIPE,
        stderr=subprocess.PIPE, check=False, timeout=timeout,
    )
    require(result.returncode == 0, "CONTENT_BLOCKED", "The isolated bank tenant operation failed")
    return result.stdout


def _remove(args):
    subprocess.run(
        [images.docker(), *args], capture_output=True, check=False, timeout=30,
    )


def _local_image(ref, purpose):
    digest = openenv.local_image_id(ref) if ref else None
    require(digest and _IMAGE_ID.fullmatch(digest), "CONTENT_BLOCKED",
            f"The pinned {purpose} image is required in local Docker")
    return digest


def _wait_for_postgres(container):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = images._run(
            ["exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres",
             "-d", "fineract_tenants"], timeout=5,
        )
        if result.returncode == 0:
            return
        time.sleep(0.5)
    require(False, "CONTENT_BLOCKED", "The isolated Postgres instance did not start")


def _start_satellites(database, tenant, network, cleanup):
    """Expose only mapped read tables inside this disposable tenant's network."""
    command = ["exec", database, "psql", "-U", "postgres", "-d", tenant,
               "-v", "ON_ERROR_STOP=1", "-At", "-c"]
    supported = [
        f"{schema}.{table}" for schema, tables in _SATELLITES.items() for table in tables
        if _docker([*command, f"SELECT to_regclass('{schema}.{table}') IS NOT NULL"]).strip() == b"t"
    ]
    if not supported:
        return None
    image = _local_image(_POSTGREST_IMAGE, "PostgREST")
    role, password = "bank_reader", secrets.token_urlsafe(24)
    schemas = ",".join(sorted({table.split(".")[0] for table in supported}))
    tables = ", ".join(supported)
    _docker([*command, (
        f"CREATE ROLE {role} LOGIN PASSWORD '{password}'; "
        f"ALTER ROLE {role} SET default_transaction_read_only = on; "
        f"GRANT USAGE ON SCHEMA {schemas} TO {role}; "
        f"GRANT SELECT ON {tables} TO {role}"
    )])
    name = f"rlgym-{tenant}-satellites"
    cleanup.callback(_remove, ["rm", "-f", "-v", name])
    _docker([
        "run", "-d", "--pull", "never", "--network", network, "--name", name,
        "-e", f"PGRST_DB_URI=postgresql://{role}:{password}@{database}:5432/{tenant}",
        "-e", f"PGRST_DB_ANON_ROLE={role}", "-e", f"PGRST_DB_SCHEMAS={schemas}", image,
    ])
    return f"http://{name}:3000"


@contextmanager
def restore(bank, guard, *, database_only=False):
    """Restore and scan the actual database before starting Fineract.

    A single-tenant Fineract instance performs registration at startup. No
    connection to an existing tenant store or bank database is used.
    """
    with ExitStack() as cleanup:
        directory = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="rlgym-bank-")))
        manifest = bank_snapshot.stage_restore(bank, directory)
        fineract = manifest.get("fineract") or {}
        fineract_id = fineract.get("image_id")
        if not database_only:
            require(isinstance(fineract_id, str) and _IMAGE_ID.fullmatch(fineract_id)
                    and _local_image(fineract_id, "Fineract") == fineract_id,
                    "HASH_MISMATCH", "The snapshot's pinned Fineract image is unavailable")
        postgres = _local_image(os.environ.get("RLGYM_BANK_POSTGRES_IMAGE", "postgres:16"), "Postgres")
        tenant = "bank" + secrets.token_hex(8)
        network, database, server = (f"rlgym-{tenant}-{name}" for name in ("net", "db", "fineract"))
        password = secrets.token_urlsafe(24)

        _docker(["network", "create", "--internal", network])
        cleanup.callback(_remove, ["network", "rm", network])
        cleanup.callback(_remove, ["rm", "-f", "-v", database])
        _docker([
            "run", "-d", "--pull", "never", "--network", network, "--name", database,
            "-e", "POSTGRES_DB=fineract_tenants", "-e", f"POSTGRES_PASSWORD={password}", postgres,
        ])
        _wait_for_postgres(database)
        _docker(["exec", database, "createdb", "-U", "postgres", tenant])
        with (directory / "tenant/tenant.dump").open("rb") as source:
            _docker([
                "exec", "-i", database, "pg_restore", "--exit-on-error", "--no-owner",
                "--no-privileges", "-U", "postgres", "-d", tenant,
            ], source=source, timeout=300)
        guard.require_tenant(lambda output: _docker(
            ["exec", database, "pg_dump", "--no-owner", "--no-privileges", "-U", "postgres", "-d", tenant],
            output=output, timeout=300,
        ), directory)

        if database_only:
            yield {"directory": directory, "database": database, "tenant": tenant, "manifest": manifest}
            return

        documents = directory / "tenant/content/documents"
        if not documents.is_dir() and any((documents.parent / entity).is_dir() for entity in ("clients", "savings")):
            documents = documents.parent
        documents.mkdir(parents=True, exist_ok=True)
        content = f"/bank-content/{tenant}/documents"
        require("," not in str(documents), "CONTENT_BLOCKED", "Invalid document staging path")
        env = {
            "FINERACT_HIKARI_JDBC_URL": f"jdbc:postgresql://{database}:5432/fineract_tenants",
            "FINERACT_HIKARI_USERNAME": "postgres",
            "FINERACT_HIKARI_PASSWORD": password,
            "FINERACT_DEFAULT_TENANTDB_HOSTNAME": database,
            "FINERACT_DEFAULT_TENANTDB_UID": "postgres",
            "FINERACT_DEFAULT_TENANTDB_PWD": password,
            "FINERACT_DEFAULT_TENANTDB_IDENTIFIER": tenant,
            "FINERACT_DEFAULT_TENANTDB_NAME": tenant,
            "FINERACT_DEFAULT_TENANTDB_DESCRIPTION": tenant,
            "FINERACT_DEFAULT_TENANTDB_TIMEZONE": fineract.get("tenant_timezone", "UTC"),
            "FINERACT_CONTENT_FILESYSTEM_ROOT_FOLDER": "/bank-content",
            "FINERACT_SERVER_SSL_ENABLED": "false",
            "FINERACT_SERVER_PORT": "8080",
        }
        cleanup.callback(_remove, ["rm", "-f", "-v", server])
        _docker([
            "run", "-d", "--pull", "never", "--network", network, "--name", server,
            "--mount", f"type=bind,src={documents},dst={content}",
            *(flag for key, value in env.items() for flag in ("-e", f"{key}={value}")), fineract_id,
        ])
        postgrest_url = _start_satellites(database, tenant, network, cleanup)
        yield {
            "directory": directory, "database": database, "network": network,
            "fineract_url": f"http://{server}:8080/fineract-provider/api/v1",
            "postgrest_url": postgrest_url, "tenant": tenant, "manifest": manifest,
        }


class CheckedBridge:
    """Apply the episode's private filter on every service response."""

    def __init__(self, bridge, guard):
        self.bridge, self.guard = bridge, guard

    @property
    def deadline(self):
        return self.bridge.deadline

    def call(self, *args, **kwargs):
        result = self.bridge.call(*args, **kwargs)
        self.guard.require_response(result)
        return result


@contextmanager
def environment(environment, bank, guard):
    """Start the registered OCI image against its own restored tenant."""
    metadata = registry.environment_service(environment)
    recipe = openenv.recipe(environment, content_at_reset=True)
    image = openenv.check_image(environment, recipe)
    with restore(bank, guard) as tenant, ExitStack() as cleanup:
        directory = tenant["directory"]
        session = directory / "session.json"
        manifest = tenant["manifest"]
        documents_scanned = "documents" in manifest["leak_check"]["searched"]
        session.write_text(json.dumps({
            "catalog_id": metadata["catalog_id"], "catalog_version": metadata["catalog_version"],
            "tenant": tenant["tenant"], "fineract_url": tenant["fineract_url"],
            "postgrest_url": tenant["postgrest_url"],
            "username": "mifos", "password": "password",
            "bank_clock": manifest["bank_clock"], "office": manifest["office"],
            "document_hashes": [file["sha256"] for file in manifest["files"]
                                if documents_scanned and file["path"].startswith(_DOCUMENT_PREFIXES)],
            "case_file_hashes": {file["path"]: file["sha256"] for file in manifest["files"]
                                 if file["path"].startswith("case-files/")},
            "time_zone": (manifest.get("fineract") or {}).get("tenant_timezone", "UTC"),
            "gl_check": manifest["gl_check"],
        }))
        session.chmod(0o444)
        name = f"rlgym-{tenant['tenant']}-service"
        cleanup.callback(_remove, ["rm", "-f", "-v", name])
        _docker([
            "run", "-d", "--pull", "never", "--network", tenant["network"], "--name", name,
            "--read-only", "--tmpfs", "/tmp:size=16m", "--cap-drop", "ALL", "--security-opt",
            "no-new-privileges", "--memory", "512m", "--cpus", "1", "--pids-limit", "64",
            "--mount", f"type=bind,src={session},dst=/run/bank/session.json,readonly",
            "--mount", f"type=bind,src={directory / 'environment'},dst=/run/bank/environment,readonly",
            "-e", f"BANK_PORT={recipe['port']}", image,
        ])
        running = _docker(["inspect", "--format", "{{.Image}}", name]).decode().strip()
        require(running == image, "HASH_MISMATCH", "The running bank service differs from the registered image")
        bridge = openenv.Bridge(name, recipe["port"], time.monotonic() + 900)
        cleanup.callback(bridge.close)
        checked = CheckedBridge(bridge, guard)
        checked.rule_container = name if metadata["catalog_version"] == 3 or any(
            operation["operation_id"] == "rule.run" for operation in environment.get("operations", [])
        ) else None
        deadline = time.monotonic() + 165
        readiness = None
        while time.monotonic() < deadline and images.instance_alive(name):
            response = checked.call("GET", recipe["ready_path"], timeout=5)
            if response.get("status") == 200 and (response.get("body") or {}).get("ready"):
                readiness = response["body"]
                break
            time.sleep(0.5)
        require(readiness, "CONTENT_BLOCKED", "The bank service did not pass the fresh-tenant GL check")
        require(
            readiness.get("environment_service") == metadata
            and not openenv.admit(environment, recipe, readiness, content_at_reset=True),
            "HASH_MISMATCH", "The running bank service differs from its registration",
        )
        yield checked
