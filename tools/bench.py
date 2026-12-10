"""速度对比基准：固定分块 vs 动态重划 vs curl 单连接。

这是本项目技术含量的直接证明 —— 检验动态重划在真实网络下是否真的更快。
"""

import os
import subprocess
import sys
import time

URL = sys.argv[1] if len(sys.argv) > 1 else (
    "https://download.microsoft.com/download/2/0/E/20E90413-712F-438C-988E-FDAA79A8AC3D/dotnetfx35.exe"
)
OUT = "bench"
os.makedirs(OUT, exist_ok=True)


def clean():
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))


def run_dman(extra, label):
    clean()
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "dman", URL, "-d", OUT, "-q"] + extra,
        capture_output=True, text=True, timeout=900,
    )
    el = time.monotonic() - t0
    ok = "✓" if "✓" in r.stdout else "✗"
    size = 0
    for f in os.listdir(OUT):
        if not f.endswith(".json"):
            size = os.path.getsize(os.path.join(OUT, f))
    print(f"  {label:<32} {el:7.1f}s  {size/1048576:8.1f}MB  {size/1048576/el:7.2f}MB/s {ok}")
    return el


def run_curl():
    clean()
    dest = os.path.join(OUT, "curl_out.bin")
    t0 = time.monotonic()
    subprocess.run(
        ["curl", "-sL", "-o", dest, URL], timeout=900
    )
    el = time.monotonic() - t0
    size = os.path.getsize(dest) if os.path.exists(dest) else 0
    print(f"  {'curl 单连接':<32} {el:7.1f}s  {size/1048576:8.1f}MB  {size/1048576/el:7.2f}MB/s")
    return el


print(f"测试源: {URL}\n")
print("速度对比：")
curl_t = run_curl()
fixed_t = run_dman(["-c", "8", "--no-dynamic"], "dman 8连接 固定分块")
dyn_t = run_dman(["-c", "8"], "dman 8连接 动态重划")
dyn16_t = run_dman(["-c", "16"], "dman 16连接 动态重划")

print("\n相对 curl 提速倍数：")
print(f"  固定分块   {curl_t/fixed_t:.2f}x")
print(f"  动态重划   {curl_t/dyn_t:.2f}x")
print(f"  16连接动态 {curl_t/dyn16_t:.2f}x")
