"""Windows 本地一键运行入口（V5.3 原生跨平台文件锁，无需任何 fcntl 补丁）。"""
import logging
import os
from pathlib import Path
import signal
import sys
from threading import Event, Thread

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _reminder_loop(service, stop_event):
    from backend.app.reminders import POLL_SECONDS
    while not stop_event.is_set():
        try:
            service.reminders.tick()
        except Exception:
            logging.exception("Reminder tick failed")
        stop_event.wait(POLL_SECONDS)


def _collection_loop(service, stop_event):
    from backend.app.auto_collection import POLL_SECONDS
    from backend.collection_worker import collect_with_deadline
    auto = service.auto_collection
    while not stop_event.is_set():
        try:
            service.retention.tick(should_stop=stop_event.is_set)
        except Exception:
            logging.exception("Retention tick failed")
        try:
            auto.tick(
                should_stop=stop_event.is_set,
                collect=lambda day, handover, scenario: collect_with_deadline(
                    auto, day, handover, scenario, should_stop=stop_event.is_set
                ),
            )
        except Exception:
            logging.exception("Collection tick failed")
        stop_event.wait(POLL_SECONDS)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8053"))

    from backend.app.main import create_app
    from waitress import serve

    app = create_app()
    service = app.extensions["handover_service"]
    stop_event = Event()

    def _stop(*_args):
        stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    Thread(target=_reminder_loop, args=(service, stop_event), daemon=True, name="ops-reminder").start()
    Thread(target=_collection_loop, args=(service, stop_event), daemon=True, name="ops-collection").start()

    logging.info("OPS 值班交接平台 V5.3 已启动：http://%s:%s (mode=%s, env=%s)",
                 host, port, service.runtime_mode, os.environ.get("OPS_ENV", "prod"))
    try:
        serve(app, host=host, port=port, threads=8)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
