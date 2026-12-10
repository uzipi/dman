"""生成应用图标 dman.ico。

用 PySide6 绘制矢量图形，再用 Pillow 导出多尺寸 ico，
Windows 资源管理器、任务栏、托盘都会用到不同尺寸。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dman.ico")


def draw(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)

    s = size / 64.0

    # 圆角蓝底
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor("#2f6fed")))
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 13 * s, 13 * s)

    # 下载箭头
    p.setBrush(QBrush(QColor("#ffffff")))
    arrow = [QPointF(32 * s, 12 * s), QPointF(45 * s, 29 * s), QPointF(36.5 * s, 29 * s),
             QPointF(36.5 * s, 41 * s), QPointF(27.5 * s, 41 * s), QPointF(27.5 * s, 29 * s),
             QPointF(19 * s, 29 * s)]
    p.drawPolygon(QPolygonF(arrow))

    # 底部横条（进度条意象）
    p.drawRoundedRect(QRectF(19 * s, 47 * s, 26 * s, 5.5 * s), 2.75 * s, 2.75 * s)

    p.end()
    return pm


def main() -> int:
    app = QApplication(sys.argv)

    from PIL import Image
    from PySide6.QtCore import QBuffer, QByteArray

    frames = []
    for sz in (16, 24, 32, 48, 64, 128, 256):
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.WriteOnly)
        draw(sz).toImage().save(buf, "PNG")
        buf.close()
        frames.append(Image.open(__import__("io").BytesIO(bytes(ba))).convert("RGBA"))

    frames[-1].save(OUT, format="ICO", sizes=[(f.width, f.height) for f in frames])
    print(f"已生成 {OUT}")
    print(f"大小 {os.path.getsize(OUT)} 字节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
