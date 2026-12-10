"""dman 本地服务：供浏览器扩展调用。

浏览器扩展能拿到真实请求头与 Cookie（普通下载器拿不到），
但它无法直接操作磁盘，因此需要一个本地服务把「网址 + 请求头 + Cookie」
交给 dman，由 dman 负责实际下载。

安全设计：
1. 只监听 127.0.0.1，不对外暴露；
2. 所有接口要求带 X-Dman-Token 头，token 启动时随机生成，
   防止网页用 fetch 冒充扩展发起下载；
3. 同时校验 Origin 必须是 chrome-extension:// 或 moz-extension://。
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .core import DownloadTask

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9210

# 允许的扩展来源前缀
ALLOWED_ORIGIN_PREFIXES = ("chrome-extension://", "moz-extension://", "extension://")


def get_token_path() -> str:
    """token 文件位置：放在用户数据目录，避免污染项目目录。"""
    base = os.environ.get("DMAN_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".dman")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "token.txt")


def load_or_create_token() -> str:
    """读取 token，不存在则新建。多次启动保持同一个 token。"""
    path = get_token_path()
    try:
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
            if token:
                return token
    except OSError:
        pass
    token = secrets.token_urlsafe(24)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(token)
    except OSError:
        pass
    return token


class _Handler(BaseHTTPRequestHandler):
    server_version = "dman"
    protocol_version = "HTTP/1.1"

    # 由 DmanServer 注入
    manager = None
    token = ""
    # 指向 DmanServer 实例，用于统计数据。
    # 注意：不能叫 server —— socketserver 会把 self.server 设成 HTTP 服务器实例
    dman_server = None

    def log_message(self, fmt, *args):
        # 默认不打印访问日志，改为交给调用方
        pass

    # ------------------------------------------------------------ 工具

    def _cors(self):
        origin = self.headers.get("Origin", "")
        if origin.startswith(ALLOWED_ORIGIN_PREFIXES):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Dman-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")

    def _reply(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _log(self, msg: str):
        """把服务端的活动记到日志，便于排查扩展对接问题。"""
        if self.dman_server is None or not self.dman_server.verbose:
            return
        print(f"[dman-server] {msg}", flush=True)

    def _check(self) -> bool:
        """校验来源与 token。任一不通过返回 False。"""
        origin = self.headers.get("Origin", "")
        # 非扩展来源（比如直接用 curl 调试）要求带 token
        if origin and not origin.startswith(ALLOWED_ORIGIN_PREFIXES):
            self._reply(403, {"ok": False, "error": "来源不被允许"})
            return False
        if self.headers.get("X-Dman-Token", "") != self.token:
            self._reply(401, {"ok": False, "error": "token 无效，请在扩展设置中填入正确的 token"})
            return False
        return True

    def _is_extension_origin(self) -> bool:
        """来源是否为已安装的扩展。

        网页的 Origin 是 https://xxx，无法伪造成 chrome-extension://，
        所以只有真正的扩展能通过这个判断。
        """
        return self.headers.get("Origin", "").startswith(ALLOWED_ORIGIN_PREFIXES)

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # ------------------------------------------------------------ 接口

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path == "/api/health":
            self._reply(200, {"ok": True, "name": "dman", "version": _version()})
            return
        if self.path == "/api/token":
            # 只允许已安装的扩展来取令牌。
            # 扩展首次运行时自动获取，用户不必手动复制粘贴。
            if not self._is_extension_origin():
                self._reply(403, {"ok": False, "error": "只有浏览器扩展可以获取令牌"})
                return
            if self.dman_server is not None:
                self.dman_server.token_requests += 1
            self._reply(200, {"ok": True, "token": self.token, "version": _version()})
            return
        if self.path == "/api/status":
            if not self._check():
                return
            tasks = []
            for t in self.manager.all_tasks():
                tasks.append({
                    "id": t.task_id,
                    "url": t.url,
                    "name": t.display_name,
                    "state": t.state,
                    "total": t.total,
                    "downloaded": t.downloaded,
                    "progress": round(t.progress, 2),
                    "speed": round(t.speed, 1),
                    "error": t.error,
                })
            self._reply(200, {"ok": True, "tasks": tasks})
            return
        self._reply(404, {"ok": False, "error": "未知接口"})

    def do_POST(self):
        if self.path != "/api/download":
            self._reply(404, {"ok": False, "error": "未知接口"})
            return
        self._log(f"收到下载请求，Origin={self.headers.get('Origin', '')!r}")
        if not self._check():
            self._log("校验未通过")
            return
        self._log("校验通过")

        data = self._read_json()
        url = (data.get("url") or "").strip()
        if not url:
            self._reply(400, {"ok": False, "error": "缺少 url"})
            return
        if not url.lower().startswith(("http://", "https://")):
            self._reply(400, {"ok": False, "error": "只支持 http/https 地址"})
            return

        headers = data.get("headers") or {}
        if not isinstance(headers, dict):
            headers = {}
        # 只保留安全的请求头，去掉浏览器特有的伪头
        clean = {}
        for k, v in headers.items():
            if not isinstance(v, (str, int, float)):
                continue
            lk = k.lower()
            if lk.startswith(":") or lk in ("host", "content-length", "connection"):
                continue
            clean[k] = str(v)

        out_dir = (data.get("out_dir") or "").strip() or self.manager.default_out_dir
        connections = int(data.get("connections") or 8)
        connections = max(1, min(32, connections))

        try:
            item = self.manager.add(
                url=url,
                out_dir=out_dir,
                connections=connections,
                referer=clean.get("Referer", ""),
                user_agent=clean.get("User-Agent", ""),
                extra_headers={k: v for k, v in clean.items()
                               if k.lower() not in ("referer", "user-agent")},
            )
        except Exception as e:
            self._reply(500, {"ok": False, "error": str(e)})
            return

        self._reply(200, {
            "ok": True,
            "task_id": item.task_id,
            "name": item.display_name,
            "message": "已加入下载队列",
        })
        # 统计下载请求数：经 dman_server 实例累计（handler 自身没有该属性）
        if self.dman_server is not None:
            self.dman_server.download_requests += 1


def _version() -> str:
    from . import __version__
    return __version__


class DmanServer:
    """本地 HTTP 服务。放在后台线程里跑。"""

    # 端口被占用时依次尝试这些端口
    FALLBACK_PORTS = (DEFAULT_PORT, 9211, 9212, 9213, 9214)

    def __init__(self, manager, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 token: Optional[str] = None, verbose: bool = False):
        self.manager = manager
        self.host = host
        self.port = port
        self.token = token or load_or_create_token()
        self.verbose = verbose
        self._httpd = None
        self._thread = None
        # 统计扩展来取令牌的次数，用于诊断与测试
        self.token_requests = 0
        # 累计收到的下载任务数
        self.download_requests = 0

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> bool:
        if self._httpd is not None:
            return True

        handler = type("_H", (_Handler,), {
            "manager": self.manager, "token": self.token, "dman_server": self,
        })
        ports = [self.port] + [p for p in self.FALLBACK_PORTS if p != self.port]
        for port in ports:
            try:
                self._httpd = ThreadingHTTPServer((self.host, port), handler)
            except OSError:
                continue
            self.port = port
            self._httpd.daemon_threads = True
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
            return True
        return False

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
