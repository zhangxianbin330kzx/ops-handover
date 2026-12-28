"""AI 大模型前端可视化配置与密钥隐藏管理（仅服务端持有密钥，接口绝不回显明文）。"""
import base64
import hashlib
from time import monotonic
from urllib.parse import urlsplit

import requests

from backend import site_config
from . import assistant_gateway, domain
from .errors import DomainError, IntegrationNotConfigured


THINKING_STYLES = ("chat_template_kwargs", "thinking", "enable_thinking", "omit")
RESPONSE_FORMATS = ("prompt", "json_object")


def mask_api_key(value):
    """Return a non-reversible masked indicator for UI display without revealing the secret."""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 6:
        return "••••••"
    return "••••" + text[-4:]


def _obfuscate(secret, salt):
    """Lightweight stdlib-only reversible encoding so raw keys are not plain ASCII strings in SQLite."""
    text = str(secret or "").strip()
    if not text:
        return ""
    raw = text.encode("utf-8")
    key = hashlib.sha256(("ops-ai-key-v52:" + str(salt)).encode("utf-8")).digest()
    xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    return "v1:" + base64.urlsafe_b64encode(xored).decode("ascii")


def _deobfuscate(stored, salt):
    text = str(stored or "").strip()
    if not text:
        return ""
    if not text.startswith("v1:"):
        return text
    try:
        xored = base64.urlsafe_b64decode(text[3:].encode("ascii"))
    except Exception:
        return ""
    key = hashlib.sha256(("ops-ai-key-v52:" + str(salt)).encode("utf-8")).digest()
    raw = bytes(b ^ key[i % len(key)] for i, b in enumerate(xored))
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return ""


def _site_defaults():
    return {
        "enabled": getattr(site_config, "AI_ASSISTANT_ENABLED", False) is True,
        "url": str(getattr(site_config, "AI_ASSISTANT_URL", "") or "").strip(),
        "api_key": str(getattr(site_config, "AI_ASSISTANT_API_KEY", "") or "").strip(),
        "model": str(getattr(site_config, "AI_ASSISTANT_MODEL", "") or "").strip(),
        "max_tokens": getattr(site_config, "AI_ASSISTANT_MAX_TOKENS", 16384),
        "stream": getattr(site_config, "AI_ASSISTANT_STREAM", True) is True,
        "enable_thinking": getattr(site_config, "AI_ASSISTANT_ENABLE_THINKING", True) is True,
        "thinking_style": str(getattr(site_config, "AI_ASSISTANT_THINKING_STYLE", "chat_template_kwargs") or "chat_template_kwargs").strip(),
        "response_format": str(getattr(site_config, "AI_ASSISTANT_RESPONSE_FORMAT", "prompt") or "prompt").strip(),
    }


def _validate_url(url):
    if not url:
        return
    if len(url) > 500 or any(ch in url for ch in "\r\n "):
        raise DomainError("模型接口地址格式无效，不能包含空格或换行符", 422, "VALIDATION_ERROR")
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
        )
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise DomainError("模型接口地址须为有效的 http:// 或 https:// 地址，且不能内嵌用户名或密码", 422, "VALIDATION_ERROR")


