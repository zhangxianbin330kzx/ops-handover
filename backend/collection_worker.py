"""后台采集进程；导入不初始化数据库、不查询来源、不发送消息。支持 Linux fork 与 Windows 线程超时。"""
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import json
import logging
import multiprocessing
import os
import signal
from threading import Event, Thread
import time


def _collect_child(sender, service, day, handover, scenario, parent_pid):
    # A fork inherits the supervisor's graceful-stop handlers; child termination must be immediate.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    def watch_parent():
        while True:
            if os.getppid() != parent_pid:
                os._exit(1)
            time.sleep(1)

    Thread(target=watch_parent, daemon=True).start()
    try:
        sender.send((True, service.collect(day, handover, scenario)))
    except Exception:
        # Source exceptions may contain credentials or entire responses. Send only a fixed failure marker.
        sender.send((False, None))
    finally:
        sender.close()


def _collect_with_thread_deadline(auto, day, handover, scenario, should_stop, timeout, poll_seconds, cancelled_cls):
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-collect")
    future = pool.submit(auto.service.collect, day, handover, scenario)
    deadline = time.monotonic() + timeout
    heartbeat_due = time.monotonic() + poll_seconds
    try:
        while True:
            if should_stop and should_stop():
                raise cancelled_cls()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Background collection timed out")
            wait_for = min(1.0, remaining, max(0.005, heartbeat_due - time.monotonic()))
            try:
                return future.result(timeout=wait_for)
            except FutureTimeout:
                pass
            except Exception:
                # Source exceptions may contain credentials or raw responses; raise only a safe fixed marker.
                raise RuntimeError("Background source collection failed") from None
            if time.monotonic() >= heartbeat_due:
                auto.heartbeat()
                heartbeat_due = time.monotonic() + poll_seconds
    finally:
        pool.shutdown(wait=False)


def collect_with_deadline(auto, day, handover, scenario, should_stop=None, timeout=None):
    """Only the supervisor commits caches; a timed-out child cannot publish late results."""
    from .app.auto_collection import COLLECTION_TIMEOUT_SECONDS, CollectionCancelled, POLL_SECONDS
    timeout = COLLECTION_TIMEOUT_SECONDS if timeout is None else timeout
    if should_stop and should_stop():
        raise CollectionCancelled()
    if os.name == "nt" or "fork" not in multiprocessing.get_all_start_methods():
        return _collect_with_thread_deadline(auto, day, handover, scenario, should_stop, timeout, POLL_SECONDS, CollectionCancelled)
    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=_collect_child,
                            args=(sender, auto.service, day, handover, scenario, os.getpid()), daemon=True)
    child.start()
    sender.close()
    deadline = time.monotonic() + timeout
    heartbeat_due = time.monotonic() + POLL_SECONDS
    try:
        while True:
            if should_stop and should_stop():
                raise CollectionCancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Background collection timed out")
            if receiver.poll(min(1, remaining, max(0, heartbeat_due - time.monotonic()))):
                ok, snapshot = receiver.recv()
                if not ok:
                    raise RuntimeError("Background source collection failed")
                return snapshot
            if not child.is_alive():
                raise RuntimeError("Background collector exited without a result")
            if time.monotonic() >= heartbeat_due:
                auto.heartbeat()
                heartbeat_due = time.monotonic() + POLL_SECONDS
    finally:
        receiver.close()
        if child.is_alive():
            child.terminate()
        child.join(2)
        if child.is_alive():
            child.kill()
            child.join(2)


def main(argv=None):
    parser = argparse.ArgumentParser(description="运行 OPS 后台自动采集服务")
    parser.add_argument("--once", action="store_true", help="检查并执行一次到期采集后退出")
    args = parser.parse_args(argv)
    from .app.main import create_app
    from .app.auto_collection import POLL_SECONDS
    service = create_app(recover_pushes=False).extensions["handover_service"]
    auto = service.auto_collection
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set():
        failed = False
        try:
            retention_result = service.retention.tick(should_stop=stop.is_set)
        except Exception:
            logging.error("记录保留清理失败，请检查数据库与后台服务配置。")
            retention_result = {"status": "error"}
            failed = True
        try:
            result = auto.tick(should_stop=stop.is_set,
                               collect=lambda day, handover, scenario: collect_with_deadline(
                                   auto, day, handover, scenario, should_stop=stop.is_set))
        except Exception:
            logging.error("自动采集扫描失败，请检查数据库与采集服务配置；现有交接数据未自动替换。")
            result = {"status": "error"}
            failed = True
        if args.once:
            print(json.dumps({"collection": result, "retention": retention_result}))
            return 1 if failed or result.get("status") == "error" or retention_result.get("status") == "error" else 0
        stop.wait(POLL_SECONDS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
