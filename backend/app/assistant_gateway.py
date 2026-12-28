"""Bearer + Chat Completions 的 SSE/JSON 适配；只返回结果，不执行模型提出的查询。"""
import json
import math
from time import monotonic
from urllib.parse import urlsplit

import requests
from urllib3.exceptions import ReadTimeoutError

from backend import site_config
from .errors import IntegrationNotConfigured
from . import diagnostics


MAX_STREAM_BYTES = 8_000_000
MAX_EVENT_BYTES = 1_000_000
# 12000 字回答经过 JSON unicode 转义后可扩展为约 72000 个字符。
MAX_CONTENT_CHARS = 100_000
FORMAT_INSTRUCTION = """
输出协议：只输出一个 JSON 对象，不附加解释或思考过程。
需要查询时：{"tool_calls":[{"name":"query_latest","arguments":{"module":"alerts"}}]}。
module 必须选自 context.tools；查询结果会在下一次请求的 context.live_queries 中提供。
最终回答时：{"answer":"简洁中文回答","evidence_ids":["引用的真实证据id"]}。
两种结构不能混用，不输出 success/content 包装。answer 内可用换行，证据不足时如实说明。
"""


class GatewayResponseError(ValueError):
    """模型流或 JSON 结果不完整/无效；异常不含响应正文。"""

    def __init__(self, message, code="ASSISTANT_MODEL_FORMAT_ERROR", reason="invalid_structure"):
        super().__init__(message)
        self.code, self.reason = code, reason


class GatewayRequestError(Exception):
    def __init__(self, message, code, http_status=None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class GatewayTimeoutError(TimeoutError):
    def __init__(self, message, code="ASSISTANT_MODEL_TIMEOUT"):
        super().__init__(message)
        self.code = code


def _cfg_get(cfg, key, attr, default):
    if cfg is not None and key in cfg:
        return cfg[key]
    return getattr(site_config, attr, default)


def options(cfg=None):
    stream = _cfg_get(cfg, "stream", "AI_ASSISTANT_STREAM", True)
    style = _cfg_get(cfg, "thinking_style", "AI_ASSISTANT_THINKING_STYLE", "chat_template_kwargs")
    output = _cfg_get(cfg, "response_format", "AI_ASSISTANT_RESPONSE_FORMAT", "prompt")
    if (type(stream) is not bool or style not in ("chat_template_kwargs", "thinking", "enable_thinking", "omit") or
            output not in ("prompt", "json_object")):
        raise IntegrationNotConfigured("模型协议配置无效，请检查流式、思考参数和 JSON 模式配置")
    return stream, style, output


def normalize_endpoint_url(url):
    """Allow OpenAI-style base URLs (e.g. https://api.deepseek.com or .../v1) while preserving explicit paths."""
    parsed = urlsplit(url.strip())
    path = (parsed.path or "").rstrip("/")
    if not path:
        return url.strip().rstrip("/") + "/v1/chat/completions"
    if path.lower().endswith("/v1"):
        return url.strip().rstrip("/") + "/chat/completions"
    return url.strip()


def configuration(cfg=None):
    url = _cfg_get(cfg, "url", "AI_ASSISTANT_URL", "")
    key = _cfg_get(cfg, "api_key", "AI_ASSISTANT_API_KEY", "")
    model = _cfg_get(cfg, "model", "AI_ASSISTANT_MODEL", "")
    max_tokens = _cfg_get(cfg, "max_tokens", "AI_ASSISTANT_MAX_TOKENS", 16384)
    thinking = _cfg_get(cfg, "enable_thinking", "AI_ASSISTANT_ENABLE_THINKING", True)
    enabled = _cfg_get(cfg, "enabled", "AI_ASSISTANT_ENABLED", False)
    if (enabled is not True or
            any(not isinstance(value, str) or not value.strip() for value in (url, key, model)) or
            type(max_tokens) is not int or max_tokens < 1 or type(thinking) is not bool):
        raise IntegrationNotConfigured("请填写模型接口地址、密钥和模型配置后启用 AI 助手")
    url, key, model = url.strip(), key.strip(), model.strip()
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname and
                 not parsed.username and not parsed.password and not parsed.fragment)
        parsed.port  # 验证端口格式，不在错误中回显 URL。
    except ValueError:
        valid = False
    if not valid or any(char in url + key + model for char in "\r\n"):
        raise IntegrationNotConfigured("模型接口配置无效，请检查服务端配置")
    url = normalize_endpoint_url(url)
    options(cfg)
    return url, key, model, max_tokens, thinking


