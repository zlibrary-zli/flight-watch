#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统计划任务专用后台抓取入口（由 pythonw.exe 无窗口调用，也可直接 python 运行测试）。

- 自动把控制台保存在 .local_secrets.json 里的 PushPlus Token / 企业微信 Webhook 注入环境变量；
- 日志写入 data/scheduled_fetch.log（超过 2MB 自动截尾保留最近 1MB）；
- web_fetch.py 自带跨进程文件锁：若与手动抓取重叠，退出码 3 视为正常跳过（对计划任务返回 0）。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from datetime import datetime  # noqa: E402


class _TimestampedStream(io.TextIOBase):
    def __init__(self, raw):
        self._raw = raw

    def write(self, s):
        if not s:
            return 0
        for line in s.splitlines(True):
            if line.strip():
                self._raw.write(datetime.now().strftime("[%Y-%m-%d %H:%M:%S] ") + line)
            elif line:
                self._raw.write(line)
        self._raw.flush()
        return len(s)

    def flush(self):
        self._raw.flush()


def main():
    data_dir = BASE_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "scheduled_fetch.log"
    if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
        tail = log_path.read_bytes()[-1024 * 1024:]
        log_path.write_bytes(tail)

    with open(log_path, "a", encoding="utf-8", buffering=1) as raw_log:
        stream = _TimestampedStream(raw_log)
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            print("==== 系统定时抓取开始 ====")
            sec_path = BASE_DIR / ".local_secrets.json"
            if sec_path.exists():
                try:
                    sec = json.loads(sec_path.read_text(encoding="utf-8")) or {}
                    if (sec.get("pushplus_token") or "").strip():
                        os.environ["PUSHPLUS_TOKEN"] = sec["pushplus_token"].strip()
                    if (sec.get("wecom_webhook") or "").strip():
                        os.environ["WECOM_WEBHOOK"] = sec["wecom_webhook"].strip()
                except (json.JSONDecodeError, OSError) as exc:
                    print(f"[提示] 读取 .local_secrets.json 失败，本次不注入推送密钥：{exc}")

            import web_fetch  # noqa: E402
            rc = 0
            try:
                web_fetch.main()
            except SystemExit as exc:
                rc = int(exc.code or 0) if isinstance(exc.code, (int, type(None))) else 1
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                rc = 1
            if rc in (0, 3):
                if rc == 0:
                    try:
                        from flight_core import board  # noqa: E402
                        board.render_inline_board(docs_dir=web_fetch.DOCS)
                        print("离线看板 local.html 已同步刷新。")
                    except Exception as exc:  # noqa: BLE001
                        print(f"[提示] 离线看板同步跳过：{exc}")
                print(f"本次定时任务正常结束（code={rc}）。")
                return 0
            print(f"抓取返回异常退出码 {rc}")
            return rc


if __name__ == "__main__":
    sys.exit(main())
