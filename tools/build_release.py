"""打包脚本：生成 exe，并把浏览器扩展一起放到 dist 目录。

用法：
    python tools/build_release.py

产物：
    dist/dman.exe            单文件可执行程序
    dist/extension/          浏览器扩展（解压后在浏览器里加载）
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")

# 从 dman/__init__.py 读版本号，保证与程序实际版本一致
def _read_version() -> str:
    import re
    path = os.path.join(ROOT, "dman", "__init__.py")
    with open(path, encoding="utf-8") as f:
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', f.read())
    return m.group(1) if m else "0.0.0"


VERSION = _read_version()


def run(cmd, cwd=ROOT):
    print(f"  $ {cmd}")
    r = subprocess.run(cmd, cwd=cwd, shell=True)
    if r.returncode != 0:
        print("失败")
        sys.exit(r.returncode)


def main() -> int:
    print("=== 1. 生成图标 ===")
    run(f"{sys.executable} tools/make_icon.py")
    run(f"{sys.executable} tools/make_ext_icons.py")

    print("\n=== 2. 打包 exe ===")
    run(f"{sys.executable} -m PyInstaller build.spec --noconfirm --clean")

    print("\n=== 3. 复制浏览器扩展 ===")
    ext_src = os.path.join(ROOT, "extension")
    ext_dst = os.path.join(DIST, "extension")
    if os.path.isdir(ext_dst):
        shutil.rmtree(ext_dst)
    shutil.copytree(ext_src, ext_dst)
    print(f"  extension/ → {ext_dst}")

    print("\n=== 4. 打包扩展 zip ===")
    import zipfile
    zip_name = f"dman-extension-v{VERSION}.zip"
    zip_path = os.path.join(DIST, zip_name)
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(ext_src):
            for f in files:
                p = os.path.join(root, f)
                # 保留 extension/ 顶层目录，
                # 用户解压后可直接在浏览器里加载这个文件夹
                z.write(p, os.path.relpath(p, ROOT))
    print(f"  {zip_name}  {os.path.getsize(zip_path)/1024:.0f}KB")

    print("\n=== 5. 生成使用说明 ===")
    readme = f"""dman 下载器 v{VERSION}
========================

一、启动程序
   双击 dman.exe 即可，无需安装 Python。

二、浏览器扩展（可选）
   1. 打开 Edge 或 Chrome 的扩展管理页
      Edge：edge://extensions
      Chrome：chrome://extensions
   2. 打开「开发者模式」
   3. 点「加载解压缩的扩展」，选择本目录下的 extension 文件夹
   4. 回到 dman 界面，右下角点「浏览器扩展」，按提示连接
      （令牌会自动获取，无需手动填写）

三、扩展能做什么
   · 在链接上点右键 →「用 dman 下载此链接」
   · 页面链接旁会出现小箭头按钮，点它即可下载
   · 点扩展图标 →「抓取本页资源」，批量找出页面里的安装包等
   · 需要登录才能下载的链接，会自动带上浏览器的 Cookie

四、命令行用法
   dman.exe <网址> -c 8 -d D:\\downloads
   dman.exe -i urls.txt -d D:\\downloads

五、进度文件集中存放
   每个下载任务的续传进度不再散落在下载目录里，
   改为统一存放到 dman.exe 运行时所在目录的 .dman.json 里。
"""
    with open(os.path.join(DIST, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(readme)
    print("  使用说明.txt")

    print("\n=== 完成 ===")
    for f in sorted(os.listdir(DIST)):
        p = os.path.join(DIST, f)
        if os.path.isdir(p):
            n = sum(len(fs) for _, _, fs in os.walk(p))
            print(f"  {f}/  ({n} 个文件)")
        else:
            print(f"  {f}  {os.path.getsize(p)/1048576:.1f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
