"""决定性验证：让文件的「后半段区间」走慢速通道。

固定分块时：慢区间所在的分段会拖住整体完成时间。
动态重划时：慢分段被识别后，其尾部剩余区间会被快连接抢走，总时间应显著缩短。

这是本项目核心创新点（动态重划）相对「固定分块」的直接证据。
"""

import os
import re
import subprocess
import sys
import time

PORT = 8881
URL = f"http://127.0.0.1:{PORT}/sample.bin"
OUT = "bench3"
os.makedirs(OUT, exist_ok=True)

# 服务端脚本：按 Range 起止位置决定限速档位
SERVER = r'''
import http.server, os, re, socketserver, time, sys
ROOT = sys.argv[1]; PORT = int(sys.argv[2])
SLOW_FROM = int(sys.argv[3]); SLOW_TO = int(sys.argv[4])
FAST_KBPS = 1024; SLOW_KBPS = 8

class H(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path): return super().send_head()
        try: f = open(path, "rb")
        except OSError: self.send_error(404); return None
        size = os.fstat(f.fileno()).st_size
        rng = self.headers.get("Range")
        ctype = self.guess_type(path)
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                s, e = m.group(1), m.group(2)
                start = int(s) if s else 0
                end = int(e) if e else size - 1
        end = min(end, size - 1)
        length = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        f.seek(start)
        # 若该 Range 与慢速区有交集，则整体走慢速
        slow = not (end < SLOW_FROM or start > SLOW_TO)
        kbps = SLOW_KBPS if slow else FAST_KBPS
        bps = max(1, kbps) * 1024
        return _R(f, length, bps)

class _R:
    def __init__(self, f, remaining, bps):
        self.f=f; self.remaining=remaining; self.bps=bps; self.chunk=max(1024,bps//20)
    def read(self, n=-1):
        if self.remaining <= 0: return b""
        want = self.chunk if n is None or n<0 else min(n,self.chunk)
        want = min(want, self.remaining)
        d = self.f.read(want); self.remaining -= len(d)
        time.sleep(len(d)/self.bps)
        return d
    def close(self): self.f.close()

class S(socketserver.ThreadingTCPServer):
    allow_reuse_address = True; daemon_threads = True

H.__init__ = H.__init__
os.chdir(ROOT)
with S(("127.0.0.1", PORT), H) as httpd:
    httpd.serve_forever()
'''


def clean():
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))


def run(label, extra, timeout=1200):
    clean()
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "dman", URL, "-d", OUT, "-q"] + extra,
        capture_output=True, text=True, timeout=timeout,
    )
    el = time.monotonic() - t0
    ok = "✓" if "✓" in r.stdout else "✗"
    print(f"  {label:<30} {el:7.1f}s  {ok}")
    return el


if len(sys.argv) > 1 and sys.argv[1] == "serve":
    # 独立服务模式：后半段 (50% ~ 100%) 走 8KB/s
    exec(SERVER)
    sys.exit(0)

print("=== 后半段区间慢速（8KB/s），前半段快（1MB/s）===")
fixed = run("dman 8连接 固定分块", ["-c", "8", "--no-dynamic"])
dyn = run("dman 8连接 动态重划", ["-c", "8"])
print("\n结论：")
print(f"  固定分块 {fixed:.1f}s → 动态重划 {dyn:.1f}s   提速 {fixed/dyn:.2f}x")
