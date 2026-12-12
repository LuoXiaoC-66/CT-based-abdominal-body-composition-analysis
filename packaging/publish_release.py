# -*- coding: utf-8 -*-
"""Create a GitHub release and upload build assets.

Authentication is read from Git Credential Manager through `git credential fill`;
the token is never printed or written to disk.
"""
import argparse
import subprocess
from pathlib import Path

import requests


OWNER = "LuoXiaoC-66"
REPO = "CT-based-abdominal-body-composition-analysis"
API = "https://api.github.com"


def github_token():
    result = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        check=True,
    )
    values = dict(
        line.split("=", 1)
        for line in result.stdout.splitlines()
        if "=" in line
    )
    token = values.get("password", "")
    if not token:
        raise RuntimeError("Git Credential Manager did not provide a GitHub token.")
    return token


def headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "AutoSegment-Release",
    }


def create_release(token, tag, title, notes):
    api_headers = headers(token)
    existing = requests.get(
        f"{API}/repos/{OWNER}/{REPO}/releases/tags/{tag}",
        headers=api_headers,
        timeout=30,
    )
    if existing.status_code == 200:
        release = existing.json()
        print(f"Using existing release: {release['html_url']}")
        return release
    if existing.status_code != 404:
        existing.raise_for_status()

    response = requests.post(
        f"{API}/repos/{OWNER}/{REPO}/releases",
        headers=api_headers,
        json={
            "tag_name": tag,
            "target_commitish": "main",
            "name": title,
            "body": notes,
            "draft": True,
            "prerelease": False,
        },
        timeout=60,
    )
    response.raise_for_status()
    release = response.json()
    print(f"Created draft release: {release['html_url']}")
    return release


def upload_asset(token, release, path: Path):
    asset_name = path.name
    for asset in release.get("assets", []):
        if asset["name"] == asset_name:
            print(f"Asset already exists, skipping: {asset_name}")
            return

    upload_url = release["upload_url"].split("{", 1)[0]
    print(f"Uploading {asset_name} ({path.stat().st_size / (1024 ** 3):.2f} GiB) ...")
    with path.open("rb") as handle:
        response = requests.post(
            upload_url,
            params={"name": asset_name},
            headers={
                **headers(token),
                "Content-Type": "application/octet-stream",
                "Content-Length": str(path.stat().st_size),
            },
            data=handle,
            timeout=(30, 7200),
        )
    response.raise_for_status()
    print(f"Uploaded: {response.json()['browser_download_url']}")


def publish_release(token, release):
    if not release.get("draft"):
        print(f"Release is already published: {release['html_url']}")
        return release
    response = requests.patch(
        f"{API}/repos/{OWNER}/{REPO}/releases/{release['id']}",
        headers=headers(token),
        json={"draft": False},
        timeout=60,
    )
    response.raise_for_status()
    release = response.json()
    print(f"Published: {release['html_url']}")
    return release


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="v2.2.0")
    parser.add_argument("--title", default="CT 身体成分分析系统 v2.2.0 - Windows x64 首次配置版")
    parser.add_argument(
        "--notes",
        type=Path,
        default=Path(__file__).resolve().parent / "RELEASE_NOTES_v2.2.0.md",
    )
    parser.add_argument("assets", nargs="+", type=Path)
    args = parser.parse_args()

    token = github_token()
    release = create_release(token, args.tag, args.title, args.notes.read_text(encoding="utf-8"))
    for asset in args.assets:
        upload_asset(token, release, asset.resolve())
    publish_release(token, release)


if __name__ == "__main__":
    main()
