#!/usr/bin/env python3
"""Pin the DomIOT-qemu pre-release that domiot is tested with (phase 1 review, finding 11).

Reads the release (GitHub's API, or the JSON file given with --release: the answer of
GET /repos/Arysis/DomIOT-qemu/releases/tags/TAG), writes src/domiot/data/emulator.json
with the archive and SHA-256 of each system, and sets QEMU_REF in
.github/workflows/ci.yml to the commit the release was built from, so that the CI tests
the emulator that `domiot emulator install` downloads.

A tag like domiot-avr-1 is a release of this repository (.github/workflows/emulators.yml):
it pins that emulator, and leaves the rest as it is.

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
OWN_REPOSITORY = "Arysis/domIOT"
OWN_TAG = re.compile(r"^domiot-([a-z0-9]+)-\d+$")
# Host triplet in the archive name -> domiot's name of the system
SYSTEMS = {
    "x86_64-linux-gnu": "linux-x86_64",
    "x86_64-w64-mingw32": "windows-x86_64",
    "aarch64-linux-gnu": "linux-arm64",
    "aarch64-apple-darwin": "macos-arm64",
    "x86_64-apple-darwin": "macos-x86_64",
}
# A program for both kinds of Macs
UNIVERSAL = "universal-apple-darwin"
SHA = re.compile(r"^[0-9a-f]{40}$")


def _api(path: str, repository: str = REPOSITORY) -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "domiot"},
    )
    if token := os.environ.get("GITHUB_TOKEN"):
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        data: dict = json.load(response)
        return data


def _archives(release: dict, prefix: str) -> dict:
    """The archives whose name holds ``prefix``, by system."""
    assets = {}
    for asset in release.get("assets") or []:
        name = asset["name"]
        if prefix not in name or not name.endswith(".tar.xz"):
            continue
        systems = [k for t, k in SYSTEMS.items() if name.endswith(f"-{t}.tar.xz")]
        if name.endswith(f"-{UNIVERSAL}.tar.xz"):
            systems = ["macos-arm64", "macos-x86_64"]
        digest = str(asset.get("digest") or "")
        if not systems:
            continue
        if not digest.startswith("sha256:"):
            sys.exit(f"{name}: GitHub gives no SHA-256 digest")
        for system in systems:
            assets[system] = {"name": name, "sha256": digest.removeprefix("sha256:")}
    return dict(sorted(assets.items()))


def pin(release: dict, commit: str) -> dict:
    """The ESP32-C3's archives (riscv32), which every release must have, and the
    classic ESP32's (xtensa, M10) when the release has them."""
    assets = _archives(release, "-riscv32-softmmu-")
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
    if xtensa := _archives(release, "-xtensa-softmmu-"):
        data["assets_xtensa"] = xtensa
    if own := json.loads(PIN.read_text(encoding="utf-8")).get("own"):
        data["own"] = own
    return data


def pin_own(target: str, release: dict, commit: str) -> dict:
    """One of this repository's emulators, beside DomIOT-qemu's pin."""
    assets = _archives(release, f"domiot-{target}-")
    if missing := set(SYSTEMS.values()) - set(assets):
        sys.exit(f"{release['tag_name']}: no archive for {', '.join(sorted(missing))}")
    data: dict = json.loads(PIN.read_text(encoding="utf-8"))
    data.setdefault("own", {})[target] = {
        "repository": OWN_REPOSITORY, "tag": release["tag_name"], "commit": commit,
        "assets": assets,
    }  # fmt: skip
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="the pre-release, like v9.2.2-domiot.1")
    parser.add_argument("--release", type=Path, help="the release as GitHub's API gives it")
    parser.add_argument("--commit", help="the commit it was built from (default: from GitHub)")
    args = parser.parse_args()
    own = OWN_TAG.match(args.tag)
    repository = OWN_REPOSITORY if own else REPOSITORY
    if args.release:
        release = json.loads(args.release.read_text(encoding="utf-8"))
    else:
        release = _api(f"releases/tags/{args.tag}", repository)
    if release.get("tag_name") != args.tag:
        sys.exit(f"the release is {release.get('tag_name')}, not {args.tag}")
    commit = args.commit or str(release.get("target_commitish") or "")
    if not SHA.match(commit):
        ref = _api(f"git/ref/tags/{args.tag}", repository)["object"]
        if ref["type"] == "tag":  # an annotated tag points at its commit
            ref = _api(f"git/tags/{ref['sha']}", repository)["object"]
        commit = ref["sha"]
    data = pin_own(own[1], release, commit) if own else pin(release, commit)
    PIN.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if own:
        print(f"Pinned {args.tag} ({commit[:8]}): {', '.join(data['own'][own[1]]['assets'])}")
        return 0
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
