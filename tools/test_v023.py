"""v0.2.3 三项修复的验证：

1. 详情窗口显示实时进度（不再卡在上一次暂停的位置）
2. 主窗口下方新增每条连接进度窗口，显示进行中任务的每条连接进度与速度
3. 状态文件集中存放（不再在下载目录里逐个生成 XXXX.dman.json）
"""

import json
import os
import shutil
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from dman import __version__
from dman.core import get_state_path
from dman.gui.app import _pick_font
from dman.gui.mainwindow import MainWindow
from dman.gui.manager import TaskState

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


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

    OUT = "v023_out"
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)

    # ------------------------------------------------ 1. 版本号载体核对
    print("=== 1. 版本号 0.2.3 ===")
    check("dman.__version__ 为 0.2.3", __version__ == "0.2.3", __version__)
    check("窗口标题含 0.2.3", "0.2.3" in win.windowTitle(), win.windowTitle())
    # 版本文件核对
    with open("dman_version.txt", encoding="utf-8") as f:
        vtxt = f.read()
    check("dman_version.txt 含 0.2.3", "0.2.3" in vtxt)
    # 扩展 manifest 核对
    with open("extension/manifest.json", encoding="utf-8") as f:
        m = json.load(f)
    check("扩展 manifest 版本为 0.2.3", m.get("version") == "0.2.3", m.get("version"))

    # ------------------------------------------------ 2. 详情窗口实时进度
    print("\n=== 2. 详情窗口实时进度 ===")
    out_dir = os.path.join(OUT, "detail")
    os.makedirs(out_dir, exist_ok=True)
    # 用 80MB 大文件 + 任务限速 128KB/s，让下载足够慢（约 640 秒），
    # 便于验证「进行中」的实时状态（本地服务器无限速，任务侧限速生效）
    task = win.manager.add(url="http://127.0.0.1:8877/sample.bin",
                            out_dir=out_dir, connections=4, rate=128 * 1024)
    pump(app, win, 3.0)
    # 打开详情窗口（模拟用户点击「详情」按钮）
    from dman.gui.mainwindow import DetailDialog
    dlg = DetailDialog(task, win)
    dlg.show()
    pump(app, win, 1.5)
    # 详情窗口应显示实时进度，且进度随下载增长
    d1 = task.downloaded
    text1 = dlg.info.toPlainText()
    check("详情窗口显示进度字样", "进度：" in text1)
    check("详情窗口显示速度字样", "速度：" in text1)
    check("详情窗口显示剩余字样", "剩余：" in text1)
    # 暂停后详情窗口仍能读到内核实时数据（不卡住）
    win.manager.pause(task.task_id)
    pump(app, win, 0.5)
    check("暂停后状态为已暂停", task.state == TaskState.PAUSED, task.state)
    # 详情窗口文本里的进度数值应与内核一致（实时读取）
    text2 = dlg.info.toPlainText()
    # 提取进度百分比部分
    import re
    m = re.search(r"进度：.*?\((\d+\.\d+)%", text2)
    check("详情窗口进度百分比与内核一致",
          m is not None and abs(float(m.group(1)) - task._core.downloaded /
           max(1, task._core.total) * 100) < 1.0,
          f"界面 {m.group(1) if m else '无'}%")
    win.manager.resume(task.task_id)
    pump(app, win, 1.0)
    d2 = task.downloaded
    check("恢复后进度继续增长", d2 > d1, f"{d1} → {d2}")
    # 详情窗口应更新（不是卡在暂停位置）
    text3 = dlg.info.toPlainText()
    m2 = re.search(r"进度：.*?\((\d+\.\d+)%", text3)
    check("详情窗口恢复后进度更新",
          m2 is not None and float(m2.group(1)) > (float(m.group(1)) if m else 0),
          f"{m.group(1) if m else '无'}% → {m2.group(1) if m2 else '无'}%")

    # ------------------------------------------------ 3. 每条连接进度窗口
    print("\n=== 3. 每条连接进度窗口 ===")
    # 主窗口下方应有连接表格
    check("存在连接进度表格", win.conn_table is not None)
    check("连接表格列数为 3", win.conn_table.columnCount() == 3)
    check("连接表格表头为 连接/已下载/速度",
          win.conn_table.horizontalHeaderItem(0).text() == "连接" and
          win.conn_table.horizontalHeaderItem(1).text() == "已下载" and
          win.conn_table.horizontalHeaderItem(2).text() == "速度")
    # 进行中任务应显示每条连接的数据（此时任务仍在下载中）
    pump(app, win, 1.0)
    win._refresh_conn_table()
    n = win.conn_table.rowCount()
    check("进行中任务的连接行数 > 0", n > 0, f"行数 {n}")
    # 第一行内容检查
    if n > 0:
        c0 = win.conn_table.item(0, 0)
        c1 = win.conn_table.item(0, 1)
        c2 = win.conn_table.item(0, 2)
        check("连接行含编号", c0 is not None and "连接" in c0.text())
        check("连接行含已下载量", c1 is not None and len(c1.text()) > 0)
        check("连接行含速度", c2 is not None and len(c2.text()) > 0)
        # 速度列显示实测速率与百分比（速率 > 0 时才含百分比）
        check("连接行速度显示速率", c2 is not None and len(c2.text()) > 0)
        check("连接行速度含百分比或速率", "%" in c2.text() or c2.text() != "—")

    # ------------------------------------------------ 4. 状态文件集中存放
    print("\n=== 4. 状态文件集中存放 ===")
    # 状态文件应在运行目录，不在下载目录
    sp = get_state_path()
    # 运行目录 = 项目根目录（dman/__init__.py 所在目录的上一级）
    pkg_dir = os.path.dirname(os.path.abspath(__import__("dman").__file__))
    project_dir = os.path.dirname(pkg_dir)
    check("状态文件路径在运行目录", os.path.normpath(sp) ==
          os.path.normpath(os.path.join(project_dir, ".dman.json")), sp)
    # 下载目录里不应有逐个生成的 .dman.json
    out_files = [f for f in os.listdir(out_dir) if f.endswith(".dman.json")]
    check("下载目录无逐个 .dman.json", len(out_files) == 0, f"{out_files}")
    # 集中文件应存在且含该任务记录（下载进行中，2 秒落盘一次）
    pump(app, win, 2.5)
    check("集中状态文件存在", os.path.exists(sp), sp)
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as f:
            states = json.load(f)
        check("集中文件含任务记录", task.url in states)
        check("集中文件按 url 作键", states.get(task.url) is not None)

    # ------------------------------------------------ 5. CLI 续传验证（集中状态文件）
    print("\n=== 5. CLI 续传验证 ===")
    cli_out = os.path.join(OUT, "cli")
    os.makedirs(cli_out, exist_ok=True)
    import subprocess
    # 先清掉集中状态文件，保证从零开始
    if os.path.exists(sp):
        os.remove(sp)
    # 用限速让下载变慢，便于中途打断
    proc = subprocess.Popen(
        [sys.executable, "-m", "dman", "http://127.0.0.1:8877/small.bin",
         "-d", cli_out, "-c", "4", "--limit", "256K", "-q"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    time.sleep(3.0)
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    # 集中状态文件应存在（不再逐个生成）
    check("中断后集中状态文件存在", os.path.exists(sp), sp)
    # 下载目录里不应有逐个 .dman.json
    cli_files = [f for f in os.listdir(cli_out) if f.endswith(".dman.json")]
    check("CLI 下载目录无逐个 .dman.json", len(cli_files) == 0, f"{cli_files}")
    # 重启续传，应自动从断点继续
    r = subprocess.run(
        [sys.executable, "-m", "dman", "http://127.0.0.1:8877/small.bin",
         "-d", cli_out, "-c", "4", "-q"],
        capture_output=True, text=True, timeout=600,
    )
    check("续传后任务完成", r.returncode == 0, r.stdout.strip()[-120:])
    # 文件完整性：MD5 与原文件一致
    import hashlib
    p = os.path.join(cli_out, "small.bin")
    ref = os.path.join("testdata", "small.bin")
    def md5(x):
        h = hashlib.md5()
        with open(x, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    check("续传后文件内容完整", os.path.exists(p) and md5(p) == md5(ref))
    # 完成后的集中文件应移除该任务记录
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as f:
            states2 = json.load(f)
        check("完成后集中文件移除该任务记录",
          "http://127.0.0.1:8877/small.bin" not in states2)

    win.manager.shutdown()
    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())