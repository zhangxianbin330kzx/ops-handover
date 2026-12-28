from datetime import date
import json
import multiprocessing
import os
import signal
import subprocess
import time
from types import SimpleNamespace

import pytest

from backend import collection_worker
from backend.app import domain
from backend.app.auto_collection import CollectionCancelled
from backend.app.config import PROJECT
from backend.app.main import create_app
from backend.tests.test_handover_api import client, create, settings, start


class Collector:
    def __init__(self, delay=0, fail=False):
        self.delay, self.fail = delay, fail

    def collect(self, day, handover, scenario):
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("secret-token-in-adapter-error")
        return {"date": day.isoformat(), "handover": handover, "scenario": scenario}


def test_bounded_worker_returns_snapshot_and_heartbeats_while_waiting(monkeypatch):
    monkeypatch.setattr("backend.app.auto_collection.POLL_SECONDS", 0.01)
    beats = []
    auto = SimpleNamespace(service=Collector(0.05), heartbeat=lambda: beats.append(True))
    result = collection_worker.collect_with_deadline(auto, date(2026, 11, 9), "morning", "sample", timeout=2)
    assert result == {"date": "2026-11-09", "handover": "morning", "scenario": "sample"}
    assert beats


def test_timeout_terminates_the_child_without_leaving_a_late_publisher():
    before = {child.pid for child in multiprocessing.active_children()}
    auto = SimpleNamespace(service=Collector(5), heartbeat=lambda: None)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        collection_worker.collect_with_deadline(auto, date(2026, 11, 9), "evening", "sample", timeout=0.05)
    assert time.monotonic() - started < 2
    assert {child.pid for child in multiprocessing.active_children()} == before


def test_stopping_does_not_start_a_collection_and_adapter_errors_are_safe():
    auto = SimpleNamespace(service=Collector(fail=True), heartbeat=lambda: None)
    with pytest.raises(CollectionCancelled):
        collection_worker.collect_with_deadline(auto, date(2026, 11, 9), "morning", "sample", should_stop=lambda: True)
    with pytest.raises(RuntimeError) as error:
        collection_worker.collect_with_deadline(auto, date(2026, 11, 9), "morning", "sample", timeout=2)
    assert "secret-token" not in str(error.value)


def test_once_worker_requests_safe_app_initialization_and_prints_summary(monkeypatch, capsys):
    initialized = []
    auto = SimpleNamespace(tick=lambda **kwargs: {"collected": 2, "skipped": False, "status": "ok"})
    retention = SimpleNamespace(tick=lambda **kwargs: {"ran": True, "deleted": 0, "skipped": 0, "status": "ok"})
    def app(**kwargs):
        initialized.append(kwargs)
        return SimpleNamespace(extensions={"handover_service": SimpleNamespace(auto_collection=auto, retention=retention)})
    monkeypatch.setattr("backend.app.main.create_app", app)
    monkeypatch.setattr(collection_worker.signal, "signal", lambda *args: None)
    assert collection_worker.main(["--once"]) == 0
    assert initialized == [{"recover_pushes": False}]
    assert json.loads(capsys.readouterr().out) == {
        "collection": {"collected": 2, "skipped": False, "status": "ok"},
        "retention": {"ran": True, "deleted": 0, "skipped": 0, "status": "ok"}}


@pytest.mark.parametrize("failed", ["collection", "retention"])
def test_worker_runs_both_services_even_when_one_fails(monkeypatch, capsys, failed):
    called = []
    def tick(name):
        def run(**kwargs):
            called.append(name)
            if name == failed:
                raise RuntimeError("private error text")
            return {"status": "ok"}
        return run
    service = SimpleNamespace(auto_collection=SimpleNamespace(tick=tick("collection")),
                              retention=SimpleNamespace(tick=tick("retention")))
    monkeypatch.setattr("backend.app.main.create_app", lambda **kwargs: SimpleNamespace(extensions={"handover_service": service}))
    monkeypatch.setattr(collection_worker.signal, "signal", lambda *args: None)
    assert collection_worker.main(["--once"]) == 1
    assert called == ["retention", "collection"]
    assert json.loads(capsys.readouterr().out)[failed]["status"] == "error"


@pytest.mark.parametrize("failed", ["collection", "retention"])
def test_once_reports_failure_for_returned_error_status(monkeypatch, capsys, failed):
    service = SimpleNamespace(
        auto_collection=SimpleNamespace(tick=lambda **kwargs: {"status": "error" if failed == "collection" else "ok"}),
        retention=SimpleNamespace(tick=lambda **kwargs: {"status": "error" if failed == "retention" else "ok"}))
    monkeypatch.setattr("backend.app.main.create_app", lambda **kwargs: SimpleNamespace(extensions={"handover_service": service}))
    monkeypatch.setattr(collection_worker.signal, "signal", lambda *args: None)
    assert collection_worker.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out)[failed]["status"] == "error"


def test_collection_worker_initialization_does_not_recover_or_change_delivery_history(client, settings):
    record = start(client, create(client))
    store = client.app.extensions["handover_service"].store
    task = domain.task_id(record, "brief")
    with store.connection(write=True) as connection:
        connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,group_id,created_at,updated_at) "
                           "VALUES(?,?,?,'handover-1','brief','sending','body','hash',1,'100',?,?)",
                           (task, record["id"], record["revision"], domain.now(), domain.now()))
        before = [tuple(row) for row in connection.execute("SELECT * FROM events ORDER BY id")]
    create_app(settings, recover_pushes=False)
    with store.connection() as connection:
        assert connection.execute("SELECT status FROM deliveries WHERE task_id=?", (task,)).fetchone()["status"] == "sending"
        assert [tuple(row) for row in connection.execute("SELECT * FROM events ORDER BY id")] == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX bash launcher script is Linux-only")
@pytest.mark.parametrize("failed_child", ["fake-web", "backend.reminder_worker", "backend.collection_worker"])
def test_launcher_stops_other_children_if_any_of_three_exits(tmp_path, failed_child):
    interpreter = tmp_path / "fake-python"
    launch_log = tmp_path / "launch.log"
    interpreter.write_text('''#!/bin/bash
if [[ "$1" == '-' ]]; then cat >/dev/null; exit 0; fi
name="$1"
if [[ "$1" == '-m' ]]; then name="$2"; fi
printf '%s start\\n' "$name" >> "$OPS_LAUNCH_LOG"
trap 'printf "%s stop\\n" "$name" >> "$OPS_LAUNCH_LOG"; exit 0' TERM INT
if [[ "$name" == "$OPS_FAIL_CHILD" ]]; then sleep 0.2; exit 9; fi
while true; do sleep 0.05; done
''', encoding="utf-8")
    interpreter.chmod(0o755)
    environment = dict(os.environ, OPS_PYTHON=str(interpreter), OPS_LAUNCH_LOG=str(launch_log), OPS_FAIL_CHILD=failed_child)
    process = subprocess.Popen(["bash", str(PROJECT / "scripts" / "run-with-reminders.sh"), "fake-web"],
                               env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, start_new_session=True)
    try:
        process.communicate(timeout=6)
        assert process.returncode == 1
        lines = launch_log.read_text(encoding="utf-8").splitlines()
        for child in ("fake-web", "backend.reminder_worker", "backend.collection_worker"):
            assert child + " start" in lines
            if child != failed_child:
                assert child + " stop" in lines
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if process.poll() is None:
            process.wait(timeout=2)
