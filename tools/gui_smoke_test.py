"""GUI 离屏自检：构建窗口、添加任务、验证渲染，不依赖真实显示设备。"""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from dman.gui.app import _pick_font
from dman.gui.mainwindow import MainWindow
from dman.gui.manager import TaskManager, TaskState


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(_pick_font())
    win = MainWindow()
    win.show()

    print("窗口构建成功", flush=True)

    # 添加一个本地任务
    url = "http://127.0.0.1:8877/sample.bin"
    out_dir = "gui_test_out"
    os.makedirs(out_dir, exist_ok=True)
    win.manager.add(url=url, out_dir=out_dir, connections=4)
    win._refresh_table()
    print(f"表格行数: {win.table.rowCount()}", flush=True)

    # 跑一会儿让进度动起来
    for _ in range(30):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        time.sleep(0.1)

    tasks = win.manager.all_tasks()
    if tasks:
        t = tasks[0]
        print(f"状态={t.state} 进度={t.progress:.1f}% 大小={t.total} 已下={t.downloaded}", flush=True)

    # 暂停 / 继续
    if tasks:
        win.manager.pause(tasks[0].task_id)
        print(f"暂停后状态: {win.manager.all_tasks()[0].state}", flush=True)
        win.manager.resume(tasks[0].task_id)
        print(f"继续后状态: {win.manager.all_tasks()[0].state}", flush=True)

    # 等待完成
    for _ in range(80):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        time.sleep(0.1)
        if tasks and win.manager.all_tasks()[0].state == TaskState.COMPLETED:
            break

    t = win.manager.all_tasks()[0]
    print(f"最终状态: {t.state}  文件: {os.path.join(out_dir, t.out_name)}", flush=True)
    if t.out_name:
        p = os.path.join(out_dir, t.out_name)
        print(f"文件大小: {os.path.getsize(p) if os.path.exists(p) else '不存在'}", flush=True)

    # 截图存档
    win.resize(1100, 500)
    app.processEvents()
    win.grab().save("gui_screenshot.png")
    print("截图已保存 gui_screenshot.png", flush=True)

    ok = t.state == TaskState.COMPLETED
    print("结果:", "✓ 通过" if ok else "✗ 未完成", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
