"""Model-driven read-only query orchestration; all adapters are local test doubles."""
from copy import deepcopy

import pytest

from backend import site_adapters
from backend.tests.test_assistant import ask, gateway
from backend.tests.test_handover_api import client, create, settings


def tool(module="alerts", **arguments):
    return {"name": "query_latest", "arguments": dict(module=module, **arguments)}


def request(*modules):
    return {"tool_calls": [tool(module) for module in modules]}


def answer(*ids):
    return {"answer": "依据本次只读查询回答", "evidence_ids": list(ids)}


@pytest.fixture
def queries(monkeypatch):
    state = {"calls": [], "results": {}, "on_run": None}

    def run(self, module):
        state["calls"].append(module)
        if state["on_run"]:
            state["on_run"](module)
        if module in state["results"]:
            return deepcopy(state["results"][module])
        return {"module": module, "label": "测试模块", "status": "ok", "source": "sample",
                "queried_at": "2026-11-09T09:00:00+08:00",
                "scope": {"handover_date": self.record["handover_date"], "handover": self.record["handover"]},
                "truncated": False, "facts": {"record_total": 1, "evidence_total": 1, "evidence_omitted": 0},
                "evidence": [{"id": "latest:" + module + ":1", "module": module, "title": "最新"}]}

    monkeypatch.setattr("backend.app.assistant.LatestQueries.run", run)
    return state


def script(monkeypatch, *steps):
    calls = []

    def run(**kwargs):
        index = len(calls)
        calls.append(deepcopy(kwargs))
        assert index < len(steps), "unexpected extra model call"
        step = steps[index]
        return step(kwargs) if callable(step) else deepcopy(step)

    monkeypatch.setattr(site_adapters, "answer_assistant", run)
    return calls


def database_state(client):
    store = client.app.extensions["handover_service"].store
    with store.connection() as connection:
        # Target SQLite 3.24 predates the sqlite_schema alias. Discover every
        # actual business table via sqlite_master, including reminder tables.
        names = [row["name"] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: sorted((tuple(row) for row in connection.execute(
            'SELECT * FROM "' + name.replace('"', '""') + '"')), key=repr) for name in names}


def change_record(client, record, deleted=False):
    store = client.app.extensions["handover_service"].store
    with store.connection(write=True) as connection:
        saved = store.get(connection, record["id"])
        if deleted:
            saved["deleted_at"] = "2026-11-09T09:00:00+08:00"
        store.save(connection, saved)


def assert_error(response, code, status=502):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert "answer" not in response.json()


def test_query_round_uses_separate_live_evidence_returns_metadata_and_never_writes(client, gateway, queries, monkeypatch):
    record = create(client, scenario="sample")
    before = database_state(client)
    calls = script(monkeypatch, request("alerts"), answer("latest:alerts:1"))
    response = ask(client, record, question="请查最新告警")
    assert response.status_code == 200, response.text
    assert queries["calls"] == ["alerts"] and len(calls) == 2
    initial, queried = [call["context"] for call in calls]
    assert initial["tools"] and initial["live_queries"] == []
    assert initial["query_budget"]["remaining_modules"] == 4
    assert queried["query_budget"]["remaining_modules"] == 3
    assert queried["context"] == initial["context"] and queried["facts"] == initial["facts"]
    assert queried["evidence"] == initial["evidence"]
    assert queried["live_queries"][0]["evidence"][0]["id"] == "latest:alerts:1"
    result = response.json()
    assert result["context"]["source"] == "sample"
    assert result["evidence"] == [{"id": "latest:alerts:1", "module": "alerts", "title": "最新"}]
    assert result["queries"] == [{"module": "alerts", "label": "测试模块", "status": "ok", "source": "sample",
                                   "queried_at": "2026-11-09T09:00:00+08:00",
                                   "scope": {"handover_date": record["handover_date"], "handover": record["handover"]},
                                   "truncated": False}]
    assert database_state(client) == before


