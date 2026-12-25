"""The emulator this domiot was tested with, and ``domiot emulator install``.

DomIOT-qemu publishes its builds as GitHub pre-releases (phase 1 review, finding
11). ``data/emulator.json`` pins one of them: its tag, the commit it was built from
(the QEMU_REF of the CI) and, for each system, the archive and its SHA-256. The
install downloads the archive of this system, checks it against the pinned
checksum, and unpacks it into domIOT's data folder, one folder per tag::

    Windows   %LOCALAPPDATA%\\domiot\\emulator\\<tag> (Store Python: ~\\.domiot\\emulator)
    macOS     ~/Library/Application Support/domiot/emulator/<tag>
    Linux     ~/.local/share/domiot/emulator/<tag> ($XDG_DATA_HOME)

DOMIOT_HOME replaces the data folder; DOMIOT_EMULATOR_URL replaces the download
address (a mirror, or a local folder in the tests).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

PIN_FILE = Path(__file__).parent / "data" / "emulator.json"
BINARY = "qemu-system-riscv32"
# DomIOT-qemu's archives, one per QEMU target: the ESP32-C3 (riscv32) and the
# classic ESP32 (xtensa, M10). The pin file lists the first under "assets", the
# second under "assets_xtensa". Each emulator of this repository's emulators/ has its own
# release, under "own": domiot-avr for Arduino's boards,
# domiot-rp2040 for the Raspberry Pi Pico.
TARGETS = {
    "riscv32": "qemu-system-riscv32",
    "xtensa": "qemu-system-xtensa",
    "avr": "domiot-avr",
    "rp2040": "domiot-rp2040",
}
OWN = ("avr", "rp2040")
MARKER = ".domiot-emulator.json"


# The system libraries the Linux archive links to (readelf -d qemu-system-riscv32:
# libslirp, libpixman-1, libgcrypt, libSDL2, besides the C library and zlib), as
# Debian and Ubuntu packages. The Windows archive carries its own DLLs.
LINUX_PACKAGES = ("libpixman-1-0", "libgcrypt20", "libsdl2-2.0-0")
LINUX_HINT = (
    "The Linux emulator needs a few system libraries. On Debian or Ubuntu: "
    "sudo apt install " + " ".join(LINUX_PACKAGES)
)
MISSING_LIBRARY = "error while loading shared libraries"


class InstallError(Exception):
    """The emulator cannot be installed; the message says why and what to do."""


@cache
def pin() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(PIN_FILE.read_text(encoding="utf-8"))
    return data


def _release(target: str) -> dict[str, Any]:
    """The release a target's archives are in: its repository, tag and commit."""
    if target not in OWN:
        return pin()
    release: dict[str, Any] = (pin().get("own") or {}).get(target) or {}
    return release


def repository(target: str = "riscv32") -> str:
    return str(_release(target).get("repository") or "Arysis/domIOT")


