"""用真实 Windows 平台渲染界面并截图，验证中文字体与视觉效果。"""

import os
import sys
import time

# 不要设置 offscreen，用真实 windows 平台
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtWidgets import QApplication

from dman.gui.app import _pick_font
from dman.gui.mainwindow import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(_pick_font())

    win = MainWindow()
    win.resize(1100, 420)
    win.show()

    # 造几条不同状态的任务，让界面内容丰富
    out_dir = "gui_test_out"
    os.makedirs(out_dir, exist_ok=True)
    win.manager.add(url="http://127.0.0.1:8877/sample.bin", out_dir=out_dir, connections=4)
    win.manager.add(url="https://mirrors.aliyun.com/ubuntu/ls-lR.gz", out_dir=out_dir, connections=8)
    win.manager.add(url="https://download.microsoft.com/download/2/0/E/20E90413-712F-438C-988E-FDAA79A8AC3D/dotnetfx35.exe",
                    out_dir=out_dir, connections=8)
    win.manager.add(url="https://example.com/notexist-file.zip", out_dir=out_dir, connections=4)

    # 让任务跑一会儿，产生不同状态
    for _ in range(40):
        app.processEvents()
        win.manager.refresh()
        win._refresh_table()
        time.sleep(0.1)

    app.processEvents()
    win.grab().save("gui_screenshot.png")
    print("截图已保存", flush=True)

    for t in win.manager.all_tasks():
        print(f"  {t.display_name[:40]:42} {t.state:8} {t.progress:5.1f}%", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
