"""dman 图形界面主窗口。"""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QPointF
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..server import get_token_path
from .manager import TaskItem, TaskManager, TaskState

APP_NAME = "dman 下载器"
# 窗口标题带上版本号，方便确认跑的是哪个版本
APP_TITLE = f"{APP_NAME} v{__version__}"

COL_NAME, COL_SIZE, COL_PROGRESS, COL_SPEED, COL_STATE, COL_PATH = range(6)


def human(n: float) -> str:
    if n <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def human_time(sec: float) -> str:
    if sec <= 0 or sec != sec or sec > 1e9:
        return "—"
    sec = int(sec)
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    if sec < 86400:
        return f"{sec // 3600} 小时 {(sec % 3600) // 60} 分"
    return f"{sec // 86400} 天 {(sec % 86400) // 3600} 小时"


def make_app_icon() -> QIcon:
    """画一个简单的下载箭头图标，免去外部资源依赖。"""
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2f6fed"))
    p.drawRoundedRect(6, 6, 52, 52, 12, 12)
    p.setBrush(QColor("#ffffff"))
    p.drawPolygon(QPolygonF([
        QPointF(32, 14), QPointF(44, 30), QPointF(36, 30),
        QPointF(36, 42), QPointF(28, 42), QPointF(28, 30), QPointF(20, 30),
    ]))
    p.drawRoundedRect(20, 48, 24, 5, 2, 2)
    p.end()
    return QIcon(pm)


