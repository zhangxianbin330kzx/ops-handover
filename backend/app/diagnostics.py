"""Request correlation and metadata-only diagnostics; never log payloads or exception text."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
import re
from threading import local
from time import monotonic
from uuid import uuid4


LOGGER = logging.getLogger("ops.assistant")
HTTP_LOGGER = logging.getLogger("ops.http")
COLLECTION_LOGGER = logging.getLogger("ops.collection")
DELIVERY_LOGGER = logging.getLogger("ops.delivery")
CHANNELS = {
    "assistant": LOGGER,
    "http": HTTP_LOGGER,
    "collection": COLLECTION_LOGGER,
    "delivery": DELIVERY_LOGGER,
}
LOCAL = local()
FIELDS = frozenset((
    "request_id", "stage", "model_call", "module", "status", "http_status", "error_code", "reason",
    "exception_type", "elapsed_ms", "input_chars", "history_count", "history_chars", "context_chars",
    "remaining_seconds", "content_type", "received_bytes", "content_chars", "reasoning_chars",
    "finish_reason", "done", "stream", "thinking_style", "response_format", "max_tokens",
    "revision", "version", "evidence_count", "response_kind", "channel", "source",
))


def configure():
    for logger in CHANNELS.values():
        if not logger.hasHandlers():
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def request_id(value=None):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", value) else uuid4().hex


def current():
    return getattr(LOCAL, "fields", {})


@contextmanager
def scope(**fields):
    previous = current()
    LOCAL.fields = dict(previous, **fields)
    try:
        yield LOCAL.fields
    finally:
        LOCAL.fields = previous


def run(fields, function, *args):
    # Executor threads do not inherit request-local state. Always restore it after completion.
    with scope(**fields):
        started = monotonic()
        emit("assistant_worker_start", stage="worker")
        try:
            return function(*args)
        finally:
            emit("assistant_worker_end", stage="worker", elapsed_ms=round((monotonic() - started) * 1000))


def emit(event, *, channel="assistant", **fields):
    values = dict(current(), **fields)
    entry = {"time": datetime.now(timezone.utc).isoformat(), "event": event, "pid": os.getpid()}
    entry.update({key: value for key, value in values.items() if key in FIELDS and
                  (value is None or type(value) in (str, int, float, bool))})
    logger = CHANNELS.get(channel, LOGGER)
    logger.info(json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
