import json
from pathlib import Path

import pytest

from timetrace.contract import Contract, ContractError

CONTRACTS = Path(__file__).parents[1] / "contracts"


def test_contract_rejects_unknown_method():
    dispatch = Contract({"shell": lambda _: "forbidden", "status": lambda _: {}}).dispatch
    request = {"id": 1, "v": 1, "method": "shell", "params": {}}
    assert dispatch(request)["error"]["code"] == "unknown_method"
    for version in [2, True, 1.0, "1"]:
        reply = dispatch({**request, "method": "status", "v": version})
        assert reply["id"] == 1
        assert reply["error"]["code"] == "unsupported_version"


@pytest.mark.parametrize("invalid", [
    {"method": []}, {"params": []}, {"params": None}, {"id": False},
    {"id": 2**53}, {"extra": "value"},
])
def test_contract_rejects_malformed_requests(invalid):
    request = {"id": 1, "v": 1, "method": "status", "params": {}}
    dispatch = Contract({"status": lambda _: pytest.fail("invalid request reached handler")}).dispatch
    assert dispatch({**request, **invalid})["error"]["code"] == "invalid_request"
    assert dispatch(None)["error"]["code"] == "invalid_request"


def test_overview_round_trip():
    example = json.loads((CONTRACTS / "fixtures/overview.json").read_text())

    def summary(params):
        assert params["gameMode"] == "screen"
        assert params["endMs"] - params["startMs"] == 14 * 86400000
        return {"appsMs": 302400000, "presenceMs": 280800000}

    assert Contract({"summary": summary}).dispatch(example["request"]) == example["reply"]


def test_schema_methods_are_routable():
    methods = json.loads((CONTRACTS / "api.json").read_text())["$defs"]["method"]["enum"]
    dispatch = Contract({name: lambda _, value=name: value for name in methods}).dispatch
    for name in methods:
        request = {"id": 10, "v": 1, "method": name, "params": {}}
        assert dispatch(request) == {"id": 10, "result": name}


def test_dispatch_handles_missing_and_failed_handlers():
    def edit(_):
        raise ContractError("conflict", "Изменение устарело")

    def status(_):
        raise RuntimeError("private path")

    dispatch = Contract({"edit": edit, "status": status}).dispatch
    request = {"id": 4, "v": 1, "method": "edit", "params": {}}
    assert dispatch(request) == {
        "id": 4, "error": {"code": "conflict", "message": "Изменение устарело"}
    }
    assert dispatch({**request, "method": "app"})["error"]["code"] == "unavailable"
    reply = dispatch({**request, "method": "status"})
    assert reply["error"]["code"] == "internal_error"
    assert "private path" not in str(reply)