def platform_key(system: str | None = None, machine: str | None = None) -> str | None:
    """'linux-x86_64', 'windows-x86_64' or 'macos-arm64', or None elsewhere."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}
    names = {"linux": "linux", "windows": "windows", "darwin": "macos"}
    if system not in names or machine not in arch:
        return None
    return f"{names[system]}-{arch[machine]}"


def store_python() -> bool:
    """Is this the Python of the Microsoft Store (a packaged app)?"""
    return "PythonSoftwareFoundation.Python" in sys.base_prefix


def data_home() -> Path:
    if home := os.environ.get("DOMIOT_HOME"):
        return Path(home)
    if sys.platform == "win32":
        if store_python():
            # The Microsoft Store's Python quietly redirects what it writes under
            # AppData\Local into its own package folder: QEMU, another process,
            # would not find its ROM there. The user's own folder is not redirected.
            return Path.home() / ".domiot"
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "domiot"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "domiot"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "domiot"


def pinned_tag(target: str = "riscv32") -> str | None:
    """The pinned pre-release, None while this domiot pins none."""
    tag = _release(target).get("tag")
    return str(tag) if tag else None


def install_dir(tag: str | None = None, target: str = "riscv32") -> Path:
    suffix = "" if target == "riscv32" else f"-{target}"
    return data_home() / "emulator" / f"{tag or pinned_tag(target)}{suffix}"


def binary_in(folder: Path, target: str = "riscv32") -> Path:
    name = TARGETS[target] + (".exe" if sys.platform == "win32" else "")
    return folder / ("domiot-emulators" if target in OWN else "qemu") / "bin" / name


def assets(target: str = "riscv32") -> dict[str, dict[str, str]]:
    """The pinned archives of a target, by system ({} if none is pinned)."""
    found: dict[str, dict[str, str]] = (
        _release(target).get(f"assets_{target}" if target == "xtensa" else "assets") or {}
    )
    return found


def _asset(target: str = "riscv32") -> dict[str, str]:
    tag, source = pinned_tag(target), f"https://github.com/{repository(target)}"
    if tag is None:
        raise InstallError(
            f"this domiot pins no {TARGETS[target]} yet. Build it from {source} and give it "
            "with --qemu."
        )
    key = platform_key()
    pinned = assets(target)
    if key is None or key not in pinned:
        systems = ", ".join(sorted(pinned)) or "no system"
        raise InstallError(
            f"{TARGETS[target]} {tag} has no build for this system "
            f"({platform.system()} {platform.machine()}; built for {systems}). Build it "
            f"from {source} and give it with --qemu."
        )
    return pinned[key]


def installed_binary(target: str = "riscv32") -> Path | None:
    """The pinned emulator, when ``domiot emulator install`` has put it here."""
    if pinned_tag(target) is None:
        return None
    folder = install_dir(target=target)
    try:
        marker = json.loads((folder / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if marker.get("tag") != pinned_tag(target) or marker.get("sha256") != _asset_sha256(target):
        return None
    binary = binary_in(folder, target)
    return binary if binary.is_file() else None


def _asset_sha256(target: str = "riscv32") -> str | None:
    try:
        return _asset(target)["sha256"]
    except InstallError:
        return None


def download_url(asset: dict[str, str], target: str = "riscv32") -> str:
    base = os.environ.get("DOMIOT_EMULATOR_URL")
    if base:
        return f"{base.rstrip('/')}/{asset['name']}"
    release = _release(target)
    return (
        f"https://github.com/{release['repository']}/releases/download/{release['tag']}/"
        f"{asset['name']}"
    )


def _download(url: str, out: Path, say: Callable[[str], None]) -> str:
    """Save url into out and return its SHA-256."""
    digest = hashlib.sha256()
    request = urllib.request.Request(url, headers={"User-Agent": "domiot"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, out.open("wb") as f:
            size = int(response.headers.get("Content-Length") or 0)
            if size:
                say(f"  {size / 1e6:.1f} MB")
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                f.write(chunk)
    except OSError as exc:  # URLError and HTTPError are OSErrors
        raise InstallError(f"cannot download {url}: {exc}") from None
    return digest.hexdigest()


def install(
    force: bool = False, say: Callable[[str], None] = print, target: str = "riscv32"
) -> Path:
    """Download, check and unpack the pinned emulator of a target; return its program."""
    asset = _asset(target)
    tag, program = pinned_tag(target), TARGETS[target]
    if not force and (binary := installed_binary(target)) is not None:
        say(f"{program} {tag} is already installed: {binary}")
        return binary
    folder = install_dir(tag, target)
    folder.parent.mkdir(parents=True, exist_ok=True)
    url = download_url(asset, target)
    say(f"Downloading {program} {tag} ({asset['name']})")
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".install-") as tmp:
        archive = Path(tmp) / asset["name"]
        sha256 = _download(url, archive, say)
        if sha256 != asset["sha256"]:
            raise InstallError(
                f"the archive does not match the checksum this domiot was tested with "
                f"(got {sha256}, expected {asset['sha256']}): it was not installed. "
                "Download it again; if this goes on, report it."
            )
        unpacked = Path(tmp) / "unpacked"
        try:
            with tarfile.open(archive, "r:*") as tar:
                tar.extractall(unpacked, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise InstallError(f"cannot unpack {asset['name']}: {exc}") from None
        if not binary_in(unpacked, target).is_file():
            raise InstallError(f"{asset['name']} has no {program}")
        marker = {
            "tag": tag, "commit": _release(target)["commit"], "sha256": sha256,
            "asset": asset["name"],
        }  # fmt: skip
        (unpacked / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        if folder.exists():
            shutil.rmtree(folder)
        unpacked.rename(folder)
    binary = binary_in(folder, target)
    say(f"Installed: {binary}")
    return binary


def start_problem(binary: Path, timeout: float = 30) -> str | None:
    """Why the installed emulator does not start on this PC, or None if it does.

    Runs ``qemu-system-riscv32 --version``: on Linux, a system library the archive
    needs may be missing (the dynamic loader names the first one).
    """
    try:
        proc = subprocess.run(
            [str(binary), "--version"], capture_output=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return f"'{binary.name} --version' did not answer within {timeout:g} s"
    except OSError as exc:
        return f"it cannot be run: {exc}"
    if proc.returncode == 0:
        return None
    text = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
    lines = text.splitlines()
    problem = lines[-1] if lines else f"exit code {proc.returncode}"
    if MISSING_LIBRARY in text:
        problem += "\n" + LINUX_HINT
    return problem
