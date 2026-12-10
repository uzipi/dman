"""本地服务接口验证。

覆盖：健康检查、token 校验、下载任务提交、请求头透传、状态查询。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dman.gui.manager import TaskManager
from dman.server import DmanServer

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def req(url, method="GET", body=None, token=None, origin=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("X-Dman-Token", token)
    if origin:
        r.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main() -> int:
    mgr = TaskManager()
    srv = DmanServer(mgr, port=9311)
    if not srv.start():
        print("服务启动失败")
        return 1
    base = srv.url
    token = srv.token
    print(f"服务地址 {base}\n")

    print("=== 1. 健康检查（无需 token）===")
    code, d = req(f"{base}/api/health")
    check("健康检查返回 200", code == 200, f"HTTP {code}")
    check("返回版本号", d.get("version") == "0.2.3", d.get("version"))

    print("\n=== 2. token 校验 ===")
    code, d = req(f"{base}/api/status")
    check("无 token 被拒绝", code == 401, f"HTTP {code}")
    code, d = req(f"{base}/api/status", token="wrong-token")
    check("错误 token 被拒绝", code == 401, f"HTTP {code}")

    print("\n=== 3. Origin 校验 ===")
    code, d = req(f"{base}/api/status", token=token, origin="https://evil.example.com")
    check("网页来源被拒绝", code == 403, f"HTTP {code}")
    code, d = req(f"{base}/api/status", token=token, origin="chrome-extension://abcdefgh")
    check("扩展来源被允许", code == 200, f"HTTP {code}")

    print("\n=== 4. 提交下载任务 ===")
    out_dir = os.path.abspath("srv_test_out")
    os.makedirs(out_dir, exist_ok=True)
    code, d = req(f"{base}/api/download", method="POST", token=token,
                  origin="chrome-extension://abcdefgh",
                  body={
                      "url": "http://127.0.0.1:8877/small.bin",
                      "headers": {
                          "Cookie": "session=abc123",
                          "Referer": "https://example.com/page",
                          "User-Agent": "TestUA/1.0",
                          "Host": "should-be-dropped",
                          "Content-Length": "999",
                      },
                      "out_dir": out_dir,
                  })
    check("提交成功", code == 200 and d.get("ok"), f"HTTP {code} {d}")
    task_id = d.get("task_id")

    print("\n=== 5. 请求头透传验证 ===")
    for _ in range(120):
        mgr.refresh()
        items = mgr.all_tasks()
        if items:
            core = items[0]._core
            if core is not None and core.headers:
                break
        time.sleep(0.05)
    items = mgr.all_tasks()
    if items and items[0]._core:
        h = items[0]._core.headers
        check("Cookie 已透传", h.get("Cookie") == "session=abc123", str(h.get("Cookie")))
        check("Referer 已透传", h.get("Referer") == "https://example.com/page", str(h.get("Referer")))
        check("User-Agent 已透传", h.get("User-Agent") == "TestUA/1.0", str(h.get("User-Agent")))
        check("Host 头已剔除", "Host" not in h, str(list(h.keys())))
        check("Content-Length 已剔除", "Content-Length" not in h, str(list(h.keys())))
    else:
        check("能取到请求头", False, "任务未启动")

    print("\n=== 6. 等待下载完成并校验 ===")
    for _ in range(200):
        mgr.refresh()
        items = mgr.all_tasks()
        if items and items[0].state == "已完成":
            break
        time.sleep(0.05)
    items = mgr.all_tasks()
    if items:
        check("任务已完成", items[0].state == "已完成", items[0].state)
        p = os.path.join(out_dir, items[0].out_name)
        check("文件已生成", os.path.exists(p), p)
        if os.path.exists(p):
            import hashlib
            h = hashlib.md5()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            ref = hashlib.md5()
            with open("testdata/small.bin", "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    ref.update(b)
            check("内容一致", h.hexdigest() == ref.hexdigest(), h.hexdigest())

    print("\n=== 7. 状态查询 ===")
    code, d = req(f"{base}/api/status", token=token, origin="chrome-extension://abcdefgh")
    check("状态接口可用", code == 200 and d.get("ok"), f"HTTP {code}")
    check("返回任务列表", isinstance(d.get("tasks"), list) and len(d["tasks"]) >= 1,
          f"{len(d.get('tasks', []))} 个任务")
    if d.get("tasks"):
        t = d["tasks"][0]
        check("任务含进度字段", "progress" in t, str(list(t.keys())))
        check("已完成任务速度为 0", t["state"] == "已完成" and t["speed"] == 0,
              f"state={t['state']} speed={t['speed']}")

    print("\n=== 8. 参数校验 ===")
    code, d = req(f"{base}/api/download", method="POST", token=token,
                  origin="chrome-extension://abcdefgh", body={})
    check("缺 url 被拒绝", code == 400, f"HTTP {code}")
    code, d = req(f"{base}/api/download", method="POST", token=token,
                  origin="chrome-extension://abcdefgh", body={"url": "file:///etc/passwd"})
    check("非 http 协议被拒绝", code == 400, f"HTTP {code}")
    code, d = req(f"{base}/api/nonexistent", method="POST", token=token,
                  origin="chrome-extension://abcdefgh", body={})
    check("未知接口返回 404", code == 404, f"HTTP {code}")

    srv.stop()
    mgr.shutdown()
    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
