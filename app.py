#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""票价雷达 · 机票监控控制台启动入口（纯标准库，无 Tkinter 依赖，任意 Python 3.10+ 可跑）。

双击「启动机票监控.bat」或直接运行：
    python app.py                # 启动本机服务并打开独立应用窗口（优先 Edge/Chrome --app 模式）
    python app.py --no-browser   # 只起服务不自动开窗口
    python app.py --port 8765    # 指定端口（占用时自动顺延）
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from flight_core.server import make_server  # noqa: E402
from flight_core.service import FlightService  # noqa: E402


def _find_browser_exe():
    env_paths = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for p in env_paths:
        if p and Path(p).is_file():
            return p
    return None


def open_app_window(url):
    exe = _find_browser_exe() if os.name == "nt" else None
    if exe:
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1360,860"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "app-window"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"




APP_TAG = "zli-radar"


def find_running_instance(host="127.0.0.1", start_port=8765, span=10, timeout=0.4):
    """探测本机候选端口上是否已有票价雷达控制台在运行；有则返回端口号，否则返回 None。

    通过轻量接口 /api/ping 校验身份，避免把其他占用 8765 端口的软件误认为本服务。
    """
    for p in range(start_port, start_port + span):
        try:
            req = urllib.request.Request(f"http://{host}:{p}/api/ping",
                                         headers={"Connection": "close"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("ok") and data.get("app") == APP_TAG:
                return p
        except Exception:  # noqa: BLE001
            continue
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="票价雷达 · 机票价格监控控制台")
    ap.add_argument("--host", default="127.0.0.1", help="默认仅本机 127.0.0.1")
    ap.add_argument("--port", type=int, default=8765, help="默认端口 8765，被占用时自动尝试后续端口")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开窗口")
    args = ap.parse_args(argv)

    existing_port = find_running_instance(args.host, args.port)
    if existing_port:
        url = f"http://{args.host}:{existing_port}/"
        print("=" * 60)
        print(f"  [票价雷达] 检测到票价雷达控制台已在运行（端口 {existing_port}），直接复用，不再重复起后台进程")
        print(f"  本机地址：{url}")
        print("=" * 60, flush=True)
        if not args.no_browser:
            open_app_window(url)
        return 0

    service = FlightService(BASE_DIR)
    server = None
    for p in range(args.port, args.port + 10):
        try:
            server = make_server(service, args.host, p)
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"端口 {args.port}~{args.port + 9} 均被占用，请用 --port 指定其他端口")

    url = f"http://{args.host}:{server.server_port}/"
    print("=" * 60)
    print("  [票价雷达] 票价雷达 · 机票价格监控控制台已启动（无需 Tkinter）")
    print(f"  本机地址：{url}")
    print("  关闭本窗口或按 Ctrl+C 即可停止服务")
    print("=" * 60, flush=True)

    if not args.no_browser:
        mode = open_app_window(url)
        print(f"已打开{'独立应用窗口' if mode == 'app-window' else '默认浏览器'}：{url}", flush=True)

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n正在停止服务…")
    finally:
        service.close()
        server.server_close()


if __name__ == "__main__":
    main()