@pytest.mark.parametrize("invalid", [
    None, "query_latest", {}, {"name": "send_notice", "arguments": {"module": "alerts"}},
    {"name": "query_latest", "arguments": "alerts"},
    {"name": "query_latest", "arguments": {}}, tool("unknown"), tool(None), tool(["alerts"]),
    tool("alerts", url="https://untrusted.invalid"), tool("alerts", sql="DROP TABLE handovers"),
    dict(tool(), function="recollect"),
])
def test_any_invalid_tool_rejects_whole_round_before_even_valid_query(client, gateway, queries, monkeypatch, invalid):
    record = create(client)
    before = database_state(client)
    calls = script(monkeypatch, {"tool_calls": [tool("alerts"), invalid]})
    assert_error(ask(client, record), "ASSISTANT_INVALID_TOOL_REQUEST")
    assert queries["calls"] == [] and len(calls) == 1
    assert database_state(client) == before


@pytest.mark.parametrize("result", [
    {"tool_calls": []}, {"tool_calls": None}, {"tool_calls": {}},
    {"tool_calls": [tool()] * 5},
    {"tool_calls": [tool()], "answer": "抢先回答", "evidence_ids": []},
])
def test_invalid_tool_envelope_cannot_start_a_query(client, gateway, queries, monkeypatch, result):
    script(monkeypatch, result)
    assert_error(ask(client, create(client)), "ASSISTANT_INVALID_TOOL_REQUEST")
    assert queries["calls"] == []


def test_four_distinct_modules_fit_two_rounds_and_three_model_calls(client, gateway, queries, monkeypatch):
    calls = script(monkeypatch, request("alerts", "batch"), request("online", "todos"), answer("latest:todos:1"))
    response = ask(client, create(client))
    assert response.status_code == 200, response.text
    assert queries["calls"] == ["alerts", "batch", "online", "todos"]
    assert len(calls) == 3 and calls[-1]["context"]["query_budget"]["remaining_modules"] == 0
    assert calls[-1]["context"]["query_budget"]["remaining_rounds"] == 0
    assert len(response.json()["queries"]) == 4


def test_fifth_distinct_module_rejects_entire_second_round(client, gateway, queries, monkeypatch):
    calls = script(monkeypatch, request("alerts", "batch"), request("online", "todos", "inspection"))
    assert_error(ask(client, create(client)), "ASSISTANT_QUERY_LIMIT")
    assert queries["calls"] == ["alerts", "batch"] and len(calls) == 2


def test_duplicates_reuse_one_cached_result_within_and_between_rounds(client, gateway, queries, monkeypatch):
    calls = script(monkeypatch, request("alerts", "alerts"), request("alerts"), answer("latest:alerts:1"))
    response = ask(client, create(client))
    assert response.status_code == 200, response.text
    assert queries["calls"] == ["alerts"] and len(calls) == 3
    assert len(response.json()["queries"]) == 1
    assert all(len(call["context"]["live_queries"]) == 1 for call in calls[1:])


@pytest.mark.parametrize("status", ["error", "no_data", "unconfigured"])
def test_failed_query_is_cached_as_unknown_without_retries_or_old_snapshot_fallback(client, gateway, queries, monkeypatch, status):
    record = create(client, scenario="sample")
    queries["results"]["alerts"] = {"module": "alerts", "label": "告警", "status": status, "source": "sample",
        "queried_at": "2026-11-09T09:00:00+08:00", "scope": {"handover_date": record["handover_date"], "handover": record["handover"]},
        "truncated": False, "facts": None, "evidence": [], "message": "本次查询不可用"}
    calls = script(monkeypatch, request("alerts"), request("alerts"), answer())
    response = ask(client, record)
    assert response.status_code == 200, response.text
    assert queries["calls"] == ["alerts"]
    assert calls[-1]["context"]["live_queries"][0]["facts"] is None
    assert calls[-1]["context"]["live_queries"][0]["evidence"] == []
    assert response.json()["queries"][0]["status"] == status


def test_third_tool_round_is_rejected_even_if_it_only_requests_cached_module(client, gateway, queries, monkeypatch):
    calls = script(monkeypatch, request("alerts"), request("alerts"), request("alerts"))
    assert_error(ask(client, create(client)), "ASSISTANT_QUERY_LIMIT")
    assert queries["calls"] == ["alerts"] and len(calls) == 3


@pytest.mark.parametrize("deleted,status,code", [(False, 409, "STALE_VERSION"), (True, 404, "NOT_FOUND")])
def test_record_change_during_model_call_stops_requested_queries(client, gateway, queries, monkeypatch, deleted, status, code):
    record = create(client)

    def changing(kwargs):
        change_record(client, record, deleted)
        return request("alerts")

    calls = script(monkeypatch, changing)
    assert_error(ask(client, record), code, status)
    assert queries["calls"] == [] and len(calls) == 1


