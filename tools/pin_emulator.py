#!/usr/bin/env python3
"""Pin the DomIOT-qemu pre-release that domiot is tested with (phase 1 review, finding 11).

Reads the release (GitHub's API, or the JSON file given with --release: the answer of
GET /repos/Arysis/DomIOT-qemu/releases/tags/TAG), writes src/domiot/data/emulator.json
with the archive and SHA-256 of each system, and sets QEMU_REF in
.github/workflows/ci.yml to the commit the release was built from, so that the CI tests
the emulator that `domiot emulator install` downloads.

Usage: python tools/pin_emulator.py TAG [--release FILE] [--commit SHA]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "src" / "domiot" / "data" / "emulator.json"
CI = ROOT / ".github" / "workflows" / "ci.yml"
REPOSITORY = "Arysis/DomIOT-qemu"
# Host triplet in the archive name -> domiot's name of the system
SYSTEMS = {
    "x86_64-linux-gnu": "linux-x86_64",
    "x86_64-w64-mingw32": "windows-x86_64",
    "aarch64-apple-darwin": "macos-arm64",
}
SHA = re.compile(r"^[0-9a-f]{40}$")


def _api(path: str) -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPOSITORY}/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "domiot"},
    )
    if token := os.environ.get("GITHUB_TOKEN"):
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        data: dict = json.load(response)
        return data


def _archives(release: dict, target: str) -> dict:
    assets = {}
    for asset in release.get("assets") or []:
        name = asset["name"]
        if f"-{target}-softmmu-" not in name or not name.endswith(".tar.xz"):
            continue
        system = next((k for t, k in SYSTEMS.items() if name.endswith(f"-{t}.tar.xz")), None)
        digest = str(asset.get("digest") or "")
        if system is None:
            continue
        if not digest.startswith("sha256:"):
            sys.exit(f"{name}: GitHub gives no SHA-256 digest")
        assets[system] = {"name": name, "sha256": digest.removeprefix("sha256:")}
    return dict(sorted(assets.items()))


def pin(release: dict, commit: str) -> dict:
    """The ESP32-C3's archives (riscv32), which every release must have, and the
    classic ESP32's (xtensa, M10) when the release has them."""
    assets = _archives(release, "riscv32")
    missing = {"linux-x86_64", "windows-x86_64"} - set(assets)
    if missing:
        sys.exit(f"{release.get('tag_name')}: no archive for {', '.join(sorted(missing))}")
    data = {
        "about": json.loads(PIN.read_text(encoding="utf-8"))["about"],
        "repository": REPOSITORY,
        "tag": release["tag_name"],
        "commit": commit,
        "assets": assets,
    }
    if xtensa := _archives(release, "xtensa"):
        data["assets_xtensa"] = xtensa
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="the pre-release, like v9.2.2-domiot.1")
    parser.add_argument("--release", type=Path, help="the release as GitHub's API gives it")
    parser.add_argument("--commit", help="the commit it was built from (default: from GitHub)")
    args = parser.parse_args()
    if args.release:
        release = json.loads(args.release.read_text(encoding="utf-8"))
    else:
        release = _api(f"releases/tags/{args.tag}")
    if release.get("tag_name") != args.tag:
        sys.exit(f"the release is {release.get('tag_name')}, not {args.tag}")
    commit = args.commit or str(release.get("target_commitish") or "")
    if not SHA.match(commit):
        ref = _api(f"git/ref/tags/{args.tag}")["object"]
        if ref["type"] == "tag":  # an annotated tag points at its commit
            ref = _api(f"git/tags/{ref['sha']}")["object"]
        commit = ref["sha"]
    data = pin(release, commit)
    PIN.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    ci = CI.read_text(encoding="utf-8")
    ci, count = re.subn(r"(?m)^(  QEMU_REF: )[0-9a-f]{40}$", rf"\g<1>{commit}", ci)
    if count != 1:
        sys.exit("QEMU_REF not found in .github/workflows/ci.yml")
    CI.write_text(ci, encoding="utf-8")
    xtensa = f"; xtensa: {', '.join(data['assets_xtensa'])}" if "assets_xtensa" in data else ""
    print(f"Pinned DomIOT-qemu {args.tag} ({commit[:8]}): {', '.join(data['assets'])}{xtensa}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
