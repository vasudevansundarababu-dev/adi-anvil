from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs.openenv import OpenEnvSession
from anvil.rlgym.v3.governed_worker import _verify_native_calls


def test_req_uc1_a299_distinguishes_pre_execution_schema_rejection():
    session = OpenEnvSession.__new__(OpenEnvSession)
    session.generation = 1
    session.bridge = SimpleNamespace(
        call=lambda *_args: {
            "status": 422,
            "body": {"code": "SCHEMA_INVALID", "message": "Invalid recommendation"},
        }
    )
    reply = session.request({"op": "call", "tool": "case.submit_for_review", "args": {}})
    assert reply["native_input_rejected"] is True
    assert reply["ok"] is False and "sequence" not in reply


def test_req_uc1_a299_preserves_native_sequence_and_hash_checks():
    args, output = {"id": "record"}, {"state": "observed"}
    calls = [(3, "read.case", args, output)]
    receipt = {
        "sequence": 3,
        "operation_id": "read.case",
        "arguments_sha256": jcs_sha256(args),
        "output_sha256": jcs_sha256(output),
    }
    _verify_native_calls({"studio_evidence": {"call_log": [receipt]}}, calls)
    for changed in (
        {**receipt, "sequence": 4},
        {**receipt, "arguments_sha256": jcs_sha256({})},
        {**receipt, "output_sha256": jcs_sha256({})},
    ):
        with pytest.raises(GymError, match="differ from the sealed native call log") as error:
            _verify_native_calls({"studio_evidence": {"call_log": [changed]}}, calls)
        assert error.value.code == "HASH_MISMATCH"
