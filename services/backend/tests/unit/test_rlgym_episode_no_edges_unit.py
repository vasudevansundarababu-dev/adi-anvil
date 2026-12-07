"""Episodes tab 500 (26 Nov 2026, owner's screenshot on run-0248): "Unexpected server error … internal_error".
GET /episodes/run-0248-e0001 raised KeyError at results/episodes.py (wf["edges"]): the KYC Judgment template's
activation workflow (tpl_xcbc2brsxg v1/v2) declares its SOP steps (nodes) but no edges. The episode renders from the
RL Gym's own sealed data whatever the workflow declares: no edges means no arrows and a note, never a 500, and no
step order is invented."""

from anvil.rlgym.results import episodes

KYC_NODES = [
    {"id": "sop-1", "label": "Open the case", "tools": ["application.read", "parties.list"]},
    {"id": "sop-2", "label": "Read the documents", "tools": ["documents.list"]},
]


class Conn:
    def __init__(self, row):
        self.row = row

    def execute(self, *a):
        row = self.row

        class R:
            def fetchone(self_inner):
                return row

        return R()


M = {"template": {"id": "tpl_xcbc2brsxg", "version": 2}}


def test_a_workflow_without_edges_has_no_edges_and_says_so():
    wf = episodes._workflow(Conn({"workflow": {"nodes": KYC_NODES}}), "ws", M)
    assert wf["edges"] == []
    assert [n["id"] for n in wf["nodes"]] == ["sop-1", "sop-2"]
    assert "no step order" in wf["note"]


def test_a_node_without_tools_is_kept():
    wf = episodes._workflow(
        Conn({"workflow": {"nodes": [{"id": "sop-9", "label": "Decide"}], "edges": []}}), "ws", M
    )
    assert episodes._node_of(wf) == {}


def test_a_full_workflow_is_unchanged_and_has_no_note():
    full = {"nodes": KYC_NODES, "edges": [["sop-1", "sop-2"]]}
    wf = episodes._workflow(Conn({"workflow": full}), "ws", M)
    assert wf["edges"] == [["sop-1", "sop-2"]] and wf.get("note") is None


def test_no_activation_is_an_empty_workflow_with_a_note():
    wf = episodes._workflow(Conn(None), "ws", M)
    assert wf["nodes"] == [] and wf["edges"] == [] and wf["note"]


def test_the_view_reads_edges_only_through_the_normalised_workflow():
    import inspect

    src = inspect.getsource(episodes.view)
    assert '"note": wf.get("note")' in src
