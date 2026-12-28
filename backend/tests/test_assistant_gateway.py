"""提供的 HTTP/SSE 调用协议；只使用内存响应和本机 HTTP 服务。"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
import requests
from urllib3.exceptions import ReadTimeoutError

from backend import site_adapters, site_config
from backend.app import assistant_gateway as gateway
from backend.app.errors import IntegrationNotConfigured
from backend.tests.test_assistant import ask
from backend.tests.test_assistant_tool_loop import database_state
from backend.tests.test_handover_api import client, create, settings


ANSWER = {"answer": "本次样例需要核查", "evidence_ids": []}


def event(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return ("data: " + text + "\n\n").encode("utf-8")


def content(text, finish=None):
    return {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}]}


def stream(value=ANSWER, finish="stop", done=True):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return (event({"choices": [{"delta": {"role": "assistant", "reasoning_content": "不展示的思考片段"}}]}) +
            event(content(text[:8])) + event(content(text[8:], finish)) +
            event({"choices": [], "usage": {"completion_tokens": 20}}) + (event("[DONE]") if done else b""))


class Response:
    def __init__(self, body, status=200, content_type="text/event-stream"):
        self.body, self.status_code, self.closed = body, status, False
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError("secret-token private-gateway raw-body")

    def iter_content(self, chunk_size):
        self.chunk_size = chunk_size
        for index in range(0, len(self.body), chunk_size):
            yield self.body[index:index + chunk_size]


@pytest.fixture
def configured(monkeypatch):
    for name, value in {"AI_ASSISTANT_ENABLED": True, "AI_ASSISTANT_URL": "http://127.0.0.1:1/model-endpoint",
                        "AI_ASSISTANT_API_KEY": "test-key", "AI_ASSISTANT_MODEL": "test-model",
                        "AI_ASSISTANT_MAX_TOKENS": 2048, "AI_ASSISTANT_ENABLE_THINKING": False}.items():
        monkeypatch.setattr(site_config, name, value, raising=False)
    monkeypatch.setattr(site_adapters, "answer_assistant", gateway.answer_assistant, raising=False)


def call(**changes):
    fields = {"system_message": "只读系统指令", "context": {"query_budget": {"remaining_seconds": 40},
              "evidence": [], "live_queries": []}, "question": "分析当前交接", "history": []}
    fields.update(changes)
    return gateway.answer_assistant(**fields)


def response_stub(monkeypatch, response):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return response

    monkeypatch.setattr(gateway.requests, "post", post)
    return calls


def test_configured_parameters_and_messages_reach_http_without_credential_in_model_context(configured, monkeypatch):
    response = Response(stream())
    calls = response_stub(monkeypatch, response)
    context = {"query_budget": {"remaining_seconds": 8}, "evidence": [{"title": "不可信业务文本"}]}
    history = [{"role": "user", "content": "前一问题"}, {"role": "assistant", "content": "前一回答"}]
    assert call(context=context, history=history) == ANSWER
    url, request = calls[0]
    assert url == site_config.AI_ASSISTANT_URL
    assert request["headers"]["Authorization"] == "Bearer test-key"
    payload = request["json"]
    assert payload["model"] == "test-model" and payload["max_tokens"] == 2048
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["stream"] is True and request["stream"] is True
    assert request["allow_redirects"] is False
    assert "timeout" not in payload and "tools" not in payload and "response_format" not in payload
    assert all(0 < value <= 8 for value in request["timeout"])
    messages = payload["messages"]
    assert messages[0]["role"] == "system" and messages[0]["content"].startswith("只读系统指令")
    assert messages[1:3] == history
    assert messages[-1]["role"] == "user"
    assert json.loads(messages[-1]["content"]) == {"question": "分析当前交接", "context": context}
    assert "test-key" not in json.dumps(payload)
    assert response.closed


@pytest.mark.parametrize("name,value", [
    ("AI_ASSISTANT_ENABLED", False), ("AI_ASSISTANT_URL", ""), ("AI_ASSISTANT_API_KEY", " "),
    ("AI_ASSISTANT_MODEL", ""), ("AI_ASSISTANT_URL", "file:///tmp/test"),
    ("AI_ASSISTANT_URL", "http://user:secret@host/"), ("AI_ASSISTANT_URL", "http://host:bad/"),
    ("AI_ASSISTANT_API_KEY", "key\nInjected: value"), ("AI_ASSISTANT_MAX_TOKENS", True),
    ("AI_ASSISTANT_MAX_TOKENS", 0), ("AI_ASSISTANT_ENABLE_THINKING", "false"),
])
def test_missing_or_invalid_config_never_sends_request(configured, monkeypatch, name, value):
    monkeypatch.setattr(site_config, name, value)
    calls = response_stub(monkeypatch, Response(stream()))
    assert gateway.configured() is False
    with pytest.raises(IntegrationNotConfigured):
        call()
    assert calls == []


def test_status_remains_unconfigured_when_enabled_without_key(client, configured, monkeypatch):
    monkeypatch.setattr(site_config, "AI_ASSISTANT_API_KEY", "")
    calls = response_stub(monkeypatch, Response(stream()))
    assert client.get("/api/assistant/status").json()["configured"] is False
    response = ask(client, create(client))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ASSISTANT_UNCONFIGURED"
    assert calls == [] and "test-key" not in response.text


@pytest.mark.parametrize("text", [json.dumps(ANSWER), "```json\n" + json.dumps(ANSWER) + "\n```",
                                 "```JSON\n" + json.dumps(ANSWER) + "\n```", "```\n" + json.dumps(ANSWER) + "\n```"])
def test_plain_json_and_whole_json_fences_are_accepted(configured, monkeypatch, text):
    response = Response(stream(text))
    response_stub(monkeypatch, response)
    assert call() == ANSWER and response.closed


@pytest.mark.parametrize("text", ["", "普通文字", "[]", "null", "{}", "```json\n{}", "```python\n{}\n```",
    '{"answer":"未结束', '{"success":true,"content":"旧包装"}',
    '{"answer":"回答","evidence_ids":[],"tool_calls":[]}',
    json.dumps(ANSWER) + "尾部文字", "解释文字\n```json\n" + json.dumps(ANSWER) + "\n```"])
def test_empty_malformed_or_wrong_json_is_never_success(configured, monkeypatch, text):
    response = Response(stream(text))
    response_stub(monkeypatch, response)
    with pytest.raises(gateway.GatewayResponseError):
        call()
    assert response.closed


@pytest.mark.parametrize("body", [
    stream(done=False), stream(finish="length"), stream(finish="content_filter"), event("[DONE]"),
    event("{invalid") + stream(), event({"error": {"message": "private failure"}}) + stream(),
    event({"choices": []}) + stream(), event({"choices": "bad"}) + stream(),
    event({"choices": [{"delta": "bad"}]}) + stream(), event(content(123)) + stream(),
    event({"choices": [{"index": 1, "delta": {"content": "bad"}}]}) + stream(),
    event({"choices": [{"delta": {"tool_calls": [{"function": {"name": "query_latest"}}]}}]}) + stream(),
    event(content(json.dumps(ANSWER), "stop")) + event(content("extra")) + event("[DONE]"),
    b"data: \xff\n\n" + stream(), stream().rstrip(b"\n"),
])
def test_incomplete_invalid_or_truncated_stream_is_rejected(configured, monkeypatch, body):
    response = Response(body)
    response_stub(monkeypatch, response)
    with pytest.raises(gateway.GatewayResponseError):
        call()
    assert response.closed


def test_sse_comments_crlf_multiple_data_lines_and_completion_without_finish_reason(configured, monkeypatch):
    body = b": heartbeat\r\n\r\nevent: message\r\ndata: {\r\ndata: \"choices\": [{\"delta\": {\"content\": "
    body += json.dumps(json.dumps(ANSWER)).encode() + b"}}]}\r\n\r\ndata:[DONE]\r\n\r\n"
    response = Response(body)
    response_stub(monkeypatch, response)
    assert call() == ANSWER and response.closed


@pytest.mark.parametrize("limit,body", [
    ("MAX_STREAM_BYTES", b": heartbeat\n\n" * 10),
    ("MAX_EVENT_BYTES", b"data: " + b"x" * 100),
    ("MAX_CONTENT_CHARS", stream({"answer": "x" * 50, "evidence_ids": []})),
])
def test_stream_event_and_content_limits_close_response(configured, monkeypatch, limit, body):
    monkeypatch.setattr(gateway, limit, 30)
    response = Response(body)
    response_stub(monkeypatch, response)
    with pytest.raises(gateway.GatewayResponseError):
        call()
    assert response.closed


def test_elapsed_budget_stops_a_dripping_partial_line_without_waiting_for_newline(configured, monkeypatch):
    now = [0]
    monkeypatch.setattr(gateway, "monotonic", lambda: now[0])

    class Dripping(Response):
        def iter_content(self, chunk_size):
            for value in b"data: {partial":
                now[0] += 1
                yield bytes([value])

    response = Dripping(b"")
    response_stub(monkeypatch, response)
    with pytest.raises(TimeoutError):
        call(context={"query_budget": {"remaining_seconds": 3}})
    assert now[0] == 3 and response.closed


@pytest.mark.parametrize("failure", [requests.exceptions.ReadTimeout("private timeout"),
    requests.exceptions.ConnectionError(ReadTimeoutError(None, "/private-url", "private timeout"))])
def test_request_and_stream_read_timeouts_are_classified(client, configured, monkeypatch, failure):
    class TimedOut(Response):
        def iter_content(self, chunk_size):
            raise failure

    response = TimedOut(b"")
    response_stub(monkeypatch, response)
    result = ask(client, create(client))
    assert result.status_code == 504 and result.json()["error"]["code"] == "ASSISTANT_MODEL_READ_TIMEOUT"
    assert "private" not in result.text and response.closed


@pytest.mark.parametrize("status,body,code", [(500, b"", "ASSISTANT_MODEL_HTTP_ERROR"),
    (307, b"", "ASSISTANT_MODEL_HTTP_ERROR"), (200, stream(done=False), "ASSISTANT_MODEL_STREAM_INTERRUPTED")])
def test_http_errors_redirects_and_broken_stream_never_expose_gateway_details(client, configured, monkeypatch, status, body, code):
    response = Response(body, status)
    response_stub(monkeypatch, response)
    result = ask(client, create(client))
    assert result.status_code == 502 and result.json()["error"]["code"] == code
    assert not any(text in result.text for text in ("secret-token", "private-gateway", "raw-body", "test-key"))
    assert response.closed


@pytest.fixture
def local_gateway(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    state = {"requests": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append({"path": self.path, "authorization": self.headers["Authorization"], "payload": payload})
            value = state["answer"](payload)
            body = (stream(value) if payload["stream"] else json.dumps({"choices": [{"index": 0,
                    "message": {"content": json.dumps(value, ensure_ascii=False)}, "finish_reason": "stop"}]}).encode("utf-8"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8" if payload["stream"] else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:{}/model-endpoint".format(server.server_port), state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("streaming", [True, False])
def test_real_http_response_runs_existing_readonly_query_loop_and_keeps_database_unchanged(client, configured, monkeypatch, local_gateway, streaming):
    url, state = local_gateway
    monkeypatch.setattr(site_config, "AI_ASSISTANT_URL", url)
    monkeypatch.setattr(site_config, "AI_ASSISTANT_STREAM", streaming, raising=False)

    def model(payload):
        incoming = json.loads(payload["messages"][-1]["content"])
        latest = incoming["context"]["live_queries"]
        if not latest:
            return {"tool_calls": [{"name": "query_latest", "arguments": {"module": "alerts"}}]}
        assert latest[0]["status"] == "ok" and latest[0]["source"] == "sample"
        return {"answer": "已查询本次样例告警，请核对来源。", "evidence_ids": [latest[0]["evidence"][0]["id"]]}

    state["answer"] = model
    record = create(client, scenario="sample")
    before = database_state(client)
    result = ask(client, record, question="查询本次最新告警")
    assert result.status_code == 200, result.text
    assert result.json()["queries"][0]["module"] == "alerts"
    assert result.json()["evidence"][0]["id"].startswith("latest:alerts:")
    assert len(state["requests"]) == 2
    assert all(item["path"] == "/model-endpoint" and item["authorization"] == "Bearer test-key" for item in state["requests"])
    assert database_state(client) == before
