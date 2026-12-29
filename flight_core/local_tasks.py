# -*- coding: utf-8 -*-
"""Windows 任务计划程序（schtasks）薄封装：把本项目的定时抓取注册为系统级后台任务。

与控制台内 _auto_loop 的区别：
- 本模块注册的任务由 Windows 系统服务托管，关闭控制台、退出 app.py 后仍按计划运行；
- 使用 pythonw.exe + scheduled_fetch.py 静默执行，不弹黑窗；
- 查询状态通过 PowerShell -EncodedCommand 输出 UTF-8 JSON，避免中文 Windows GBK 列名解析问题。
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TASK_NAME = "FeibiFlightWatchFetch"
ALLOWED_INTERVALS = (15, 20, 30, 60)
BASE_DIR = Path(__file__).resolve().parent.parent

_CACHE = {"ts": 0.0, "val": None}


def pythonw_for(sys_exe=None):
    """选官方稳定 Python 同目录的 pythonw.exe（无控制台窗口）。

    后台计划任务要跨会话长期存在，若本代码运行在豆包沙箱内置 Python 下，
    优先通过 py -3 解析用户本机安装的官方 Python，避免沙箱运行时目录被清理后任务失效。
    """
    exe = None
    if sys_exe:
        exe = Path(sys_exe)
    elif os.name == "nt":
        try:
            pr = subprocess.run(["py", "-3", "-c", "import sys; print(sys.executable)"],
                                capture_output=True, timeout=8, creationflags=_no_window_flags())
            lines = pr.stdout.decode("utf-8", errors="replace").strip().splitlines()
            if pr.returncode == 0 and lines and Path(lines[-1].strip()).is_file():
                exe = Path(lines[-1].strip())
        except Exception:  # noqa: BLE001
            pass
        if exe is None:
            exe = Path(sys.executable)
    else:
        exe = Path(sys.executable)
    if os.name == "nt":
        w = exe.with_name("pythonw.exe")
        if w.is_file():
            return str(w)
    return str(exe)


def build_tr_command(interval_min=30, base_dir=None, pythonw=None):
    """纯函数：构造任务要执行的命令行字符串与 schtasks 参数。"""
    iv = int(interval_min)
    if iv not in ALLOWED_INTERVALS:
        raise ValueError(f"计划任务间隔仅支持 {'/'.join(map(str, ALLOWED_INTERVALS))} 分钟")
    bd = Path(base_dir or BASE_DIR).resolve()
    pyw = pythonw or pythonw_for()
    script = bd / "scheduled_fetch.py"
    tr = f'"{pyw}" "{script}"'
    create_args = ["/Create", "/TN", TASK_NAME, "/TR", tr, "/SC", "MINUTE", "/MO", str(iv), "/F"]
    return tr, create_args


def parse_interval_minutes(interval_text):
    """从 'PT30M' / 'PT1H' / 'PT1H30M' 解析分钟数（纯函数），无法解析返回 None。"""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?", str(interval_text or "").strip().upper())
    if not m:
        return None
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    return h * 60 + mins or None


def _no_window_flags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _decode(b):
    if not b:
        return ""
    for enc in (("mbcs",) if os.name == "nt" else ()) + ("utf-8", "gbk"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", errors="replace")


def _schtasks(args, timeout=30):
    return subprocess.run(["schtasks", *args], capture_output=True, timeout=timeout,
                          creationflags=_no_window_flags())


def _ps_json(script, timeout=20):
    raw = script.encode("utf-16-le")
    enc = base64.b64encode(raw).decode("ascii")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
        capture_output=True, timeout=timeout, creationflags=_no_window_flags())
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if not out:
        raise RuntimeError(_decode(proc.stderr).strip() or f"PowerShell 查询失败（退出码 {proc.returncode}）")
    return json.loads(out)


_STATUS_PS = """
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function fmtDt($v) { if ($null -eq $v) { return '' }; try { return ([datetime]$v).ToString('yyyy-MM-dd HH:mm:ss') } catch { return '' } }
$t = Get-ScheduledTask -TaskName 'FeibiFlightWatchFetch' -ErrorAction SilentlyContinue
if ($null -eq $t) { @{ installed = $false } | ConvertTo-Json -Compress; exit 0 }
$info = $t | Get-ScheduledTaskInfo
$act = $t.Actions[0]
$iv = ''
if ($t.Triggers -and $t.Triggers.Count -gt 0) { $iv = [string]$t.Triggers[0].Repetition.Interval }
@{
  installed = $true
  state = [string]$t.State
  last_run = (fmtDt $info.LastRunTime)
  next_run = (fmtDt $info.NextRunTime)
  last_result = $info.LastTaskResult
  interval_raw = $iv
  command = [string]$act.Execute
  arguments = [string]$act.Arguments
} | ConvertTo-Json -Compress
"""


def status(force=False):
    """查询系统计划任务状态；结果缓存 15 秒，避免界面刷新频繁拉取 PowerShell。"""
    if os.name != "nt":
        return {"ok": True, "supported": False, "installed": False,
                "message": "系统级任务计划仅支持 Windows；当前系统可用控制台驻留定时或 cron。"}
    now = time.time()
    if not force and _CACHE["val"] is not None and now - _CACHE["ts"] < 15:
        return dict(_CACHE["val"])
    try:
        d = _ps_json(_STATUS_PS)
        iv_min = parse_interval_minutes(d.get("interval_raw"))
        out = {
            "ok": True,
            "supported": True,
            "task_name": TASK_NAME,
            "installed": bool(d.get("installed")),
            "state": d.get("state") or "",
            "last_run": d.get("last_run") or "",
            "next_run": d.get("next_run") or "",
            "last_result": d.get("last_result"),
            "interval_min": iv_min,
            "command": d.get("command") or "",
            "arguments": d.get("arguments") or "",
        }
        _CACHE.update({"ts": now, "val": out})
        return dict(out)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "supported": True, "installed": False, "task_name": TASK_NAME,
                "error": f"读取计划任务状态失败：{exc}"}


def _allow_on_battery():
    """用 PowerShell CIM 关闭『使用电池时不启动/停止』默认限制（schtasks CLI 不支持该开关）。"""
    ps = (
        f"$t = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction Stop; "
        "$t.Settings.DisallowStartIfOnBatteries = $false; "
        "$t.Settings.StopIfGoingOnBatteries = $false; "
        "$t.Settings.MultipleInstances = 'IgnoreNew'; "
        "Set-ScheduledTask -InputObject $t -ErrorAction Stop | Out-Null"
    )
    enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
            capture_output=True, timeout=25, creationflags=_no_window_flags())
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def install(interval_min=30, base_dir=None):
    """注册或覆盖系统计划任务（幂等）。"""
    _tr, args = build_tr_command(interval_min, base_dir=base_dir)
    proc = _schtasks(args)
    _CACHE["ts"] = 0.0
    if proc.returncode != 0:
        msg = (_decode(proc.stderr) + "\n" + _decode(proc.stdout)).strip()
        raise RuntimeError(f"注册计划任务失败（schtasks 返回 {proc.returncode}）：{msg}")
    on_bat = _allow_on_battery()
    extra = "（已允许电池供电时运行）" if on_bat else ""
    return {"ok": True, "interval_min": int(interval_min),
            "message": f"已开启 Windows 系统定时抓取：每 {int(interval_min)} 分钟一次，关闭控制台窗口也会后台执行{extra}。"}


def remove():
    """卸载本项目的系统计划任务；原本未安装也视为成功。"""
    proc = _schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    _CACHE["ts"] = 0.0
    txt = (_decode(proc.stdout) + "\n" + _decode(proc.stderr)).strip()
    if proc.returncode != 0 and ("找不到" not in txt and "does not exist" not in txt.lower()
                                 and "cannot find" not in txt.lower()):
        raise RuntimeError(f"卸载计划任务失败（返回码 {proc.returncode}）：{txt}")
    return {"ok": True, "message": "已关闭 Windows 系统定时抓取。"}


def run_now():
    """立即触发一次已注册的系统计划任务。"""
    proc = _schtasks(["/Run", "/TN", TASK_NAME])
    _CACHE["ts"] = 0.0
    txt = (_decode(proc.stdout) + "\n" + _decode(proc.stderr)).strip()
    if proc.returncode != 0:
        raise RuntimeError(f"触发计划任务失败（请先开启系统定时）：{txt}")
    return {"ok": True, "message": "已通知 Windows 立即执行一次后台抓取（无窗口静默运行），约半分钟后可刷新看板查看。"}
