"""决定性验证：固定分块 vs 动态重划（慢区间在后半段）。

服务端对文件后半段 [40MB, 80MB] 限速 8KB/s，前半段 1MB/s。
- 固定分块：慢区间所在分段拖住整体
- 动态重划：慢分段被识别后，尾部剩余区间被快连接抢走
"""

import os
import subprocess
import sys
import time

URL = "http://127.0.0.1:8882/small.bin"
OUT = "bench4"
os.makedirs(OUT, exist_ok=True)


def clean():
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))


def run(label, extra, timeout=1800):
    clean()
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "dman", URL, "-d", OUT, "-q"] + extra,
        capture_output=True, text=True, timeout=timeout,
    )
    el = time.monotonic() - t0
    ok = "✓" if "✓" in r.stdout else "✗"
    print(f"  {label:<30} {el:7.1f}s  {ok}", flush=True)
    return el


print("=== 文件后半段限速 8KB/s，前半段 1MB/s ===")
fixed = run("dman 8连接 固定分块", ["-c", "8", "--no-dynamic"])
dyn = run("dman 8连接 动态重划", ["-c", "8"])
print("\n结论：")
print(f"  固定分块 {fixed:.1f}s → 动态重划 {dyn:.1f}s   提速 {fixed/dyn:.2f}x")
