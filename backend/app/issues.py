"""交接事项台账服务（替代原 OPS 周例会/交接事项登记页，并与值班交接按类联动）。"""
import hashlib
from html.parser import HTMLParser
from html import escape
import re
from uuid import uuid4

from . import domain
from .errors import DomainError
from .text import plain

REASON_TYPES = ("原因排查", "值班待办", "自动切换", "故障告警", "变更反馈")
GOVERNANCE_STATUSES = ("1_未分拣", "2_分析中", "3_治理中", "4_待验收", "5_已闭环")
URGENCIES = ("紧急", "高", "中", "低")
ISSUE_STATUSES = ("open", "closed")
LOG_KINDS = ("worklog", "remark", "status", "jira", "handover_note")
ALLOWED_IMAGE_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024

_ALLOWED_TAGS = frozenset((
    "p", "br", "b", "strong", "i", "em", "u", "s", "del",
    "ul", "ol", "li", "blockquote", "code", "pre", "span", "div", "a", "img",
))
_VOID_TAGS = frozenset(("br", "img"))


class _SafeHtmlSanitizer(HTMLParser):
    """Whitelist HTML sanitizer preserving formatting and safe image/link references."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style", "iframe", "object", "embed"):
            self._skip_depth += 1
            return
        if self._skip_depth or tag not in _ALLOWED_TAGS:
            return
        safe_attrs = []
        for name, value in attrs:
            name = name.lower()
            if value is None:
                continue
            value = value.strip()
            if tag == "a" and name == "href":
                if value.startswith(("http://", "https://", "/")):
                    safe_attrs.append('href="{}" target="_blank" rel="noopener noreferrer"'.format(escape(value, quote=True)))
            elif tag == "img" and name == "src":
                if value.startswith(("api/issues/attachments/", "/api/issues/attachments/", "data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,", "data:image/gif;base64,")):
                    safe_attrs.append('src="{}"'.format(escape(value, quote=True)))
            elif tag == "img" and name == "alt":
                safe_attrs.append('alt="{}"'.format(escape(value[:200], quote=True)))
            elif name == "style":
                # Allow only safe color / font-size / text-align declarations.
                decls = []
                for chunk in value.split(";"):
                    if ":" not in chunk:
                        continue
                    prop, val = chunk.split(":", 1)
                    prop, val = prop.strip().lower(), val.strip()
                    if prop in ("color", "background-color") and re.fullmatch(r"#[0-9a-fA-F]{3,8}|rgb\([0-9,\s]+\)", val):
                        decls.append("{}:{}".format(prop, val))
                    elif prop == "font-size" and re.fullmatch(r"[0-9]{1,2}px", val):
                        decls.append("{}:{}".format(prop, val))
                    elif prop == "text-align" and val in ("left", "center", "right"):
                        decls.append("{}:{}".format(prop, val))
                if decls:
                    safe_attrs.append('style="{}"'.format(escape(";".join(decls), quote=True)))
        attr_text = (" " + " ".join(safe_attrs)) if safe_attrs else ""
        self.parts.append("<{}{}>".format(tag, attr_text))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "iframe", "object", "embed"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if not self._skip_depth and tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.parts.append("</{}>".format(tag))

    def handle_data(self, data):
        if not self._skip_depth:
            self.parts.append(escape(data))


def sanitize_html(raw_html):
    if not raw_html:
        return ""
    parser = _SafeHtmlSanitizer()
    parser.feed(str(raw_html))
    parser.close()
    return "".join(parser.parts).strip()


def derive_title(title, content_text):
    clean_title = " ".join(str(title or "").split())
    if clean_title:
        return clean_title[:200]
    first_line = next((line.strip() for line in str(content_text or "").splitlines() if line.strip()), "")
    if not first_line:
        return "日常交接事项"
    return first_line[:80] + ("…" if len(first_line) > 80 else "")


def _validate_url(url):
    value = str(url or "").strip()
    if not value:
        return ""
    if not value.startswith(("http://", "https://")) or any(ch in value for ch in "\r\n "):
        raise DomainError("知识库链接须以 http:// 或 https:// 开头", 422, "INVALID_WIKI_URL")
    return value[:1000]


class IssueLedgerService:
    """Native handover issue registration & governance ledger."""

    def __init__(self, store, runtime_mode="demo"):
        self.store = store
        self.runtime_mode = runtime_mode

    def _attachments_dir(self):
        directory = self.store.path.resolve().parent / "attachments"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def seed_demo_if_empty(self):
        if self.runtime_mode != "demo":
            return
        with self.store.connection(write=True) as connection:
            existing = connection.execute("SELECT COUNT(*) FROM handover_issues").fetchone()[0]
            if existing:
                return
            stamp = domain.now()
            samples = [
                {
                    "issue_no": 20250,
                    "status": "open",
                    "reason_type": "值班待办",
                    "show_in_handover": 1,
                    "governance_status": "1_未分拣",
                    "urgency": "高",
                    "system_code": "PAY",
                    "title": "支付渠道夜间对账文件延迟到达需持续关注",
                    "content_html": "<p>支付系统（PAY）夜间渠道对账文件延迟 18 分钟落地，已联系上游确认今日批次补齐。</p><p><strong>交接动作：</strong>请下一班在 10:30 前复核对账状态是否转为完成，若仍卡滞立即联系渠道联系人。</p>",
                    "reporter": "张三",
                    "assignee": "王五",
                    "alert_no": "ALT-DEMO-20261214-01",
                    "jira_key": "PAY-17352",
                    "jira_status": "待办",
                    "wiki_url": "https://wiki.example.invalid/pages/viewpage.action?pageId=102401",
                    "wiki_rejected": 0,
                    "remark": "已电话同步渠道值班接口人",
                },
                {
                    "issue_no": 20251,
                    "status": "open",
                    "reason_type": "值班待办",
                    "show_in_handover": 1,
                    "governance_status": "2_分析中",
                    "urgency": "紧急",
                    "system_code": "ORDER",
                    "title": "订单库主从复制延迟偶发超 5 秒，需盯防晚高峰",
                    "content_html": "<p>订单核心库在批量导入期间出现主从同步延迟峰值 6.2s，目前回落至 0.4s。</p><p>已临时限流非核心报表只读查询，请接班持续观察晚高峰 18:00-20:00 复制水位。</p>",
                    "reporter": "李四",
                    "assignee": "赵六",
                    "alert_no": "ALT-DEMO-20261214-02",
                    "jira_key": "ORDER-8841",
                    "jira_status": "处理中",
                    "wiki_url": "",
                    "wiki_rejected": 0,
                    "remark": "DBA 已介入分析慢 SQL",
                },
                {
                    "issue_no": 20257,
                    "status": "open",
                    "reason_type": "原因排查",
                    "show_in_handover": 0,
                    "governance_status": "1_未分拣",
                    "urgency": "中",
                    "system_code": "DASP",
                    "title": "DASP 调度节点定时任务偶发超时根因排查",
                    "content_html": "<p>本周累计出现 2 次 DASP 调度节点任务心跳超时，已自动重试恢复，纳入周例会根因治理清单。</p>",
                    "reporter": "周九",
                    "assignee": "吴十",
                    "alert_no": "",
                    "jira_key": "DASP-29403",
                    "jira_status": "待办",
                    "wiki_url": "https://wiki.example.invalid/pages/viewpage.action?pageId=102488",
                    "wiki_rejected": 1,
                    "remark": "知识库复盘文档被驳回，需补充根因日志截图后重新提交",
                },
                {
                    "issue_no": 20260,
                    "status": "open",
                    "reason_type": "自动切换",
                    "show_in_handover": 0,
                    "governance_status": "3_治理中",
                    "urgency": "中",
                    "system_code": "USER",
                    "title": "用户系统自动切换开关演练后待恢复自动策略",
                    "content_html": "<p>上周演练期间临时关闭 USER 自动切换，研发正在验证探针稳定性，周例会跟踪恢复进度。</p>",
                    "reporter": "钱七",
                    "assignee": "孙八",
                    "alert_no": "",
                    "jira_key": "USER-5120",
                    "jira_status": "处理中",
                    "wiki_url": "",
                    "wiki_rejected": 0,
                    "remark": "",
                },
                {
                    "issue_no": 20264,
                    "status": "open",
                    "reason_type": "变更反馈",
                    "show_in_handover": 0,
                    "governance_status": "1_未分拣",
                    "urgency": "低",
                    "system_code": "INVENTORY",
                    "title": "库存系统变更后监控指标命名变更需更新巡检规则",
                    "content_html": "<p>库存服务升级后指标后缀调整，建议研发和监控团队统一更新北极星巡检规则。</p>",
                    "reporter": "张三",
                    "assignee": "李四",
                    "alert_no": "",
                    "jira_key": "DASP-29412",
                    "jira_status": "待办",
                    "wiki_url": "",
                    "wiki_rejected": 0,
                    "remark": "",
                },
            ]
            for item in samples:
                issue_id = str(uuid4())
                text_body = plain(item["content_html"])
                connection.execute(
                    "INSERT INTO handover_issues(id,issue_no,status,reason_type,show_in_handover,governance_status,"
                    "urgency,system_code,title,content_html,content_text,reporter,assignee,alert_no,jira_key,"
                    "jira_status,wiki_url,wiki_rejected,remark,source,runtime_mode,version,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'native',?,1,?,?)",
                    (
                        issue_id, item["issue_no"], item["status"], item["reason_type"], item["show_in_handover"],
                        item["governance_status"], item["urgency"], item["system_code"], item["title"],
                        sanitize_html(item["content_html"]), text_body, item["reporter"], item["assignee"],
                        item["alert_no"], item["jira_key"], item["jira_status"], item["wiki_url"],
                        item["wiki_rejected"], item["remark"], self.runtime_mode, stamp, stamp,
                    ),
                )
                connection.execute(
                    "INSERT INTO handover_issue_logs(issue_id,kind,author,content,created_at) VALUES(?,?,?,?,?)",
                    (issue_id, "worklog", item["reporter"], "初始登记事项。", stamp),
                )

    @staticmethod
    def _serialize(row, log_count=0, logs=None):
        item = dict(row)
        item["show_in_handover"] = bool(item["show_in_handover"])
        item["wiki_rejected"] = bool(item["wiki_rejected"])
        item["log_count"] = log_count
        if logs is not None:
            item["logs"] = logs
        return item

    def _next_issue_no(self, connection):
        row = connection.execute("SELECT MAX(issue_no) AS max_no FROM handover_issues").fetchone()
        return max(20265, (row["max_no"] or 20264) + 1)

    def list(self, *, issue_no=None, status=None, governance_status=None, reason_type=None,
             system_code=None, urgency=None, reporter=None, assignee=None, q=None,
             date_from=None, date_to=None, handover_only=False, wiki_rejected_only=False,
             page=1, page_size=20):
        filters = ["runtime_mode=?"]
        values = [self.runtime_mode]
        if issue_no:
            filters.append("CAST(issue_no AS TEXT) LIKE ?")
            values.append("%" + str(issue_no).strip() + "%")
        if status in ISSUE_STATUSES:
            filters.append("status=?")
            values.append(status)
        if governance_status:
            filters.append("governance_status=?")
            values.append(governance_status)
        if reason_type:
            filters.append("reason_type=?")
            values.append(reason_type)
        if system_code:
            filters.append("system_code=?")
            values.append(system_code)
        if urgency:
            filters.append("urgency=?")
            values.append(urgency)
        if reporter:
            filters.append("reporter LIKE ?")
            values.append("%" + reporter.strip() + "%")
        if assignee:
            filters.append("assignee LIKE ?")
            values.append("%" + assignee.strip() + "%")
        if handover_only:
            filters.append("show_in_handover=1")
        if wiki_rejected_only:
            filters.append("wiki_rejected=1")
        if date_from:
            filters.append("substr(created_at,1,10)>=?")
            values.append(date_from)
        if date_to:
            filters.append("substr(created_at,1,10)<=?")
            values.append(date_to)
        if q and q.strip():
            like = "%" + q.strip() + "%"
            filters.append("(title LIKE ? OR content_text LIKE ? OR remark LIKE ? OR jira_key LIKE ? OR alert_no LIKE ? OR system_code LIKE ?)")
            values.extend([like] * 6)

        where = " WHERE " + " AND ".join(filters)
        with self.store.connection() as connection:
            total = connection.execute("SELECT COUNT(*) FROM handover_issues" + where, values).fetchone()[0]
            offset = (max(1, page) - 1) * page_size
            rows = connection.execute(
                "SELECT i.*, (SELECT COUNT(*) FROM handover_issue_logs l WHERE l.issue_id=i.id) AS _log_count "
                "FROM handover_issues i" + where + " ORDER BY i.wiki_rejected DESC, CASE i.status WHEN 'open' THEN 0 ELSE 1 END, i.created_at DESC, i.issue_no DESC LIMIT ? OFFSET ?",
                values + [page_size, offset],
            ).fetchall()
            stats = connection.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
                "SUM(CASE WHEN status='open' AND show_in_handover=1 THEN 1 ELSE 0 END) AS handover_open_count, "
                "SUM(CASE WHEN wiki_rejected=1 AND status='open' THEN 1 ELSE 0 END) AS wiki_rejected_count "
                "FROM handover_issues WHERE runtime_mode=?",
                (self.runtime_mode,),
            ).fetchone()
            systems = [
                row["system_code"]
                for row in connection.execute(
                    "SELECT DISTINCT system_code FROM handover_issues WHERE runtime_mode=? AND system_code!='' ORDER BY system_code",
                    (self.runtime_mode,),
                )
            ]
        items = []
        for row in rows:
            data = dict(row)
            log_count = data.pop("_log_count", 0)
            items.append(self._serialize(data, log_count=log_count))
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "stats": {
                "total": stats["total"] or 0,
                "open_count": stats["open_count"] or 0,
                "handover_open_count": stats["handover_open_count"] or 0,
                "wiki_rejected_count": stats["wiki_rejected_count"] or 0,
            },
            "facets": {
                "reason_types": list(REASON_TYPES),
                "governance_statuses": list(GOVERNANCE_STATUSES),
                "urgencies": list(URGENCIES),
                "systems": systems,
            },
        }

    def get(self, issue_id):
        with self.store.connection() as connection:
            row = connection.execute("SELECT * FROM handover_issues WHERE id=? AND runtime_mode=?",
                                     (issue_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("交接事项不存在", 404, "NOT_FOUND")
            logs = [dict(item) for item in connection.execute(
                "SELECT id,kind,author,content,created_at FROM handover_issue_logs WHERE issue_id=? ORDER BY id DESC",
                (issue_id,),
            )]
            return self._serialize(row, log_count=len(logs), logs=logs)

    def create(self, payload):
        reason_type = str(payload.get("reason_type") or "").strip()
        if reason_type not in REASON_TYPES:
            raise DomainError("请选择有效的交接原因分类", 422, "VALIDATION_ERROR")
        urgency = str(payload.get("urgency") or "中").strip()
        if urgency not in URGENCIES:
            raise DomainError("请选择有效的紧急程度", 422, "VALIDATION_ERROR")
        governance_status = str(payload.get("governance_status") or "1_未分拣").strip()
        if governance_status not in GOVERNANCE_STATUSES:
            raise DomainError("请选择有效的治理状态", 422, "VALIDATION_ERROR")
        status = str(payload.get("status") or "open").strip()
        if status not in ISSUE_STATUSES:
            raise DomainError("事项状态只支持 open 或 closed", 422, "VALIDATION_ERROR")
        system_code = str(payload.get("system_code") or "").strip()[:100]
        if not system_code:
            raise DomainError("请选择或填写所属 S项目/系统", 422, "VALIDATION_ERROR")
        assignee = str(payload.get("assignee") or "").strip()[:100]
        if not assignee:
            raise DomainError("请填写经办人", 422, "VALIDATION_ERROR")
        content_html = sanitize_html(payload.get("content_html") or payload.get("content") or "")
        content_text = plain(content_html)
        title = derive_title(payload.get("title"), content_text)
        if not content_text and not str(payload.get("title") or "").strip():
            raise DomainError("请填写事项描述", 422, "VALIDATION_ERROR")
        wiki_url = _validate_url(payload.get("wiki_url"))
        # Default: 值班待办 automatically enters shift handover; other types opt-in.
        if "show_in_handover" in payload and payload["show_in_handover"] is not None:
            show_in_handover = 1 if bool(payload["show_in_handover"]) else 0
        else:
            show_in_handover = 1 if reason_type == "值班待办" else 0
        reporter = str(payload.get("reporter") or "值班员").strip()[:100]
        alert_no = str(payload.get("alert_no") or "").strip()[:120]
        jira_key = str(payload.get("jira_key") or "").strip()[:120]
        jira_status = str(payload.get("jira_status") or ("待办" if jira_key else "")).strip()[:60]
        remark = str(payload.get("remark") or "").strip()[:4000]
        wiki_rejected = 1 if bool(payload.get("wiki_rejected", False)) else 0
        issue_id = str(uuid4())
        stamp = domain.now()
        closed_at = stamp if status == "closed" else None

        with self.store.connection(write=True) as connection:
            issue_no = self._next_issue_no(connection)
            connection.execute(
                "INSERT INTO handover_issues(id,issue_no,status,reason_type,show_in_handover,governance_status,"
                "urgency,system_code,title,content_html,content_text,reporter,assignee,alert_no,jira_key,"
                "jira_status,wiki_url,wiki_rejected,remark,source,runtime_mode,version,created_at,updated_at,closed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'native',?,1,?,?,?)",
                (
                    issue_id, issue_no, status, reason_type, show_in_handover, governance_status,
                    urgency, system_code, title, content_html, content_text, reporter, assignee,
                    alert_no, jira_key, jira_status, wiki_url, wiki_rejected, remark,
                    self.runtime_mode, stamp, stamp, closed_at,
                ),
            )
            connection.execute(
                "INSERT INTO handover_issue_logs(issue_id,kind,author,content,created_at) VALUES(?,?,?,?,?)",
                (issue_id, "worklog", reporter, "新增事项（分类：{}，紧急程度：{}）。".format(reason_type, urgency), stamp),
            )
            self.store.audit(connection, "issue.create", "issue", issue_id,
                             "登记交接事项 #{} [{}] {}".format(issue_no, reason_type, title), actor=reporter)
        return self.get(issue_id)

    def update(self, issue_id, payload):
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT * FROM handover_issues WHERE id=? AND runtime_mode=?",
                                     (issue_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("交接事项不存在", 404, "NOT_FOUND")
            expected = payload.get("expected_version")
            if expected is not None and int(expected) != row["version"]:
                raise DomainError("事项已被他人更新，请刷新后重试", 409, "STALE_VERSION")

            current = dict(row)
            reason_type = str(payload.get("reason_type", current["reason_type"])).strip()
            if reason_type not in REASON_TYPES:
                raise DomainError("请选择有效的交接原因分类", 422, "VALIDATION_ERROR")
            urgency = str(payload.get("urgency", current["urgency"])).strip()
            if urgency not in URGENCIES:
                raise DomainError("请选择有效的紧急程度", 422, "VALIDATION_ERROR")
            governance_status = str(payload.get("governance_status", current["governance_status"])).strip()
            if governance_status not in GOVERNANCE_STATUSES:
                raise DomainError("请选择有效的治理状态", 422, "VALIDATION_ERROR")
            status = str(payload.get("status", current["status"])).strip()
            if status not in ISSUE_STATUSES:
                raise DomainError("事项状态只支持 open 或 closed", 422, "VALIDATION_ERROR")
            system_code = str(payload.get("system_code", current["system_code"])).strip()[:100]
            assignee = str(payload.get("assignee", current["assignee"])).strip()[:100]
            if not system_code or not assignee:
                raise DomainError("S项目和经办人不能为空", 422, "VALIDATION_ERROR")
            if "content_html" in payload or "content" in payload:
                content_html = sanitize_html(payload.get("content_html", payload.get("content", "")))
                content_text = plain(content_html)
            else:
                content_html = current["content_html"]
                content_text = current["content_text"]
            title = derive_title(payload.get("title", current["title"]), content_text)
            wiki_url = _validate_url(payload.get("wiki_url", current["wiki_url"]))
            if "show_in_handover" in payload and payload["show_in_handover"] is not None:
                show_in_handover = 1 if bool(payload["show_in_handover"]) else 0
            elif "reason_type" in payload and reason_type != current["reason_type"]:
                show_in_handover = 1 if reason_type == "值班待办" else current["show_in_handover"]
            else:
                show_in_handover = current["show_in_handover"]
            alert_no = str(payload.get("alert_no", current["alert_no"]) or "").strip()[:120]
            jira_key = str(payload.get("jira_key", current["jira_key"]) or "").strip()[:120]
            jira_status = str(payload.get("jira_status", current["jira_status"]) or "").strip()[:60]
            remark = str(payload.get("remark", current["remark"]) or "").strip()[:4000]
            wiki_rejected = 1 if bool(payload.get("wiki_rejected", current["wiki_rejected"])) else 0
            actor = str(payload.get("actor") or payload.get("reporter") or current["reporter"] or "值班员").strip()[:100]
            stamp = domain.now()
            closed_at = current["closed_at"]
            if status == "closed" and current["status"] != "closed":
                closed_at = stamp
            elif status == "open":
                closed_at = None

            connection.execute(
                "UPDATE handover_issues SET status=?,reason_type=?,show_in_handover=?,governance_status=?,"
                "urgency=?,system_code=?,title=?,content_html=?,content_text=?,assignee=?,alert_no=?,"
                "jira_key=?,jira_status=?,wiki_url=?,wiki_rejected=?,remark=?,version=version+1,updated_at=?,closed_at=? "
                "WHERE id=?",
                (
                    status, reason_type, show_in_handover, governance_status, urgency, system_code,
                    title, content_html, content_text, assignee, alert_no, jira_key, jira_status,
                    wiki_url, wiki_rejected, remark, stamp, closed_at, issue_id,
                ),
            )
            changes = []
            if status != current["status"]:
                changes.append("状态改为「{}」".format("正常(开启)" if status == "open" else "已关闭"))
            if governance_status != current["governance_status"]:
                changes.append("治理状态改为「{}」".format(governance_status))
            if bool(show_in_handover) != bool(current["show_in_handover"]):
                changes.append("纳入值班交接：{}".format("是" if show_in_handover else "否"))
            if changes:
                connection.execute(
                    "INSERT INTO handover_issue_logs(issue_id,kind,author,content,created_at) VALUES(?,?,?,?,?)",
                    (issue_id, "status", actor, "；".join(changes), stamp),
                )
            self.store.audit(connection, "issue.update", "issue", issue_id,
                             "更新事项 #{} {}".format(current["issue_no"], "；".join(changes) or title), actor=actor)
        return self.get(issue_id)

    def delete(self, issue_id, actor="值班员"):
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT issue_no,title FROM handover_issues WHERE id=? AND runtime_mode=?",
                                     (issue_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("交接事项不存在", 404, "NOT_FOUND")
            connection.execute("DELETE FROM handover_issues WHERE id=?", (issue_id,))
            self.store.audit(connection, "issue.delete", "issue", issue_id,
                             "删除事项 #{} {}".format(row["issue_no"], row["title"]), actor=actor)
        return {"deleted": True, "id": issue_id}

    def add_log(self, issue_id, payload):
        kind = str(payload.get("kind") or "worklog").strip()
        if kind not in LOG_KINDS:
            raise DomainError("日志类型无效", 422, "VALIDATION_ERROR")
        content = str(payload.get("content") or "").strip()
        if not content or len(content) > 4000:
            raise DomainError("跟进内容须为 1—4000 字符", 422, "VALIDATION_ERROR")
        author = str(payload.get("author") or "值班员").strip()[:100]
        stamp = domain.now()
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT issue_no,remark FROM handover_issues WHERE id=? AND runtime_mode=?",
                                     (issue_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("交接事项不存在", 404, "NOT_FOUND")
            connection.execute(
                "INSERT INTO handover_issue_logs(issue_id,kind,author,content,created_at) VALUES(?,?,?,?,?)",
                (issue_id, kind, author, content, stamp),
            )
            if kind == "remark":
                connection.execute("UPDATE handover_issues SET remark=?,updated_at=?,version=version+1 WHERE id=?",
                                   (content, stamp, issue_id))
            else:
                connection.execute("UPDATE handover_issues SET updated_at=? WHERE id=?", (stamp, issue_id))
            self.store.audit(connection, "issue.log", "issue", issue_id,
                             "事项 #{} 新增{}记录".format(row["issue_no"], "备注" if kind == "remark" else "工作日志"), actor=author)
        return self.get(issue_id)

    def convert_jira(self, issue_id, payload):
        """Link or simulate creating a JIRA ticket for this issue."""
        actor = str(payload.get("actor") or "值班员").strip()[:100]
        jira_key = str(payload.get("jira_key") or "").strip()[:120]
        jira_status = str(payload.get("jira_status") or "待办").strip()[:60]
        stamp = domain.now()
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT issue_no,system_code,jira_key FROM handover_issues WHERE id=? AND runtime_mode=?",
                                     (issue_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("交接事项不存在", 404, "NOT_FOUND")
            if not jira_key:
                if self.runtime_mode == "production":
                    raise DomainError("生产模式请填写已创建的 JIRA 单号或对接行内 JIRA 接口", 422, "JIRA_KEY_REQUIRED")
                prefix = re.sub(r"[^A-Za-z0-9]", "", row["system_code"] or "OPS").upper()[:12] or "OPS"
                jira_key = "{}-{}".format(prefix, row["issue_no"])
            connection.execute(
                "UPDATE handover_issues SET jira_key=?,jira_status=?,updated_at=?,version=version+1 WHERE id=?",
                (jira_key, jira_status, stamp, issue_id),
            )
            connection.execute(
                "INSERT INTO handover_issue_logs(issue_id,kind,author,content,created_at) VALUES(?,?,?,?,?)",
                (issue_id, "jira", actor, "关联/转入 JIRA：{}（状态：{}）".format(jira_key, jira_status), stamp),
            )
            self.store.audit(connection, "issue.convert_jira", "issue", issue_id,
                             "事项 #{} 关联 JIRA {}".format(row["issue_no"], jira_key), actor=actor)
        return self.get(issue_id)

    def save_attachment(self, filename, mime_type, raw_bytes):
        mime = str(mime_type or "").split(";", 1)[0].strip().lower()
        if mime not in ALLOWED_IMAGE_MIMES:
            raise DomainError("仅支持 PNG、JPG、GIF、WEBP 图片附件", 422, "INVALID_ATTACHMENT_TYPE")
        if not raw_bytes or len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            raise DomainError("图片附件不能为空且不能超过 5MB", 422, "INVALID_ATTACHMENT_SIZE")
        attachment_id = uuid4().hex
        ext = ALLOWED_IMAGE_MIMES[mime]
        stored_name = attachment_id + ext
        digest = hashlib.sha256(raw_bytes).hexdigest()
        target = self._attachments_dir() / stored_name
        target.write_bytes(raw_bytes)
        clean_name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", str(filename or "screenshot" + ext))[:120]
        with self.store.connection(write=True) as connection:
            connection.execute(
                "INSERT INTO handover_issue_attachments(id,filename,mime_type,size_bytes,sha256,stored_name,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (attachment_id, clean_name, mime, len(raw_bytes), digest, stored_name, domain.now()),
            )
        return {
            "id": attachment_id,
            "filename": clean_name,
            "mime_type": mime,
            "size_bytes": len(raw_bytes),
            "url": "api/issues/attachments/" + attachment_id,
        }

    def read_attachment(self, attachment_id):
        if not re.fullmatch(r"[0-9a-f]{32}", str(attachment_id or "")):
            raise DomainError("附件不存在", 404, "NOT_FOUND")
        with self.store.connection() as connection:
            row = connection.execute("SELECT filename,mime_type,stored_name FROM handover_issue_attachments WHERE id=?",
                                     (attachment_id,)).fetchone()
        if not row:
            raise DomainError("附件不存在", 404, "NOT_FOUND")
        target = (self._attachments_dir() / row["stored_name"]).resolve()
        if self._attachments_dir().resolve() not in target.parents or not target.is_file():
            raise DomainError("附件文件缺失", 404, "NOT_FOUND")
        return target.read_bytes(), row["mime_type"], row["filename"]

    def active_handover_todos(self):
        """Return open issues flagged for shift handover display in todo-row shape."""
        with self.store.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM handover_issues WHERE runtime_mode=? AND status='open' AND show_in_handover=1 "
                "ORDER BY CASE urgency WHEN '紧急' THEN 0 WHEN '高' THEN 1 WHEN '中' THEN 2 ELSE 3 END, created_at DESC",
                (self.runtime_mode,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            key = item["jira_key"] or ("OPS-{}".format(item["issue_no"]))
            result.append({
                "ledger_issue_id": item["id"],
                "issue_no": item["issue_no"],
                "source": "ledger",
                "reason_type": item["reason_type"],
                "urgency": item["urgency"],
                "governance_status": item["governance_status"],
                "system": item["system_code"],
                "title": item["title"],
                "status": "0",
                "jira_key": key,
                "jira_status": item["jira_status"] or "跟进中",
                "handover_content": item["content_html"] or item["title"],
                "handover_by": item["reporter"],
                "assignee": item["assignee"],
                "handover_time": item["created_at"].replace("T", " ")[:19],
                "handover_alertNo": item["alert_no"] or None,
                "project_id": item["system_code"],
                "wiki_url": item["wiki_url"] or "",
                "wiki_rejected": bool(item["wiki_rejected"]),
                "remark": item["remark"] or None,
            })
        return result
