"""ESPHome firmware (milestone M7): build an ESPHome YAML and connect it to the
run's Home Assistant through the native API.

- ``read(path)`` reads what domIOT needs from the configuration: the device name,
  the API encryption key and ``api: outgoing_connection`` (``!secret`` values come
  from ``secrets.yaml`` next to it, ``substitutions`` are applied).
- ``build(path, ...)`` runs ``esphome compile``: the ``esphome`` command when it is
  installed, else the official Docker image, pinned. The flash image is ESPHome's
  ``firmware.factory.bin``.

The device dials Home Assistant (``api: outgoing_connection``, Home Assistant
2026.12 and ESPHome 2026.11): the simulated network is closed, Home Assistant
cannot reach the device, but the device reaches 192.168.4.2:6054, which the run
sends to its Home Assistant. A device asleep is not dialled in vain, as on a real
network where a sleeping device cannot be reached either.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from . import buildcache

# The official image, the same ESPHome on every PC (when the esphome command is
# not installed)
ESPHOME_VERSION = "2026.11.3"
ESPHOME_IMAGE = f"ghcr.io/esphome/esphome:{ESPHOME_VERSION}"
# ESP-IDF and the toolchains, tens of thousands of files, kept in a Docker volume for
# all the projects: in the project's folder, a Windows disk takes them very slowly
CACHE_VOLUME = "domiot-esphome-cache"
# On Linux what the container writes in the project belongs to root: give it to the project's
# owner, also after a failed build. (Docker Desktop does it by itself.)
_OWNED = """\
trap 'find /config -user 0 -exec chown -h "$(stat -c %u:%g /config)" {} +' EXIT
"""
# In the container: compile in that volume too (thousands of small files again), then
# copy the image where esphome would have put it, in the project's folder
_IN_DOCKER = """\
/entrypoint.sh compile "/config/$1" || exit
cd "$ESPHOME_BUILD_PATH/$2" && mkdir -p "/config/.esphome/build/$2/build" || exit
image=$(ls -t build/firmware.factory.bin ".pioenvs/$2/firmware.factory.bin" 2>/dev/null | head -n 1)
[ -n "$image" ] && cp "$image" "/config/.esphome/build/$2/build/firmware.factory.bin"
"""
# Where Home Assistant listens for devices that dial in (aioesphomeapi's default)
OUTGOING_PORT = 6054


class EsphomeError(Exception):
    """An ESPHome configuration domIOT cannot use, or a failed build."""


@dataclass(frozen=True)
class Config:
    path: Path
    name: str  # esphome: name, after substitutions
    friendly_name: str
    api: bool  # an api: section
    encryption_key: str  # api: encryption: key, "" without
    outgoing_host: str | None  # api: outgoing_connection: host
    outgoing_port: int
    deep_sleep: bool

    @property
    def factory_bins(self) -> list[Path]:
        """Where esphome compile puts the merged flash image: build/ with ESP-IDF's
        own build (ESPHome 2026), .pioenvs/<name>/ with PlatformIO (before)."""
        build = self.path.parent / ".esphome" / "build" / self.name
        return [
            build / "build" / "firmware.factory.bin",
            build / ".pioenvs" / self.name / "firmware.factory.bin",
        ]

    @property
    def factory_bin(self) -> Path:
        """The newest of factory_bins, else the first."""
        found = [p for p in self.factory_bins if p.is_file()]
        if not found:
            return self.factory_bins[0]
        return max(found, key=lambda p: p.stat().st_mtime)


class _Loader(yaml.SafeLoader):
    """ESPHome's own tags: !secret is resolved, the others are kept as text."""


