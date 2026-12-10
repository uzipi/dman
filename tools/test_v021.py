"""v0.2.1 三项改动的验证：

1. 窗口标题含版本号
2. 已完成任务的速度不再变化
3. 所有列的宽度都可以拖动调整
"""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QHeaderView

from dman import __version__
from dman.gui.app import _pick_font
from dman.gui.mainwindow import COL_NAME, COL_PATH, COL_PROGRESS, COL_SIZE, COL_SPEED, COL_STATE, MainWindow
from dman.gui.manager import TaskState

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(_pick_font())
    win = MainWindow()
    win.show()

    print("=== 1. 标题栏版本号 ===")
    title = win.windowTitle()
    check("标题含版本号", __version__ in title, title)
    check("标题含程序名", "dman" in title, title)

    print("\n=== 2. 已完成任务的速度停止变化 ===")
    out_dir = "v021_out"
    os.makedirs(out_dir, exist_ok=True)
    task = win.manager.add(url="http://127.0.0.1:8877/small.bin", out_dir=out_dir, connections=4)
    for _ in range(200):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        if task.state == TaskState.COMPLETED:
            break
        time.sleep(0.05)
    check("任务已完成", task.state == TaskState.COMPLETED, task.state)

    # 完成后连续采样速度，看是否还在变
    samples = []
    for _ in range(6):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        samples.append(task.speed)
        time.sleep(0.4)
    check("完成后速度归零", all(s == 0 for s in samples), f"采样 {[round(s) for s in samples]}")
    check("速度全程无变化", len(set(samples)) == 1, f"采样 {[round(s) for s in samples]}")

    # 界面上的显示
    speed_cell = win.table.item(0, COL_SPEED)
    check("界面速度显示为 —", speed_cell is not None and speed_cell.text() == "—",
          speed_cell.text() if speed_cell else "无")

    print("\n=== 3. 列宽可拖动 ===")
    h = win.table.horizontalHeader()
    for name, col in (("名称", COL_NAME), ("大小", COL_SIZE), ("进度", COL_PROGRESS),
                      ("速度", COL_SPEED), ("状态", COL_STATE), ("保存位置", COL_PATH)):
        mode = h.sectionResizeMode(col)
        check(f"{name}列可拖动", mode == QHeaderView.Interactive,
              f"模式={mode.name} (Interactive={QHeaderView.Interactive.name})")

    # 实际验证：改宽度后确实生效
    before = win.table.columnWidth(COL_SIZE)
    win.table.setColumnWidth(COL_SIZE, before + 77)
    after = win.table.columnWidth(COL_SIZE)
    check("列宽可被程序设置并生效", after == before + 77, f"{before} → {after}")

    win.manager.shutdown()
    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
