"""The v1 export path's source, for the tests that check what it does: receive_export and the steps it shares with the
v2 export (projects/export_v2.py), in the order receive_export calls them."""

import inspect

from anvil.rlgym.projects import service as projects

STEPS = (
    "receive_export",
    "check_export_fields",
    "replayed_export",
    "active_template",
    "project_for_export",
    "finish_export",
)


def export_source():
    return "\n".join(inspect.getsource(getattr(projects, name)) for name in STEPS)


def calls_in_order(src, *calls):
    """True when each call appears in `src`, in this order."""
    at = [src.find(c) for c in calls]
    return all(i >= 0 for i in at) and at == sorted(at)