def _loader(secrets: dict[str, Any]) -> type[_Loader]:
    class Loader(_Loader):
        pass

    def secret(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
        key = loader.construct_scalar(node)  # type: ignore[arg-type]
        if key not in secrets:
            raise EsphomeError(f"!secret {key}: not in secrets.yaml")
        return secrets[key]

    def other(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
        if isinstance(node, yaml.ScalarNode):
            return loader.construct_scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node)
        return loader.construct_mapping(node)  # type: ignore[arg-type]

    Loader.add_constructor("!secret", secret)
    Loader.add_multi_constructor("!", other)
    return Loader


def _substitute(value: Any, subs: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return re.sub(
            r"\$\{(\w+)\}|\$(\w+)",
            lambda m: str(subs.get(m.group(1) or m.group(2), m.group(0))),
            value,
        )
    return value


def read(path: Path) -> Config:
    """What domIOT needs from an ESPHome configuration."""
    if not path.is_file():
        raise EsphomeError(f"{path} does not exist")
    secrets: dict[str, Any] = {}
    secrets_file = path.parent / "secrets.yaml"
    if secrets_file.is_file():
        secrets = yaml.safe_load(secrets_file.read_text(encoding="utf-8")) or {}
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_loader(secrets))
    except yaml.YAMLError as exc:
        raise EsphomeError(f"{path}: {exc}") from None
    if not isinstance(data, dict):
        raise EsphomeError(f"{path}: not an ESPHome configuration")
    subs = data.get("substitutions") or {}
    core = data.get("esphome") or {}
    name = _substitute(core.get("name"), subs) if isinstance(core, dict) else None
    if not isinstance(name, str) or not name:
        raise EsphomeError(f"{path}: no esphome: name")
    friendly = _substitute(core.get("friendly_name") or name, subs)
    api = data.get("api", False)
    has_api = "api" in data
    api = api if isinstance(api, dict) else {}
    encryption = api.get("encryption") or {}
    key = (
        str(_substitute(encryption.get("key") or "", subs)) if isinstance(encryption, dict) else ""
    )
    outgoing = api.get("outgoing_connection", False) if "outgoing_connection" in api else None
    host = port = None
    if outgoing is not None:
        outgoing = outgoing if isinstance(outgoing, dict) else {}
        host = _substitute(outgoing.get("host"), subs)
        port = outgoing.get("port")
    return Config(
        path=path,
        name=name,
        friendly_name=str(friendly),
        api=has_api,
        encryption_key=key,
        outgoing_host=None if outgoing is None else str(host or ""),
        outgoing_port=int(port or OUTGOING_PORT),
        deep_sleep="deep_sleep" in data,
    )


def problems(config: Config, host_address: str) -> list[str]:
    """What keeps the device from reaching the run's Home Assistant."""
    if not config.api:
        return ["it has no api: section, so Home Assistant cannot see it"]
    if config.outgoing_host is None:
        return [
            (
                "it has no api: outgoing_connection: the simulated network is closed and "
                "Home Assistant cannot dial the device; add outgoing_connection: "
                f"{{host: {host_address}, delay: 0s}} under api:"
            )
        ]
    if config.outgoing_host != host_address:
        return [
            (
                f"api: outgoing_connection: host is {config.outgoing_host or 'not set'}: "
                f"the run's Home Assistant is at {host_address}"
            )
        ]
    if config.outgoing_port != OUTGOING_PORT:
        return [f"api: outgoing_connection: port must be {OUTGOING_PORT} in the simulator"]
    return []


def find_esphome() -> str | None:
    return shutil.which("esphome")


def docker_command(docker: str, config: Config) -> list[str]:
    """esphome compile in the official image, for a project's configuration."""
    folder = config.path.parent.resolve()
    # A build folder per project: two may hold devices of the same name
    place = hashlib.sha256(str(folder).encode()).hexdigest()[:12]
    return [
        docker, "run", "--rm", "--volume", f"{folder}:/config", "--volume", f"{CACHE_VOLUME}:/cache",
        "--env", f"ESPHOME_BUILD_PATH=/cache/domiot-build/{place}", "--env", "PYTHONUNBUFFERED=1",
        "--entrypoint", "bash", ESPHOME_IMAGE, "-c",
        (_OWNED if sys.platform == "linux" else "") + _IN_DOCKER, "bash",
        config.path.name, config.name,
    ]  # fmt: skip


def _stamp(image: Path) -> list[int] | None:
    try:
        stat = image.stat()
    except OSError:
        return None
    return [stat.st_size, stat.st_mtime_ns]


def build(
    config: Config,
    build: bool,
    say: Callable[[str], None],
    docker: str | None,
    always: bool = False,
) -> Path:
    """Compile the configuration; the path of firmware.factory.bin.

    When nothing changed since the last build, its image is used, unless always. Without
    esphome and Docker, or with build=False, the last build is used."""
    image = config.factory_bin
    if not build:
        if image.is_file():
            return image
        raise EsphomeError(f"no ESPHome build yet ({image}): build it first (domiot build)")
    exe = find_esphome()
    folder = config.path.parent
    if exe is not None:
        command = [exe, "compile", config.path.name]
        how = "esphome compile"
    elif docker is not None:
        command = docker_command(docker, config)
        how = f"esphome compile in Docker ({ESPHOME_IMAGE})"
    else:
        if image.is_file():
            say(f"ESPHome and Docker not found: using the last build, {image}")
            return image
        raise EsphomeError(
            "neither the esphome command (pip install esphome) nor Docker was found: "
            "domiot needs one of them to build an ESPHome configuration, or give a "
            "ready flash image with --flash"
        )
    waiting = "Waiting for the build that is already going"
    with buildcache.alone(folder / ".esphome" / "domiot.lock", lambda: say(waiting)):
        # Asked again: the other build may have made the first one
        image = config.factory_bin
        made_of = [config.path.name, buildcache.environment("ESPHOME_", "PLATFORMIO_")]
        made_of += buildcache.tool(exe) if exe is not None else [ESPHOME_IMAGE, _IN_DOCKER]
        sources = buildcache.fingerprint(folder, *made_of)
        record = buildcache.Record(folder / ".esphome" / "domiot-build.json")
        same = not always and record.matches("sources", sources)
        if same and image.is_file() and record.data.get("image") == _stamp(image):
            say("The firmware has not changed since its last build: using it")
            return image
        say(f"Building the firmware: {how} {config.path.name} (in {folder})")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        if subprocess.run(command, cwd=folder, env=env, check=False).returncode:
            raise EsphomeError(f"the ESPHome build failed ({how})")
        image = config.factory_bin
        if not image.is_file():
            where = ", ".join(str(p) for p in config.factory_bins)
            raise EsphomeError(f"esphome compile gave no firmware.factory.bin: looked in {where}")
        if buildcache.fingerprint(folder, *made_of) == sources:  # nothing saved meanwhile
            record.write(sources=sources, image=_stamp(image))
        return image


def mac_text(mac: bytes) -> str:
    return ":".join(f"{b:02x}" for b in mac)