def configured(cfg=None):
    try:
        configuration(cfg)
        return True
    except IntegrationNotConfigured:
        return False


def remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise GatewayTimeoutError("模型调用已超过本轮剩余时间预算")
    return seconds


def elapsed():
    started = diagnostics.current().get("_started")
    return round((monotonic() - started) * 1000) if started is not None else 0


def content_type(response):
    value = getattr(response, "headers", {}).get("Content-Type", "").split(";", 1)[0].strip().lower()
    # Do not put arbitrary response headers into logs.
    if value.startswith("application/") and value.endswith("+json"):
        return "application/json"
    return value if value in ("application/json", "text/event-stream", "text/html", "text/plain") else "unknown"


def chunks(response, deadline):
    total = 0
    for chunk in response.iter_content(chunk_size=1024):
        remaining(deadline)
        if not chunk:
            continue
        if not total:
            diagnostics.emit("model_first_byte", elapsed_ms=elapsed())
        total += len(chunk)
        diagnostics.current()["received_bytes"] = total
        if total > MAX_STREAM_BYTES:
            raise GatewayResponseError("模型响应超过读取上限", reason="response_too_large")
        yield chunk


def events(response, deadline):
    buf, data = bytearray(), []
    event_size = 0
    # 按 1024 字节块读取后按行切分，既避免逐字节 Python 循环开销，又实时检查时间与体积预算。
    for chunk in chunks(response, deadline):
        event_size += len(chunk)
        if event_size > MAX_EVENT_BYTES:
            raise GatewayResponseError("模型单个流事件超过读取上限", reason="event_too_large")
        buf.extend(chunk)
        while True:
            newline = buf.find(b"\n")
            if newline < 0:
                break
            value = bytes(buf[:newline]).rstrip(b"\r")
            del buf[:newline + 1]
            if not value:
                if data:
                    try:
                        yield b"\n".join(data).decode("utf-8")
                    except UnicodeError:
                        raise GatewayResponseError("模型响应编码无效", reason="invalid_encoding") from None
                data, event_size = [], len(buf)
            elif value.startswith(b"data:"):
                value = value[5:]
                data.append(value[1:] if value.startswith(b" ") else value)
    # 不把 EOF 或未结束的 SSE 事件当成完成；调用方必须读到 [DONE]。


def parse_result(content):
    value = content.strip()
    if not value:
        raise GatewayResponseError("模型没有返回可用答案内容", reason="empty_content")
    if value.startswith("```"):
        lines = value.splitlines()
        if len(lines) < 3 or lines[0].strip().lower() not in ("```json", "```") or lines[-1].strip() != "```":
            raise GatewayResponseError("模型 JSON 代码块不完整", reason="invalid_json_fence")
        value = "\n".join(lines[1:-1]).strip()
    try:
        result = json.loads(value)
    except (ValueError, RecursionError):
        raise GatewayResponseError("模型答案不是有效 JSON，请检查模型输出格式", reason="invalid_json") from None
    if not isinstance(result, dict) or set(result) not in ({"tool_calls"}, {"answer", "evidence_ids"}):
        raise GatewayResponseError("模型返回结构不符合助手协议")
    # 工具白名单、参数、答案长度和证据归属由 AssistantService 统一验证。
    return result


def check_finish(finish):
    if finish is not None:
        diagnostics.current()["finish_reason"] = finish if finish in ("stop", "length", "tool_calls", "content_filter") else "other"
        if finish != "stop":
            raise GatewayResponseError("模型生成被截断或提前终止，未接收不完整答案",
                                       "ASSISTANT_MODEL_TRUNCATED", "abnormal_finish")


