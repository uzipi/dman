"""dman 命令行界面。

用法示例：
    python -m dman <url>                     # 下载到当前目录
    python -m dman <url> -o out.bin          # 指定输出路径
    python -m dman <url> -c 16               # 16 条连接
    python -m dman <url> -k 5 --limit 2M     # 限速 2MB/s
    python -m dman -i urls.txt               # 批量下载（每行一个 URL）
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from .core import DownloadTask, get_state_path


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def parse_rate(s: str) -> int:
    s = s.strip().lower()
    mult = 1
    if s.endswith("k"):
        mult, s = 1024, s[:-1]
    elif s.endswith("m"):
        mult, s = 1024 * 1024, s[:-1]
    elif s.endswith("g"):
        mult, s = 1024 * 1024 * 1024, s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        raise argparse.ArgumentTypeError(f"无法解析限速值：{s}")


def parse_kb(s: str) -> int:
    s = s.strip().upper()
    mult = 1
    if s.endswith("KB"):
        mult, s = 1024, s[:-2]
    elif s.endswith("MB"):
        mult, s = 1024 * 1024, s[:-2]
    elif s.endswith("GB"):
        mult, s = 1024 * 1024 * 1024, s[:-2]
    try:
        return int(float(s) * mult)
    except ValueError:
        raise argparse.ArgumentTypeError(f"无法解析大小：{s}")


class ProgressPrinter:
    """单行刷新进度条。"""

    def __init__(self, quiet: bool = False):
        self.quiet = quiet
        self.last = 0.0

    def __call__(self, task: DownloadTask) -> None:
        if self.quiet:
            return
        now = time.monotonic()
        if now - self.last < 0.2:
            return
        self.last = now
        total = task.total or 1
        pct = min(100.0, task.downloaded / total * 100)
        bar_w = 28
        filled = int(bar_w * pct / 100)
        bar = "█" * filled + "░" * (bar_w - filled)
        sys.stderr.write(
            f"\r[{bar}] {pct:5.1f}%  {human(task.downloaded)}/{human(task.total)}  "
            f"{human(task.speed)}/s  ETA {int(task.eta)}s"
        )
        sys.stderr.flush()

    def done(self, task: DownloadTask) -> None:
        if self.quiet:
            return
        sys.stderr.write("\r" + " " * 100 + "\r")
        sys.stderr.flush()


def download_one(url: str, args) -> bool:
    headers = {}
    if args.referer:
        headers["Referer"] = args.referer
    if args.user_agent:
        headers["User-Agent"] = args.user_agent

    out_dir = args.output_dir or "."
    os.makedirs(out_dir, exist_ok=True)

    task = DownloadTask(
        url=url,
        # 指定了输出名就用它；没指定则留空，由内核按服务器文件名定名
        out_path=os.path.join(out_dir, args.output) if args.output else "",
        out_dir=out_dir,
        trust_env=not args.no_proxy,
        insecure=args.insecure,
        connections=args.connections,
        rate=args.limit,
        dynamic=not args.no_dynamic,
        headers=headers,
        chunks_per_conn=args.chunks_per_conn,
        on_progress=ProgressPrinter(quiet=args.quiet),
        log=(lambda m: print(m, file=sys.stderr)) if not args.quiet else None,
    )

    printer = task.on_progress
    ok = task.run()
    printer.done(task)

    if ok:
        print(f"✓ {task.out_path}  {human(task.total)}  用时 {time.monotonic() - task.started_at:.1f}s")
        # 状态文件集中存放：不再删除下载目录里的 XXXX.dman.json，
        # 改为从集中文件里移除该任务的记录。
        try:
            states = task._load_all_states()
            states.pop(task.url, None)
            tmp = get_state_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                import json
                json.dump(states, f)
            os.replace(tmp, get_state_path())
        except OSError:
            pass
        return True
    print(f"✗ 失败：{task.error or '未知错误'}")
    return False


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="dman",
        description="基于 HTTP Range 的多连接分段下载器",
    )
    p.add_argument("url", nargs="?", help="下载地址")
    p.add_argument("-i", "--input-file", help="批量下载，文件内每行一个 URL")
    p.add_argument("-o", "--output", help="输出文件名")
    p.add_argument("-d", "--output-dir", help="输出目录")
    p.add_argument("-c", "--connections", type=int, default=8, help="并发连接数（默认 8）")
    p.add_argument("-k", "--chunks-per-conn", type=int, default=3, help="每连接初始分段数（默认 3）")
    p.add_argument("--limit", type=parse_rate, default=0, help="全局限速，如 500K / 2M")
    p.add_argument("--referer", help="Referer 请求头")
    p.add_argument("--user-agent", help="User-Agent 请求头")
    p.add_argument("--no-dynamic", action="store_true", help="禁用动态重划（固定分块，用于对比测试）")
    p.add_argument("--no-proxy", action="store_true", help="忽略系统代理设置，���接连接")
    p.add_argument("--insecure", action="store_true", help="跳过 TLS 证书校验")
    p.add_argument("-q", "--quiet", action="store_true", help="静默模式")
    args = p.parse_args(argv)

    urls = []
    if args.input_file:
        with open(args.input_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    urls.append(line)
    if args.url:
        urls.append(args.url)
    if not urls:
        p.print_help()
        return 2

    results = []
    for i, url in enumerate(urls, 1):
        if len(urls) > 1:
            print(f"\n=== [{i}/{len(urls)}] {url} ===", file=sys.stderr)
        results.append(download_one(url, args))

    ok = sum(1 for r in results if r)
    print(f"\n完成 {ok}/{len(results)} 个任务")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
