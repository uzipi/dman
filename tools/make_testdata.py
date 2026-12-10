"""生成测试用的样例文件。

用法：
    python tools/make_testdata.py            # 生成到 testdata/
    python tools/make_testdata.py --size 80  # 指定 MB

测试数据不入库，由脚本按需生成，保证仓库干净。
"""

from __future__ import annotations

import argparse
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(ROOT, "testdata")


def make(path: str, size: int, seed: int) -> None:
    random.seed(seed)
    block = bytes(random.getrandbits(8) for _ in range(65536))
    written = 0
    with open(path, "wb") as f:
        while written < size:
            n = min(len(block), size - written)
            f.write(block[:n])
            written += n
    print(f"  {os.path.basename(path):16} {size/1048576:6.1f}MB")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=80, help="主样例文件大小（MB）")
    args = ap.parse_args()

    os.makedirs(OUTDIR, exist_ok=True)
    print(f"生成测试数据到 {OUTDIR}")
    # 主样例：80MB，含换行符与二进制混合，用于暴露文本模式转换类 bug
    make(os.path.join(OUTDIR, "sample.bin"), args.size * 1024 * 1024, seed=20261210)
    # 小样例：8MB，用于快速测试
    make(os.path.join(OUTDIR, "small.bin"), 8 * 1024 * 1024, seed=7)
    return 0


if __name__ == "__main__":
    sys.exit(main())
