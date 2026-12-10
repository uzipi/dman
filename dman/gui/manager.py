"""GUI 任务管理层。

把下载内核包成可在界面里管理的任务对象：
- 每个任务在独立后台线程里跑，界面线程只读状态，绝不阻塞；
- 暂停 / 继续 / 取消通过内核已有的开关实现；
- 状态变化用回调推给界面（回调在后台线程触发，界面层负责转成信号）。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..core import DownloadTask


class TaskState:
    """任务状态常量。"""
    QUEUED = "排队中"
    RUNNING = "下载中"
    PAUSED = "已暂停"
    COMPLETED = "已完成"
    FAILED = "失败"
    CANCELED = "已取消"


@dataclass
class TaskItem:
    """界面上的一个下载任务。"""

    task_id: int
    url: str
    out_dir: str
    out_name: str = ""
    connections: int = 8
    rate: int = 0
    referer: str = ""
    user_agent: str = ""
    dynamic: bool = True
    # 浏览器扩展传来的真实请求头（含 Cookie），普通场景为空
    extra_headers: dict = field(default_factory=dict)

    state: str = TaskState.QUEUED
    total: int = 0
    downloaded: int = 0
    speed: float = 0.0
    eta: float = 0.0
    error: str = ""
    log_lines: list = field(default_factory=list)

    # 内部句柄
    _core: Optional[DownloadTask] = None
    _thread: Optional[threading.Thread] = None
    _cancel: bool = False
    _finished: threading.Event = field(default_factory=threading.Event)

    @property
    def display_name(self) -> str:
        return self.out_name or self.url.rsplit("/", 1)[-1] or self.url

    @property
    def progress(self) -> float:
        if self.total <= 0:
            return 0.0
        return min(100.0, self.downloaded / self.total * 100)

    @property
    def is_active(self) -> bool:
        return self.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.PAUSED)

    @property
    def is_running(self) -> bool:
        return self._core is not None and not self._finished.is_set()

    def pause(self) -> None:
        if self._core is not None:
            self._core.pause()

    def resume(self) -> None:
        if self._core is not None:
            self._core.resume()


class TaskManager:
    """管理所有下载任务。"""

    def __init__(self, on_update: Optional[Callable[[TaskItem], None]] = None,
                 on_finished: Optional[Callable[[TaskItem], None]] = None,
                 max_concurrent: int = 3):
        self._on_update = on_update or (lambda t: None)
        self._on_finished = on_finished or (lambda t: None)
        self.max_concurrent = max_concurrent

        self._tasks: dict[int, TaskItem] = {}
        self._order: list[int] = []
        self._next_id = 1
        self._lock = threading.Lock()
        self._stopping = False
        # 默认保存目录，可由外部（界面或本地服务）修改
        self.default_out_dir = os.path.join(os.path.expanduser("~"), "Downloads")

    # ------------------------------------------------------------ 增删查

    def add(self, url: str, out_dir: str, out_name: str = "", connections: int = 8,
            rate: int = 0, referer: str = "", user_agent: str = "",
            dynamic: bool = True, extra_headers: Optional[dict] = None) -> TaskItem:
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            item = TaskItem(
                task_id=tid, url=url, out_dir=out_dir, out_name=out_name,
                connections=connections, rate=rate, referer=referer,
                user_agent=user_agent, dynamic=dynamic,
                extra_headers=dict(extra_headers or {}),
            )
            self._tasks[tid] = item
            self._order.append(tid)
        self._pump()
        return item

    def get(self, task_id: int) -> Optional[TaskItem]:
        with self._lock:
            return self._tasks.get(task_id)

    def all_tasks(self) -> list[TaskItem]:
        with self._lock:
            return [self._tasks[i] for i in self._order if i in self._tasks]

    def remove(self, task_id: int, delete_file: bool = False) -> None:
        item = self.get(task_id)
        if item is None:
            return
        self.cancel(task_id)
        if delete_file and item.out_name:
            try:
                p = os.path.join(item.out_dir, item.out_name)
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        with self._lock:
            self._tasks.pop(task_id, None)
            if task_id in self._order:
                self._order.remove(task_id)
        self._pump()

    def clear_finished(self) -> None:
        for item in self.all_tasks():
            if item.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELED):
                self.remove(item.task_id)

    # ------------------------------------------------------------ 控制

    def start(self, task_id: int) -> None:
        item = self.get(task_id)
        if item is None or item.state == TaskState.RUNNING:
            return
        if item.state == TaskState.PAUSED:
            item.resume()
            item.state = TaskState.RUNNING
            self._notify(item)
            return
        if item.state == TaskState.COMPLETED:
            return
        item.state = TaskState.QUEUED
        self._pump()

    def pause(self, task_id: int) -> None:
        item = self.get(task_id)
        if item is None:
            return
        if item.state == TaskState.RUNNING:
            item.pause()
            item.state = TaskState.PAUSED
        elif item.state == TaskState.QUEUED:
            item.state = TaskState.PAUSED
        self._notify(item)

    def resume(self, task_id: int) -> None:
        item = self.get(task_id)
        if item is None:
            return
        if item.state == TaskState.PAUSED:
            item.resume()
            item.state = TaskState.RUNNING if item.is_running else TaskState.QUEUED
            self._notify(item)
            self._pump()

    def cancel(self, task_id: int) -> None:
        item = self.get(task_id)
        if item is None:
            return
        item._cancel = True
        if item._core is not None:
            item._core.stop()
        if item.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.PAUSED):
            item.state = TaskState.CANCELED
        self._notify(item)

    def pause_all(self) -> None:
        for item in self.all_tasks():
            if item.state == TaskState.RUNNING:
                self.pause(item.task_id)

    def resume_all(self) -> None:
        for item in self.all_tasks():
            if item.state == TaskState.PAUSED:
                self.resume(item.task_id)

    # ------------------------------------------------------------ 调度

    def _pump(self) -> None:
        """启动排队中的任务，直到达到并发上限。

        若并发上限被调低，超出的运行中任务会被转为「排队」状态——
        它们并未停止下载（保留进度），只是暂时不再推进，
        等上限调高或前面的任务结束后自动继续。
        """
        if self._stopping:
            return
        running = [t for t in self.all_tasks() if t.state == TaskState.RUNNING]
        # 上限被调低时，把超出的任务转为排队
        if len(running) > self.max_concurrent:
            for item in running[self.max_concurrent:]:
                item.pause()
                item.state = TaskState.QUEUED
                self._notify(item)
            running = running[: self.max_concurrent]

        for item in self.all_tasks():
            if len(running) >= self.max_concurrent:
                break
            if item.state != TaskState.QUEUED:
                continue
            if item._thread is None:
                # 还没启动过，正常启动
                item.resume()
                running.append(item)
                self._launch(item)
            elif item.is_running:
                # 因并发上限被压下来的任务，线程还活着，恢复即可
                item.resume()
                item.state = TaskState.RUNNING
                running.append(item)
                self._notify(item)

    def _launch(self, item: TaskItem) -> None:
        item.state = TaskState.RUNNING
        item.error = ""
        headers = dict(item.extra_headers)
        if item.referer:
            headers["Referer"] = item.referer
        if item.user_agent:
            headers["User-Agent"] = item.user_agent

        core = DownloadTask(
            url=item.url,
            out_path=os.path.join(item.out_dir, item.out_name) if item.out_name else "",
            out_dir=item.out_dir,
            connections=item.connections,
            rate=item.rate,
            dynamic=item.dynamic,
            headers=headers,
            log=lambda m, it=item: self._log(it, m),
        )
        item._core = core

        def worker():
            try:
                core.run()
            except Exception as e:
                item.error = str(e)
            finally:
                item.downloaded = core.downloaded
                item.total = core.total or item.total
                if item.out_name == "" and core.probe is not None:
                    item.out_name = os.path.basename(core.out_path)
                if item._cancel:
                    item.state = TaskState.CANCELED
                elif item.error or core.error:
                    item.state = TaskState.FAILED
                    item.error = item.error or core.error
                elif core.downloaded >= (core.total or 0) > 0:
                    item.state = TaskState.COMPLETED
                else:
                    item.state = TaskState.CANCELED
                item._finished.set()
                self._notify(item)
                self._on_finished(item)
                self._pump()

        item._thread = threading.Thread(target=worker, daemon=True)
        item._thread.start()
        self._notify(item)

    def _log(self, item: TaskItem, message: str) -> None:
        item.log_lines.append(message)
        if len(item.log_lines) > 500:
            del item.log_lines[:-500]
        self._notify(item)

    def _notify(self, item: TaskItem) -> None:
        try:
            self._on_update(item)
        except Exception:
            pass

    def shutdown(self) -> None:
        self._stopping = True
        for item in self.all_tasks():
            if item.is_active:
                item._cancel = True
                if item._core is not None:
                    item._core.stop()

    # ------------------------------------------------------------ 刷新

    def refresh(self) -> None:
        """把后台线程里的实时数据同步到任务对象上（由界面定时调用）。"""
        for item in self.all_tasks():
            core = item._core
            if core is None:
                continue
            item.total = core.total or item.total
            item.downloaded = core.downloaded
            item.speed = core.speed
            item.eta = core.eta
            if item.state == TaskState.RUNNING and core.paused:
                item.state = TaskState.PAUSED