class AiSettingsService:
    """Manages frontend-editable AI LLM configuration while keeping API keys hidden on the server."""

    def __init__(self, store):
        self.store = store

    def _salt(self):
        return str(self.store.path.resolve())

    def _read_row(self, connection):
        return connection.execute("SELECT * FROM ai_settings WHERE id=1").fetchone()

    def _build_runtime(self, row):
        defaults = _site_defaults()
        if row is None:
            return {
                **defaults,
                "source": "config",
                "api_key_source": "config" if defaults["api_key"] else "none",
                "version": 0,
                "updated_at": None,
            }
        saved_key = _deobfuscate(row["api_key_enc"], self._salt())
        if saved_key:
            effective_key = saved_key
            key_source = "saved"
        elif not row["api_key_cleared"] and defaults["api_key"]:
            effective_key = defaults["api_key"]
            key_source = "config"
        else:
            effective_key = ""
            key_source = "none"
        return {
            "enabled": bool(row["enabled"]),
            "url": str(row["url"] or "").strip(),
            "api_key": effective_key,
            "model": str(row["model"] or "").strip(),
            "max_tokens": int(row["max_tokens"]),
            "stream": bool(row["stream"]),
            "enable_thinking": bool(row["enable_thinking"]),
            "thinking_style": str(row["thinking_style"] or "chat_template_kwargs"),
            "response_format": str(row["response_format"] or "prompt"),
            "source": "saved",
            "api_key_source": key_source,
            "version": int(row["version"]),
            "updated_at": row["updated_at"],
        }

    def runtime_config(self):
        """Server-internal full config (includes decrypted API key). NEVER serialize to HTTP."""
        with self.store.connection() as connection:
            return self._build_runtime(self._read_row(connection))

    @staticmethod
    def _to_public(runtime):
        api_key = runtime.get("api_key", "")
        is_configured = assistant_gateway.configured(runtime)
        resolved_url = ""
        if runtime["url"]:
            try:
                resolved_url = assistant_gateway.normalize_endpoint_url(runtime["url"])
            except Exception:
                resolved_url = runtime["url"]
        return {
            "enabled": runtime["enabled"],
            "url": runtime["url"],
            "resolved_url": resolved_url,
            "model": runtime["model"],
            "max_tokens": runtime["max_tokens"],
            "stream": runtime["stream"],
            "enable_thinking": runtime["enable_thinking"],
            "thinking_style": runtime["thinking_style"],
            "response_format": runtime["response_format"],
            "api_key_configured": bool(api_key),
            "api_key_masked": mask_api_key(api_key),
            "api_key_source": runtime["api_key_source"],
            "source": runtime["source"],
            "configured": is_configured,
            "version": runtime["version"],
            "updated_at": runtime["updated_at"],
        }

    def public_settings(self):
        """Safe browser-facing AI settings payload — API key plaintext is strictly excluded."""
        return self._to_public(self.runtime_config())

    def update(self, payload):
        if not isinstance(payload, dict):
            raise DomainError("请求体必须是 JSON 对象", 422, "VALIDATION_ERROR")

        expected_version = payload.get("expected_version")
        if type(expected_version) is not int or expected_version < 0:
            raise DomainError("缺少有效的 expected_version", 422, "VALIDATION_ERROR")

        reset_to_config = bool(payload.get("reset_to_config", False))

        with self.store.connection(write=True) as connection:
            existing = self._read_row(connection)
            current_version = int(existing["version"]) if existing is not None else 0
            if expected_version != current_version:
                raise DomainError("AI 模型配置已被更新，请重新读取后再保存", 409, "STALE_SETTINGS")

            if reset_to_config:
                connection.execute("DELETE FROM ai_settings WHERE id=1")
                self.store.audit(connection, "settings.ai.reset", "settings", "ai", "恢复 AI 模型配置为服务端文件默认")
                return self._to_public(self._build_runtime(None))

            enabled = payload.get("enabled")
            if type(enabled) is not bool:
                raise DomainError("enabled 必须为布尔值", 422, "VALIDATION_ERROR")
            url = str(payload.get("url") or "").strip()
            model = str(payload.get("model") or "").strip()
            if len(model) > 200 or any(ch in model for ch in "\r\n"):
                raise DomainError("模型名称长度不能超过 200 字符，且不能包含换行符", 422, "VALIDATION_ERROR")
            _validate_url(url)

            max_tokens = payload.get("max_tokens", 16384)
            if type(max_tokens) is not int or not 1 <= max_tokens <= 131072:
                raise DomainError("max_tokens 须为 1—131072 的整数", 422, "VALIDATION_ERROR")

            stream = payload.get("stream", True)
            enable_thinking = payload.get("enable_thinking", True)
            if type(stream) is not bool or type(enable_thinking) is not bool:
                raise DomainError("stream 与 enable_thinking 必须为布尔值", 422, "VALIDATION_ERROR")

            thinking_style = str(payload.get("thinking_style") or "chat_template_kwargs").strip()
            if thinking_style not in THINKING_STYLES:
                raise DomainError("不支持的 thinking_style 参数", 422, "VALIDATION_ERROR")

            response_format = str(payload.get("response_format") or "prompt").strip()
            if response_format not in RESPONSE_FORMATS:
                raise DomainError("不支持的 response_format 参数", 422, "VALIDATION_ERROR")

            clear_api_key = bool(payload.get("clear_api_key", False))
            incoming_key = payload.get("api_key")
            if incoming_key is not None and not isinstance(incoming_key, str):
                raise DomainError("api_key 必须为字符串", 422, "VALIDATION_ERROR")
            new_key = (incoming_key or "").strip()
            if any(ch in new_key for ch in "\r\n") or len(new_key) > 512:
                raise DomainError("API Key 格式无效（不能包含换行符且不超过 512 字符）", 422, "VALIDATION_ERROR")

            salt = self._salt()
            prev_enc = existing["api_key_enc"] if existing is not None else ""
            prev_cleared = int(existing["api_key_cleared"]) if existing is not None else 0

            if clear_api_key:
                api_key_enc = ""
                api_key_cleared = 1
            elif new_key:
                api_key_enc = _obfuscate(new_key, salt)
                api_key_cleared = 0
            else:
                api_key_enc = prev_enc
                api_key_cleared = prev_cleared

            # Validate full effective configuration when enabling AI assistant
            defaults = _site_defaults()
            effective_key = (
                _deobfuscate(api_key_enc, salt)
                or ("" if api_key_cleared else defaults["api_key"])
            )
            if enabled and (not url or not model or not effective_key):
                raise DomainError("启用 AI 助手前，请填写完整的模型接口地址、模型名称和 API Key", 422, "VALIDATION_ERROR")

            stamp = domain.now()
            next_version = current_version + 1
            connection.execute(
                "INSERT INTO ai_settings(id,enabled,url,model,api_key_enc,api_key_cleared,max_tokens,"
                "stream,enable_thinking,thinking_style,response_format,version,updated_at) "
                "VALUES(1,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,url=excluded.url,model=excluded.model,"
                "api_key_enc=excluded.api_key_enc,api_key_cleared=excluded.api_key_cleared,"
                "max_tokens=excluded.max_tokens,stream=excluded.stream,enable_thinking=excluded.enable_thinking,"
                "thinking_style=excluded.thinking_style,response_format=excluded.response_format,"
                "version=excluded.version,updated_at=excluded.updated_at",
                (
                    int(enabled), url, model, api_key_enc, api_key_cleared, max_tokens,
                    int(stream), int(enable_thinking), thinking_style, response_format,
                    next_version, stamp,
                ),
            )
            key_note = "已清除密钥" if clear_api_key else ("已更新密钥" if new_key else "密钥未变更")
            self.store.audit(
                connection, "settings.ai.update", "settings", "ai",
                "更新 AI 大模型配置（enabled={}，model={}，{}）".format(enabled, model or "未填", key_note),
            )
            updated = self._read_row(connection)
            return self._to_public(self._build_runtime(updated))

    def test_connection(self):
        """Read-only minimal probe against the configured AI endpoint; never echoes keys or raw bodies."""
        runtime = self.runtime_config()
        try:
            url, key, model, _, _ = assistant_gateway.configuration(runtime)
        except IntegrationNotConfigured as err:
            return {"ok": False, "status": "unconfigured", "message": str(err), "elapsed_ms": 0}

        started = monotonic()
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "stream": False,
            "max_tokens": 8,
        }
        try:
            with requests.post(
                url,
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
                json=payload,
                timeout=(5, 10),
                allow_redirects=False,
            ) as resp:
                elapsed = round((monotonic() - started) * 1000)
                if 200 <= resp.status_code < 300:
                    return {
                        "ok": True,
                        "status": "ok",
                        "http_status": resp.status_code,
                        "resolved_url": url,
                        "message": "模型网关连通正常（HTTP {}，{} ms，已连接 {}）".format(resp.status_code, elapsed, url),
                        "elapsed_ms": elapsed,
                    }
                hint = ""
                try:
                    err_json = resp.json()
                    err_obj = err_json.get("error") if isinstance(err_json, dict) else None
                    if isinstance(err_obj, dict):
                        err_msg = str(err_obj.get("message") or err_obj.get("code") or "").strip()
                        if err_msg and key not in err_msg:
                            hint = "：" + err_msg[:120]
                except Exception:
                    pass
                return {
                    "ok": False,
                    "status": "http_error",
                    "http_status": resp.status_code,
                    "resolved_url": url,
                    "message": "模型网关返回 HTTP {}{}（请求地址：{}，模型：{}）".format(resp.status_code, hint, url, model),
                    "elapsed_ms": elapsed,
                }
        except requests.exceptions.Timeout:
            return {
                "ok": False,
                "status": "timeout",
                "message": "连接模型网关超时（>10s），请检查内网路由或网关负载",
                "elapsed_ms": round((monotonic() - started) * 1000),
            }
        except requests.exceptions.RequestException:
            return {
                "ok": False,
                "status": "network_error",
                "message": "无法连接模型网关，请检查地址、端口或 TLS 证书配置",
                "elapsed_ms": round((monotonic() - started) * 1000),
            }
