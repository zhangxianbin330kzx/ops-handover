"""Synthetic HTTP/worker tests: response compatibility, error ownership and redaction."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from threading import Barrier

import pytest
import requests

from backend import site_adapters, site_config
from backend.app import assistant_gateway as gateway, diagnostics
from backend.tests.test_assistant import ask
from backend.tests.test_assistant_gateway import ANSWER, Response, call, configured, event, response_stub, stream
from backend.tests.test_handover_api import client, create, settings


def completion(answer=ANSWER, finish="stop"):
    return json.dumps({"choices": [{"index": 0, "message": {"content": json.dumps(answer, ensure_ascii=False)},
                                   "finish_reason": finish}]}, ensure_ascii=False).encode()


@pytest.mark.parametrize("mime", ["application/json; charset=utf-8", "application/vnd.gateway+json"])
def test_nonstreaming_envelope_is_normalized_when_gateway_ignores_stream_flag(configured, monkeypatch, mime):
    response = Response(completion(), content_type=mime)
    calls = response_stub(monkeypatch, response)
    assert call() == ANSWER and response.closed
    assert calls[0][1]["json"]["stream"] is True


@pytest.mark.parametrize("style,field,value", [
    ("thinking", "thinking", {"type": "disabled"}),
    ("enable_thinking", "enable_thinking", False),
    ("chat_template_kwargs", "chat_template_kwargs", {"enable_thinking": False}),
    ("omit", None, None),
])
def test_explicit_capabilities_control_request_without_provider_guessing(configured, monkeypatch, style, field, value):
    monkeypatch.setattr(site_config, "AI_ASSISTANT_THINKING_STYLE", style, raising=False)
    monkeypatch.setattr(site_config, "AI_ASSISTANT_STREAM", False, raising=False)
    monkeypatch.setattr(site_config, "AI_ASSISTANT_RESPONSE_FORMAT", "json_object", raising=False)
    calls = response_stub(monkeypatch, Response(completion(), content_type="application/json"))
    assert call() == ANSWER
    payload = calls[0][1]["json"]
    assert payload["stream"] is False and payload["response_format"] == {"type": "json_object"}
    assert {key for key in ("thinking", "enable_thinking", "chat_template_kwargs") if key in payload} == ({field} if field else set())
    if field:
        assert payload[field] == value
    assert "tools" not in payload


@pytest.mark.parametrize("body,code", [
    (completion(finish="length"), "ASSISTANT_MODEL_TRUNCATED"),
    (b'{"success":true,"content":"answer"}', "ASSISTANT_MODEL_PROTOCOL_ERROR"),
    (b'{broken', "ASSISTANT_MODEL_PROTOCOL_ERROR"),
    (completion({"answer": "hello", "evidence_ids": [], "extra": True}), "ASSISTANT_MODEL_FORMAT_ERROR"),
])
def test_json_normalization_does_not_bypass_completion_or_shape_validation(configured, monkeypatch, body, code):
    response_stub(monkeypatch, Response(body, content_type="application/json"))
    with pytest.raises(gateway.GatewayResponseError) as caught:
        call()
    assert caught.value.code == code


@pytest.mark.parametrize("body,mime,status,code", [
    (stream("plain SECRET_BODY"), "text/event-stream", 200, "ASSISTANT_MODEL_FORMAT_ERROR"),
    (stream(done=False), "text/event-stream", 200, "ASSISTANT_MODEL_STREAM_INTERRUPTED"),
    (stream(finish="length"), "text/event-stream", 200, "ASSISTANT_MODEL_TRUNCATED"),
    (event({"choices": "SECRET_BODY"}), "text/event-stream", 200, "ASSISTANT_MODEL_PROTOCOL_ERROR"),
    (b'<html>SECRET_BODY</html>', "text/html", 200, "ASSISTANT_MODEL_PROTOCOL_ERROR"),
    (b'SECRET_BODY', "text/html", 400, "ASSISTANT_MODEL_HTTP_ERROR"),
    (b'SECRET_BODY', "text/html", 403, "ASSISTANT_MODEL_HTTP_ERROR"),
    (b'SECRET_BODY', "text/html", 429, "ASSISTANT_MODEL_HTTP_ERROR"),
    (b'SECRET_BODY', "text/html", 504, "ASSISTANT_MODEL_HTTP_ERROR"),
])
def test_model_error_classes_reach_browser_with_correlated_metadata_only_logs(
        client, configured, monkeypatch, caplog, body, mime, status, code):
    caplog.set_level(logging.INFO, logger=diagnostics.LOGGER.name)
    response_stub(monkeypatch, Response(body, status, mime))
    record = create(client)
    caplog.clear()
    result = client.post("/api/handovers/" + record["id"] + "/assistant", headers={"X-OPS-Request-ID": "trace-model-123"},
                         json={"expected_version": record["version"], "revision": record["revision"],
                               "question": "SECRET_QUESTION"})
    assert result.status_code == 502
    assert result.json()["error"]["code"] == code
    assert result.json()["error"]["request_id"] == result.headers["X-OPS-Request-ID"] == "trace-model-123"
    rows = [json.loads(r.message) for r in caplog.records if r.name == diagnostics.LOGGER.name]
    assert all(r["request_id"] == "trace-model-123" for r in rows)
    assert any(r["event"] == "model_headers" and r["http_status"] == status for r in rows)
    assert any(r["event"] == "model_http_failed" and r["error_code"] == code for r in rows)
    assert not any(secret in caplog.text + result.text for secret in ("SECRET_BODY", "SECRET_QUESTION", "test-key", "不展示的思考片段"))


@pytest.mark.parametrize("exception,code", [
    (requests.exceptions.ConnectTimeout("SECRET"), "ASSISTANT_MODEL_CONNECT_TIMEOUT"),
    (requests.exceptions.ReadTimeout("SECRET"), "ASSISTANT_MODEL_READ_TIMEOUT"),
    (requests.exceptions.ConnectionError("SECRET"), "ASSISTANT_MODEL_NETWORK_ERROR"),
])
def test_network_and_model_timeouts_are_distinct(client, configured, monkeypatch, exception, code):
    def fail(*args, **kwargs):
        raise exception
    monkeypatch.setattr(gateway.requests, "post", fail)
    result = ask(client, create(client))
    assert result.json()["error"]["code"] == code
    assert "SECRET" not in result.text


def test_unexpected_backend_exception_returns_json_without_exception_text(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=diagnostics.LOGGER.name)
    def fail(*args, **kwargs):
        raise RuntimeError("SECRET_TOKEN raw-business")
    monkeypatch.setattr(client.app.extensions["handover_service"], "push_settings", fail)
    result = client.get("/api/health", headers={"X-OPS-Request-ID": "invalid id"})
    assert result.status_code == 500 and result.json()["error"]["code"] == "BACKEND_ERROR"
    assert result.json()["error"]["request_id"] == result.headers["X-OPS-Request-ID"]
    assert len(result.headers["X-OPS-Request-ID"]) == 32
    assert "SECRET_TOKEN" not in caplog.text + result.text and "raw-business" not in caplog.text + result.text


def test_simultaneous_workers_keep_separate_request_ids(client, configured, monkeypatch):
    barrier = Barrier(2)
    def answer(**kwargs):
        barrier.wait(timeout=3)
        return {"answer": diagnostics.current()["request_id"], "evidence_ids": []}
    monkeypatch.setattr(site_adapters, "answer_assistant", answer)
    record = create(client)
    def send(identifier):
        return client.post("/api/handovers/" + record["id"] + "/assistant", headers={"X-OPS-Request-ID": identifier},
                           json={"expected_version": record["version"], "revision": record["revision"], "question": "test"})
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(send, ["trace-worker-one", "trace-worker-two"]))
    assert [r.json()["answer"] for r in responses] == ["trace-worker-one", "trace-worker-two"]
    assert diagnostics.current() == {}
