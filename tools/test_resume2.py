"""续传验证：真实中断 → 恢复 → 完整性校验。

用限速制造足够长的下载时间，中途终止进程，然后重启续传。
状态文件集中存放：不再在下载目录里生成 XXXX.dman.json，
改为放到运行目录的统一 .dman.json 里。
"""

import hashlib
import os
import subprocess
import sys
import time

URL = "http://127.0.0.1:8888/sample.bin"   # 限速服务器（每连接 200KB/s）
ORIG = "testdata/sample.bin"
OUT = "out/sample.bin"
# 集中状态文件位置：运行目录下的 .dman.json（dman 运行时所在目录）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) or ".")
from dman.core import get_state_path
STATE_FILE = get_state_path()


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
# 清掉集中状态文件，保证从零开始
if os.path.exists(STATE_FILE):
    os.remove(STATE_FILE)

print(f"原文件 md5={orig_md5}\n")

# 用限速服务器（每连接 200KB/s），80MB 约需 20 秒，中途打断
proc = subprocess.Popen(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "4", "--limit", "2M", "-q"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
time.sleep(6)
proc.terminate()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()
    proc.wait(timeout=5)

part = os.path.getsize(OUT) if os.path.exists(OUT) else 0
print(f"中断后已下载 {part} 字节 ({part/1048576:.1f}MB)")

# 检查集中状态文件是否存在（不再逐个生成 .dman.json）
if not os.path.exists(STATE_FILE):
    print("✗ 未生成集中状态文件")
    sys.exit(1)
print(f"集中状态文件存在：{STATE_FILE}")

# 续传
print("\n重启续传...")
r = subprocess.run(
    [sys.executable, "-m", "dman", URL, "-d", "out", "-c", "4", "-q"],
    capture_output=True, text=True, timeout=600,
)
print(r.stdout.strip()[-120:])

final_md5 = md5(OUT)
print(f"\n续传后 md5={final_md5}")
print("完整性: " + ("✓ 与原文件完全一致" if final_md5 == orig_md5 else "✗ 不一致"))
sys.exit(0 if final_md5 == orig_md5 else 1)
