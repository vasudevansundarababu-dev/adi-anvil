import os
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("ANVIL_ROOT", Path(__file__).resolve().parents[4]))
if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key, value)

LOCAL_ORIGIN = "http://127.0.0.1:3202"
PILOT_ORIGIN = "http://127.0.0.1:18082"
PILOT_ISSUER = "http://127.0.0.1:8180/realms/adi-v3-pilot"
C4_ORIGIN = "http://gym.localhost:3202"
C4_ISSUER = "http://127.0.0.1:8280/realms/adi-v3-build"
C4_PROFILES = ("admin", "rl_engineer")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing configuration: {name}")
    return value


def https_origin(name: str, path_prefix: str = "") -> str:
    value = setting(name)
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.hostname in LOOPBACK_HOSTS
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or value.endswith("/")
        or not parts.path.startswith(path_prefix)
        or (not path_prefix and parts.path)
    ):
        raise RuntimeError(f"Unqualified cloud setting: {name}")
    return value


def validate_cloud():
    """HTTPS only; legacy live/email stay off. Harbor has independent admission gates."""
    https_origin("WEB_ORIGIN")
    issuer = https_origin("OIDC_ISSUER", "/realms/")
    if not issuer.rsplit("/realms/", 1)[1] or "/" in issuer.rsplit("/realms/", 1)[1]:
        raise RuntimeError("Unqualified cloud setting: OIDC_ISSUER")
    for flag in ("ANVIL_LIVE_PROVIDERS_ENABLED", "ANVIL_REAL_EMAIL_ENABLED"):
        if os.environ.get(flag, "false") != "false":
            raise RuntimeError(f"{flag} must remain false in cloud mode")
    if os.environ.get("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED", "false") not in {"true", "false"}:
        raise RuntimeError("Unqualified cloud Harbor admission flag")
    if len(setting("ANVIL_SESSION_KEY")) < 32:
        raise RuntimeError("ANVIL_SESSION_KEY too short for cloud mode")


def environment() -> str:
    env = setting("ANVIL_ENV")
    if c4_oidc():
        validate_c4(env)
    elif os.environ.get("RLGYM_PILOT_OIDC_ENABLED") == "true":
        if (env, setting("WEB_ORIGIN"), setting("OIDC_ISSUER")) != (
            "local",
            PILOT_ORIGIN,
            PILOT_ISSUER,
        ):
            raise RuntimeError("Unqualified isolated pilot OIDC origin")
    elif env == "local":
        if setting("WEB_ORIGIN") != LOCAL_ORIGIN:
            raise RuntimeError("Unqualified web origin")
    elif env == "cloud":
        validate_cloud()
    else:
        raise RuntimeError("Development identity/fixture installation is local-only")
    return env


def c4_oidc():
    return os.environ.get("RLGYM_C4_OIDC_ENABLED") == "true"


def validate_c4(env):
    if (
        (env, setting("WEB_ORIGIN"), setting("OIDC_ISSUER"), setting("OIDC_CLIENT_ID"))
        != ("local", C4_ORIGIN, C4_ISSUER, "rlgym-build")
        or len(setting("ANVIL_SESSION_KEY")) < 32
        or not setting("OIDC_CLIENT_SECRET")
    ):
        raise RuntimeError("RL Gym C4 requires the isolated build issuer and browser origin")
    for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL", "WORKER_DATABASE_URL"):
        target = urlsplit(setting(name))
        if (
            (target.scheme, target.hostname, target.port, target.path)
            not in {
                ("postgres", "127.0.0.1", 55443, "/adi_gym_v3_build"),
                ("postgresql", "127.0.0.1", 55443, "/adi_gym_v3_build"),
            }
            or target.query
            or target.fragment
        ):
            raise RuntimeError(f"RL Gym C4 requires the isolated build database for {name}")
    # Owner, 20 Dec 2026: live model calls are allowed on the build (ANVIL_LIVE_PROVIDERS_ENABLED may be true). Each
    # live call still needs its Admin's live approval and, for a V4 run, the person's confirmation. The pilot sign-in,
    # single-operator approval and real email stay off here.
    for name in (
        "RLGYM_PILOT_OIDC_ENABLED",
        "RLGYM_SINGLE_OPERATOR_LIVE",
        "ANVIL_REAL_EMAIL_ENABLED",
    ):
        if os.environ.get(name, "false") != "false":
            raise RuntimeError(f"{name} must be false in the isolated C4 build")
    if os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") not in {"true", "false"}:
        raise RuntimeError("ANVIL_LIVE_PROVIDERS_ENABLED must be true or false in the isolated C4 build")


ENV = environment()
CLOUD = ENV == "cloud"

SINGLE_OPERATOR_PILOT_WORKSPACE = "3981732d-51f5-5fd2-a151-ec2b6687a27d"


def single_operator_live(workspace_id) -> bool:
    """The A170 authorization applies only to the isolated local pilot workspace."""
    return (
        ENV == "local"
        and str(workspace_id) == SINGLE_OPERATOR_PILOT_WORKSPACE
        and os.environ.get("RLGYM_SINGLE_OPERATOR_LIVE", "false") == "true"
    )


def harbor_live_enabled():
    flag = "ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED" if CLOUD else "ANVIL_LIVE_PROVIDERS_ENABLED"
    return os.environ.get(flag, "false") == "true"


def private_file_owner(uid):
    # The Docker-host worker is root; the API owns the same read-only mounted files.
    return uid == os.getuid() or (CLOUD and os.getuid() == 0 and uid == 10001)


def local_only():
    """Synthetic identities, demo projects and compose-based backups never run in cloud."""
    if ENV != "local":
        raise RuntimeError("Development identity/fixture installation is local-only")
