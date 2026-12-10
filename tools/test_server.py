"""本地测试服务器：支持 Range 的静态文件服务，用于离线验证下载器内核。

用法：
    python tools/test_server.py --root T:\\testdata --port 8000
"""

from __future__ import annotations

import argparse
import http.server
import os
import re
import socketserver
import threading
import time


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    root = "."
    # 必须用 HTTP/1.1，否则连接会被服务端关闭，客户端复用连接时两个响应会串流
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None

        size = os.fstat(f.fileno()).st_size
        rng = self.headers.get("Range")
        ctype = self.guess_type(path)

        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                s, e = m.group(1), m.group(2)
                if s == "" and e == "":
                    f.close()
                    self.send_error(416, "Invalid Range")
                    return None
                start = int(s) if s else 0
                end = int(e) if e else size - 1
                if start >= size:
                    f.close()
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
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
                return _RangeReader(f, length)
        f.close()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        f = open(path, "rb")
        return f

    def end_headers(self):
        if not self.headers.get("Range"):
            self.send_header("Accept-Ranges", "bytes")
        super().end_headers()


class _RangeReader:
    """只暴露指定长度的文件包装，让 copyfile 正确终止。"""

    def __init__(self, f, length):
        self.f = f
        self.remaining = length

    def read(self, n=-1):
        if self.remaining <= 0:
            return b""
        if n is None or n < 0:
            n = self.remaining
        n = min(n, self.remaining)
        data = self.f.read(n)
        self.remaining -= len(data)
        return data

    def close(self):
        self.f.close()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    RangeHandler.root = os.path.abspath(args.root)
    os.chdir(args.root)

    with Server(("127.0.0.1", args.port), RangeHandler) as httpd:
        print(f"测试服务器运行于 http://127.0.0.1:{args.port}  根目录 {RangeHandler.root}")
        print(f"按 Ctrl+C 停止")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n已停止")


if __name__ == "__main__":
    main()
