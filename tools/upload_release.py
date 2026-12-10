"""把打包好的 exe 上传到 GitHub Release。

用法：
    python tools/upload_release.py dist/dman.exe v0.2.0
"""

from __future__ import annotations

import os
import subprocess
import sys

import requests

API = "https://api.github.com"


def get_token() -> str:
    """从 git 凭据管理器取 GitHub token。"""
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("取不到 GitHub token，请先配置 git 凭据")


def main() -> int:
    if len(sys.argv) < 3:
        print("用法：python tools/upload_release.py <文件> <tag>")
        return 1
    path, tag = sys.argv[1], sys.argv[2]
    repo = os.environ.get("DMAN_REPO", "uzipi/dman")

    if not os.path.isfile(path):
        print(f"文件不存在：{path}")
        return 1
    token = get_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    # 找已有的 release
    rel = requests.get(f"{API}/repos/{repo}/releases/tags/{tag}", headers=headers, timeout=60)
    if rel.status_code != 200:
        print(f"找不到 tag {tag} 对应的 Release：{rel.status_code} {rel.text[:200]}")
        return 1
    info = rel.json()

    name = os.path.basename(path)
    size = os.path.getsize(path)
    print(f"上传 {name}（{size/1048576:.1f}MB）到 {tag} ...")

    upload_url = info["upload_url"].split("{")[0]
    # GitHub 要求明确指定 Content-Type，否则报 "Invalid Content-Type"
    upload_headers = dict(headers)
    upload_headers["Content-Type"] = "application/octet-stream"
    with open(path, "rb") as f:
        resp = requests.post(
            upload_url,
            headers=upload_headers,
            params={"name": name, "label": f"dman {tag} Windows 可执行程序"},
            data=f,
            timeout=(60, 1800),
        )

    if resp.status_code not in (200, 201):
        print(f"上传失败：HTTP {resp.status_code}")
        print(resp.text[:500])
        return 1

    d = resp.json()
    print("✓ 上传成功")
    print(f"  下载地址：{d['browser_download_url']}")
    print(f"  大小：{d['size']/1048576:.1f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