def text_delta(delta):
    if not isinstance(delta, dict):
        raise GatewayResponseError("模型消息结构无效", reason="invalid_message")
    if delta.get("tool_calls") or delta.get("function_call"):
        raise GatewayResponseError("模型返回了原生工具调用，当前适配要求内容中的查询 JSON",
                                   "ASSISTANT_MODEL_PROTOCOL_ERROR", "native_tools_not_enabled")
    observation = diagnostics.current()
    for field, counter, event in (("content", "content_chars", "model_first_content"),
                                  ("reasoning_content", "reasoning_chars", "model_first_reasoning")):
        value = delta.get(field)
        if value is not None and not isinstance(value, str):
            raise GatewayResponseError("模型消息文本类型无效", reason="invalid_text_type")
        if value:
            if not observation.get(counter):
                diagnostics.emit(event, elapsed_ms=elapsed())
            observation[counter] = observation.get(counter, 0) + len(value)
    return delta.get("content")


def read_json_response(response, deadline):
    raw = bytearray()
    for chunk in chunks(response, deadline):
        raw.extend(chunk)
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise GatewayResponseError("模型接口返回的 HTTP 内容不是有效 JSON",
                                   "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_http_json") from None
    choices = envelope.get("choices") if isinstance(envelope, dict) else None
    if (not isinstance(envelope, dict) or "error" in envelope or not isinstance(choices, list) or
            len(choices) != 1 or not isinstance(choices[0], dict) or choices[0].get("index", 0) != 0):
        raise GatewayResponseError("模型接口 JSON 不符合 Chat Completions 响应结构",
                                   "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_envelope")
    check_finish(choices[0].get("finish_reason"))
    text = text_delta(choices[0].get("message"))
    if text is not None and len(text) > MAX_CONTENT_CHARS:
        raise GatewayResponseError("模型回答超过读取上限", reason="content_too_large")
    return parse_result(text or "")


def read_response(response, deadline, stream=True):
    mime = content_type(response)
    if mime == "text/html":
        raise GatewayResponseError("模型接口返回了网页，请检查模型网关路由或登录拦截",
                                   "ASSISTANT_MODEL_PROTOCOL_ERROR", "html_response")
    if mime == "application/json" or (not stream and mime != "text/event-stream"):
        diagnostics.current()["response_kind"] = "json"
        return read_json_response(response, deadline)
    diagnostics.current()["response_kind"] = "sse"
    parts, size, finished = [], 0, False
    for data in events(response, deadline):
        remaining(deadline)
        if data.strip() == "[DONE]":
            diagnostics.current()["done"] = True
            return parse_result("".join(parts))
        try:
            item = json.loads(data)
        except (ValueError, RecursionError):
            raise GatewayResponseError("模型 SSE 事件不是有效 JSON", "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_sse_event") from None
        if not isinstance(item, dict) or "error" in item or not isinstance(item.get("choices"), list):
            raise GatewayResponseError("模型流返回错误或缺少 choices", "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_envelope")
        if not item["choices"] and "usage" in item:
            continue
        if len(item["choices"]) != 1 or not isinstance(item["choices"][0], dict):
            raise GatewayResponseError("模型流 choices 无效", "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_choices")
        choice = item["choices"][0]
        delta = choice.get("delta", {})
        if choice.get("index", 0) != 0:
            raise GatewayResponseError("模型流不是约定的文本 JSON 返回", "ASSISTANT_MODEL_PROTOCOL_ERROR", "invalid_choice_index")
        text = text_delta(delta)
        if text is not None:
            if not isinstance(text, str) or (finished and text):
                raise GatewayResponseError("模型流文本无效")
            size += len(text)
            if size > MAX_CONTENT_CHARS:
                raise GatewayResponseError("模型回答超过读取上限")
            parts.append(text)
        finish = choice.get("finish_reason")
        check_finish(finish)
        if finish is not None:
            finished = True
    raise GatewayResponseError("模型流已中断，未收到完成标记", "ASSISTANT_MODEL_STREAM_INTERRUPTED", "missing_done")


