"""按文件区间限速的测试服务器。

用法：
    python tools/slow_region_server.py <root> <port> <slow_from> <slow_to> <fast_kbps> <slow_kbps>

若请求的 Range 与 [slow_from, slow_to] 有交集，则整个 Range 走慢速档；
否则走快速档。用于验证「动态重划」能否把慢区间的任务抢给快连接。
"""

from __future__ import annotations

import http.server
import os
import re
import socketserver
import sys
import time


class RangeReader:
    def __init__(self, f, remaining, bps):
        self.f = f
        self.remaining = remaining
        self.bps = bps
        self.chunk = max(1024, bps // 20)

    def read(self, n=-1):
        if self.remaining <= 0:
            return b""
        want = self.chunk if n is None or n < 0 else min(n, self.chunk)
        want = min(want, self.remaining)
        d = self.f.read(want)
        self.remaining -= len(d)
        time.sleep(len(d) / self.bps)
        return d

    def close(self):
        self.f.close()


class Handler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    slow_from = 0
    slow_to = 0
    fast_kbps = 1024
    slow_kbps = 8

    def log_message(self, *a):
        pass

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404)
            return None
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
        slow = not (end < self.slow_from or start > self.slow_to)
        kbps = self.slow_kbps if slow else self.fast_kbps
        return RangeReader(f, length, max(1, kbps) * 1024)

    def do_GET(self):
        f = self.send_head()
        if f is None:
            return
        try:
            while True:
                data = f.read(65536)
                if not data:
                    break
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            f.close()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    root, port, sfrom, sto, fkbps, skbps = sys.argv[1:7]
    Handler.slow_from = int(sfrom)
    Handler.slow_to = int(sto)
    Handler.fast_kbps = int(fkbps)
    Handler.slow_kbps = int(skbps)
    os.chdir(os.path.abspath(root))
    with Server(("127.0.0.1", int(port)), Handler) as httpd:
        print(f"slow-region server on {port}: slow [{sfrom},{sto}] {skbps}KB/s, else {fkbps}KB/s", flush=True)
        httpd.serve_forever()
