"""续传验证：真实中断 → 恢复 → 完整性校验。

用限速制造足够长的下载时间，中途终止进程，然后重启续传。
"""

import hashlib
import os
import subprocess
import sys
import time

URL = "http://127.0.0.1:8877/sample.bin"
ORIG = "testdata/sample.bin"
OUT = "out/sample.bin"


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


orig_md5 = md5(ORIG)
os.makedirs("out", exist_ok=True)
for f in os.listdir("out"):
    os.remove(os.path.join("out", f))

print(f"原文件 md5={orig_md5}\n")

# 限速 3MB/s，80MB 约需 27 秒，中途打断
proc = subprocess.Popen(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "8", "--limit", "3M", "-q"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
time.sleep(8)
proc.terminate()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()
    proc.wait(timeout=5)

part = os.path.getsize(OUT) if os.path.exists(OUT) else 0
state = [f for f in os.listdir("out") if f.endswith(".dman.json")]
print(f"中断后已下载 {part} 字节 ({part/1048576:.1f}MB)")
print(f"状态文件: {state}")
if not state:
    print("✗ 未生成状态文件")
    sys.exit(1)

# 续传
print("\n重启续传...")
r = subprocess.run(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "8", "-q"],
    capture_output=True, text=True, timeout=600,
)
print(r.stdout.strip()[-120:])

final_md5 = md5(OUT)
print(f"\n续传后 md5={final_md5}")
print("完整性: " + ("✓ 与原文件完全一致" if final_md5 == orig_md5 else "✗ 不一致"))
sys.exit(0 if final_md5 == orig_md5 else 1)
