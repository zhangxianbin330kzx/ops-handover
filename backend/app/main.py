"""Flask 1.0.2 HTTP 接口（V5.2）；导入此模块不创建数据库或连接上游。"""
from datetime import datetime
from functools import wraps
import os
from time import monotonic

from flask import Flask, Response, abort, g, json, jsonify, request, send_from_directory
from werkzeug.exceptions import BadRequest, HTTPException

from .config import PROJECT, Settings
from .assistant import AssistantQuestion, AssistantService
from .change_tracking import IMPACT_FILTERS
from . import diagnostics
from .errors import DomainError
from .integrations.collection import build_collector
from .integrations.collection import GROUPS as CHANGE_GROUPS
from .integrations.duty import CST, build_duty_provider
from .integrations.messaging import build_messenger
from .models import (
    MISSING, HANDOVERS, GROUPS, ApplyCollection, BulkCheck, CheckUpdate,
    CollectionSettingsUpdate, CreateHandover, DraftUpdate, ManageHandovers,
    NoticeUpdate, OpenCurrentHandover, PushDelivery, PushSettingsUpdate,
    Recollect, RecollectModule, RejectHandover, ReminderSettingsUpdate,
    ResolveDelivery, ResumeReminder, RetentionSettingsUpdate, Versioned,
    boolean, choice, day_value, integer, invalid, nullable, text,
)
from .service import HandoverService
from .store import Store

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<rect width="32" height="32" rx="7" fill="#172b4d"/>'
    '<path d="M8 16h16M16 8v16" stroke="#7ab3ff" stroke-width="3" stroke-linecap="round"/>'
    '<circle cx="16" cy="16" r="4" fill="#ffffff"/>'
    '</svg>'
)


def body(model, optional=False):
    if optional and not request.get_data():
        return model.from_dict({})
    if not request.is_json:
        invalid("请求体必须使用 application/json")
    try:
        value = request.get_json()
    except BadRequest:
        invalid("请求体不是有效 JSON")
    if value is None and optional:
        value = {}
    return model.from_dict(value)


def raw_json_body():
    if not request.is_json:
        invalid("请求体必须使用 application/json")
    try:
        value = request.get_json()
    except BadRequest:
        invalid("请求体不是有效 JSON")
    if not isinstance(value, dict):
        invalid("请求体必须是 JSON 对象")
    return value


def query(name, parser, default=MISSING):
    value = request.args.get(name, default)
    if value is MISSING:
        invalid("缺少查询参数：" + name)
    try:
        return parser(value)
    except DomainError as error:
        invalid(name + ": " + error.message)


