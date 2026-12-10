"""限速测试服务器：模拟真实 CDN 的两种限制场景。

模式 1（--mode per-conn）：每条连接限速 X。多连接可突破总带宽上限。
模式 2（--mode slow-tail）：前 N 条连接很快，其余连接极慢。
    用于验证「动态重划」能否把慢连接的任务抢给快连接。

另有 --mode flaky：随机返回 502，验证重试与故障隔离。
"""

from __future__ import annotations

import argparse
import http.server
import os
import random
import re
import socketserver
import threading
import time
from collections import Counter

conn_counter = Counter()
counter_lock = threading.Lock()
# 按真实 TCP 连接（客户端端口）追踪，因为 keep-alive 会让多个请求共用一个 socket
socket_ids = {}
socket_lock = threading.Lock()


def socket_id(handler):
    """给每个真实 TCP 连接分配一个稳定 ID。"""
    key = handler.client_address[1]  # 客户端端口，keep-alive 期间不变
    with socket_lock:
        if key not in socket_ids:
            socket_ids[key] = len(socket_ids) + 1
        return socket_ids[key]


class Handler(http.server.SimpleHTTPRequestHandler):
    root = "."
    protocol_version = "HTTP/1.1"
    mode = "per-conn"
    conn_kbps = 512          # 每连接限速 KB/s
    slow_conn_kbps = 16      # 慢连接限速
    slow_after = 4           # 前 N 条连接是快的
    flaky_rate = 0.0         # 502 概率

    def log_message(self, fmt, *args):
        pass

    def _conn_id(self):
        return socket_id(self)

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()

        cid = self._conn_id()

        if self.flaky_rate and random.random() < self.flaky_rate:
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None

        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404)
            return None

        size = os.fstat(f.fileno()).st_size
        rng = self.headers.get("Range")
        ctype = self.guess_type(path)

        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                s, e = m.group(1), m.group(2)
                start = int(s) if s else 0
                end = int(e) if e else size - 1
                if start >= size:
                    f.close()
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                end = min(end, size - 1)
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                f.seek(start)
                if self.mode == "slow-tail" and cid > self.slow_after:
                    return _RateLimited(f, length, self.slow_conn_kbps)
                if self.mode == "per-conn":
                    return _RateLimited(f, length, self.conn_kbps)
                return _RangeReader(f, length)

        f.close()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        f = open(path, "rb")
        if self.mode == "per-conn":
            return _RateLimited(f, size, self.conn_kbps)
        if self.mode == "slow-tail" and cid > self.slow_after:
            return _RateLimited(f, size, self.slow_conn_kbps)
        return _RangeReader(f, size)

    def do_GET(self):
        """自己实现响应体发送。

        SimpleHTTPRequestHandler.copyfile 走 shutil.copyfileobj，
        会绕过我们 read() 包装里的限速与长度限制，所以必须自己写。
        """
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


class _RangeReader:
    def __init__(self, f, length):
        self.f = f
        self.remaining = length

    def read(self, n=-1):
        if self.remaining <= 0:
            return b""
        if n is None or n < 0:
            n = self.remaining
        n = min(n, self.remaining)
        d = self.f.read(n)
        self.remaining -= len(d)
        return d

    def close(self):
        self.f.close()


class _RateLimited(_RangeReader):
    """按 KB/s 限速输出。"""

    def __init__(self, f, length, kbps):
        super().__init__(f, length)
        self.bps = max(1, kbps) * 1024
        self.chunk = max(1024, self.bps // 20)

    def read(self, n=-1):
        if self.remaining <= 0:
            return b""
        want = self.chunk if n is None or n < 0 else min(n, self.chunk)
        want = min(want, self.remaining)
        d = self.f.read(want)
        self.remaining -= len(d)
        time.sleep(len(d) / self.bps)
        return d


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="testdata")
    ap.add_argument("--port", type=int, default=8878)
    ap.add_argument("--mode", default="per-conn", choices=["per-conn", "slow-tail", "flaky"])
    ap.add_argument("--conn-kbps", type=int, default=512)
    ap.add_argument("--slow-kbps", type=int, default=16)
    ap.add_argument("--slow-after", type=int, default=4)
    ap.add_argument("--flaky-rate", type=float, default=0.0)
    args = ap.parse_args()

    Handler.root = os.path.abspath(args.root)
    Handler.mode = args.mode
    Handler.conn_kbps = args.conn_kbps
    Handler.slow_conn_kbps = args.slow_kbps
    Handler.slow_after = args.slow_after
    Handler.flaky_rate = args.flaky_rate
    os.chdir(args.root)

    with Server(("127.0.0.1", args.port), Handler) as httpd:
        print(f"[{args.mode}] http://127.0.0.1:{args.port}  root={Handler.root}", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
