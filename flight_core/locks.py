# -*- coding: utf-8 -*-
"""跨平台进程级文件锁（纯标准库）：防止手动抓取、控制台驻留定时与系统计划任务并发写同一批数据。

锁基于打开的文件句柄（Windows msvcrt.locking / Unix fcntl.flock），
进程异常退出时由操作系统自动释放锁，不会留下永远删不掉的死锁文件。
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class FetchLockBusy(Exception):
    """已有另一个进程持有抓取锁。"""


class FileLock:
    def __init__(self, path, blocking=False, timeout=0.0):
        self.path = Path(path)
        self.blocking = blocking
        self.timeout = timeout
        self._fh = None

    def _try_lock_once(self):
        fd = self._fh.fileno()
        if os.name == "nt":
            self._fh.seek(0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(self):
        try:
            self._fh.seek(0)
            if os.name == "nt":
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        self._fh = fh
        if fh.read(1) == b"":
            fh.write(b"0")
            fh.flush()
        deadline = time.time() + max(0.0, self.timeout)
        while True:
            try:
                self._try_lock_once()
                break
            except OSError:
                if not self.blocking or time.time() >= deadline:
                    fh.close()
                    self._fh = None
                    raise FetchLockBusy(f"锁文件 {self.path} 正被占用")
                time.sleep(0.2)
        # 记录持锁者信息仅用于排查，实际锁定状态由系统内核维护
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid={os.getpid()} ts={datetime.now().isoformat(timespec='seconds')}\n".encode("utf-8"))
        fh.flush()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._fh is not None:
            self._unlock()
        return False