def create_app(settings=None, *, collector=None, duty_provider=None, messenger=None, recover_pushes=True, seed_demo=None):
    settings = settings or Settings.from_env()
    collector = collector or build_collector(settings)
    duty_provider = duty_provider or build_duty_provider(settings)
    messenger = messenger or build_messenger(settings)
    expected_source = "sample" if settings.runtime_mode == "demo" else "upstream"
    if collector.source != expected_source or duty_provider.source != expected_source:
        raise ValueError("数据适配器与运行模式不一致，已阻止启动")
    if (settings.runtime_mode == "demo") != (messenger.mode == "simulated"):
        raise ValueError("消息适配器与运行模式不一致，已阻止启动")
    store = Store(settings.database)
    service = HandoverService(store, collector, duty_provider, messenger,
                              runtime_mode=settings.runtime_mode,
                              test_tools_enabled=settings.test_tools_enabled,
                              default_group_id=settings.robot_group_id,
                              group_source="environment" if settings.robot_group_id else None)
    store.initialize(runtime_mode=settings.runtime_mode, recover_pushes=recover_pushes)
    should_seed = (os.environ.get("OPS_SEED_DEMO", "").strip().lower() in ("1", "true", "yes")
                   if seed_demo is None else bool(seed_demo))
    if should_seed and settings.runtime_mode == "demo":
        service.issues.seed_demo_if_empty()
        service.controls.seed_demo_if_empty()

    app = Flask(__name__, static_folder=None)
    app.config.update(JSON_AS_ASCII=False, JSON_SORT_KEYS=False, MAX_CONTENT_LENGTH=16000000)
    app.extensions["handover_service"] = service
    assistant = AssistantService(service)
    diagnostics.configure()

    @app.before_request
    def start_diagnostics():
        g.request_id = diagnostics.request_id(request.headers.get("X-OPS-Request-ID"))
        g.request_started = monotonic()
        g.diagnostic_scope = diagnostics.scope(request_id=g.request_id, stage="http")
        g.diagnostic_scope.__enter__()
        if request.endpoint == "assistant_answer":
            diagnostics.emit("assistant_request_start")

    @app.teardown_request
    def end_diagnostics(error):
        context = getattr(g, "diagnostic_scope", None)
        if context is not None:
            context.__exit__(None, None, None)

    def error_response(code, message, status):
        channel = "assistant" if request.endpoint == "assistant_answer" or code.startswith("ASSISTANT_") else "http"
        diagnostics.emit("http_error", channel=channel, error_code=code, http_status=status)
        return jsonify(error={"code": code, "message": message, "request_id": g.request_id}), status

    def api(rule, methods=("GET",), status=200):
        # Flask 1.0 不会自动将 dict/list 转换为 JSON，统一显式序列化。
        def decorate(handler):
            @wraps(handler)
            def respond(*args, **kwargs):
                return jsonify(handler(*args, **kwargs)), status
            app.route(rule, methods=list(methods))(respond)
            return handler
        return decorate

    @app.errorhandler(DomainError)
    def domain_error(error):
        return error_response(error.code, error.message, error.status)

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        channel = "assistant" if request.endpoint == "assistant_answer" else "http"
        diagnostics.emit("http_error", channel=channel, error_code="HTTP_" + str(error.code), http_status=error.code)
        response.set_data(json.dumps({"error": {"code": "HTTP_" + str(error.code), "message": error.name,
                                                "request_id": g.request_id}}))
        response.content_type = "application/json"
        return response

    @app.errorhandler(Exception)
    def unexpected_error(error):
        # Tracebacks and exception messages may include upstream credentials or business data.
        diagnostics.emit("backend_exception", channel="assistant", exception_type=type(error).__name__)
        return error_response("BACKEND_ERROR", "OPS 后端处理请求时发生异常，请按诊断编号查看服务日志", 500)

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-OPS-Request-ID"] = g.request_id
        if request.endpoint == "assistant_answer":
            diagnostics.emit("assistant_request_end", http_status=response.status_code,
                             elapsed_ms=round((monotonic() - g.request_started) * 1000))
        return response

    @app.route("/favicon.ico")
    @app.route("/favicon.svg")
    def favicon():
        return Response(_FAVICON_SVG, mimetype="image/svg+xml")

    @api("/api/health")
    def health():
        push = service.push_settings()
        return {"status": "ok", "version": "5.2", "database": "sqlite",
                "collection_source": service.collector.source,
                "duty_source": service.duty_provider.source, "push_mode": push["push_mode"],
                "push_group": push["group_id"], "environment": settings.environment,
                "runtime_mode": settings.runtime_mode,
                "frontend_ready": (PROJECT / "web" / "dist" / "index.html").is_file(),
                "test_tools_enabled": settings.test_tools_enabled}

    @api("/api/options")
    def options():
        current = datetime.now(CST)
        return {"today": current.date().isoformat(), "default_handover": "morning" if current.hour < 15 else "evening",
                "help_url": settings.help_url, "feedback_url": settings.feedback_url,
                "duty_calendar_url": settings.duty_calendar_url, "duty_signin_url": settings.duty_signin_url, **health()}

    @api("/api/assistant/status")
    def assistant_status():
        return assistant.status()

    @api("/api/handovers/<handover_id>/assistant", methods=("POST",))
    def assistant_answer(handover_id):
        return assistant.answer(handover_id, body(AssistantQuestion))

    @api("/api/handovers/<handover_id>/assistant/draft-reason", methods=("POST",))
    def assistant_draft_reason(handover_id):
        payload = raw_json_body()
        item_id = text(1, 120)(payload.get("item_id"))
        return service.draft_reason(handover_id, item_id)

    @api("/api/handovers/<handover_id>/diff")
    def handover_diff(handover_id):
        return service.shift_diff(handover_id)

    @api("/api/handovers/<handover_id>/briefing")
    def handover_briefing(handover_id):
        return service.briefing(handover_id)

    @api("/api/handovers/<handover_id>/changes/ai-summary", methods=("POST",))
    def handover_change_ai_summary(handover_id):
        return service.change_ai_summary(handover_id)

    @api("/api/handovers/<handover_id>/similar-history")
    def handover_similar_history(handover_id):
        return service.similar_history(
            handover_id,
            system=query("system", text(maximum=120, strip=False), ""),
            query=query("q", text(maximum=500, strip=False), ""),
            limit=query("limit", integer(1, 20), 5),
        )

    @api("/api/settings/push")
    def get_push_settings():
        return service.push_settings()

    @api("/api/settings/push", methods=("PUT",))
    def update_push_settings():
        return service.update_push_settings(body(PushSettingsUpdate))

    @api("/api/settings/reminders")
    def get_reminder_settings():
        return service.reminders.settings()

    @api("/api/settings/reminders", methods=("PUT",))
    def update_reminder_settings():
        return service.reminders.update_settings(body(ReminderSettingsUpdate))

    @api("/api/settings/collection")
    def get_collection_settings():
        return service.auto_collection.settings()

    @api("/api/settings/retention")
    def get_retention_settings():
        return service.retention.settings()

    @api("/api/settings/retention", methods=("PUT",))
    def update_retention_settings():
        return service.retention.update_settings(body(RetentionSettingsUpdate))

    @api("/api/settings/collection", methods=("PUT",))
    def update_collection_settings():
        return service.auto_collection.update_settings(body(CollectionSettingsUpdate))

    @api("/api/settings/ai")
    def get_ai_settings():
        return service.ai_settings.public_settings()

    @api("/api/settings/ai", methods=("PUT",))
    def update_ai_settings():
        return service.ai_settings.update(raw_json_body())

    @api("/api/settings/ai/test", methods=("POST",))
    def test_ai_settings():
        return service.ai_settings.test_connection()

    @api("/api/handovers/<handover_id>/collection")
    def get_collection(handover_id):
        return service.auto_collection.status(handover_id)

    @api("/api/handovers/<handover_id>/apply-collection", methods=("POST",))
    def apply_collection(handover_id):
        return service.auto_collection.apply(handover_id, body(ApplyCollection), compact=query("compact", boolean, False))

    @api("/api/handovers")
    def list_handovers():
        return service.list(query("handover_date", nullable(day_value), None),
                            query("handover", nullable(choice(HANDOVERS)), None),
                            deleted=query("deleted", boolean, False))

    @api("/api/handovers/manage", methods=("POST",))
    def manage_handovers():
        return service.manage(body(ManageHandovers))

    @api("/api/handovers", methods=("POST",), status=201)
    def create_handover():
        return service.create(body(CreateHandover), compact=query("compact", boolean, False))

    @api("/api/handovers/current", methods=("POST",))
    def open_current():
        current = datetime.now(CST)
        handover = body(OpenCurrentHandover, optional=True).handover
        return service.open_current(current.date(), handover or ("morning" if current.hour < 15 else "evening"))

    @api("/api/handovers/<handover_id>")
    def get_handover(handover_id):
        return service.get(handover_id)

    @api("/api/handovers/<handover_id>/summary")
    def get_summary(handover_id):
        return service.get(handover_id, summary=True)

    @api("/api/handovers/<handover_id>/reminder")
    def get_reminder(handover_id):
        return service.reminders.status(handover_id)

    @api("/api/handovers/<handover_id>/reminder/resume", methods=("POST",))
    def resume_reminder(handover_id):
        parsed = body(ResumeReminder)
        return service.reminders.resume(handover_id, parsed.expected_version, parsed.note)

    @api("/api/handovers/<handover_id>/activity")
    def get_activity(handover_id):
        return service.activity(handover_id)

    @api("/api/handovers/<handover_id>/items")
    def get_items(handover_id):
        revision = query("revision", integer(1))
        group = query("group", choice(GROUPS), "all")
        page = query("page", integer(1), 1)
        page_size = query("page_size", integer(20, 100), 20)
        if page_size not in (20, 50, 100):
            raise DomainError("每页条数须为 20、50 或 100", 422, "INVALID_PAGE_SIZE")
        return service.items(
            handover_id, revision, group, page, page_size,
            query("q", text(maximum=2000, strip=False), ""),
            query("system", text(strip=False), ""), query("status", text(strip=False), ""),
            query("level", text(strip=False), ""),
            query("check_state", choice(("all", "unchecked", "checked", "annotated")), "all"),
            query("sort", choice(("attention", "time_desc", "time_asc")), "attention"),
            query("change_group", choice(("",) + tuple(key for key, _ in CHANGE_GROUPS)), ""),
            query("execution_mode", choice(("", "AUTO", "MANUAL", "UNKNOWN")), ""),
            query("execution_bucket", choice(("", "risk_blocked", "in_progress", "not_started", "finished", "unfinished")), ""),
            query("core_system", text(maximum=40, strip=False), ""),
            query("order_category", choice(("", "change", "release")), ""),
            query("impact_filter", choice(IMPACT_FILTERS), ""),
        )

    @api("/api/handovers/<handover_id>/rounds/<round_number>")
    def get_round(handover_id, round_number):
        return service.archived_round(handover_id, integer(1, 9223372036854775807)(round_number))

    @api("/api/handovers/<handover_id>", methods=("PATCH",))
    def update_handover(handover_id):
        return service.update(handover_id, body(DraftUpdate), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/notice", methods=("PUT",))
    def update_notice(handover_id):
        return service.update_notice(handover_id, body(NoticeUpdate))

    @api("/api/handovers/<handover_id>/recollect", methods=("POST",))
    def recollect(handover_id):
        return service.recollect(handover_id, body(Recollect), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/recollect-module", methods=("POST",))
    def recollect_module(handover_id):
        return service.recollect_module(handover_id, body(RecollectModule), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/refresh-maintenance", methods=("POST",))
    def refresh_maintenance(handover_id):
        return service.refresh_maintenance(handover_id, body(Versioned), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/submit", methods=("POST",))
    def submit(handover_id):
        return service.submit(handover_id, body(Versioned), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/reject", methods=("POST",))
    def reject(handover_id):
        return service.reject(handover_id, body(RejectHandover), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/checks", methods=("PATCH",))
    def check(handover_id):
        return service.check(handover_id, body(CheckUpdate), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/checks/bulk", methods=("POST",))
    def bulk_check(handover_id):
        return service.bulk_check(handover_id, body(BulkCheck), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/confirm", methods=("POST",))
    def confirm(handover_id):
        return service.confirm(handover_id, body(Versioned), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/deliveries/<kind>", methods=("POST",))
    def push(handover_id, kind):
        return service.push(handover_id, choice(("brief", "notice"))(kind), body(PushDelivery), compact=query("compact", boolean, False))

    @api("/api/handovers/<handover_id>/deliveries/<kind>/resolve", methods=("POST",))
    def resolve_delivery(handover_id, kind):
        return service.resolve_delivery(handover_id, choice(("brief", "notice"))(kind), body(ResolveDelivery), compact=query("compact", boolean, False))

    @app.route("/api/handovers/<handover_id>/image")
    def image(handover_id):
        return Response(service.image(handover_id, query("revision", nullable(integer(1)), None)), mimetype="image/png")

    @api("/api/handovers/<handover_id>/versions/<revision>")
    def version(handover_id, revision):
        info = query("info", nullable(choice(("maintenance", "alert_events"))), None)
        return service.version(handover_id, integer(1, 9223372036854775807)(revision), info)

    # --- V5.2 Change step progress tracking (B2-B4) ---
    @api("/api/changes/<order_id>/progress", methods=("PUT",))
    def update_change_progress(order_id):
        return service.change_tracking.update_progress(order_id, raw_json_body())

    # --- V5.2 Handover Issues Ledger (A1-A4) ---
    @api("/api/issues")
    def list_issues():
        return service.issues.list(
            issue_no=query("issue_no", text(maximum=40, strip=False), ""),
            status=query("status", text(maximum=20, strip=False), ""),
            governance_status=query("governance_status", text(maximum=40, strip=False), ""),
            reason_type=query("reason_type", text(maximum=40, strip=False), ""),
            system_code=query("system_code", text(maximum=100, strip=False), ""),
            urgency=query("urgency", text(maximum=20, strip=False), ""),
            reporter=query("reporter", text(maximum=100, strip=False), ""),
            assignee=query("assignee", text(maximum=100, strip=False), ""),
            q=query("q", text(maximum=200, strip=False), ""),
            date_from=query("date_from", text(maximum=20, strip=False), ""),
            date_to=query("date_to", text(maximum=20, strip=False), ""),
            handover_only=query("handover_only", boolean, False),
            wiki_rejected_only=query("wiki_rejected_only", boolean, False),
            page=query("page", integer(1), 1),
            page_size=query("page_size", integer(5, 100), 20),
        )

    @api("/api/issues", methods=("POST",), status=201)
    def create_issue():
        return service.issues.create(raw_json_body())

    @api("/api/issues/<issue_id>")
    def get_issue(issue_id):
        return service.issues.get(issue_id)

    @api("/api/issues/<issue_id>", methods=("PATCH",))
    def update_issue(issue_id):
        return service.issues.update(issue_id, raw_json_body())

    @api("/api/issues/<issue_id>", methods=("DELETE",))
    def delete_issue(issue_id):
        return service.issues.delete(issue_id)

    @api("/api/issues/<issue_id>/logs", methods=("POST",), status=201)
    def add_issue_log(issue_id):
        return service.issues.add_log(issue_id, raw_json_body())

    @api("/api/issues/<issue_id>/convert-jira", methods=("POST",))
    def convert_issue_jira(issue_id):
        return service.issues.convert_jira(issue_id, raw_json_body() if request.get_data() else {})

    @api("/api/issues/attachments", methods=("POST",), status=201)
    def upload_issue_attachment():
        if "file" in request.files:
            uploaded = request.files["file"]
            return service.issues.save_attachment(uploaded.filename, uploaded.mimetype, uploaded.read())
        payload = raw_json_body()
        data_url = str(payload.get("data_url") or "")
        if not data_url.startswith("data:image/") or ";base64," not in data_url:
            invalid("请提供 multipart 文件或 base64 图片 data_url")
        header, b64 = data_url.split(";base64,", 1)
        mime = header[5:]
        import base64
        try:
            raw = base64.b64decode(b64, validate=True)
        except ValueError:
            invalid("图片 base64 编码无效")
        return service.issues.save_attachment(payload.get("filename") or "paste.png", mime, raw)

    @app.route("/api/issues/attachments/<attachment_id>")
    def read_issue_attachment(attachment_id):
        raw, mime, _ = service.issues.read_attachment(attachment_id)
        return Response(raw, mimetype=mime)

    # --- V5.2 Operational Controls: Alert Silences Ledger (C1) ---
    @api("/api/controls")
    def list_controls():
        return service.controls.list(
            kind=query("kind", text(maximum=20, strip=False), ""),
            status=query("status", text(maximum=20, strip=False), ""),
        )

    @api("/api/controls", methods=("POST",), status=201)
    def create_control():
        return service.controls.create(raw_json_body())

    @api("/api/controls/<control_id>/restore", methods=("POST",))
    def restore_control(control_id):
        return service.controls.restore(control_id, raw_json_body() if request.get_data() else {})

    @api("/api/controls/<control_id>", methods=("DELETE",))
    def delete_control(control_id):
        return service.controls.delete(control_id)

    # --- V5.2 Analytics, Compliance Audit Export & Self-Check (F3/G3) ---
    @api("/api/analytics/summary")
    def analytics_summary():
        return service.analytics.summary(days=query("days", integer(1, 365), 30))

    @api("/api/analytics/audit-export")
    def analytics_audit_export():
        return service.analytics.audit_export(days=query("days", integer(1, 365), 30))

    @api("/api/diagnostics/self-check", methods=("POST",))
    def diagnostics_self_check():
        return service.analytics.self_check()

    # 限定为前端构建目录；拒绝隐藏文件、目录穿越和指向目录外的软链接。
    static_dir = (PROJECT / "web" / "dist").resolve()
    if (static_dir / "index.html").is_file():
        @app.route("/", defaults={"filename": "index.html"})
        @app.route("/<path:filename>")
        def frontend(filename):
            if any(part.startswith(".") for part in filename.split("/")):
                abort(404)
            try:
                target = (static_dir / filename).resolve()
                if static_dir not in target.parents or not target.is_file():
                    abort(404)
            except (ValueError, OSError, RuntimeError):
                abort(404)
            return send_from_directory(str(static_dir), filename)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=False, use_reloader=False)
