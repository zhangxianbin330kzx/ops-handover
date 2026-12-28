"""SQLite persistence layer (Schema v6, cross-platform locking, WAL tuned)."""
from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import sqlite3

from . import domain
from .domain import now
from .errors import DomainError
from .locking import exclusive_lock, try_push_lock as _try_push_lock


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, path):
        self.path = path

    @staticmethod
    def validate_runtime(connection, runtime_mode):
        tables = {row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        saved = None
        if "runtime_metadata" in tables:
            row = connection.execute("SELECT value FROM runtime_metadata WHERE key='runtime_mode'").fetchone()
            saved = row["value"] if row else None
        if saved is not None and saved != runtime_mode:
            raise DomainError("数据库运行模式与当前配置不一致，请使用独立数据库；原数据未修改", 503, "DATABASE_MODE_MISMATCH")
        if saved is None and runtime_mode == "production":
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                if connection.execute("SELECT 1 FROM " + quoted + " LIMIT 1").fetchone():
                    raise DomainError("生产模式不能接管未标识的已有数据，请使用新的生产数据库；原数据未修改", 503, "DATABASE_MODE_UNKNOWN")

    def initialize(self, runtime_mode="demo", *, recover_pushes=True):
        if runtime_mode not in ("demo", "production"):
            raise ValueError("数据库运行模式只支持 demo 或 production")
        if self.path.exists() and self.path.stat().st_size:
            # 先只读校验，拒绝跨模式或未知旧库时不改变原库及其配置。
            with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
                connection.row_factory = sqlite3.Row
                self.validate_runtime(connection, runtime_mode)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        with self.connection(write=True) as connection:
            self.validate_runtime(connection, runtime_mode)
            schema = """
                CREATE TABLE IF NOT EXISTS handovers (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
                    handover_date TEXT NOT NULL, handover TEXT NOT NULL,
                    phase TEXT NOT NULL, revision INTEGER NOT NULL, version INTEGER NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, body TEXT NOT NULL,
                    deleted_at TEXT,
                    round_num INTEGER,
                    is_current_flag INTEGER,
                    runtime_mode_col TEXT,
                    total_items INTEGER,
                    checked_items INTEGER,
                    annotated_items INTEGER
                );
                CREATE INDEX IF NOT EXISTS handover_date_idx ON handovers(handover_date, handover, created_at);
                CREATE TABLE IF NOT EXISTS snapshots (
                    handover_id TEXT NOT NULL REFERENCES handovers(id), revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL, body TEXT NOT NULL,
                    blob_hash TEXT,
                    PRIMARY KEY(handover_id, revision)
                );
                CREATE TABLE IF NOT EXISTS snapshot_blobs (
                    content_hash TEXT PRIMARY KEY,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, handover_id TEXT NOT NULL REFERENCES handovers(id),
                    at TEXT NOT NULL, message TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    task_id TEXT PRIMARY KEY, handover_id TEXT NOT NULL REFERENCES handovers(id),
                    revision INTEGER NOT NULL, stage TEXT NOT NULL, kind TEXT NOT NULL,
                    status TEXT NOT NULL, content TEXT NOT NULL, content_hash TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, receipt TEXT, error TEXT,
                    group_id TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS delivery_sending_idx ON deliveries(status) WHERE status='sending';
                CREATE INDEX IF NOT EXISTS delivery_handover_idx ON deliveries(handover_id, revision);
                CREATE TABLE IF NOT EXISTS brief_images (
                    task_id TEXT PRIMARY KEY,
                    handover_id TEXT NOT NULL REFERENCES handovers(id),
                    revision INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    png_blob BLOB NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS brief_images_handover_idx ON brief_images(handover_id, revision);
                CREATE TABLE IF NOT EXISTS round_history (
                    handover_id TEXT NOT NULL REFERENCES handovers(id), round INTEGER NOT NULL,
                    revision INTEGER NOT NULL, archived_at TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(handover_id, round)
                );
                CREATE TABLE IF NOT EXISTS push_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), group_id TEXT NOT NULL,
                    version INTEGER NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ai_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    enabled INTEGER NOT NULL DEFAULT 0,
                    url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    api_key_enc TEXT NOT NULL DEFAULT '',
                    api_key_cleared INTEGER NOT NULL DEFAULT 0,
                    max_tokens INTEGER NOT NULL DEFAULT 16384,
                    stream INTEGER NOT NULL DEFAULT 1,
                    enable_thinking INTEGER NOT NULL DEFAULT 1,
                    thinking_style TEXT NOT NULL DEFAULT 'chat_template_kwargs',
                    response_format TEXT NOT NULL DEFAULT 'prompt',
                    version INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reminder_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    interval_minutes INTEGER NOT NULL, version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL, escalation_contact TEXT,
                    max_reminders INTEGER NOT NULL DEFAULT 8,
                    stop_after_hours INTEGER NOT NULL DEFAULT 12
                );
                CREATE TABLE IF NOT EXISTS reminder_schedules (
                    handover_id TEXT NOT NULL REFERENCES handovers(id), revision INTEGER NOT NULL,
                    round INTEGER NOT NULL, state TEXT NOT NULL, started_at TEXT NOT NULL,
                    next_due_at TEXT, group_id TEXT NOT NULL, recipients TEXT NOT NULL,
                    sent_count INTEGER NOT NULL DEFAULT 0, attempt_number INTEGER NOT NULL DEFAULT 0,
                    last_sent_at TEXT, task_id TEXT, claim_until TEXT, error TEXT,
                    updated_at TEXT NOT NULL, PRIMARY KEY(handover_id,revision,round)
                );
                CREATE INDEX IF NOT EXISTS reminder_due_idx ON reminder_schedules(state,next_due_at);
                CREATE TABLE IF NOT EXISTS collection_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    interval_minutes INTEGER NOT NULL, version INTEGER NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS collection_state (
                    id INTEGER PRIMARY KEY CHECK(id=1), next_due_at TEXT, run_started_at TEXT,
                    last_run_at TEXT, last_status TEXT, message TEXT
                );
                CREATE TABLE IF NOT EXISTS collection_cache (
                    handover_date TEXT NOT NULL, handover TEXT NOT NULL, runtime_mode TEXT NOT NULL,
                    cache_id TEXT NOT NULL, fetched_at TEXT NOT NULL, status TEXT NOT NULL,
                    message TEXT NOT NULL, source TEXT NOT NULL, snapshot TEXT,
                    PRIMARY KEY(handover_date,handover)
                );
                CREATE TABLE IF NOT EXISTS retention_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    retention_days INTEGER NOT NULL, version INTEGER NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS retention_state (
                    id INTEGER PRIMARY KEY CHECK(id=1), next_due_at TEXT, run_started_at TEXT,
                    last_run_at TEXT, last_deleted_count INTEGER NOT NULL DEFAULT 0,
                    last_skipped_count INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS runtime_metadata (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS handover_issues (
                    id TEXT PRIMARY KEY,
                    issue_no INTEGER UNIQUE,
                    status TEXT NOT NULL DEFAULT 'open',
                    reason_type TEXT NOT NULL,
                    show_in_handover INTEGER NOT NULL DEFAULT 0,
                    governance_status TEXT NOT NULL DEFAULT '1_未分拣',
                    urgency TEXT NOT NULL DEFAULT '中',
                    system_code TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    content_html TEXT NOT NULL DEFAULT '',
                    content_text TEXT NOT NULL DEFAULT '',
                    reporter TEXT NOT NULL DEFAULT '',
                    assignee TEXT NOT NULL DEFAULT '',
                    alert_no TEXT NOT NULL DEFAULT '',
                    jira_key TEXT NOT NULL DEFAULT '',
                    jira_status TEXT NOT NULL DEFAULT '',
                    wiki_url TEXT NOT NULL DEFAULT '',
                    wiki_rejected INTEGER NOT NULL DEFAULT 0,
                    remark TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'native',
                    runtime_mode TEXT NOT NULL DEFAULT 'demo',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    closed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS handover_issues_status_idx ON handover_issues(status, show_in_handover, reason_type);
                CREATE INDEX IF NOT EXISTS handover_issues_created_idx ON handover_issues(created_at DESC);
                CREATE TABLE IF NOT EXISTS handover_issue_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_id TEXT NOT NULL REFERENCES handover_issues(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL DEFAULT 'worklog',
                    author TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS handover_issue_logs_idx ON handover_issue_logs(issue_id, id DESC);
                CREATE TABLE IF NOT EXISTS handover_issue_attachments (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS change_progress (
                    order_id TEXT PRIMARY KEY,
                    stage TEXT NOT NULL DEFAULT 'not_started',
                    current_step_note TEXT NOT NULL DEFAULT '',
                    not_started_reason TEXT NOT NULL DEFAULT '',
                    next_shift_action TEXT NOT NULL DEFAULT '',
                    rollback_ready INTEGER NOT NULL DEFAULT 0,
                    steps_json TEXT,
                    impact_tags_json TEXT,
                    updated_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS operational_controls (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    system_code TEXT NOT NULL DEFAULT '',
                    target TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    impact TEXT NOT NULL DEFAULT '',
                    related_order_id TEXT NOT NULL DEFAULT '',
                    operator TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    expected_restore_at TEXT NOT NULL DEFAULT '',
                    restored_at TEXT,
                    restored_by TEXT NOT NULL DEFAULT '',
                    restore_note TEXT NOT NULL DEFAULT '',
                    runtime_mode TEXT NOT NULL DEFAULT 'demo',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS operational_controls_kind_idx ON operational_controls(kind, status);
                CREATE TABLE IF NOT EXISTS audit_trail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS audit_trail_at_idx ON audit_trail(at DESC);
                CREATE INDEX IF NOT EXISTS audit_trail_entity_idx ON audit_trail(entity_type, entity_id);
            """
            for statement in schema.split(";"):
                if statement.strip():
                    connection.execute(statement)

            # Additive column migrations for existing databases
            delivery_cols = {row["name"] for row in connection.execute("PRAGMA table_info(deliveries)")}
            if "group_id" not in delivery_cols:
                connection.execute("ALTER TABLE deliveries ADD COLUMN group_id TEXT")

            handover_cols = {row["name"] for row in connection.execute("PRAGMA table_info(handovers)")}
            for col_name, col_type in (
                ("deleted_at", "TEXT"),
                ("round_num", "INTEGER"),
                ("is_current_flag", "INTEGER"),
                ("runtime_mode_col", "TEXT"),
                ("total_items", "INTEGER"),
                ("checked_items", "INTEGER"),
                ("annotated_items", "INTEGER"),
            ):
                if col_name not in handover_cols:
                    connection.execute("ALTER TABLE handovers ADD COLUMN {} {}".format(col_name, col_type))

            snapshot_cols = {row["name"] for row in connection.execute("PRAGMA table_info(snapshots)")}
            if "blob_hash" not in snapshot_cols:
                connection.execute("ALTER TABLE snapshots ADD COLUMN blob_hash TEXT")

            reminder_cols = {row["name"] for row in connection.execute("PRAGMA table_info(reminder_settings)")}
            if "escalation_contact" not in reminder_cols:
                connection.execute("ALTER TABLE reminder_settings ADD COLUMN escalation_contact TEXT")
            if "max_reminders" not in reminder_cols:
                connection.execute("ALTER TABLE reminder_settings ADD COLUMN max_reminders INTEGER NOT NULL DEFAULT 8")
            if "stop_after_hours" not in reminder_cols:
                connection.execute("ALTER TABLE reminder_settings ADD COLUMN stop_after_hours INTEGER NOT NULL DEFAULT 12")

            change_prog_cols = {row["name"] for row in connection.execute("PRAGMA table_info(change_progress)")}
            if "impact_tags_json" not in change_prog_cols:
                connection.execute("ALTER TABLE change_progress ADD COLUMN impact_tags_json TEXT")

            if connection.execute("PRAGMA user_version").fetchone()[0] < 6:
                connection.execute("PRAGMA user_version=6")
            connection.execute("INSERT OR IGNORE INTO runtime_metadata(key,value) VALUES('runtime_mode',?)", (runtime_mode,))
            if recover_pushes:
                self.recover_interrupted_pushes(connection)

    @contextmanager
    def current_collection_lock(self, handover):
        # 每个库只有早、晚两把固定锁。等待者进锁后重新读取已提交的交接记录。
        database = self.path.resolve()
        path = database.with_name(database.name + ".current-" + handover + ".lock")
        with exclusive_lock(path):
            yield

    def try_push_lock(self, stack, task_id):
        # 在 SQLite 写事务中建立/检查；文件锁跨越网关调用，进程异常退出由内核释放。
        database = self.path.resolve()
        digest = hashlib.sha256(task_id.encode()).hexdigest()
        path = database.with_name(database.name + ".push-" + digest + ".lock")
        return _try_push_lock(stack, path)

    def recover_interrupted_pushes(self, connection):
        tasks = connection.execute("SELECT task_id,handover_id,revision,kind FROM deliveries "
                                   "WHERE status='sending' AND kind IN ('brief','notice')").fetchall()
        for task in tasks:
            with ExitStack() as locks:
                path = self.try_push_lock(locks, task["task_id"])
                if path is None:
                    continue
                stamp = now()
                error = "推送进程已中断，结果未知，请核实接收群或网关记录。"
                connection.execute("UPDATE deliveries SET status='unknown',error=?,updated_at=? WHERE task_id=?",
                                   (error, stamp, task["task_id"]))
                kind = "图片简报" if task["kind"] == "brief" else "文字通知"
                connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)",
                                   (task["handover_id"], stamp, "V{} {}：{}".format(task["revision"], kind, error)))
                path.unlink(missing_ok=True)

    @contextmanager
    def connection(self, write=False):
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA cache_size=-16000")
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            if write:
                connection.commit()
        except Exception:
            if write:
                connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def audit(connection, action, entity_type, entity_id, summary, actor="", metadata=None):
        connection.execute(
            "INSERT INTO audit_trail(at,action,entity_type,entity_id,actor,summary,metadata) VALUES(?,?,?,?,?,?,?)",
            (now(), action, entity_type, str(entity_id), actor or "", summary, encode(metadata or {})),
        )

    @staticmethod
    def get(connection, handover_id, *, include_deleted=False):
        row = connection.execute("SELECT body,deleted_at FROM handovers WHERE id=?", (handover_id,)).fetchone()
        if row is None or row["deleted_at"] is not None and not include_deleted:
            raise DomainError("交接记录不存在", 404, "NOT_FOUND")
        record = json.loads(row["body"])
        record["deleted_at"] = row["deleted_at"]
        return record

    @staticmethod
    def event(connection, record, message):
        connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)", (record["id"], now(), message))

    @staticmethod
    def _summary_columns(record):
        counts = domain.check_counts(record)
        return (
            record.get("round", 0),
            1 if record.get("is_current", False) else 0,
            record.get("runtime_mode", "demo"),
            counts["total"],
            counts["checked"],
            counts["annotated"],
        )

    @staticmethod
    def snapshot(connection, record):
        raw_snapshot = encode(record["snapshot"])
        blob_hash = hashlib.sha256(raw_snapshot.encode("utf-8")).hexdigest()
        stamp = now()
        connection.execute(
            "INSERT OR IGNORE INTO snapshot_blobs(content_hash,body,created_at) VALUES(?,?,?)",
            (blob_hash, raw_snapshot, stamp),
        )
        content = {key: record[key] for key in ("handover", "handover_date", "scenario", "revision", "picks", "manuals")}
        content["brief_item_ids"] = record.get("brief_item_ids", [])
        content["exception_reasons"] = record.get("exception_reasons", {})
        content["collection_exceptions"] = record.get("collection_exceptions", {})
        content["runtime_mode"] = record.get("runtime_mode", "demo")
        content["snapshot_blob_hash"] = blob_hash
        connection.execute(
            "INSERT INTO snapshots(handover_id,revision,created_at,body,blob_hash) VALUES(?,?,?,?,?)",
            (record["id"], record["revision"], stamp, encode(content), blob_hash),
        )

    @staticmethod
    def load_snapshot_row(connection, row):
        archived = json.loads(row["body"])
        if "snapshot" not in archived:
            blob_hash = archived.pop("snapshot_blob_hash", None) or (row["blob_hash"] if "blob_hash" in row.keys() else None)
            if blob_hash:
                blob = connection.execute("SELECT body FROM snapshot_blobs WHERE content_hash=?", (blob_hash,)).fetchone()
                if blob is not None:
                    archived["snapshot"] = json.loads(blob["body"])
        return archived

    @staticmethod
    def save_brief_image(connection, task_id, handover_id, revision, content_hash, png_bytes):
        connection.execute(
            "INSERT INTO brief_images(task_id,handover_id,revision,content_hash,png_blob,created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET png_blob=excluded.png_blob,content_hash=excluded.content_hash,created_at=excluded.created_at",
            (task_id, handover_id, revision, content_hash, sqlite3.Binary(png_bytes), now()),
        )

    @staticmethod
    def archive_round(connection, record, reason):
        if not record["round"]:
            return
        archived_at = now()
        content = {**record, "archived_at": archived_at, "archive_reason": reason}
        # 退回后的内容可编辑，但首次归档的核对结果和批注不可被覆盖。
        connection.execute("INSERT OR IGNORE INTO round_history(handover_id,round,revision,archived_at,body) VALUES(?,?,?,?,?)",
                           (record["id"], record["round"], record["revision"], archived_at, encode(content)))

    def insert(self, connection, record, request_id):
        round_num, is_curr, mode_col, total_items, checked_items, annotated_items = self._summary_columns(record)
        connection.execute(
            "INSERT INTO handovers(id,request_id,handover_date,handover,phase,revision,version,created_at,updated_at,body,"
            "round_num,is_current_flag,runtime_mode_col,total_items,checked_items,annotated_items) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["id"], request_id, record["handover_date"], record["handover"], record["phase"],
             record["revision"], record["version"], record["created_at"], record["updated_at"], encode(record),
             round_num, is_curr, mode_col, total_items, checked_items, annotated_items),
        )
        self.snapshot(connection, record)
        self.event(connection, record, "已创建交接并保存首次采集快照。")
        self.audit(connection, "handover.create", "handover", record["id"],
                   "创建{}交接（{}）".format("早上" if record["handover"] == "morning" else "晚上", record["handover_date"]))

    def save(self, connection, record, message=None, snapshot=False):
        record["version"] += 1
        record["updated_at"] = now()
        round_num, is_curr, mode_col, total_items, checked_items, annotated_items = self._summary_columns(record)
        connection.execute(
            "UPDATE handovers SET phase=?,revision=?,version=?,updated_at=?,body=?,deleted_at=?,"
            "round_num=?,is_current_flag=?,runtime_mode_col=?,total_items=?,checked_items=?,annotated_items=? WHERE id=?",
            (record["phase"], record["revision"], record["version"], record["updated_at"], encode(record),
             record.get("deleted_at"), round_num, is_curr, mode_col, total_items, checked_items, annotated_items, record["id"]),
        )
        if snapshot:
            self.snapshot(connection, record)
        if message:
            self.event(connection, record, message)

    @staticmethod
    def check_version(record, expected):
        if record["version"] != expected:
            raise DomainError("记录已被更新，请刷新后重试", 409, "STALE_VERSION")

    @staticmethod
    def ensure_not_sending(connection, record):
        if connection.execute("SELECT 1 FROM deliveries WHERE handover_id=? AND status='sending'", (record["id"],)).fetchone():
            raise DomainError("有推送正在处理或结果待核实，暂不能修改交接", 409, "DELIVERY_IN_PROGRESS")
