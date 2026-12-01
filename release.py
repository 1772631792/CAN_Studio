"""Publish the packaged exe as a GitHub Release via an HTTP proxy.

Usage:
    python release.py                 # create/update v1.0.0 release
    python release.py --tag v1.0.1    # choose another tag

Token order: GITHUB_TOKEN / GH_TOKEN / credentials cached by Git Credential Manager.
Nothing secret is written to the repository.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_EXE = ROOT / "dist" / "CAN_Studio.exe"
DEFAULT_PROXY = "http://127.0.0.1:7897"
API = "https://api.github.com"


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def repository() -> tuple[str, str]:
    url = _git("remote", "get-url", "origin")
    if url.startswith("git@"):
        path = url.split(":", 1)[1]
    else:
        path = url.split("://", 1)[-1].split("/", 1)[1]
    if path.endswith(".git"):
        path = path[:-4]
    owner, name = path.split("/", 1)
    return owner, name


def token() -> str:
    for key in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    result = subprocess.run(
        ["git", "credential", "fill"],
        cwd=ROOT,
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        timeout=20,
    )
    for line in result.stdout.splitlines():
        if line.startswith("password=") and len(line) > 9:
            return line.split("=", 1)[1].strip()
    raise RuntimeError("没有找到 GitHub 凭证：请设置 GITHUB_TOKEN，或先 git push 登录一次")


def session_for(proxy: str, auth: str) -> requests.Session:
    client = requests.Session()
    client.proxies = {"http": proxy, "https": proxy} if proxy else {}
    client.headers.update(
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {auth}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "CAN-Studio-Release",
        }
    )
    return client


def _check(response: requests.Response, action: str) -> None:
    if response.status_code >= 400:
        detail = response.text[:400].replace("\n", " ")
        raise RuntimeError(f"{action} 失败（HTTP {response.status_code}）：{detail}")


def release_body(tag: str) -> str:
    commit = _git("rev-parse", "--short", "HEAD")
    return f"""CAN Studio Windows 单文件版（{tag}，来自 {commit}）。

- COM 口 SLCAN 真机接入，内置多尺寸应用图标
- 帧详情可折叠、冗余按钮清理、界面刷新与闭环控制稳定性优化
- 支持 PID 双击编辑、电流归零锁定、解析页登记设备
- 直接运行 `CAN_Studio.exe`，无需安装 Python 或 Qt

PCAN / Kvaser / Vector 等非串口适配器需要源码环境安装 `python-can`。"""


def publish(exe: Path, tag: str, proxy: str | None, dry_run: bool) -> None:
    if not exe.is_file():
        raise FileNotFoundError(f"找不到打包产物：{exe}")
    owner, name = repository()
    auth = token()
    use_proxy = proxy if proxy is not None else os.environ.get("HTTPS_PROXY") or DEFAULT_PROXY
    client = session_for(use_proxy, auth)
    base = f"{API}/repos/{owner}/{name}"

    found = client.get(f"{base}/releases/tags/{tag}", timeout=30)
    if found.status_code == 200:
        release = found.json()
        print(f"release exists: {release['html_url']}")
    elif found.status_code == 404:
        if dry_run:
            print(f"dry run: release {tag} does not exist yet")
            return
        created = client.post(
            f"{base}/releases",
            json={
                "tag_name": tag,
                "name": f"CAN Studio {tag}",
                "body": release_body(tag),
                "draft": False,
                "prerelease": False,
            },
            timeout=30,
        )
        _check(created, "创建 release")
        release = created.json()
        print(f"release created: {release['html_url']}")
    else:
        _check(found, "查询 release")

    if dry_run:
        print(f"dry run: would upload {exe.name} ({exe.stat().st_size:,} bytes)")
        return

    assets = client.get(release["assets_url"], timeout=30)
    _check(assets, "查询已有资源")
    for asset in assets.json():
        if asset["name"] == exe.name:
            deleted = client.delete(asset["url"], timeout=30)
            _check(deleted, "删除旧资源")
            print(f"removed old asset: {asset['name']}")

    upload_url = release["upload_url"].split("{", 1)[0]
    with exe.open("rb") as handle:
        uploaded = client.post(
            upload_url,
            params={"name": exe.name},
            data=handle,
            headers={"Content-Type": "application/octet-stream"},
            timeout=180,
        )
    _check(uploaded, "上传 exe")
    print(f"uploaded: {uploaded.json()['browser_download_url']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="v1.0.0", help="release tag（默认 v1.0.0）")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="打包产物路径")
    parser.add_argument("--proxy", help=f"HTTP 代理（默认 {DEFAULT_PROXY}）")
    parser.add_argument("--no-proxy", action="store_true", help="不使用代理")
    parser.add_argument("--dry-run", action="store_true", help="只检查凭证与 release，不上传")
    args = parser.parse_args()
    publish(args.exe.resolve(), args.tag, "" if args.no_proxy else args.proxy, args.dry_run)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - CLI tool should report cleanly
        print(f"发布失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
