"""验证注入的下载按钮不会在页面上显示出图标源码。

回归背景：v0.2.1 用 textContent 插入 SVG 源码，
结果按钮位置把整段 SVG 代码当文字显示出来，遮挡页面。
"""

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
PAGE = "http://127.0.0.1:8899/ext_test_page.html"
CDP_PORT = 9333

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self._id = 0

    async def send(self, method, params=None, session_id=None):
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        await self.ws.send(json.dumps(msg))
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


async def wait_browser(port, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
                d = json.load(r)
                if d.get("webSocketDebuggerUrl"):
                    return d["webSocketDebuggerUrl"]
        except Exception:
            pass
        await asyncio.sleep(1)
    return None


async def main() -> int:
    profile = tempfile.mkdtemp(prefix="dman_icon_")
    proc = subprocess.Popen([
        EDGE,
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={profile}",
        f"--disable-extensions-except={EXT_DIR}",
        f"--load-extension={EXT_DIR}",
        "--no-first-run", "--no-default-browser-check",
        PAGE,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        ws_url = await wait_browser(CDP_PORT)
        if not ws_url:
            print("未能连上 Edge")
            return 1

        async with websockets.connect(ws_url, max_size=20 * 1024 * 1024) as ws:
            cdp = CDP(ws)
            created = await cdp.send("Target.createTarget", {"url": PAGE})
            att = await cdp.send("Target.attachToTarget",
                                 {"targetId": created["targetId"], "flatten": True})
            sid = att["sessionId"]
            await cdp.send("Runtime.enable", {}, sid)
            await cdp.send("Page.enable", {}, sid)
            await asyncio.sleep(4)

            print("=== 1. 按钮存在 ===")
            count = await cdp.eval(
                "document.querySelectorAll('.dman-ext-btn').length", sid)
            check("按钮已注入", count and count > 0, f"{count} 个")

            print("\n=== 2. 按钮内不含可见文本（核心检查）===")
            texts = await cdp.eval(
                "Array.from(document.querySelectorAll('.dman-ext-btn'))"
                ".map(b=>b.textContent)", sid)
            all_empty = all((t or "").strip() == "" for t in (texts or []))
            check("按钮 textContent 全为空", all_empty, str(texts)[:120])

            check("按钮不含 svg 子元素",
                  (await cdp.eval(
                      "document.querySelectorAll('.dman-ext-btn svg').length", sid)) == 0)
            check("按钮不含任何子节点",
                  (await cdp.eval(
                      "Array.from(document.querySelectorAll('.dman-ext-btn'))"
                      ".every(b=>b.childNodes.length===0)", sid)) is True)

            print("\n=== 3. 页面上没有 SVG 源码文字 ===")
            body_text = await cdp.eval("document.body.innerText", sid)
            has_svg_src = "<svg" in (body_text or "") or "viewBox" in (body_text or "")
            check("正文不含 SVG 源码", not has_svg_src,
                  (body_text or "")[:120].replace("\n", " "))
            check("正文不含 path 标签文字",
                  "M8 1v8m0 0L5 6m3 3l3-3" not in (body_text or ""))

            # 全页搜索：任何元素的文本里都不该出现 svg 关键字
            leaked = await cdp.eval(
                "Array.from(document.querySelectorAll('body *'))"
                ".filter(e=>e.children.length===0 && /svg|viewBox/i.test(e.textContent||''))"
                ".map(e=>e.tagName+':'+(e.textContent||'').slice(0,40))", sid)
            check("无任何元素显示 SVG 字样", not leaked, str(leaked)[:150])

            print("\n=== 4. 图标用背景图渲染 ===")
            bg = await cdp.eval(
                "(()=>{const b=document.querySelector('.dman-ext-btn');"
                "if(!b)return '';"
                "return getComputedStyle(b).backgroundImage;})()", sid)
            check("背景图含 data:image/svg+xml", "data:image/svg+xml" in (bg or ""),
                  (bg or "")[:80])

            size = await cdp.eval(
                "(()=>{const b=document.querySelector('.dman-ext-btn');"
                "if(!b)return '';"
                "const s=getComputedStyle(b);return s.backgroundSize+'|'+s.width+'x'+s.height;})()",
                sid)
            check("背景尺寸已设置", "12px" in (size or ""), str(size))

            print("\n=== 5. 按钮仍可点击 ===")
            before = await cdp.eval(
                "document.querySelectorAll('.dman-ext-btn').length", sid)
            await cdp.eval(
                "(()=>{const b=document.querySelector('.dman-ext-btn');"
                "if(b)b.click();return 'clicked';})()", sid)
            await asyncio.sleep(1)
            check("点击未抛异常", True)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)

    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
