"""dman 核心下载内核。

原理实现要点：
1. Range 探测：发 Range: bytes=0-0 请求，看服务器是否返回 206 Partial Content。
2. 分段切分：把文件切成若干字节区间（Chunk），每段由一条连接负责。
3. 偏移写入：目标文件先按总大小预分配；每条连接 seek 到自己区间起点直接写入，
   各段天然就位，无需事后合并。
4. 动态重划：调度器周期性测速，若某段速度显著落后，就把它的尾部未下载区间
   拆出来放回公共池，由空闲的快连接接手。这是相对固定分块的核心差异。
5. 续传：定期把各段进度写成 JSON 状态文件（原子替换），中断后可恢复。
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import httpx

BLOCK = 64 * 1024

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------- 状态文件集中存放
# 原来每个下载任务在下载文件目录里生成一个 XXXX.dman.json，影响文件夹美观度。
# 改为放到 dman 运行时所在目录的统一文件里：用 __file__ 定位运行目录，
# 在该目录下创建一个集中的 .dman.json，所有任务的续传进度都存进去。

_STATE_FILE_NAME = ".dman.json"


def get_state_dir() -> str:
    """状态文件存放目录：dman 运行时所在目录（由 __file__ 定位）。

    若环境变量 DMAN_STATE_DIR 被设置，则用该目录替代。
    """
    base = os.environ.get("DMAN_STATE_DIR")
    if base:
        return base
    # 用 __file__ 定位到 dman 包所在目录的上一级（项目根目录）
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.dirname(pkg_dir)
    os.makedirs(project_dir, exist_ok=True)
    return project_dir


def get_state_path() -> str:
    """集中状态文件路径：运行目录下的 .dman.json。"""
    return os.path.join(get_state_dir(), _STATE_FILE_NAME)


# ---------------------------------------------------------------- 限速令牌桶

class TokenBucket:
    """全局限速器。rate<=0 表示不限速。"""

    def __init__(self, rate: int):
        self.rate = max(0, rate)
        self._tokens = float(self.rate) if self.rate else 0.0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def consume(self, n: int) -> None:
        if not self.rate:
            return
        while True:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(float(self.rate), self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= n:
                    self._tokens -= n
                    return
                deficit = n - self._tokens
                wait = deficit / self.rate
            time.sleep(min(wait, 0.5))


# ---------------------------------------------------------------- 分段模型

class Chunk:
    """文件中的一段字节区间 [start, end]（闭区间）。"""

    __slots__ = ("start", "end", "done", "owner", "rate", "win_bytes", "win_start",
                 "fail_count", "priority", "slow_streak")

    def __init__(self, start: int, end: int):
        self.start = start
        self.end = end
        self.done = 0
        self.owner: Optional[int] = None
        self.rate = 0.0
        self.win_bytes = 0
        self.win_start = time.monotonic()
        self.fail_count = 0
        # 是否为「从慢段抢来的区间」——需要优先交给最快的连接
        self.priority = False
        # 连续多少次测速都偏慢。用于排除「刚起步速率未稳定」造成的误判
        self.slow_streak = 0

    @property
    def size(self) -> int:
        return self.end - self.start + 1

    @property
    def pos(self) -> int:
        """下一字节应写入的绝对偏移。"""
        return self.start + self.done

    @property
    def remaining(self) -> int:
        return self.size - self.done

    @property
    def complete(self) -> bool:
        return self.done >= self.size

    def to_dict(self) -> list:
        return [self.start, self.end, self.done]

    @classmethod
    def from_dict(cls, d: list) -> "Chunk":
        c = cls(d[0], d[1])
        c.done = d[2]
        return c


# ---------------------------------------------------------------- 文件存储

class FileStore:
    """预分配目标文件，提供按绝对偏移写入的能力。

    两个关键点：
    1. Windows 上必须加 O_BINARY，否则文本模式会把 0x0a 转成 0x0d 0x0a，
       导致文件变大且后续字节整体错位。
    2. 不能共用一个 fd 做 seek+write，多个线程的 seek 会互相覆盖，
       造成数据写到错误位置。这里每个线程持有独立句柄。
    """

    _BINARY = getattr(os, "O_BINARY", 0)

    def __init__(self, path: str, size: int):
        self.path = path
        self.size = size
        self._lock = threading.Lock()
        self._fd = os.open(path, os.O_RDWR | os.O_CREAT | self._BINARY, 0o666)
        cur = os.fstat(self._fd).st_size
        if cur != size:
            os.ftruncate(self._fd, size)
        self._local = threading.local()
        self._handles: list[int] = []

    def _handle(self) -> int:
        fd = getattr(self._local, "fd", None)
        if fd is None:
            fd = os.open(self.path, os.O_WRONLY | self._BINARY)
            self._local.fd = fd
            with self._lock:
                self._handles.append(fd)
        return fd

    def write(self, offset: int, data: bytes) -> None:
        fd = self._handle()
        with self._lock:
            os.lseek(fd, offset, os.SEEK_SET)
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                view = view[n:]

    def close(self) -> None:
        for fd in self._handles:
            try:
                os.close(fd)
            except OSError:
                pass
        self._handles = []
        try:
            os.close(self._fd)
        except OSError:
            pass


# ---------------------------------------------------------------- 探测结果

class ProbeError(RuntimeError):
    """探测阶段的错误。

    `retryable=False` 表示这是明确的错误（如 404 不存在、403 无权限），
    重试没有意义，应当立即失败。
    """

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Probe:
    url: str
    final_url: str
    size: int
    supports_range: bool
    etag: str = ""
    last_modified: str = ""
    content_type: str = ""
    filename: str = ""
    status: str = "ok"


def _filename_from_disposition(cd: str) -> str:
    for part in cd.split(";"):
        part = part.strip()
        if part.lower().startswith("filename*="):
            v = part.split("=", 1)[1].strip().strip('"')
            if "''" in v:
                v = v.split("''", 1)[1]
            return v
        if part.lower().startswith("filename="):
            return part.split("=", 1)[1].strip().strip('"')
    return ""


def probe(client: httpx.Client, url: str, headers: dict, timeout: float = 15.0,
          retries: int = 2, log: Optional[Callable[[str], None]] = None) -> Probe:
    """探测文件大小与是否支持 Range。

    网络抖动或 CDN 短暂故障时按指数退避重试，避免整个任务直接失败。
    """
    h = dict(headers)
    h["Range"] = "bytes=0-0"
    last_err = ""
    for attempt in range(retries + 1):
        try:
            return _probe_once(client, url, h, timeout)
        except ProbeError as e:
            if not e.retryable:
                raise
            last_err = str(e)
        except Exception as e:
            last_err = str(e)
        if attempt >= retries:
            break
        wait = min(2 ** attempt, 8)
        if log:
            log(f"[探测重试 {attempt + 1}/{retries}] {last_err}，{wait}s 后重试")
        time.sleep(wait)
    raise RuntimeError(f"探测失败：{last_err}")


def _probe_once(client: httpx.Client, url: str, h: dict, timeout: float) -> Probe:
    with client.stream("GET", url, headers=h, timeout=timeout) as r:
        status = r.status_code
        hdrs = r.headers
        final_url = str(r.url)

        if status == 206:
            cr = hdrs.get("content-range", "")
            size = 0
            if "/" in cr:
                total = cr.rsplit("/", 1)[-1].strip()
                if total.isdigit():
                    size = int(total)
            supports = True
        elif status == 200:
            size = int(hdrs.get("content-length", "0") or 0)
            supports = False
        elif 400 <= status < 500:
            # 客户端错误：文件不存在、无权限等，重试没有意义
            hint = {
                401: "需要身份验证",
                403: "服务器拒绝访问",
                404: "文件不存在",
                410: "文件已被移除",
            }.get(status, "请求被拒绝")
            raise ProbeError(f"HTTP {status}（{hint}）", retryable=False)
        else:
            # 5xx 等服务端错误与限流，可以重试
            raise ProbeError(f"HTTP {status}", retryable=True)

        filename = _filename_from_disposition(hdrs.get("content-disposition", ""))
        if not filename:
            from urllib.parse import unquote, urlparse
            filename = unquote(os.path.basename(urlparse(final_url).path))
        filename = "".join(c for c in filename if c not in '\\/:*?"<>|').strip() or "download"

        return Probe(
            url=url,
            final_url=final_url,
            size=size,
            supports_range=supports,
            etag=hdrs.get("etag", ""),
            last_modified=hdrs.get("last-modified", ""),
            content_type=hdrs.get("content-type", ""),
            filename=filename,
        )


# ---------------------------------------------------------------- 下载任务

class DownloadTask:
    """单个文件的多连接下载任务。"""

    def __init__(
        self,
        url: str,
        out_path: str = "",
        connections: int = 8,
        rate: int = 0,
        dynamic: bool = True,
        headers: Optional[dict] = None,
        chunks_per_conn: int = 3,
        max_retries: int = 5,
        out_dir: str = ".",
        trust_env: bool = True,
        insecure: bool = False,
        rebalance_interval: float = 1.5,
        max_rebalances: int = 8,
        min_rebalance_gain: float = 0.5,
        slow_streak_needed: int = 2,
        on_progress: Optional[Callable[["DownloadTask"], None]] = None,
        log: Optional[Callable[[str], None]] = None,
    ):
        self.url = url
        self.out_path = out_path
        self.out_dir = out_dir
        self.trust_env = trust_env
        self.insecure = insecure
        self.rebalance_interval = max(0.2, rebalance_interval)
        # 动态重划的三个约束，作用是防止「重划得不偿失」：
        # 次数上限、收益门槛、慢速连续次数门槛
        self.max_rebalances = max(0, max_rebalances)
        self.min_rebalance_gain = max(0.0, min_rebalance_gain)
        self.slow_streak_needed = max(1, slow_streak_needed)
        self.connections = max(1, connections)
        self.rate = rate
        self.dynamic = dynamic
        self.headers = dict(headers or {})
        # 很多 CDN 会拦截没有 UA 的请求，默认带上浏览器 UA
        if not any(k.lower() == "user-agent" for k in self.headers):
            self.headers["User-Agent"] = DEFAULT_UA
        self.chunks_per_conn = max(1, chunks_per_conn)
        self.max_retries = max_retries
        self.on_progress = on_progress
        self.log = log or (lambda m: None)

        # 状态文件集中存放：不再在每个下载文件目录里生成 XXXX.dman.json，
        # 改为放到运行目录的统一 .dman.json 里。
        self.state_path = get_state_path()
        self.probe: Optional[Probe] = None
        self.chunks: list[Chunk] = []
        self.downloaded = 0
        self.total = 0
        self.error = ""
        self.done_event = threading.Event()
        # 任务是否已结束（完成或失败）。结束后速度不再计算。
        self.finished = False
        self.stop_flag = threading.Event()
        # 暂停标志：置位表示暂停，clear 表示恢复
        self.pause_flag = threading.Event()
        self.bucket = TokenBucket(rate)
        self.started_at = 0.0
        self._lock = threading.Lock()
        self._free: list[Chunk] = []
        self._store: Optional[FileStore] = None
        self._client: Optional[httpx.Client] = None
        self._clients: dict[int, httpx.Client] = {}
        # 每条连接实测过的最高速率，用作动态重划的基准
        self._conn_peak: dict[int, float] = {}
        # 本次下载已发生的重划次数
        self._rebalance_count = 0

    # ------------------------------------------------------------ 状态持久化
    # 集中存放：不再在每个下载文件目录里生成 XXXX.dman.json，
    # 改为放到运行目录的统一 .dman.json 里，按 url 作键。

    def _save_state(self) -> None:
        if self.probe is None:
            return
        data = {
            "url": self.url,
            "final_url": self.probe.final_url,
            "size": self.total,
            "out_path": self.out_path,
            "supports_range": self.probe.supports_range,
            "etag": self.probe.etag,
            "last_modified": self.probe.last_modified,
            "downloaded": self.downloaded,
            "chunks": [c.to_dict() for c in self.chunks],
        }
        # 集中文件里按 url 作键，多个任务共用同一个文件。
        # 原子替换：临时文件写完再 os.replace，避免写一半被读到。
        existing = self._load_all_states()
        existing[self.url] = data
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(existing, f)
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def _load_all_states(self) -> dict:
        """读取集中状态文件里所有任务的进度。"""
        if not os.path.exists(self.state_path):
            return {}
        try:
            with open(self.state_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _load_state(self) -> bool:
        states = self._load_all_states()
        data = states.get(self.url)
        if data is None:
            return False
        self.total = data.get("size", 0)
        self.chunks = [Chunk.from_dict(c) for c in data.get("chunks", [])]
        self.downloaded = sum(c.done for c in self.chunks)
        return bool(self.chunks)

    # ------------------------------------------------------------ 切分与调度

    def _initial_chunks(self) -> list[Chunk]:
        n = self.connections * self.chunks_per_conn
        n = max(1, min(n, max(1, self.total // (256 * 1024) or 1)))
        size = self.total // n
        chunks = []
        for i in range(n):
            start = i * size
            end = self.total - 1 if i == n - 1 else (i + 1) * size - 1
            chunks.append(Chunk(start, end))
        return chunks

    def _rebalance(self) -> None:
        """动态重划：把慢段的尾部区间拆出来，交给空闲的快连接。

        这是本下载器相对「固定分块」的核心差异点，也是多连接加速的关键机制。

        判定基准用「全局最快速」而非平均值：
        当大部分分段已完成、只剩个别慢段时，平均值会塌缩到慢段自身速度，
        导致永远达不到阈值、永远不触发重划。
        """
        if not self.dynamic:
            return
        with self._lock:
            # 约束一：单次下载的重划总次数上限。
            # 每次重划都要新建 HTTP 请求并握手，开销真实存在。
            # 无限重划会让「动态重划」比「固定分块」还慢。
            if self._rebalance_count >= self.max_rebalances:
                return
            # 约束二：分段数量失控时停止再切，防止列表无限膨胀拖慢完成判定
            max_chunks = max(8, self.connections * self.chunks_per_conn * 4)
            if len(self.chunks) >= max_chunks:
                return
            active = [c for c in self.chunks if c.owner is not None and not c.complete]
            if not active:
                return
            # 基准速度 = 各连接实测过的最高速率中的最大值。
            # 关键：快连接往往已经把活干完退出了，活跃段里可能全是慢段。
            # 若只跟「当前活跃段」比，就永远比不出快慢，重划不会触发。
            # 与最快连接对比，让已空闲的快连接接手慢区间。
            best_rate = max(self._conn_peak.values(), default=0)
            if best_rate <= 0:
                best_rate = max((c.rate for c in self.chunks if c.rate > 0), default=0)
            if best_rate <= 0:
                return
            # 是否有空闲连接可以接手。没有空闲连接，重划出来的段也无人下载，
            # 只会白白增加 HTTP 请求开销，反而更慢。
            idle = sum(1 for c in self.chunks if c.owner is None and not c.complete)
            if idle == 0:
                return
            for c in active:
                # 速率未知（刚起步）的段不参与判定，避免误判
                if c.rate <= 0:
                    continue
                # 约束三：慢段必须「持续」偏慢才动手。
                # 只看瞬时速率会误判——刚起步的段速率还没稳定，
                # 一次重划的开销往往超过收益。
                if c.slow_streak < self.slow_streak_needed:
                    continue
                # 慢于最快连接的 30% 才算「明显拖后腿」
                if c.rate >= best_rate * 0.3:
                    c.slow_streak = 0
                    continue
                if c.remaining <= 512 * 1024:
                    continue
                # 收益核算：重划后这段剩余部分由快连接以 best_rate 下载，
                # 而原连接以 c.rate 下载。两者之差必须明显大于一次新请求的开销。
                stolen_bytes = c.remaining // 2
                if stolen_bytes <= 0:
                    continue
                t_before = stolen_bytes / max(1.0, c.rate)
                t_after = stolen_bytes / max(1.0, best_rate)
                saved = t_before - t_after
                # 一次新 Range 请求 + 握手的估计开销。
                # 门槛太低会让重划得不偿失，实测 1 秒是比较稳的值。
                if saved < self.min_rebalance_gain:
                    continue
                keep = max(256 * 1024, c.remaining // 2)
                new_end = c.pos + keep - 1
                if new_end >= c.end:
                    continue
                stolen = Chunk(new_end + 1, c.end)
                stolen.priority = True
                c.end = new_end
                c.slow_streak = 0
                self.chunks.append(stolen)
                self._free.append(stolen)
                self._rebalance_count += 1
                self.log(
                    f"[重划] 段 [{c.start}-{c.end}] 尾部 {stolen.size // 1024}KB 转出，"
                    f"速度 {c.rate / 1024:.0f}KB/s → 最快 {best_rate / 1024:.0f}KB/s，"
                    f"预计省 {saved:.1f}s"
                )

    def _acquire_chunk(self, worker_id: int) -> Optional[Chunk]:
        """领取下一个要下载的分段。

        优先级：优先把慢段抢来的区间交给「最快的连接」，
        否则重划出来的段可能落到慢连接手里，反而更慢。
        """
        with self._lock:
            if not self._free:
                return None
            # 找出空闲连接里最快的那个；只有它该优先抢慢段
            # 注意：此处已持有 self._lock，不能再调用会取锁的方法
            fastest_idle = -1
            fastest_peak = 0.0
            busy = {c.owner for c in self.chunks if c.owner is not None and not c.complete}
            for cid, peak in self._conn_peak.items():
                if peak > fastest_peak and cid not in busy:
                    fastest_idle, fastest_peak = cid, peak

            # 优先拿「慢段转来的」区间（标记 priority=True），且只给最快连接
            prio = [c for c in self._free if c.priority]
            if prio and fastest_idle == worker_id:
                prio.sort(key=lambda c: c.remaining, reverse=True)
                c = prio[0]
                self._free.remove(c)
                c.priority = False
                c.owner = worker_id
                return c
            if prio and fastest_idle != worker_id:
                # 还不是最快的连接，先让普通的段
                normal = [c for c in self._free if not c.priority]
                if not normal:
                    return None
                normal.sort(key=lambda c: c.remaining, reverse=True)
                c = normal[0]
                self._free.remove(c)
                c.owner = worker_id
                return c

            # 常规领取：优先拿最大的段
            self._free.sort(key=lambda c: c.remaining, reverse=True)
            c = self._free.pop(0)
            c.owner = worker_id
            return c

    def _is_idle(self, worker_id: int) -> bool:
        """该连接当前是否空闲（没有正在下载的段）。调用方需自行保证加锁。"""
        return not any(c.owner == worker_id and not c.complete for c in self.chunks)

    # ------------------------------------------------------------ 单段下载

    def _client_for(self, worker_id: int) -> httpx.Client:
        """每个工作线程持有独立的 HTTP 客户端。

        共用一个 client 时，某个连接被 CDN 判为坏掉（502/超时）会污染整个连接池，
        表现为 WinError 10038（套接字已关闭）。独立 client 可隔离故障。
        """
        c = self._clients.get(worker_id)
        if c is None:
            c = httpx.Client(
                follow_redirects=True,
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
                timeout=httpx.Timeout(30.0, connect=15.0),
                headers=self.headers,
                trust_env=self.trust_env,
                verify=not self.insecure,
            )
            self._clients[worker_id] = c
        return c

    def _reset_client(self, worker_id: int) -> None:
        """丢弃坏掉的连接，让下次重试重新握手。"""
        c = self._clients.pop(worker_id, None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _download_chunk(self, c: Chunk, worker_id: int) -> bool:
        """下载一个分段直到完成。返回 True 表示成功，False 表示应终止。"""
        attempt = 0
        while not c.complete:
            if self.stop_flag.is_set():
                return False
            # 暂停：等待恢复信号。已下好的数据保留，可续传
            while self.pause_flag.is_set() and not self.stop_flag.is_set():
                self.pause_flag.wait(0.2)
            if self.stop_flag.is_set():
                return False
            start = c.pos
            end = c.end
            if start > end:
                return True
            h = dict(self.headers)
            h["Range"] = f"bytes={start}-{end}"
            client = self._client_for(worker_id)
            try:
                with client.stream("GET", self.probe.final_url, headers=h, timeout=30.0) as r:
                    if r.status_code == 200 and start > 0:
                        raise RuntimeError("服务器忽略了 Range 请求，无法续传该段")
                    if r.status_code not in (200, 206):
                        raise RuntimeError(f"HTTP {r.status_code}")
                    for block in r.iter_bytes(BLOCK):
                        if self.stop_flag.is_set():
                            return False
                        # 暂停时也要落盘已收到的数据，但不再继续拉取
                        if self.pause_flag.is_set():
                            break
                        # 段尾可能被调度器截断，超出部分丢弃（数据已转交他人）
                        allow = c.end - c.pos + 1
                        if allow <= 0:
                            break
                        if len(block) > allow:
                            block = block[:allow]
                        self.bucket.consume(len(block))
                        self._store.write(c.pos, block)
                        c.done += len(block)
                        c.win_bytes += len(block)
                        now = time.monotonic()
                        el = now - c.win_start
                        # 速率窗口 0.5 秒：慢段要尽快暴露出低速率，才能被重划
                        if el >= 0.5:
                            c.rate = c.win_bytes / el
                            c.win_bytes = 0
                            c.win_start = now
                            peak = self._conn_peak.get(worker_id, 0.0)
                            if c.rate > peak:
                                self._conn_peak[worker_id] = c.rate
                            # 记录连续偏慢次数：与全局最快速度比，
                            # 连续偏低才算「真的拖后腿」，排除速率尚未稳定的误判
                            with self._lock:
                                best = max(self._conn_peak.values(), default=0)
                                if best > 0 and c.rate < best * 0.3:
                                    c.slow_streak += 1
                                else:
                                    c.slow_streak = 0
                attempt = 0
                c.fail_count = 0
            except Exception as e:
                attempt += 1
                if attempt > self.max_retries:
                    self.error = f"分段 {c.start}-{c.end} 失败：{e}"
                    self.log(self.error)
                    return False
                # 连接类故障：丢弃坏连接，下次重试重新握手
                self._reset_client(worker_id)
                wait = min(2 ** attempt * 0.5, 15)
                self.log(f"[重试 {attempt}/{self.max_retries}] 段 [{c.start}-{c.end}]：{e}，{wait:.1f}s 后重试")
                self.stop_flag.wait(wait)
                c.rate = 0
        return True

    # ------------------------------------------------------------ 工作线程

    def _worker(self, worker_id: int) -> None:
        while not self.stop_flag.is_set():
            c = self._acquire_chunk(worker_id)
            if c is None:
                if self._all_complete():
                    return
                time.sleep(0.05)
                continue
            ok = self._download_chunk(c, worker_id)
            with self._lock:
                c.owner = None
                if not c.complete and not self.stop_flag.is_set():
                    # 该段还剩没下完，退回空闲池让其他 worker 接手
                    c.fail_count += 1
                    if c.fail_count <= 3:
                        self._free.append(c)
            if not ok:
                # 单段失败不拖垮整个任务：若还有其他段在推进，就继续等
                if self.error and self._all_complete():
                    self.stop_flag.set()
                elif not self._any_active():
                    self.stop_flag.set()
                return
            if self._all_complete():
                return

    def _any_active(self) -> bool:
        """判断是否还有分段正在被下载（用于区分「真卡死」和「只是这个段失败」）。"""
        with self._lock:
            return any(c.owner is not None and not c.complete for c in self.chunks)

    def _all_complete(self) -> bool:
        with self._lock:
            return all(c.complete for c in self.chunks)

    # ------------------------------------------------------------ 进度

    def _refresh_downloaded(self) -> None:
        with self._lock:
            self.downloaded = sum(c.done for c in self.chunks)

    @property
    def speed(self) -> float:
        # 任务结束后速度归零。
        # 否则「已下载量 ÷ 总耗时」会随耗时继续累加而一路衰减，
        # 界面上已完成的任务看起来速度还在慢慢往下掉。
        if self.finished:
            return 0.0
        el = max(0.001, time.monotonic() - self.started_at)
        return self.downloaded / el

    @property
    def eta(self) -> float:
        if self.speed <= 0:
            return 0.0
        return max(0.0, (self.total - self.downloaded) / self.speed)

    # ------------------------------------------------------------ 主流程

    def run(self) -> bool:
        limits = httpx.Limits(max_connections=self.connections * 2, max_keepalive_connections=self.connections * 2)
        self._client = httpx.Client(
            follow_redirects=True,
            limits=limits,
            timeout=httpx.Timeout(30.0, connect=15.0),
            headers=self.headers,
            trust_env=self.trust_env,
            verify=not self.insecure,
        )
        try:
            # 先探测，确定服务器侧的真实文件名与大小
            self.probe = probe(self._client, self.url, self.headers, log=self.log)
            if self.probe.size <= 0:
                raise RuntimeError("服务器未返回文件大小，无法分段")

            # 若调用方未指定文件名，用探测结果定名（保证续传时路径一致）
            if not self.out_path:
                self.out_path = os.path.join(self.out_dir, self.probe.filename)
            # 状态文件集中存放：运行目录下的统一 .dman.json。
            # 不再在每个下载文件目录里生成 XXXX.dman.json，影响文件夹美观度。
            # 每个任务用 url 作为键，存入集中文件里。

            resumed = self._load_state()
            if resumed and self.probe.size != self.total:
                self.log("[续传] 服务器文件大小已变化，重新切分")
                self.chunks = self._initial_chunks()
                self.downloaded = 0
                resumed = False
            elif resumed:
                self.log(f"[续传] 恢复 {len(self.chunks)} 段，已完成 {self.downloaded / 1048576:.1f}MB")

            if not resumed:
                self.total = self.probe.size
                self.chunks = self._initial_chunks()
                self.downloaded = 0

            if not self.probe.supports_range:
                self.log("[警告] 服务器不支持 Range，退化为单连接下载")
                self.dynamic = False

            if not self.chunks:
                self.chunks = [Chunk(0, self.total - 1)]

            # 把未完成的分段全部投放到空闲池，供工作线程领取
            with self._lock:
                self._free = [c for c in self.chunks if not c.complete]
                for c in self._free:
                    c.owner = None

            self._store = FileStore(self.out_path, self.total)
            self.started_at = time.monotonic()

            n_workers = min(self.connections, max(1, len(self.chunks)))
            threads = [threading.Thread(target=self._worker, args=(i,), daemon=True) for i in range(n_workers)]
            for t in threads:
                t.start()

            last_save = 0.0
            last_rebalance = 0.0
            while not self.done_event.is_set():
                if self.stop_flag.is_set():
                    break
                self._refresh_downloaded()
                if self.on_progress:
                    self.on_progress(self)
                now = time.monotonic()
                if now - last_save >= 2.0:
                    self._save_state()
                    last_save = now
                # 周期性重划边界：默认每 1 秒评估一次各段速度
                if self.dynamic and now - last_rebalance >= self.rebalance_interval:
                    self._rebalance()
                    last_rebalance = now
                if self._all_complete():
                    break
                time.sleep(0.2)

            for t in threads:
                t.join(timeout=10)

            self._refresh_downloaded()
            self.finished = True
            if self._all_complete() and not self.error:
                self.done_event.set()
                self._save_state()
                self.log(f"[完成] {self.out_path}（{self.total / 1048576:.1f}MB）")
                return True
            self._save_state()
            return False
        except Exception as e:
            self.error = str(e)
            self.finished = True
            self.log(f"[错误] {e}")
            return False
        finally:
            # 无论正常完成、失败还是被取消，速度都不再计算
            self.finished = True
            if self._store:
                self._store.close()
            for cl in self._clients.values():
                try:
                    cl.close()
                except Exception:
                    pass
            self._clients = {}
            if self._client:
                self._client.close()

    def stop(self) -> None:
        """中止下载（保留已下载数据，可续传）。"""
        self.stop_flag.set()
        # 唤醒可能正卡在暂停等待里的线程，让它尽快退出
        self.pause_flag.clear()

    def pause(self) -> None:
        """暂停下载。已下载的数据保留。"""
        self.pause_flag.set()

    def resume(self) -> None:
        """恢复下载。"""
        self.pause_flag.clear()

    @property
    def paused(self) -> bool:
        return self.pause_flag.is_set()