class AddDialog(QDialog):
    """添加下载任务对话框。"""

    def __init__(self, parent=None, out_dir: str = ""):
        super().__init__(parent)
        self.setWindowTitle("添加下载任务")
        self.setMinimumWidth(560)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("下载地址，支持一次粘贴多条（每行一条）")
        self.dir_edit = QLineEdit(out_dir or os.path.join(os.path.expanduser("~"), "Downloads"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("留空则使用服务器提供的文件名")

        self.conn_spin = QSpinBox()
        self.conn_spin.setRange(1, 32)
        self.conn_spin.setValue(8)

        self.rate_combo = QComboBox()
        self.rate_combo.addItems(["不限速", "256 KB/s", "512 KB/s", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s"])

        self.referer_edit = QLineEdit()
        self.referer_edit.setPlaceholderText("可选")
        self.ua_edit = QLineEdit()
        self.ua_edit.setPlaceholderText("可选，留空使用默认浏览器 UA")

        self.dynamic_check = QCheckBox("启用动态区间重划（慢连接自动让出任务）")
        self.dynamic_check.setChecked(True)

        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)

        dir_row = QHBoxLayout()
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse)

        form = QVBoxLayout()
        rows = [
            ("下载地址", self.url_edit),
            ("保存到", None),
            ("文件名", self.name_edit),
        ]
        for label, widget in rows:
            h = QHBoxLayout()
            lb = QLabel(label)
            lb.setFixedWidth(70)
            h.addWidget(lb)
            if widget is not None:
                h.addWidget(widget, 1)
            else:
                h.addLayout(dir_row)
            form.addLayout(h)

        opt = QHBoxLayout()
        opt.addWidget(QLabel("连接数"))
        opt.addWidget(self.conn_spin)
        opt.addSpacing(16)
        opt.addWidget(QLabel("限速"))
        opt.addWidget(self.rate_combo, 1)
        form.addLayout(opt)

        form.addWidget(self.dynamic_check)

        adv = QVBoxLayout()
        for label, widget in (("Referer", self.referer_edit), ("User-Agent", self.ua_edit)):
            h = QHBoxLayout()
            lb = QLabel(label)
            lb.setFixedWidth(70)
            h.addWidget(lb)
            h.addWidget(widget, 1)
            adv.addLayout(h)
        form.addLayout(adv)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("添加")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addWidget(buttons)

        self.setLayout(form)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "选择保存目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def values(self) -> dict:
        rate_text = self.rate_combo.currentText()
        rate = 0
        if "KB/s" in rate_text:
            rate = int(rate_text.split()[0]) * 1024
        elif "MB/s" in rate_text:
            rate = int(rate_text.split()[0]) * 1024 * 1024
        return {
            "urls": [u.strip() for u in self.url_edit.text().splitlines() if u.strip()],
            "out_dir": self.dir_edit.text().strip(),
            "out_name": self.name_edit.text().strip(),
            "connections": self.conn_spin.value(),
            "rate": rate,
            "referer": self.referer_edit.text().strip(),
            "user_agent": self.ua_edit.text().strip(),
            "dynamic": self.dynamic_check.isChecked(),
        }


class DetailDialog(QDialog):
    """任务详情与日志窗口。"""

    def __init__(self, item: TaskItem, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"任务详情 — {item.display_name}")
        self.resize(760, 520)
        self.item = item

        self.info = QTextEdit()
        self.info.setReadOnly(True)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("运行日志")

        lay = QVBoxLayout()
        lay.addWidget(self.info)
        lay.addWidget(QLabel("日志"))
        lay.addWidget(self.log, 1)
        self.setLayout(lay)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(500)

    def _refresh(self):
        it = self.item
        # 直接读取内核的实时数据，不依赖 manager.refresh() 的同步结果。
        # 否则详情窗口打开期间 manager.refresh() 不被触发，
        # 进度、速度、剩余时间全部停在旧值不更新。
        core = it._core
        if core is not None:
            total = core.total
            downloaded = core.downloaded
            speed = core.speed
            eta = core.eta
            progress = core.downloaded / max(1, core.total) * 100 if core.total else 0.0
        else:
            total = it.total
            downloaded = it.downloaded
            speed = it.speed
            eta = it.eta
            progress = it.progress
        total_str = human(total) if total else "未知"
        speed_str = human(speed) + "/s" if speed > 0 else "—"
        eta_str = human_time(eta) if eta > 0 else "—"
        self.info.setPlainText(
            f"名称：{it.display_name}\n"
            f"地址：{it.url}\n"
            f"保存位置：{os.path.join(it.out_dir, it.out_name) if it.out_name else it.out_dir}\n"
            f"状态：{it.state}\n"
            f"进度：{human(downloaded)} / {total_str}  ({progress:.1f}%)\n"
            f"速度：{speed_str}    剩余：{eta_str}\n"
            f"连接数：{it.connections}    限速：{human(it.rate) + '/s' if it.rate else '不限'}"
        )
        self.log.setPlainText("\n".join(it.log_lines[-300:]))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def closeEvent(self, ev):
        self.timer.stop()
        super().closeEvent(ev)


class DropTable(QTableWidget):
    """支持把浏览器里的链接拖进来的表格。

    QTableWidget 自己会处理拖放事件，不转发到父窗口，
    所以这里重写相关方法，把网址交给主窗口处理。
    """

    urlDropped = Signal(list)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        urls = []
        for url in event.mimeData().urls():
            text = url.toString()
            if text.startswith("file://"):
                continue
            urls.append(text)
        if urls:
            self.urlDropped.emit(urls)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class ExtensionInfoDialog(QDialog):
    """显示本地服务地址与访问令牌，并给出扩展连接方法。"""

    def __init__(self, server, error: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("浏览器扩展连接信息")
        self.setMinimumWidth(560)

        lay = QVBoxLayout()

        if server is None:
            warn = QLabel(f"本地服务未能启动：{error or '未知原因'}\n\n"
                          "请检查端口是否被占用，或关闭占用该端口的程序后重启 dman。")
            warn.setWordWrap(True)
            warn.setStyleSheet("color: #b42318;")
            lay.addWidget(warn)
        else:
            head = QLabel("把下面的地址与令牌填进浏览器扩展的设置里，即可使用"
                          "「复制链接下载」和「一键抓取」。")
            head.setWordWrap(True)
            lay.addWidget(head)

            for label, value in (("服务地址", server.url), ("访问令牌", server.token)):
                row = QHBoxLayout()
                lb = QLabel(label)
                lb.setFixedWidth(60)
                edit = QLineEdit(value)
                edit.setReadOnly(True)
                row.addWidget(lb)
                row.addWidget(edit, 1)
                lay.addLayout(row)

            token_path = get_token_path()
            tip = QLabel(f"令牌保存在：{token_path}\n"
                          "令牌用于防止网页冒充扩展发起下载，请勿公开分享。")
            tip.setWordWrap(True)
            tip.setStyleSheet("color: #666;")
            lay.addWidget(tip)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        lay.addWidget(buttons)
        self.setLayout(lay)


class MainWindow(QMainWindow):
    """主窗口。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1040, 620)

        self.icon = make_app_icon()
        self.setWindowIcon(self.icon)

        self.manager = TaskManager(on_update=self._on_task_update, on_finished=self._on_task_finished)
        self._detail_dialogs: dict[int, DetailDialog] = {}
        self._closing = False

        self._build_ui()
        self._build_tray()

        # 后台线程回调 → 界面刷新（用信号跨线程安全传递）
        self._bridge = Bridge()
        self._bridge.updated.connect(self._schedule_refresh)
        self.manager._on_update = self._bridge.updated.emit

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)

        self.out_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        self.manager.default_out_dir = self.out_dir

        # 启动本地服务，供浏览器扩展把任务送进来
        self.server = None
        self.server_error = ""
        self._start_server()

    def _start_server(self):
        """开启本地服务，浏览器扩展通过它下发下载任务。"""
        from ..server import DmanServer
        try:
            srv = DmanServer(self.manager)
            if srv.start():
                self.server = srv
                self.manager.default_out_dir = self.out_dir
            else:
                self.server_error = "端口被占用"
        except Exception as e:
            self.server_error = str(e)

    # ------------------------------------------------------------ 构建界面

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 8)
        root.setSpacing(8)

        # 顶部工具栏
        top = QHBoxLayout()
        self.btn_add = QPushButton("添加任务")
        self.btn_add.clicked.connect(self._on_add)
        self.btn_start = QPushButton("开始")
        self.btn_start.clicked.connect(lambda: self._for_selected(lambda t: self.manager.start(t.task_id)))
        self.btn_pause = QPushButton("暂停")
        self.btn_pause.clicked.connect(lambda: self._for_selected(lambda t: self.manager.pause(t.task_id)))
        self.btn_resume = QPushButton("继续")
        self.btn_resume.clicked.connect(lambda: self._for_selected(lambda t: self.manager.resume(t.task_id)))
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self._on_cancel)
        self.btn_del = QPushButton("删除")
        self.btn_del.clicked.connect(self._on_delete)
        self.btn_detail = QPushButton("详情")
        self.btn_detail.clicked.connect(self._on_detail)
        self.btn_open = QPushButton("打开目录")
        self.btn_open.clicked.connect(self._on_open_folder)

        for b in (self.btn_add, self.btn_start, self.btn_pause, self.btn_resume,
                  self.btn_cancel, self.btn_del, self.btn_detail, self.btn_open):
            top.addWidget(b)
        top.addStretch(1)

        self.chk_concurrent = QComboBox()
        for n in (1, 2, 3, 5, 8):
            self.chk_concurrent.addItem(f"同时 {n} 个任务", n)
        self.chk_concurrent.setCurrentIndex(2)
        self.chk_concurrent.currentIndexChanged.connect(self._on_concurrent_changed)
        top.addWidget(self.chk_concurrent)
        root.addLayout(top)

        # 任务表格
        self.table = DropTable(0, 6)
        self.table.setHorizontalHeaderLabels(["名称", "大小", "进度", "速度", "状态", "保存位置"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        self.table.doubleClicked.connect(self._on_detail)
        self.table.urlDropped.connect(self._add_urls)
        self.table.setAlternatingRowColors(True)
        # 支持从浏览器把链接拖进窗口
        self.setAcceptDrops(True)
        self.table.setAcceptDrops(True)
        h = self.table.horizontalHeader()
        # 所有列都用 Interactive —— 用户可以自由拖动调整宽度。
        # ResizeToContents / Fixed / Stretch 模式下表头分隔条都不可拖动。
        # 窗口变宽时最后一列自动补足余量（setStretchLastSection）。
        for col in (COL_NAME, COL_SIZE, COL_PROGRESS, COL_SPEED, COL_STATE, COL_PATH):
            h.setSectionResizeMode(col, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        self.table.setColumnWidth(COL_NAME, 240)
        self.table.setColumnWidth(COL_SIZE, 130)
        self.table.setColumnWidth(COL_PROGRESS, 180)
        self.table.setColumnWidth(COL_SPEED, 130)
        self.table.setColumnWidth(COL_STATE, 100)
        self.table.setColumnWidth(COL_PATH, 320)
        root.addWidget(self.table, 1)

        # 每条连接的进度窗口：显示当前进行中任务的每条下载连接进度与速度
        self.conn_table = QTableWidget(0, 3)
        self.conn_table.setHorizontalHeaderLabels(["连接", "已下载", "速度"])
        self.conn_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hc = self.conn_table.horizontalHeader()
        for col in (0, 1, 2):
            hc.setSectionResizeMode(col, QHeaderView.Interactive)
        hc.setStretchLastSection(True)
        self.conn_table.setColumnWidth(0, 120)
        self.conn_table.setColumnWidth(1, 140)
        self.conn_table.setColumnWidth(2, 140)
        self.conn_table.setAlternatingRowColors(True)
        root.addWidget(self.conn_table, 1)

        # 底部状态栏
        bottom = QHBoxLayout()
        self.status = QLabel("就绪")
        bottom.addWidget(self.status)
        bottom.addStretch(1)
        self.summary = QLabel("")
        bottom.addWidget(self.summary)
        self.btn_ext = QPushButton("浏览器扩展")
        self.btn_ext.setToolTip("查看本地服务地址与访问令牌，用于连接浏览器扩展")
        self.btn_ext.clicked.connect(self._on_extension_info)
        bottom.addWidget(self.btn_ext)
        root.addLayout(bottom)

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.icon, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        act_show = QAction("显示主窗口", self)
        act_show.triggered.connect(self._restore)
        act_pause_all = QAction("全部暂停", self)
        act_pause_all.triggered.connect(lambda: self.manager.pause_all())
        act_resume_all = QAction("全部继续", self)
        act_resume_all.triggered.connect(lambda: self.manager.resume_all())
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self._quit)
        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_pause_all)
        menu.addAction(act_resume_all)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    # ------------------------------------------------------------ 事件

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self._restore()

    def _restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        if self._closing:
            self.manager.shutdown()
            ev.accept()
            return
        # 关闭窗口时最小化到托盘，由用户从托盘真正退出
        ev.ignore()
        self.hide()
        self.tray.showMessage(
            "dman 仍在后台运行",
            "有下载任务在继续。点击托盘图标可重新打开窗口。",
            QSystemTrayIcon.Information,
            3000,
        )

    def _quit(self):
        self._closing = True
        self.manager.shutdown()
        self.tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------ 操作

    def _on_add(self):
        dlg = AddDialog(self, self.out_dir)
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.values()
        if not v["urls"]:
            return
        if not os.path.isdir(v["out_dir"]):
            try:
                os.makedirs(v["out_dir"], exist_ok=True)
            except OSError as e:
                QMessageBox.warning(self, "无法创建目录", str(e))
                return
        self.out_dir = v["out_dir"]
        # 一次只加一条时用指定文件名；多条时只能让服务器定名
        name = v["out_name"] if len(v["urls"]) == 1 else ""
        for u in v["urls"]:
            self.manager.add(
                url=u, out_dir=v["out_dir"], out_name=name,
                connections=v["connections"], rate=v["rate"],
                referer=v["referer"], user_agent=v["user_agent"],
                dynamic=v["dynamic"],
            )
        self._refresh_table()
        if len(v["urls"]) > 1:
            self.tray.showMessage("已添加下载任务", f"共 {len(v['urls'])} 条",
                                  QSystemTrayIcon.Information, 2000)

    def _selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _for_selected(self, fn):
        for row in self._selected_rows():
            item = self.manager.all_tasks()[row] if row < len(self.manager.all_tasks()) else None
            if item:
                fn(item)

    def _on_cancel(self):
        rows = self._selected_rows()
        if not rows:
            return
        for row in rows:
            tasks = self.manager.all_tasks()
            if row < len(tasks):
                self.manager.cancel(tasks[row].task_id)

    def _on_delete(self):
        rows = self._selected_rows()
        if not rows:
            return
        tasks = self.manager.all_tasks()
        if len(rows) == 1 and rows[0] < len(tasks):
            item = tasks[rows[0]]
            if item.state == TaskState.COMPLETED:
                ans = QMessageBox.question(
                    self, "删除任务",
                    f"「{item.display_name}」已下载完成。\n是否同时删除已下载的文件？",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
                if ans == QMessageBox.Cancel:
                    return
                self.manager.remove(item.task_id, delete_file=(ans == QMessageBox.Yes))
                self._refresh_table()
                return
        for row in reversed(rows):
            if row < len(tasks):
                self.manager.remove(tasks[row].task_id)
        self._refresh_table()

    def _on_detail(self):
        rows = self._selected_rows()
        if not rows:
            return
        tasks = self.manager.all_tasks()
        if rows[0] >= len(tasks):
            return
        item = tasks[rows[0]]
        dlg = self._detail_dialogs.get(item.task_id)
        if dlg is None:
            dlg = DetailDialog(item, self)
            self._detail_dialogs[item.task_id] = dlg
            dlg.destroyed.connect(lambda _=None, tid=item.task_id: self._detail_dialogs.pop(tid, None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_extension_info(self):
        dlg = ExtensionInfoDialog(self.server, self.server_error, self)
        dlg.exec()

    def _on_open_folder(self):
        rows = self._selected_rows()
        tasks = self.manager.all_tasks()
        target = None
        if rows and rows[0] < len(tasks):
            item = tasks[rows[0]]
            target = os.path.join(item.out_dir, item.out_name) if item.out_name else item.out_dir
        else:
            target = self.out_dir
        if not os.path.exists(target):
            QMessageBox.information(self, "打开目录", "目标不存在：" + target)
            return
        try:
            if os.path.isfile(target):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
            else:
                os.startfile(os.path.normpath(target))
        except Exception as e:
            QMessageBox.warning(self, "打开目录失败", str(e))

    def _on_concurrent_changed(self, idx):
        self.manager.max_concurrent = self.chk_concurrent.currentData()
        self.manager._pump()

    def _on_context_menu(self, pos):
        rows = self._selected_rows()
        if not rows:
            return
        menu = QMenu(self)
        menu.addAction("开始", lambda: self._for_selected(lambda t: self.manager.start(t.task_id)))
        menu.addAction("暂停", lambda: self._for_selected(lambda t: self.manager.pause(t.task_id)))
        menu.addAction("继续", lambda: self._for_selected(lambda t: self.manager.resume(t.task_id)))
        menu.addSeparator()
        menu.addAction("复制地址", self._on_copy_url)
        menu.addAction("打开目录", self._on_open_folder)
        menu.addAction("查看详情", self._on_detail)
        menu.addSeparator()
        menu.addAction("取消任务", self._on_cancel)
        menu.addAction("删除任务", self._on_delete)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _on_copy_url(self):
        rows = self._selected_rows()
        tasks = self.manager.all_tasks()
        if rows and rows[0] < len(tasks):
            QApplication.clipboard().setText(tasks[rows[0]].url)

    # ------------------------------------------------------------ 拖放

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = []
        for url in event.mimeData().urls():
            text = url.toString()
            if text.startswith("file://"):
                continue
            urls.append(text)
        if not urls:
            return
        event.acceptProposedAction()
        self._add_urls(urls)

    def _add_urls(self, urls: list):
        """把一组网址加进任务列表。"""
        os.makedirs(self.out_dir, exist_ok=True)
        for u in urls:
            self.manager.add(url=u, out_dir=self.out_dir, connections=8)
        self._refresh_table()
        self.tray.showMessage("已添加下载任务", f"共 {len(urls)} 条", QSystemTrayIcon.Information, 2000)

    # ------------------------------------------------------------ 刷新

    def _on_task_update(self, item):
        pass

    def _on_task_finished(self, item):
        pass

    def _schedule_refresh(self, _=None):
        # 后台线程的回调，用信号把刷新挪回界面线程
        if not self._refresh_pending:
            self._refresh_pending = True
            QTimer.singleShot(0, self._do_refresh)

    def _do_refresh(self):
        self._refresh_pending = False
        self._refresh_table()

    def _tick(self):
        self.manager.refresh()
        self._refresh_table()
        self._update_tray()

    def _update_tray(self):
        """把整体进度反映到托盘图标与提示上。"""
        tasks = self.manager.all_tasks()
        if not tasks:
            self.tray.setToolTip(APP_NAME)
            return
        total = sum(t.total for t in tasks if t.total > 0)
        done = sum(t.downloaded for t in tasks)
        active = [t for t in tasks if t.state == TaskState.RUNNING]
        speed = sum(t.speed for t in active)
        if total > 0:
            pct = int(done / total * 100)
            tip = f"{APP_NAME} — 总进度 {pct}%  ({len(active)} 个进行中)"
            if speed > 0:
                tip += f"  {human(speed)}/s"
        else:
            tip = f"{APP_NAME} — {len(active)} 个进行中"
        self.tray.setToolTip(tip)

    def _refresh_table(self):
        tasks = self.manager.all_tasks()
        self.table.setRowCount(len(tasks))
        for row, item in enumerate(tasks):
            self._set_row(row, item)
        # 汇总统计
        running = sum(1 for t in tasks if t.state == TaskState.RUNNING)
        done = sum(1 for t in tasks if t.state == TaskState.COMPLETED)
        total_speed = sum(t.speed for t in tasks if t.state == TaskState.RUNNING)
        self.summary.setText(
            f"任务 {len(tasks)} 个    进行中 {running}    已完成 {done}    总速度 {human(total_speed)}/s"
        )
        self.status.setText("就绪" if not tasks else f"共 {len(tasks)} 个任务")
        self._refresh_conn_table()

    def _refresh_conn_table(self):
        """把每条下载连接的进度与速度反映到下方的连接表格。

        只统计当前进行中任务里正在被下载的段：按 owner（worker_id）分组，
        每条连接的已下载字节数与实测速率。完成后或取消后清空表格。
        """
        tasks = self.manager.all_tasks()
        # 收集所有进行中任务的连接数据
        rows = []
        for item in tasks:
            if item.state != TaskState.RUNNING:
                continue
            core = item._core
            if core is None:
                continue
            # 按 owner 分组统计每条连接的进度
            conn_done: dict[int, int] = {}
            conn_rate: dict[int, float] = {}
            for c in core.chunks:
                if c.owner is None or c.complete:
                    continue
                cid = c.owner
                conn_done[cid] = conn_done.get(cid, 0) + c.done
                # 速率取该连接实测过的最高速率（用于动态重划的基准）
                peak = core._conn_peak.get(cid, 0.0)
                if peak > 0:
                    conn_rate[cid] = peak
            # 按 worker_id 排序，构造表格行
            ids = sorted(conn_done.keys())
            for cid in ids:
                done = conn_done[cid]
                rate = conn_rate.get(cid, 0.0)
                # 该连接负责的段总大小（用于算百分比）
                seg_total = 0
                for c in core.chunks:
                    if c.owner == cid and not c.complete:
                        seg_total += c.size
                pct = done / max(1, seg_total) * 100 if seg_total else 0.0
                rows.append((cid, done, rate, pct))
        self.conn_table.setRowCount(len(rows))
        for row, (cid, done, rate, pct) in enumerate(rows):
            self._set_conn_row(row, cid, done, rate, pct)

    def _set_conn_row(self, row: int, cid: int, done: int, rate: float, pct: float):
        def put(col: int, text: str):
            cell = self.conn_table.item(row, col)
            if cell is None:
                cell = QTableWidgetItem()
                self.conn_table.setItem(row, col, cell)
            if cell.text() != text:
                cell.setText(text)
            return cell

        # 连接编号（从 1 起，便于用户辨认）
        put(0, f"连接 {cid + 1}")
        # 已下载字节数
        put(1, human(done))
        # 速度（实测最高速率）
        speed_text = human(rate) + "/s" if rate > 0 else "—"
        if rate > 0:
            speed_text += f"  ({pct:.1f}%)"
        put(2, speed_text)

    def _set_row(self, row: int, item: TaskItem):
        def put(col: int, text: str):
            cell = self.table.item(row, col)
            if cell is None:
                cell = QTableWidgetItem()
                self.table.setItem(row, col, cell)
            if cell.text() != text:
                cell.setText(text)
            return cell

        put(COL_NAME, item.display_name)
        size_text = human(item.total) if item.total else "—"
        if item.total and item.downloaded and item.total != item.downloaded:
            size_text = f"{human(item.downloaded)} / {size_text}"
        put(COL_SIZE, size_text)

        # 进度列用进度条呈现
        bar = self.table.cellWidget(row, COL_PROGRESS)
        if not isinstance(bar, QProgressBar):
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            bar.setFormat("%p%")
            self.table.setCellWidget(row, COL_PROGRESS, bar)
        bar.setValue(int(item.progress))
        if item.state == TaskState.COMPLETED:
            bar.setStyleSheet("QProgressBar { color: #1a7f37; }")
        elif item.state == TaskState.FAILED:
            bar.setStyleSheet("QProgressBar { color: #b42318; }")
        else:
            bar.setStyleSheet("")

        speed_text = human(item.speed) + "/s" if item.speed > 0 else "—"
        if item.speed > 0 and item.eta > 0:
            speed_text += f"  ({human_time(item.eta)})"
        put(COL_SPEED, speed_text)

        state_text = item.state
        if item.state == TaskState.FAILED and item.error:
            state_text = f"失败：{item.error[:40]}"
        put(COL_STATE, state_text)

        path = os.path.join(item.out_dir, item.out_name) if item.out_name else item.out_dir
        put(COL_PATH, path)


class Bridge(QObject):
    """后台线程 → 界面线程的信号桥。"""
    updated = Signal()