def test_record_change_during_first_query_stops_rest_of_batch_and_further_model_calls(client, gateway, queries, monkeypatch):
    record = create(client)
    queries["on_run"] = lambda module: change_record(client, record)
    calls = script(monkeypatch, request("alerts", "batch"))
    assert_error(ask(client, record), "STALE_VERSION", 409)
    assert queries["calls"] == ["alerts"] and len(calls) == 1


def test_model_input_mutation_cannot_change_future_context_cache_permissions_or_returned_evidence(client, gateway, queries, monkeypatch):
    original = {}
    history = [{"role": "user", "content": "前一个问题"}, {"role": "assistant", "content": "前一个回答"}]

    def first(kwargs):
        original.update(deepcopy(kwargs["context"]))
        context = kwargs["context"]
        context["context"]["source"] = "forged-source"
        context["facts"].clear()
        context["tools"].clear()
        context["query_budget"] = {"unlimited": True}
        context["live_queries"].append({"module": "fake", "evidence": [{"id": "forged"}]})
        context["evidence"][0]["title"] = "forged-title"
        kwargs["history"][0]["content"] = "forged-history"
        return request("alerts")

    def second(kwargs):
        context = kwargs["context"]
        assert context["context"] == original["context"] and context["facts"] == original["facts"]
        assert context["tools"] == original["tools"] and context["evidence"] == original["evidence"]
        assert "unlimited" not in context["query_budget"] and kwargs["history"] == history
        assert [query["module"] for query in context["live_queries"]] == ["alerts"]
        context["live_queries"][0]["evidence"][0]["title"] = "forged-latest-title"
        context["live_queries"][0]["facts"]["record_total"] = 9999
        return request("alerts")

    def third(kwargs):
        latest = kwargs["context"]["live_queries"][0]
        assert latest["evidence"][0]["title"] == "最新" and latest["facts"]["record_total"] == 1
        latest["evidence"][0]["title"] = "forged-return-title"
        return answer("latest:alerts:1")

    calls = script(monkeypatch, first, second, third)
    response = ask(client, create(client), history=history)
    assert response.status_code == 200, response.text
    assert queries["calls"] == ["alerts"] and len(calls) == 3
    assert response.json()["evidence"][0]["title"] == "最新"
    assert response.json()["context"]["source"] == "sample"


def test_fabricated_live_evidence_in_adapter_input_is_not_accepted(client, gateway, queries, monkeypatch):
    def forged(kwargs):
        kwargs["context"]["live_queries"][0]["evidence"].append({"id": "forged", "module": "alerts", "title": "伪造"})
        return answer("forged")

    script(monkeypatch, request("alerts"), forged)
    assert_error(ask(client, create(client)), "ASSISTANT_INVALID_RESPONSE")
    assert queries["calls"] == ["alerts"]


@pytest.mark.parametrize("reference,expected", [("latest:alerts:15", 200), ("latest:alerts:16", 502)])
def test_live_evidence_budget_preserves_full_statistics_and_only_retained_ids_are_citable(client, gateway, queries, monkeypatch, reference, expected):
    record = create(client)
    queries["results"]["alerts"] = {"module": "alerts", "label": "告警", "status": "ok", "source": "sample",
        "queried_at": "2026-11-09T09:00:00+08:00", "scope": {"handover_date": record["handover_date"], "handover": record["handover"]},
        "truncated": False, "facts": {"record_total": 100, "evidence_total": 30, "evidence_omitted": 0},
        "evidence": [{"id": "latest:alerts:{}".format(index), "module": "alerts", "title": "最新"} for index in range(1, 31)]}
    calls = script(monkeypatch, request("alerts"), answer(reference))
    response = ask(client, record)
    latest = calls[-1]["context"]["live_queries"][0]
    assert len(latest["evidence"]) == 15 and latest["truncated"] is True
    assert latest["facts"] == {"record_total": 100, "evidence_total": 30, "evidence_omitted": 15}
    assert response.status_code == expected, response.text
    if expected == 200:
        assert response.json()["queries"][0]["truncated"] is True
    else:
        assert_error(response, "ASSISTANT_INVALID_RESPONSE")
