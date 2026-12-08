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
MARKER = ".domiot-emulator.json"


# The system libraries the Linux archive links to (readelf -d qemu-system-riscv32:
# libslirp, libpixman-1, libgcrypt, libSDL2, besides the C library and zlib), as
# Debian and Ubuntu packages. The Windows archive carries its own DLLs.
LINUX_PACKAGES = ("libslirp0", "libpixman-1-0", "libgcrypt20", "libsdl2-2.0-0")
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


def pinned_tag() -> str | None:
    """The pinned pre-release, None while this domiot pins none."""
    tag = pin().get("tag")
    return str(tag) if tag else None


def install_dir(tag: str | None = None) -> Path:
    return data_home() / "emulator" / str(tag or pinned_tag())


def binary_in(folder: Path) -> Path:
    name = BINARY + (".exe" if sys.platform == "win32" else "")
    return folder / "qemu" / "bin" / name


def _asset() -> dict[str, str]:
    if pinned_tag() is None:
        raise InstallError(
            "this domiot pins no DomIOT-qemu pre-release yet. Build qemu-system-riscv32 "
            f"from https://github.com/{pin()['repository']} (branch domiot/main) and give "
            "it with --qemu."
        )
    key = platform_key()
    assets: dict[str, dict[str, str]] = pin()["assets"]
    if key is None or key not in assets:
        systems = ", ".join(sorted(assets))
        raise InstallError(
            f"DomIOT-qemu {pin()['tag']} has no build for this system "
            f"({platform.system()} {platform.machine()}; built for {systems}). Build "
            f"qemu-system-riscv32 from https://github.com/{pin()['repository']} "
            "(branch domiot/main) and give it with --qemu."
        )
    return assets[key]


def installed_binary() -> Path | None:
    """The pinned emulator, when ``domiot emulator install`` has put it here."""
    if pinned_tag() is None:
        return None
    folder = install_dir()
    try:
        marker = json.loads((folder / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if marker.get("tag") != pin()["tag"] or marker.get("sha256") != _asset_sha256():
        return None
    binary = binary_in(folder)
    return binary if binary.is_file() else None


def _asset_sha256() -> str | None:
    try:
        return _asset()["sha256"]
    except InstallError:
        return None


def download_url(asset: dict[str, str]) -> str:
    base = os.environ.get("DOMIOT_EMULATOR_URL")
    if base:
        return f"{base.rstrip('/')}/{asset['name']}"
    return (
        f"https://github.com/{pin()['repository']}/releases/download/{pin()['tag']}/{asset['name']}"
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


def install(force: bool = False, say: Callable[[str], None] = print) -> Path:
    """Download, check and unpack the pinned emulator; return its qemu-system-riscv32."""
    asset = _asset()
    tag = pin()["tag"]
    if not force and (binary := installed_binary()) is not None:
        say(f"DomIOT-qemu {tag} is already installed: {binary}")
        return binary
    folder = install_dir(tag)
    folder.parent.mkdir(parents=True, exist_ok=True)
    url = download_url(asset)
    say(f"Downloading DomIOT-qemu {tag} ({asset['name']})")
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
        if not binary_in(unpacked).is_file():
            raise InstallError(f"{asset['name']} has no qemu/bin/{BINARY}")
        marker = {"tag": tag, "commit": pin()["commit"], "sha256": sha256, "asset": asset["name"]}
        (unpacked / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        if folder.exists():
            shutil.rmtree(folder)
        unpacked.rename(folder)
    binary = binary_in(folder)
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
