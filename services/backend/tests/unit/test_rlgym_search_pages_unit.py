"""B (owner, 26 Nov 2026): "Add search buttons and Pagination to Live approvals, Environments, Evaluators, Templates,
Models and Keys". One search box (name, id, provider, status) and obvious filters (approvals: active, revoked,
expired); server-side pages of 25 with a page count and next/prev; the URL keeps the query and page. Keys stay masked.
A caller that sends no `page` (pickers, other pages) still gets every item, as before."""

import inspect
from pathlib import Path

import pytest

from anvil.rlgym.common import GymError, paginate

ROWS = [
    {
        "id": f"m-{i:02d}",
        "name": f"Model {i}",
        "provider": "anthropic" if i % 2 else "together",
        "state": "active" if i % 3 else "revoked",
    }
    for i in range(60)
]
FIELDS = ("id", "name", "provider", "state")


def test_without_a_page_every_item_comes_back_as_before():
    out = paginate(ROWS, page=None, q=None, fields=FIELDS)
    assert out == {"items": ROWS}


def test_pages_of_10_with_a_count():
    """D-120 (owner, 27 Nov 2026: "D120 -- 10"): 10 rows a page."""
    p1 = paginate(ROWS, page=1, fields=FIELDS)
    assert [r["id"] for r in p1["items"]] == [f"m-{i:02d}" for i in range(10)]
    assert p1["page"] == {"number": 1, "per_page": 10, "total": 60, "pages": 6, "q": None}
    p6 = paginate(ROWS, page=6, fields=FIELDS)
    assert len(p6["items"]) == 10 and p6["page"]["number"] == 6


def test_a_page_past_the_end_is_the_last_page_and_zero_items_is_one_page():
    assert paginate(ROWS, page=9, fields=FIELDS)["page"]["number"] == 6
    empty = paginate([], page=1, fields=FIELDS)
    assert empty["items"] == [] and empty["page"]["pages"] == 1 and empty["page"]["total"] == 0


def test_search_matches_any_named_field_case_insensitively_then_pages():
    out = paginate(ROWS, page=1, q="TOGETHER", fields=FIELDS)
    assert out["page"]["total"] == 30 and all(r["provider"] == "together" for r in out["items"])
    assert paginate(ROWS, page=1, q="m-07", fields=FIELDS)["page"]["total"] == 1
    assert paginate(ROWS, page=1, q="revoked", fields=FIELDS)["page"]["total"] == 20


def test_search_reads_only_the_named_fields():
    rows = [{"id": "k-1", "name": "Anthropic key", "secret_ref": "local-store:abc"}]
    assert paginate(rows, page=1, q="local-store", fields=("id", "name"))["page"]["total"] == 0


def test_a_bad_page_is_a_validation_error():
    with pytest.raises(GymError):
        paginate(ROWS, page=0, fields=FIELDS)


@pytest.mark.parametrize(
    "module,route",
    [
        ("anvil.rlgym.routes", '"/catalog/environments"'),
        ("anvil.rlgym.routes", '"/catalog/evaluators"'),
        ("anvil.rlgym.routes", '"/templates"'),
        ("anvil.rlgym.systems.routes", '"/systems"'),
        ("anvil.rlgym.systems.routes", '"/live/approvals"'),
        ("anvil.rlgym.systems.routes", '"/keys"'),
    ],
)
def test_each_list_route_pages(module, route):
    import importlib

    src = inspect.getsource(importlib.import_module(module))
    start = src.index(f"@r.get(W + {route})")
    body = src[start : src.index("@r.", start + 10)]
    assert "page: int | None = None" in body and "paginate(" in body


def test_approvals_filter_by_state_and_keys_stay_masked():
    from anvil.rlgym.systems import routes

    src = inspect.getsource(routes)
    start = src.index('@r.get(W + "/live/approvals")')
    body = src[start : src.index("@r.", start + 10)]
    assert "state: str | None = None" in body and 'r["state"] == state' in body
    start = src.index('@r.get(W + "/keys")')
    body = src[start : src.index("@r.", start + 10)]
    assert "service.list_keys(" in body and "secret" not in body.replace("secrets", "")


def test_the_six_pages_have_search_pager_and_url_state():
    web = Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym"
    ui = (web / "ui.tsx").read_text()
    assert "export function Pager(" in ui and "export function useListQuery(" in ui
    admin = (web / "Admin.tsx").read_text()
    models = (web / "Models.tsx").read_text()
    live = (web / "Live.tsx").read_text()
    for name, src, count in (
        ("Admin (environments, evaluators, templates)", admin, 3),
        ("Models (models, keys)", models, 2),
        ("Live approvals", live, 1),
    ):
        assert src.count("useListQuery(") >= count, name
        assert src.count("<Pager ") >= count, name
    assert "Search approvals" in live and "Search keys" in models
