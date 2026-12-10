"""生成浏览器扩展所需的 PNG 图标。

复用 dman 应用的图标样式，输出 16/32/48/128 四种尺寸。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(ROOT, "extension", "icons")
SIZES = (16, 32, 48, 128)


def draw(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64.0

    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor("#2f6fed")))
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 13 * s, 13 * s)

    p.setBrush(QBrush(QColor("#ffffff")))
    arrow = [QPointF(32 * s, 12 * s), QPointF(45 * s, 29 * s), QPointF(36.5 * s, 29 * s),
             QPointF(36.5 * s, 41 * s), QPointF(27.5 * s, 41 * s), QPointF(27.5 * s, 29 * s),
             QPointF(19 * s, 29 * s)]
    p.drawPolygon(QPolygonF(arrow))
    p.drawRoundedRect(QRectF(19 * s, 47 * s, 26 * s, 5.5 * s), 2.75 * s, 2.75 * s)
    p.end()
    return pm


def main() -> int:
    app = QApplication(sys.argv)
    os.makedirs(OUTDIR, exist_ok=True)
    for sz in SIZES:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.WriteOnly)
        draw(sz).toImage().save(buf, "PNG")
        buf.close()
        path = os.path.join(OUTDIR, f"icon{sz}.png")
        with open(path, "wb") as f:
            f.write(bytes(ba))
        print(f"  {os.path.basename(path):14} {len(ba)} 字节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
