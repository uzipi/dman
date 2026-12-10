"""单连接下载速度基线测试（用 httpx，与 dman 同一网络栈，保证可比）。"""

import sys
import time

import httpx

URL = sys.argv[1] if len(sys.argv) > 1 else "https://file.drivergenius.com/dg_u11155498_197_4.exe"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

total = 0
t0 = time.monotonic()
last = t0
with httpx.Client(follow_redirects=True, timeout=60, headers={"User-Agent": UA}) as c:
    with c.stream("GET", URL) as r:
        print(f"status={r.status_code} len={r.headers.get('content-length')}")
        for b in r.iter_bytes(65536):
            total += len(b)
            now = time.monotonic()
            if now - last >= 1.0:
                print(f"  {total/1048576:7.1f}MB  {total/1048576/(now-t0):6.2f}MB/s")
                last = now
el = time.monotonic() - t0
print(f"\n单连接完成：{total/1048576:.1f}MB  用时 {el:.1f}s  平均 {total/1048576/el:.2f}MB/s")
