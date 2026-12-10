"""端到端验证打包后的 exe。

思路：用 --test-url 参数启动 exe（隐藏窗口），
让它自动添加任务并下载，验证 exe 内核与网络链路可用。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time

EXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dist", "dman.exe")
OUT = "exe_e2e_out"
URL = "http://127.0.0.1:8877/sample.bin"
REF = "testdata/sample.bin"


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))

    # 通过环境变量给 exe 传参（避免改动 GUI 代码）
    env = dict(os.environ)
    env["DMAN_TEST_URL"] = URL
    env["DMAN_TEST_DIR"] = os.path.abspath(OUT)
    env["DMAN_TEST_EXIT"] = "1"

    print(f"启动 {EXE}")
    proc = subprocess.Popen([EXE], env=env)

    target = os.path.join(OUT, "sample.bin")
    deadline = time.time() + 120
    last_size = -1
    while time.time() < deadline:
        time.sleep(1)
        if os.path.exists(target):
            sz = os.path.getsize(target)
            if sz != last_size:
                print(f"  已下载 {sz/1048576:.1f}MB")
                last_size = sz
        # 状态文件被清理 = 下载完成
        if os.path.exists(target) and not os.path.exists(target + ".dman.json"):
            break

    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.terminate()

    print(f"\n结果：")
    if os.path.exists(target):
        print(f"  文件大小 {os.path.getsize(target)}")
        print(f"  期望大小 {os.path.getsize(REF)}")
        same = md5(target) == md5(REF)
        print(f"  内容校验 {'✓ 一致' if same else '✗ 不一致'}")
        return 0 if same else 1
    print("  ✗ 未生成文件")
    return 1


if __name__ == "__main__":
    sys.exit(main())