def answer_assistant(*, system_message, context, question, history, _config=None):
    url, key, model, max_tokens, thinking = configuration(_config)
    budget = context["query_budget"]["remaining_seconds"]
    if not isinstance(budget, (int, float)) or isinstance(budget, bool) or not math.isfinite(budget) or budget <= 0:
        raise GatewayTimeoutError("模型调用没有剩余时间预算")
    deadline = monotonic() + budget
    messages = [{"role": "system", "content": system_message + "\n" + FORMAT_INSTRUCTION}]
    messages.extend({"role": item["role"], "content": item["content"]} for item in history)
    messages.append({"role": "user", "content": json.dumps({"question": question, "context": context},
                                                             ensure_ascii=False, separators=(",", ":"))})
    stream, style, output = options(_config)
    payload = {"model": model, "messages": messages, "stream": stream, "max_tokens": max_tokens}
    if style == "chat_template_kwargs":
        payload[style] = {"enable_thinking": thinking}
    elif style == "thinking":
        payload[style] = {"type": "enabled" if thinking else "disabled"}
    elif style == "enable_thinking":
        payload[style] = thinking
    if output == "json_object":
        payload["response_format"] = {"type": "json_object"}
    with diagnostics.scope(stage="model_headers", _started=monotonic(), received_bytes=0, content_chars=0,
                           reasoning_chars=0, done=False, finish_reason=None):
        diagnostics.emit("model_http_start", stream=stream, thinking_style=style, response_format=output,
                         max_tokens=max_tokens, input_chars=sum(len(item["content"]) for item in messages))
        try:
            result = exchange(url, key, payload, deadline)
            diagnostics.emit("model_http_complete", elapsed_ms=elapsed())
            return result
        except (GatewayRequestError, GatewayResponseError, GatewayTimeoutError) as error:
            diagnostics.emit("model_http_failed", error_code=error.code, reason=getattr(error, "reason", None),
                             exception_type=type(error).__name__, elapsed_ms=elapsed())
            raise


def exchange(url, key, payload, deadline):
    seconds = remaining(deadline)
    try:
        with requests.post(url, headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
                           json=payload, stream=True, timeout=(min(5, seconds), min(30, seconds)),
                           allow_redirects=False) as response:
            remaining(deadline)
            diagnostics.emit("model_headers", http_status=response.status_code, content_type=content_type(response),
                             elapsed_ms=elapsed())
            if not 200 <= response.status_code < 300:
                raise GatewayRequestError("模型网关返回 HTTP {}，请检查该模型的权限、参数或上游服务状态".format(response.status_code),
                                          "ASSISTANT_MODEL_HTTP_ERROR", response.status_code)
            diagnostics.current()["stage"] = "model_body"
            result = read_response(response, deadline, stream=payload["stream"])
            remaining(deadline)
            return result
    except requests.exceptions.ConnectTimeout:
        raise GatewayTimeoutError("连接模型服务超时", "ASSISTANT_MODEL_CONNECT_TIMEOUT") from None
    except requests.exceptions.Timeout:
        raise GatewayTimeoutError("等待模型响应数据超时", "ASSISTANT_MODEL_READ_TIMEOUT") from None
    except requests.exceptions.ConnectionError as error:
        # Requests 2.19.1 的 iter_content 将 urllib3 读取超时包装为 ConnectionError。
        if error.args and isinstance(error.args[0], ReadTimeoutError):
            raise GatewayTimeoutError("读取模型响应超时", "ASSISTANT_MODEL_READ_TIMEOUT") from None
        raise GatewayRequestError("连接模型服务失败，请检查模型网关的网络或证书", "ASSISTANT_MODEL_NETWORK_ERROR") from None
    except requests.exceptions.ChunkedEncodingError:
        raise GatewayResponseError("模型 HTTP 响应读取中断", "ASSISTANT_MODEL_STREAM_INTERRUPTED", "http_body_interrupted") from None
    except requests.exceptions.RequestException:
        raise GatewayRequestError("模型 HTTP 请求失败，请按诊断编号检查模型适配", "ASSISTANT_MODEL_NETWORK_ERROR") from None
