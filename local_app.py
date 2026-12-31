"""本机正式自用入口：仅监听 127.0.0.1，启用本地离线 OCR 与正式 SQLite 台账。"""
from __future__ import annotations

import argparse
import socket
import threading
import webbrowser

import uvicorn

from app import create_app


def _pick_port(host: str, preferred: int) -> int:
    for port in (preferred, *range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return preferred


def main() -> None:
    parser = argparse.ArgumentParser(description="启动数电发票智能审核工作台（本机正式模式）")
    parser.add_argument("--port", type=int, default=8501, help="监听端口（默认 8501，被占用时自动顺延）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    host = "127.0.0.1"
    port = _pick_port(host, args.port)
    url = f"http://{host}:{port}"
    application = create_app(local=True, host=host)

    if not args.no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()

    print(f"票审工作台（本机正式模式）已启动：{url}", flush=True)
    uvicorn.run(application, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
