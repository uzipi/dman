"""扩展静态检查。

浏览器扩展没法在无头环境里完整跑一遍，但可以做静态校验：
1. manifest.json 合法性与字段完整性；
2. 引用的文件都存在；
3. JS 语法正确；
4. 权限声明与代码实际用到的 API 是否匹配。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "extension")

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def check_js_syntax(path):
    """用 node 检查 JS 语法；没有 node 就跳过。"""
    if not shutil_which("node"):
        return None
    r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or "").strip()[:200]


def shutil_which(name):
    from shutil import which
    return which(name)


def main() -> int:
    print("=== 1. manifest.json ===")
    mpath = os.path.join(EXT, "manifest.json")
    check("manifest.json 存在", os.path.isfile(mpath))
    try:
        with open(mpath, encoding="utf-8") as f:
            m = json.load(f)
        check("JSON 格式合法", True)
    except Exception as e:
        check("JSON 格式合法", False, str(e))
        return 1

    check("manifest_version 为 3", m.get("manifest_version") == 3, str(m.get("manifest_version")))
    check("有 name", bool(m.get("name")), m.get("name"))
    check("有 version", bool(m.get("version")), m.get("version"))
    check("有 description", len(m.get("description", "")) > 10)
    check("声明了 background service_worker", "background" in m)
    check("声明了 content_scripts", "content_scripts" in m)
    check("声明了 action", "action" in m)
    check("声明了 options_page", "options_page" in m)

    print("\n=== 2. 引用的文件都存在 ===")
    files = []
    if "background" in m:
        files.append(m["background"]["service_worker"])
    for cs in m.get("content_scripts", []):
        files.extend(cs.get("js", []))
    if "action" in m:
        files.append(m["action"]["default_popup"])
    if "options_page" in m:
        files.append(m["options_page"])
    for scope in m.get("web_accessible_resources", []):
        files.extend(scope.get("resources", []))
    for icons in list(m.get("icons", {}).values()) + list(m.get("action", {}).get("default_icon", {}).values()):
        files.append(icons)

    for f in files:
        p = os.path.join(EXT, f)
        check(f"存在 {f}", os.path.isfile(p))

    print("\n=== 3. JS 语法 ===")
    for f in ("background.js", "content.js", "popup.js", "options.js"):
        p = os.path.join(EXT, f)
        if not os.path.isfile(p):
            check(f"{f} 存在", False)
            continue
        r = check_js_syntax(p)
        if r is None:
            check(f"{f} 语法（跳过，无 node）", True)
        else:
            ok, err = r
            check(f"{f} 语法正确", ok, err if not ok else "")

    print("\n=== 4. 权限与代码匹配 ===")
    perms = set(m.get("permissions", []))
    bg_path = os.path.join(EXT, "background.js")
    with open(bg_path, encoding="utf-8") as f:
        bg = f.read()

    need = {
        "contextMenus": "chrome.contextMenus" in bg,
        "storage": "chrome.storage" in bg,
        "scripting": "chrome.scripting" in bg,
        "notifications": "chrome.notifications" in bg,
        "webRequest": "chrome.webRequest" in bg,
    }
    for p, used in need.items():
        if used:
            check(f"权限 {p} 已声明", p in perms)

    print("\n=== 5. 关键功能实现检查 ===")
    check("监听了 onBeforeSendHeaders（捕获请求头）",
          "onBeforeSendHeaders" in bg)
    check("捕获了 Cookie 头", "cookie" in bg.lower())
    check("有「用 dman 下载」右键菜单", "dman-download" in bg)
    check("有「一键抓取」右键菜单", "dman-grab-page" in bg)
    check("有「复制链接」右键菜单", "dman-copy-link" in bg)
    check("抓取逻辑收集了链接资源", "collectResources" in bg)
    check("会向本地服务提交任务", "/api/download" in bg)
    check("提交时带上 token 头", "X-Dman-Token" in bg)

    cpath = os.path.join(EXT, "content.js")
    with open(cpath, encoding="utf-8") as f:
        cs = f.read()
    check("页面脚本注入下载按钮", "dman-ext-btn" in cs)
    check("页面脚本支持复制到剪贴板", "clipboard" in cs.lower())

    print("\n=== 6. 无外部网络请求（安全检查）===")
    external = re.findall(r"https?://(?!127\.0\.0\.1|localhost)[^\s\"'<>)]+", bg + cs)
    # 只允许出现文档里的说明性链接
    real = [u for u in external if "example.com" not in u and "w3.org" not in u]
    check("扩展代码中无外部请求地址", not real, str(real[:3]))

    passed = sum(1 for _, c in results if c)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
