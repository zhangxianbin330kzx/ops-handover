"""独立提醒进程；导入不初始化应用、不查询数据、不发送消息。"""
import argparse
import json
import logging
import signal
from threading import Event


def main(argv=None):
    parser = argparse.ArgumentParser(description="运行 OPS 未确认提醒服务")
    parser.add_argument("--once", action="store_true", help="仅扫描一次并退出")
    args = parser.parse_args(argv)
    from .app.main import create_app
    from .app.reminders import POLL_SECONDS
    reminders = create_app().extensions["handover_service"].reminders
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set():
        try:
            result = reminders.tick(should_stop=stop.is_set)
            if args.once:
                print(json.dumps(result))
        except Exception:
            logging.exception("未确认提醒扫描失败")
            if args.once:
                return 1
        if args.once:
            return 0
        stop.wait(POLL_SECONDS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
