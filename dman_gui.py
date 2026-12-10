"""dman 图形界面启动入口。

打包成 exe 后，双击运行这个文件对应的入口。
"""

import os
import sys

# 打包成 exe 后需要把资源目录加进来
if getattr(sys, "frozen", False):
    base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    sys.path.insert(0, base)

from dman.gui.app import main

if __name__ == "__main__":
    sys.exit(main())
