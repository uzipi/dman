"""GUI 功能验证：暂停、继续、取消、删除、批量添加、错误处理。

全部在离屏模式下运行，验证界面逻辑与内核联动是否正确。
"""

import os
import shutil
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from dman.gui.app import _pick_font
from dman.gui.mainwindow import MainWindow
from dman.gui.manager import TaskState

OUT = "gui_func_out"
# 用限速服务器（每连接 200KB/s），否则本地太快，任务在测试开始前就下完了
SLOW = "http://127.0.0.1:8888/small.bin"
results = []


def check(name: str, cond: bool, detail: str = ""):
    results.append((name, cond, detail))
    mark = "✓" if cond else "✗"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def pump(app, win, seconds: float, step: float = 0.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        time.sleep(step)


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(_pick_font())
    win = MainWindow()
    win.show()

    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)

    print("=== 1. 添加任务 ===")
    # 每个阶段用独立子目录，避免同名文件的状态文件互相干扰
    out_a = os.path.join(OUT, "a")
    os.makedirs(out_a, exist_ok=True)
    win.manager.add(url=SLOW, out_dir=out_a, connections=4)
    check("任务已添加", len(win.manager.all_tasks()) == 1)
    win._refresh_table()
    check("表格行数同步", win.table.rowCount() == 1)

    print("\n=== 2. 暂停 / 继续 ===")
    pump(app, win, 0.6)
    tid = win.manager.all_tasks()[0].task_id
    win.manager.pause(tid)
    pump(app, win, 0.4)
    check("暂停后状态为已暂停", win.manager.all_tasks()[0].state == TaskState.PAUSED,
          win.manager.all_tasks()[0].state)

    # 暂停后进度应停止增长
    d1 = win.manager.all_tasks()[0].downloaded
    pump(app, win, 1.0)
    d2 = win.manager.all_tasks()[0].downloaded
    check("暂停期间进度停止", d1 == d2, f"{d1} → {d2}")

    win.manager.resume(tid)
    pump(app, win, 0.3)
    check("继续后状态为下载中", win.manager.all_tasks()[0].state == TaskState.RUNNING,
          win.manager.all_tasks()[0].state)
    pump(app, win, 1.0)
    d3 = win.manager.all_tasks()[0].downloaded
    check("继续后进度恢复增长", d3 > d2, f"{d2} → {d3}")

    print("\n=== 3. 取消任务 ===")
    out_c = os.path.join(OUT, "c")
    os.makedirs(out_c, exist_ok=True)
    win.manager.add(url=SLOW, out_dir=out_c, connections=4)
    pump(app, win, 0.5)
    t2 = win.manager.all_tasks()[-1]
    win.manager.cancel(t2.task_id)
    pump(app, win, 0.5)
    check("取消后状态为已取消", win.manager.all_tasks()[-1].state == TaskState.CANCELED,
          win.manager.all_tasks()[-1].state)

    print("\n=== 4. 失败任务（404）===")
    win.manager.add(url="https://example.com/notexist-file.zip", out_dir=OUT, connections=2)
    pump(app, win, 4.0)
    failed = [t for t in win.manager.all_tasks() if t.state == TaskState.FAILED]
    check("404 任务标记为失败", len(failed) == 1)
    if failed:
        check("错误信息含 404", "404" in failed[0].error, failed[0].error)

    print("\n=== 5. 删除任务 ===")
    n0 = len(win.manager.all_tasks())
    win.manager.remove(win.manager.all_tasks()[0].task_id)
    pump(app, win, 0.3)
    check("任务已删除", len(win.manager.all_tasks()) == n0 - 1)

    print("\n=== 6. 批量添加 ===")
    before = len(win.manager.all_tasks())
    for u in [SLOW, SLOW, SLOW]:
        win.manager.add(url=u, out_dir=OUT, connections=2)
    check("批量添加 3 条", len(win.manager.all_tasks()) == before + 3)

    print("\n=== 7. 并发上限 ===")
    win.manager.max_concurrent = 1
    win.manager._pump()
    pump(app, win, 0.5)
    running = 0
    for t in win.manager.all_tasks():
        if t.state == TaskState.RUNNING:
            running += 1
    check("并发不超过上限", running <= 1, f"运行中 {running}")

    print("\n=== 8. 等待完成并校验文件 ===")
    # 恢复并发上限，并等前面占位的慢速任务腾出名额
    win.manager.max_concurrent = 3
    win.manager._pump()
    for _ in range(400):
        pump(app, win, 0.1)
        active = [t for t in win.manager.all_tasks() if t.state == TaskState.RUNNING]
        if len(active) < 3:
            break
    pump(app, win, 0.5)
    # 用快速本地源完成一次完整下载，验证文件内容正确
    # 注意：每个任务用独立目录，避免同名文件的状态文件互相干扰
    out_fast = os.path.join(OUT, "fast")
    os.makedirs(out_fast, exist_ok=True)
    fast_task = win.manager.add(url="http://127.0.0.1:8877/small.bin",
                                out_dir=out_fast, connections=4)
    for _ in range(300):
        pump(app, win, 0.1)
        if fast_task.state in (TaskState.COMPLETED, TaskState.FAILED):
            break
    import hashlib

    def md5(p):
        h = hashlib.md5()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()

    fast_ok = False
    if fast_task.state == TaskState.COMPLETED and fast_task.out_name:
        p = os.path.join(out_fast, fast_task.out_name)
        ref = os.path.join("testdata", fast_task.out_name)
        fast_ok = os.path.exists(p) and md5(p) == md5(ref)
        if not fast_ok:
            print(f"    实际大小 {os.path.getsize(p) if os.path.exists(p) else '无'}，"
                  f"期望 {os.path.getsize(ref)}")
    check("已完成任务的文件内容正确", fast_ok, fast_task.state)

    print("\n=== 8b. 限速任务下载完成校验 ===")
    out_slow = os.path.join(OUT, "slow")
    os.makedirs(out_slow, exist_ok=True)
    slow_task = win.manager.add(url="http://127.0.0.1:8888/small.bin",
                                out_dir=out_slow, connections=2)
    for _ in range(600):
        pump(app, win, 0.1)
        if slow_task.state in (TaskState.COMPLETED, TaskState.FAILED):
            break
    slow_ok = False
    if slow_task.state == TaskState.COMPLETED and slow_task.out_name:
        p = os.path.join(out_slow, slow_task.out_name)
        ref = os.path.join("testdata", slow_task.out_name)
        slow_ok = os.path.exists(p) and md5(p) == md5(ref)
    check("限速任务下载完成且内容正确", slow_ok, slow_task.state)

    print("\n=== 9. 清除已完成 ===")
    win.manager.clear_finished()
    pump(app, win, 0.3)
    check("清除后无已完成任务",
          all(t.state != TaskState.COMPLETED for t in win.manager.all_tasks()))

    win.manager.shutdown()
    passed = sum(1 for _, c, _ in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
