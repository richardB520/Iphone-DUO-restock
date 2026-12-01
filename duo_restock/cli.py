"""Command line entry point: `python -m duo_restock <command>`."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
import threading
from pathlib import Path

from . import __version__, apple, autostart, catalog, config, notifiers
from .monitor import Monitor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="duo-restock", description="iPhone Duo Apple Store 补货监控")
    parser.add_argument("-c", "--config", default="config.toml", help="配置文件路径 (默认 config.toml)")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="持续监控，有货时推送")
    run.add_argument("--no-dashboard", action="store_true", help="不启动本地网页看板")
    run.add_argument("--log-file", help="把日志写到这个文件（超过 1MB 自动轮换，保留 3 份）")
    sub.add_parser("install-autostart", help="macOS：登录后自动启动监控，意外退出自动重启")
    sub.add_parser("uninstall-autostart", help="macOS：取消自动启动")
    sub.add_parser("check", help="只检查一次并打印结果")
    sub.add_parser("stats", help="分析补货记录：几点放货、货能留多久、哪些店和型号")
    sub.add_parser("test-notify", help="向所有已配置的通知渠道发送一条测试消息")
    sub.add_parser("url", help="打印实际请求的 Apple 接口地址，方便在浏览器里排查")
    models = sub.add_parser("models", help="列出内置的 iPhone Duo 型号号码")
    models.add_argument("region", nargs="?", help="地区，默认取配置文件里的 region")

    args = parser.parse_args(argv)
    handlers = None
    if getattr(args, "log_file", None):
        handlers = [
            logging.handlers.RotatingFileHandler(
                args.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            )
        ]
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%m-%d %H:%M:%S",
        handlers=handlers,
    )

    if args.command == "models":
        return print_models(args.region, args.config)

    try:
        cfg = config.load(args.config)
    except config.ConfigError as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return 2

    if args.command == "stats":
        from . import stats

        return stats.report(cfg.state_file.with_name("history.jsonl"))

    if args.command == "install-autostart":
        return autostart.install(Path(args.config))
    if args.command == "uninstall-autostart":
        return autostart.uninstall()

    if args.command == "url":
        print(apple.pickup_url(cfg.region, cfg.parts, cfg.location, cfg.store))
        return 0

    if args.command == "test-notify":
        if not cfg.notify:
            print("没有启用任何 [notify.*] 渠道", file=sys.stderr)
            return 1
        msg = notifiers.Message(
            title="🍏 iPhone Duo 补货监控测试",
            body="如果你看到这条消息，说明通知配置正确。",
            url=apple.buy_page(cfg.region),
        )
        results = notifiers.send_all(cfg.notify, msg)
        for name, outcome in results.items():
            print(f"{name:12} {outcome}")
        return 0 if all(v == "ok" for v in results.values()) else 1

    monitor = Monitor(cfg)

    if args.command == "check":
        try:
            # A one-off check should report, not push.
            monitor.cfg.notify = {}
            monitor.poll_once()
        except apple.AppleError as e:
            print(f"检查失败: {e}", file=sys.stderr)
            return 1
        print_table(monitor.snapshot())
        return 0

    # Two monitors on one network double the requests and get blocked twice
    # as fast, so a second copy bows out.
    lock = acquire_lock(cfg.state_file.with_name("monitor.lock"))
    if lock is None:
        print(f"监控已经在运行了，不再重复启动。看板：http://127.0.0.1:{cfg.dashboard_port}")
        return 0

    if not args.no_dashboard:
        from . import dashboard

        try:
            dashboard.serve(monitor, cfg.dashboard_host, cfg.dashboard_port)
        except OSError as e:
            logging.warning("dashboard not started (%s) - continuing without it", e)

    stop = threading.Event()
    try:
        monitor.run(stop)
    except KeyboardInterrupt:
        stop.set()
        print("\n已停止")
    return 0


def acquire_lock(path: Path):
    """Hold an exclusive lock for the life of the process; None if another copy has it."""
    try:
        import fcntl
    except ImportError:  # Windows: no cheap advisory lock, so no guard there
        return path
    handle = path.open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def print_table(status: dict) -> None:
    if not status["pickup"]:
        print("没有返回任何门店数据（检查型号和 location 是否正确，或 store_filter 是否过滤掉了所有门店）")
    for p in status["pickup"]:
        mark = {"available": "✅", "not_open": "⏳"}.get(p["status"], "  ")
        quote = p["quote"] or ("尚未开放到店取货" if p["status"] == "not_open" else "")
        print(f"{mark} {p['name']:<28} {p['store_name']:<24} {p['city']:<14} {quote}")


def print_models(region: str | None, config_path: str) -> int:
    if not region:
        try:
            region = config.load(config_path).region
        except config.ConfigError:
            region = "us"
    parts = catalog.DUO_PARTS.get(region)
    if not parts:
        print(f"没有地区 {region} 的内置型号，可选：{', '.join(catalog.DUO_PARTS)}", file=sys.stderr)
        return 1
    print(f"iPhone Duo 型号号码（地区 {region}）：在 config.toml 里写 capacity + color 即可")
    for (capacity, color), part in parts.items():
        print(f"  capacity = \"{capacity}\"  color = \"{color}\"   {part}   {catalog.display_name(capacity, color)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
