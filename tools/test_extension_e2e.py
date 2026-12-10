"""浏览器扩展端到端验证。

流程：
1. 启动 dman 本地服务；
2. 用 Edge 加载扩展，打开测试页；
3. 通过 CDP 检查「用 dman 下载」按钮是否正确注入；
4. 点击按钮，验证下载任务真的提交到了 dman；
5. 验证下载的文件内容正确。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_DIR = os.path.join(ROOT, "extension")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
# 测试页用 HTTP 提供：Chromium 默认不对 file:// 页面注入扩展脚本
PAGE = "http://127.0.0.1:8899/ext_test_page.html"
CDP_PORT = 9333
DMAN_PORT = 9210

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


class CDP:
    """极简 Chrome DevTools Protocol 客户端。"""

    def __init__(self, ws):
        self.ws = ws
        self._id = 0

    async def send(self, method, params=None, session_id=None):
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        await self.ws.send(json.dumps(msg))
        # 等对应 id 的响应
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=30)
            data = json.loads(raw)
            if data.get("id") == self._id:
                if "error" in data:
                    raise RuntimeError(data["error"])
                return data.get("result", {})

    async def eval(self, expr, session_id=None):
        r = await self.send("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True,
        }, session_id)
        return r.get("result", {}).get("value")


async def wait_for_target(ws_url, timeout=60):
    """等浏览器调试端口就绪。Edge 启动较慢，需要耐心重试。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"{ws_url}/json/version", timeout=5) as r:
                data = json.load(r)
            if data.get("webSocketDebuggerUrl"):
                return {"webSocketDebuggerUrl": data["webSocketDebuggerUrl"]}
        except Exception:
            pass
        await asyncio.sleep(1)
    return None


