"""命令行启动入口：默认仅监听本地回环地址 127.0.0.1。"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser

import uvicorn

from pencilcase_audit.app import create_app
from pencilcase_audit.config import APP_TITLE, DEFAULT_HOST, DEFAULT_PORT


def _open_browser_later(url: str) -> None:
    time.sleep(0.9)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description=f"{APP_TITLE} (Pencilcase Audit) 网页审计服务")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址（默认 127.0.0.1，仅本机访问）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", DEFAULT_PORT)), help="监听端口（默认 8765）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--demo", action="store_true", help="启动时默认进入演示体验模式")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print("=" * 60)
    print(f"  [Pencilcase Audit] {APP_TITLE}")
    print(f"  访问地址: {url}")
    print("  网页版 · 台账由浏览器保存，服务端按请求计算")
    print("  按 Ctrl+C 停止服务")
    print("=" * 60, flush=True)

    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    app = create_app(start_in_demo=args.demo)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False, limit_concurrency=32)


if __name__ == "__main__":
    main()
