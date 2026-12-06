"""E-012 step 5 (owner's go, 29 Nov 2026): a suite or run pins one policy-library revision.

An environment version that loads its library at run time says so in its registry record (`accepts_library`). For it:
- the suite pins one revision that Studio lists as approved for runs (id, number, sha256), shown on the suite page;
- admission checks that the pin is still approved with the same hash and freezes it in the run manifest; grading uses
  that revision's scorer copy (its hash checked);
- every episode's reset asks the environment for the pinned revision, and the environment's echo must name the same
  revision and hash, or the episode is blocked (never a pass); every sealed bundle records the revision.
An environment version without `accepts_library` keeps its baked-in library exactly as before; a pin on such a version
is refused at admission (it couldn't be served).

The field names are the RL Gym's proposal to Studio (29 Nov 2026); they live only here, so an agreed rename is one edit.
"""

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError

ACCEPTS = "accepts_library"
REVISIONS_PATH = "/versions/{vid}/library-revisions"
RESET_FIELD = "library_revision"
ECHO_FIELD = "library_revision"
UNAVAILABLE = "library_revision_unavailable"
PIN_FIELDS = (
    "revision_id",
    "number",
    "sha256",
    "project_id",
    "rule_count",
    "approved_for_runs_at",
    "approved_by_role",  # Studio 31861b5: "admin" (the owner approves as Admin)
)
# The C1 format names RL Gym can grade (Studio 9a0b179 sends Authoring's export name). Any other declared format is
# refused at the suite and at admission: never loaded and graded on a guess.
FORMATS = ("adi.utility.policy-library.v1.1",)


def format_problem(accepts):
    """Why an environment's declared library format can't be used, or None."""
    fmt = (accepts or {}).get("format")
    if fmt in FORMATS:
        return None
    return f"The environment loads library format {fmt!r}; RL Gym grades only {', '.join(FORMATS)}"


def short(sha256):
    return (sha256 or "")[:12]


def label(pin):
    """ "Revision 4 · 3f2a9c1b0d7e" (or the id when the number isn't known)."""
    if not pin:
        return None
    head = f"Revision {pin['number']}" if pin.get("number") is not None else pin["revision_id"]
    return f"{head} · {short(pin.get('sha256'))}"


def accepts(version):
    """What the environment version says it loads at run time ({project_id, fact_catalog_version, format}), or None for
    a version that carries its own library. Read from the live registry record (the mirror doesn't keep it)."""
    if version.get(ACCEPTS) is not None:
        return version[ACCEPTS] or None
    try:
        rec = integrations.registry_get(
            f"/versions/{version['id']}", timeout=10, base=version.get("registry")
        )
    except GymError:
        return None
    return rec.get(ACCEPTS) or None


def approved(version):
    """Revisions Studio lists as approved for runs on this environment version, newest first. Raises GymError when
    the list can't be read (admission then blocks; the suite page says why)."""
    got = integrations.registry_get(
        REVISIONS_PATH.format(vid=version["id"]),
        audience="scorer",
        timeout=15,
        base=version.get("registry"),
    )
    out = []
    for r in got.get("revisions") or []:
        if not isinstance(r, dict) or not r.get("revision_id") or not r.get("sha256"):
            continue
        out.append({k: r.get(k) for k in PIN_FIELDS})
    return sorted(out, key=lambda r: -(r.get("number") or 0))


def pin_problem(pin, revisions):
    """Why a pin can't be used with the approved list, or None. A revision that is no longer listed, or that is listed
    with another hash, is never used."""
    match = next((r for r in revisions if r["revision_id"] == pin["revision_id"]), None)
    if match is None:
        return f"{label(pin)} is not approved for runs on this environment version"
    if match["sha256"] != pin["sha256"]:
        return f"{label(pin)}: Studio now lists it with another hash ({short(match['sha256'])})"
    return None


def manifest_part(pin):
    """What the run manifest freezes (and every receipt repeats)."""
    return {k: pin.get(k) for k in ("revision_id", "number", "sha256")}


def reset_body(pinned):
    """The /reset body that asks for the pinned revision; None (an empty reset, as before) without a pin. Studio
    (9a0b179): the library travels inline, the scorer copy whose hash admission checked, because the image makes no
    network call. Without it, the image looks in its own ADI_LIBRARY_DIR."""
    if not pinned:
        return None
    body = {"revision_id": pinned["revision_id"], "sha256": pinned["sha256"]}
    if pinned.get("library") is not None:
        body["library"] = pinned["library"]
    return {RESET_FIELD: body}


def with_library(pin, judgment):
    """The pin a session sends: the pin plus the frozen library of the same revision (from the run manifest's or the
    verification run's judgment part, whose hash is the pin's), or None without a pin."""
    if not pin:
        return None
    lib = (judgment or {}).get("library")
    same = lib is not None and (judgment or {}).get("library_sha256") == pin["sha256"]
    return {**pin, **({"library": lib} if same else {})}


def served(pinned, observation):
    """The environment's echo of the revision policy.read now serves, checked against the pin. Raises GymError
    (LIBRARY_REVISION_BLOCKED: the episode errors, is not retried and never scores as a pass) when the echo is missing
    or names another revision or hash."""
    echo = (observation or {}).get(ECHO_FIELD)
    if not isinstance(echo, dict):
        raise GymError(
            "LIBRARY_REVISION_BLOCKED",
            f"Blocked: the environment didn't say which library revision it loaded (pinned {label(pinned)})",
        )
    if echo.get("revision_id") != pinned["revision_id"] or echo.get("sha256") != pinned["sha256"]:
        raise GymError(
            "LIBRARY_REVISION_BLOCKED",
            f"Blocked: the environment loaded {echo.get('revision_id')} · {short(echo.get('sha256'))}, "
            f"not the pinned {label(pinned)}",
        )
    return {k: echo.get(k) for k in ("revision_id", "sha256", "rule_count") if k in echo}