async def main() -> int:
    sys.path.insert(0, ROOT)
    from dman.gui.manager import TaskManager
    from dman.server import DmanServer

    # 1) 启动本地服务
    mgr = TaskManager()
    out_dir = os.path.abspath("ext_e2e_out")
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    mgr.default_out_dir = out_dir
    srv = DmanServer(mgr, port=DMAN_PORT, verbose=True)
    if not srv.start():
        print("dman 本地服务启动失败")
        return 1
    print(f"dman 服务: {srv.url}\n")

    # 2) 启动带扩展的 Edge
    profile = tempfile.mkdtemp(prefix="dman_edge_")
    proc = subprocess.Popen([
        EDGE,
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={profile}",
        f"--disable-extensions-except={EXT_DIR}",
        f"--load-extension={EXT_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeSidebarV2",
        PAGE,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    ws_base = f"http://127.0.0.1:{CDP_PORT}"
    try:
        target = await wait_for_target(ws_base)
        if not target:
            print("未能连上 Edge 调试端口")
            return 1

        # 连接浏览器级 websocket，再 attach 到页面
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=20 * 1024 * 1024) as ws:
            cdp = CDP(ws)
            # 显式新建一个测试页 target，避免拿到已有的空白页
            created = await cdp.send("Target.createTarget", {"url": PAGE})
            page_tid = created.get("targetId")
            if not page_tid:
                print("创建页面 target 失败")
                return 1

            att = await cdp.send("Target.attachToTarget", {"targetId": page_tid, "flatten": True})
            sid = att["sessionId"]

            await cdp.send("Runtime.enable", {}, sid)
            await cdp.send("Page.enable", {}, sid)
            # 等待 content script 注入
            await asyncio.sleep(3)

            print("=== 0. 扩展加载诊断 ===")
            # 列出所有 target，看扩展的 service worker 是否起来了
            r = await cdp.send("Target.getTargets")
            targets = r.get("targetInfos", [])
            ext_targets = [t for t in targets if "extension" in (t.get("url") or "")
                           or t.get("type") == "service_worker"]
            check("扩展已加载（存在扩展 target）", len(ext_targets) > 0,
                  f"{len(targets)} 个 target，扩展相关 {len(ext_targets)} 个")
            for t in ext_targets[:3]:
                print(f"      - {t.get('type')}: {t.get('url', '')[:90]}")

            # 检查页面 URL —— content script 只在匹配的页面注入
            page_url = await cdp.eval("location.href", sid)
            check("测试页已加载", page_url.startswith("http"), str(page_url)[:80])
            print(f"      页面: {str(page_url)[:100]}")

            # 从 content script 拿到扩展自己的 ID
            ext_id = await cdp.eval(
                "document.documentElement.getAttribute('data-dman-ext-id')||''", sid)
            print(f"      本扩展 ID: {ext_id}")
            check("能取到扩展 ID", bool(ext_id), str(ext_id)[:40])

            own_sw = None
            own_sid = None
            # MV3 的 service worker 不会主动出现在 targets 里，
            # 必须先发消息唤醒它，再去找。
            if ext_id:
                await cdp.eval(
                    "chrome.runtime.sendMessage({type:'dman:ensure-token'})"
                    ".catch(()=>{})", sid)
                await asyncio.sleep(3)

            r3 = await cdp.send("Target.getTargets")
            for t in r3.get("targetInfos", []):
                if t.get("type") == "service_worker" and ext_id and ext_id in (t.get("url") or ""):
                    own_sw = t
                    break
            if own_sw:
                a = await cdp.send("Target.attachToTarget",
                                   {"targetId": own_sw["targetId"], "flatten": True})
                own_sid = a["sessionId"]
                await cdp.send("Runtime.enable", {}, own_sid)
                print(f"      找到本扩展 SW: {own_sw.get('url')}")
            check("定位到本扩展的 service worker", own_sw is not None,
                  f"候选 {len(ext_targets)} 个")

            if own_sw:
                # 扩展会自动来取令牌，服务端会记到请求次数
                for _ in range(20):
                    if srv.token_requests > 0:
                        break
                    await asyncio.sleep(0.5)
                check("扩展自动向 dman 取令牌", srv.token_requests > 0,
                      f"服务端收到 {srv.token_requests} 次令牌请求")

            print("=== 1. 按钮注入 ===")
            marker = await cdp.eval(
                "document.documentElement.getAttribute('data-dman-ext')", sid)
            check("content script 已执行", marker == "loaded", f"marker={marker}")
            count = await cdp.eval(
                "document.querySelectorAll('.dman-ext-btn').length", sid)
            check("页面出现下载按钮", count and count > 0, f"{count} 个")

            # 只有可下载链接应被注入，普通链接不应有
            plain_has = await cdp.eval(
                "!!document.getElementById('lnk5').parentElement.querySelector('.dman-ext-btn')", sid)
            check("普通链接未被注入", not plain_has)

            forced_has = await cdp.eval(
                "!!document.getElementById('lnk6').parentElement.querySelector('.dman-ext-btn')", sid)
            check("带 download 属性的链接已注入", bool(forced_has))

            print("\n=== 2. 点击按钮提交任务 ===")
            # 先让服务记录一下当前任务数
            before = len(mgr.all_tasks())
            # 点击 sample.zip 那个按钮
            await cdp.eval(
                "(function(){var a=document.getElementById('lnk1');"
                "var b=a.parentElement.querySelector('.dman-ext-btn');"
                "if(b){b.click();return 'clicked';}return 'no-btn';})()", sid)

            for _ in range(60):
                await asyncio.sleep(0.1)
                if len(mgr.all_tasks()) > before:
                    break
            check("点击后 dman 收到任务", len(mgr.all_tasks()) > before,
                  f"{before} → {len(mgr.all_tasks())}")

            if mgr.all_tasks():
                t = mgr.all_tasks()[-1]
                check("任务 URL 正确", t.url.endswith("sample.zip"), t.url)
                check("任务保存目录正确", t.out_dir == out_dir, t.out_dir)

            print("\n=== 3. 下载完成与内容校验 ===")
            for _ in range(300):
                await asyncio.sleep(0.1)
                mgr.refresh()
                if mgr.all_tasks() and mgr.all_tasks()[-1].state == "已完成":
                    break
            if mgr.all_tasks():
                t = mgr.all_tasks()[-1]
                check("任务已完成", t.state == "已完成", t.state)
                if t.out_name:
                    p = os.path.join(out_dir, t.out_name)
                    check("文件已生成", os.path.exists(p), p)
                    if os.path.exists(p):
                        import hashlib
                        def md5(fp):
                            h = hashlib.md5()
                            with open(fp, "rb") as f:
                                for b in iter(lambda: f.read(1 << 20), b""):
                                    h.update(b)
                            return h.hexdigest()
                        # sample.zip 指向 small.bin 内容（测试服务器按名字找文件）
                        ref = md5("testdata/small.bin")
                        got = md5(p)
                        check("内容与源文件一致", got == ref, got)

            print("\n=== 4. 一键抓取本页资源 ===")
            before2 = len(mgr.all_tasks())
            if own_sw:
                sw_sid = own_sid
                # executeScript 需要标签页 ID（tabId），不是 CDP 的 targetId。
                # 在扩展上下文里用 chrome.tabs.query 拿。
                tab_id = await cdp.eval(
                    "(async()=>{try{const ts=await chrome.tabs.query({});"
                    "const hit=ts.find(t=>t.url&&t.url.includes('ext_test_page'));"
                    "return hit?hit.id:-1;}catch(e){return 'err:'+e.message}})()", sw_sid)
                check("能取到标签页 ID", isinstance(tab_id, int) and tab_id >= 0, f"tabId={tab_id}")

                # 先单独验证「注入页面收集资源」这一步
                res = await cdp.eval(
                    "(async()=>{try{const r=await chrome.scripting.executeScript("
                    "{target:{tabId:" + str(tab_id) + "},func:()=>{"
                    "return Array.from(document.querySelectorAll('a[href]')).map(a=>a.href);"
                    "}});return r&&r[0]&&r[0].result?r[0].result.length:-1;}"
                    "catch(e){return 'err:'+e.message}})()", sw_sid)
                check("扩展能注入页面脚本收集链接", isinstance(res, int) and res > 0, f"收集 {res} 个")

                # 触发完整抓取。扩展自己的 sendMessage 不会回到自己的监听器，
                # 所以直接调挂到 globalThis 上的函数
                await cdp.eval(
                    "(async()=>{try{const ts=await chrome.tabs.query({});"
                    "const tab=ts.find(t=>t.url&&t.url.includes('ext_test_page'));"
                    "if(!tab)return 'no-tab';"
                    "await globalThis.dmanGrab(tab);"
                    "return 'ok';}catch(e){return 'err:'+e.message}})()", sw_sid)
                for _ in range(100):
                    await asyncio.sleep(0.15)
                    mgr.refresh()
                    if len(mgr.all_tasks()) > before2 + 1:
                        break
                got = len(mgr.all_tasks()) - before2
                check("抓取到多个资源", got >= 3, f"提交了 {got} 个任务")
                if got:
                    urls = [t.url for t in mgr.all_tasks()[before2:]]
                    has_zip = any(".zip" in u for u in urls)
                    has_exe = any(".exe" in u for u in urls)
                    check("抓取包含 zip 资源", has_zip, str(urls[:3]))
                    check("抓取包含 exe 资源", has_exe, str(urls[:3]))

            print("\n=== 5. 请求头捕获（Cookie 透传）===")
            sw_sid = own_sid
            # 确认监听器已注册（SW 唤醒后 init() 会跑）
            for _ in range(20):
                cap_active = await cdp.eval(
                    "globalThis.dmanCaptureActive === true", sw_sid)
                if cap_active:
                    break
                await asyncio.sleep(0.5)
            cap_err = await cdp.eval("globalThis.dmanCaptureError || ''", sw_sid)
            print(f"      监听器注册状态: {cap_active}  错误: {str(cap_err)[:120]}")
            check("请求头监听器已注册", cap_active is True, str(cap_err)[:80])

            # 让页面带 Cookie 发一个请求，扩展的 webRequest 监听会捕获到
            await cdp.eval(
                "fetch('http://127.0.0.1:8877/small.bin',{"
                "credentials:'include',"
                "headers:{'X-Dman-Test':'probe'}"
                "}).catch(()=>{})", sid)
            await asyncio.sleep(2)

            # 用 cookies API 写一个测试 Cookie，验证能否读出来
            ck = await cdp.eval(
                "(async()=>{try{await chrome.cookies.set({"
                "url:'http://127.0.0.1:8877/',name:'dman_test',value:'cookie123'});"
                "const cs=await chrome.cookies.getAll({url:'http://127.0.0.1:8877/'});"
                "return cs.map(c=>c.name+'='+c.value).join(';');}"
                "catch(e){return 'err:'+e.message}})()", sw_sid)
            print(f"      cookies API 读到: {str(ck)[:80]}")
            check("cookies API 可读写", ck and "dman_test=cookie123" in str(ck), str(ck)[:50])

            # 扩展捕获后，用 pickHeaders 取出来
            captured = await cdp.eval(
                "(async()=>{try{const h=await globalThis.dmanCollectHeaders("
                "'http://127.0.0.1:8877/small.bin');"
                "return Object.keys(h).join(',');}catch(e){return 'err:'+e.message}})()", sw_sid)
            settings = await cdp.eval(
                "JSON.stringify(globalThis.dmanSettings())", sw_sid)
            print(f"      扩展捕获到的头: {captured}")
            print(f"      当前设置: {str(settings)[:150]}")
            check("扩展捕获到请求头", captured and "err:" not in str(captured) and str(captured) != "",
                  str(captured)[:60])

            # 提交一个带 Cookie 的任务，确认头能透传到内核
            before3 = len(mgr.all_tasks())
            # 诊断：从页面上下文发消息给扩展。
            # 注意：页面主世界没有 chrome API，必须通过 content script 转发。
            # 这里改用点击按钮的路径来验证（content script 在隔离世界，能用 chrome.runtime）
            diag = await cdp.eval(
                "(function(){return 'main-world-has-chrome:'+(typeof chrome!=='undefined'&&!!chrome.runtime)})()",
                sid)
            print(f"      页面主世界 chrome.runtime: {diag}")

            # 用 SW 会话直接读 storage 里的令牌
            tok = await cdp.eval(
                "(async()=>{try{const s=await chrome.storage.local.get('token');"
                "return s.token?s.token.slice(0,10):'no-token';}catch(e){return 'err:'+e.message}})()",
                sw_sid)
            print(f"      SW 内存储的令牌: {tok}")
            print(f"      本次服务令牌: {srv.token[:10]}")
            check("扩展里存的令牌与本地服务一致", tok == srv.token[:10], f"{tok}")
            await cdp.eval(
                    "(async()=>{try{const h=await globalThis.dmanCollectHeaders("
                    "'http://127.0.0.1:8877/small.bin');"
                    "const r=await fetch('http://127.0.0.1:" + str(DMAN_PORT) + "/api/download',{method:'POST',"
                    "headers:{'Content-Type':'application/json','X-Dman-Token':"
                    "(await chrome.storage.local.get('token')).token},"
                    "body:JSON.stringify({url:'http://127.0.0.1:8877/small.bin',headers:h})});"
                    "return (await r.json()).ok?'ok':'fail';}catch(e){return 'err:'+e.message}})()",
                    sw_sid)
            for _ in range(40):
                await asyncio.sleep(0.1)
                mgr.refresh()
                if len(mgr.all_tasks()) > before3:
                    break
            check("带请求头的任务已提交", len(mgr.all_tasks()) > before3)
            if len(mgr.all_tasks()) > before3:
                t = mgr.all_tasks()[-1]
                core = t._core
                hdrs = core.headers if core else {}
                check("请求头透传到内核", bool(hdrs), str(list(hdrs.keys()))[:80])
                check("含 User-Agent", "User-Agent" in hdrs, str(hdrs.get("User-Agent"))[:50])

            code = await cdp.eval("1", sid)
            check("CDP 会话保持正常", code == 1)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
        srv.stop()
        mgr.shutdown()

    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
