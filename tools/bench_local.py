"""受控环境下的提速验证。

场景 1（每连接限速 512KB/s）：单连接只能跑 512KB/s，多连接应线性叠加。
        —— 证明「多连接」本身的价值。

场景 2（前 4 条连接快、其余极慢）：固定分块时慢连接会拖住整体；
        动态重划应把慢段的任务抢给快连接，显著缩短总时间。
        —— 证明「动态重划」的价值，这是本项目的核心创新点。
"""

import os
import subprocess
import sys
import time

URL = "http://127.0.0.1:8878/sample.bin"
OUT = "bench2"
os.makedirs(OUT, exist_ok=True)


def clean():
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))


def run(label, extra, timeout=900):
    clean()
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "dman", URL, "-d", OUT, "-q"] + extra,
        capture_output=True, text=True, timeout=timeout,
    )
    el = time.monotonic() - t0
    ok = "✓" if "✓" in r.stdout else "✗"
    size = 0
    for f in os.listdir(OUT):
        if not f.endswith(".json"):
            size = os.path.getsize(os.path.join(OUT, f))
    print(f"  {label:<34} {el:7.1f}s  {size/1048576:7.1f}MB  {size/1048576/el:7.2f}MB/s {ok}")
    return el


def run_curl():
    clean()
    dest = os.path.join(OUT, "c.bin")
    t0 = time.monotonic()
    subprocess.run(["curl", "-s", "-o", dest, URL], timeout=900)
    el = time.monotonic() - t0
    size = os.path.getsize(dest) if os.path.exists(dest) else 0
    print(f"  {'curl 单连接':<34} {el:7.1f}s  {size/1048576:7.1f}MB  {size/1048576/el:7.2f}MB/s")
    return el


mode = sys.argv[1] if len(sys.argv) > 1 else "per-conn"
print(f"=== 场景: {mode} ===\n")

if mode == "per-conn":
    print("每条连接限速 512KB/s：")
    curl_t = run_curl()
    c1 = run("dman 1连接", ["-c", "1"])
    c8 = run("dman 8连接 固定分块", ["-c", "8", "--no-dynamic"])
    d8 = run("dman 8连接 动态重划", ["-c", "8"])
    c16 = run("dman 16连接 动态重划", ["-c", "16"])
    print("\n相对单连接提速：")
    print(f"  1连接      {curl_t/c1:.2f}x")
    print(f"  8连接固定  {curl_t/c8:.2f}x")
    print(f"  8连接动态  {curl_t/d8:.2f}x")
    print(f"  16连接动态 {curl_t/c16:.2f}x")

elif mode == "slow-tail":
    print("前 4 条连接 512KB/s，其余 16KB/s：")
    curl_t = run_curl()
    fixed = run("dman 8连接 固定分块", ["-c", "8", "--no-dynamic"])
    dyn = run("dman 8连接 动态重划", ["-c", "8"])
    print("\n动态重划相对固定分块：")
    print(f"  提速 {fixed/dyn:.2f}x  （{fixed:.1f}s → {dyn:.1f}s）")
