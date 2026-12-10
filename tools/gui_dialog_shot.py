"""截取添加任务对话框与详情窗口，验证界面外观。"""

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtWidgets import QApplication

from dman.gui.app import _pick_font
from dman.gui.mainwindow import AddDialog, DetailDialog, MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(_pick_font())

    # 1) 添加任务对话框
    dlg = AddDialog(None, "D:/Downloads")
    dlg.url_edit.setText("https://example.com/big-file.zip")
    dlg.name_edit.setText("big-file.zip")
    dlg.show()
    app.processEvents()
    time.sleep(0.5)
    app.processEvents()
    dlg.grab().save("shot_add_dialog.png")
    print("已保存 shot_add_dialog.png")
    dlg.close()

    # 2) 详情窗口
    win = MainWindow()
    win.show()
    out_dir = "gui_shot_out"
    os.makedirs(out_dir, exist_ok=True)
    win.manager.add(url="http://127.0.0.1:8877/sample.bin", out_dir=out_dir, connections=4)
    for _ in range(30):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        time.sleep(0.1)

    item = win.manager.all_tasks()[0]
    det = DetailDialog(item, win)
    det.resize(780, 480)
    det.show()
    app.processEvents()
    time.sleep(0.5)
    app.processEvents()
    det.grab().save("shot_detail.png")
    print("已保存 shot_detail.png")

    # 3) 主窗口（带任务）
    win.resize(1080, 400)
    app.processEvents()
    time.sleep(0.3)
    app.processEvents()
    win.grab().save("shot_main.png")
    print("已保存 shot_main.png")

    win.manager.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
