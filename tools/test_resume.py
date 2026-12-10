"""续传测试：下载中途杀掉进程，重启后应从断点继续且内容完整。"""

import hashlib
import os
import signal
import subprocess
import sys
import time

OUT = "out/sample.bin"
URL = "http://127.0.0.1:8877/sample.bin"
ORIG = "testdata/sample.bin"


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def size(path):
    return os.path.getsize(path) if os.path.exists(path) else 0


orig_md5 = md5(ORIG)
print(f"原文件 md5={orig_md5} 大小={size(ORIG)}")

os.makedirs("out", exist_ok=True)
for f in os.listdir("out"):
    os.remove(os.path.join("out", f))

# 用限速让下载变慢，便于中途打断
proc = subprocess.Popen(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "4", "--limit", "2M", "-q"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)

time.sleep(2.0)
# 只终止子进程，不能用 CTRL_BREAK（会波及父进程）
proc.terminate()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()
    proc.wait(timeout=5)

part = size(OUT)
print(f"中断后已下载 {part} 字节 ({part/1048576:.1f}MB)")

# 状态文件应存在
state_files = [f for f in os.listdir("out") if f.endswith(".dman.json")]
print(f"状态文件: {state_files}")
if not state_files:
    print("✗ 没有生成状态文件，无法续传")
    sys.exit(1)

# 重新运行，应续传
print("重新运行（应续传）...")
r = subprocess.run(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "4", "-q"],
    capture_output=True, text=True, timeout=300,
)
print(r.stdout.strip()[-200:])

final = size(OUT)
final_md5 = md5(OUT) if final else ""
print(f"\n续传后 大小={final} md5={final_md5}")
print(f"完整性: {'✓ 一致' if final_md5 == orig_md5 else '✗ 不一致'}")
sys.exit(0 if final_md5 == orig_md5 else 1)
