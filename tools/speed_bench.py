"""dman 多连接速度基准测试。

对同一个文件依次用不同连接数下载，报告总耗时与平均速度。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

URL = sys.argv[1] if len(sys.argv) > 1 else "https://file.drivergenius.com/dg_u11155498_197_4.exe"
CONNS = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 else [1, 2, 4, 8, 16]
OUT = "speedbench"
REPEAT = 1


def clean():
    if os.path.isdir(OUT):
        for f in os.listdir(OUT):
            os.remove(os.path.join(OUT, f))
    else:
        os.makedirs(OUT)


def run(conns: int, dynamic: bool):
    clean()
    extra = [] if dynamic else ["--no-dynamic"]
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "dman", URL, "-d", OUT, "-c", str(conns), "-q"] + extra,
        capture_output=True, text=True, timeout=1800,
    )
    el = time.monotonic() - t0
    ok = "✓" in r.stdout
    size = 0
    for f in os.listdir(OUT):
        if not f.endswith(".json"):
            size = os.path.getsize(os.path.join(OUT, f))
    return el, size, ok


def main() -> int:
    print(f"测试源：{URL}\n")
    print(f"{'连接数':<8}{'方式':<10}{'最快':<12}{'平均':<12}{'速度':<12}")
    print("-" * 56)

    results = {}
    for c in CONNS:
        for dynamic in (True, False):
            times = []
            size = 0
            ok = True
            for _ in range(REPEAT):
                el, size, ok = run(c, dynamic)
                times.append(el)
            best = min(times)
            avg = sum(times) / len(times)
            mode = "动态重划" if dynamic else "固定分块"
            speed = size / 1048576 / avg if avg > 0 else 0
            results[(c, dynamic)] = (best, avg, speed, size)
            print(f"{c:<10}{mode:<12}{best:<12.1f}{avg:<12.1f}{speed:<12.2f}MB/s")

    print()
    base = results.get((1, True))
    if base:
        print("相对 1 连接动态重划的提速：")
        for (c, dyn), (best, avg, speed, size) in results.items():
            if c == 1:
                continue
            mode = "动态" if dyn else "固定"
            print(f"  {c:>3} 连接 {mode}: {base[2]/speed:.2f}x")

    return 0


if __name__ == "__main__":
    sys.exit(main())
