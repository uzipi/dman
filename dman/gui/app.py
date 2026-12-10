"""dman 图形界面入口。

启动方式：
    python -m dman.gui
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from .mainwindow import APP_NAME, MainWindow

# 优先使用的中文字体，按常见程度排列
CJK_FONTS = [
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "SimHei",
    "SimSun",
]


def _pick_font() -> QFont:
    """挑选一个能正常显示中文的字体。

    Qt 默认字体在部分环境下不覆盖中文，会显示成方块，
    这里显式指定中文字体，避免界面全是豆腐块。
    """
    families = set(QFontDatabase.families())
    for name in CJK_FONTS:
        if name in families:
            return QFont(name, 9)
    return QFont()


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("dman")
    app.setFont(_pick_font())
    # 关闭最后一个窗口时不退出程序（托盘仍在运行）
    app.setQuitOnLastWindowClosed(False)

    win = MainWindow()
    win.show()

    # 自动化测试钩子：设置 DMAN_TEST_URL 后自动添加任务并运行，
    # DMAN_TEST_EXIT=1 表示下载结束后自动退出。正常使用时不受影响。
    test_url = os.environ.get("DMAN_TEST_URL")
    if test_url:
        out_dir = os.environ.get("DMAN_TEST_DIR") or win.out_dir
        os.makedirs(out_dir, exist_ok=True)
        win.manager.add(url=test_url, out_dir=out_dir, connections=4)

        def _auto_quit():
            if os.environ.get("DMAN_TEST_EXIT") and not win.manager.all_tasks():
                app.quit()
            elif os.environ.get("DMAN_TEST_EXIT"):
                active = [t for t in win.manager.all_tasks() if t.is_active]
                if not active:
                    app.quit()

        timer = QTimer(win)
        timer.timeout.connect(_auto_quit)
        timer.start(1000)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
