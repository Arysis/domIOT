"""The services of one run, on a closed network (milestone M2a, ADR 0008).

QEMU's user network runs with ``restrict=on``: the firmware reaches nothing on
the PC or the Internet, only the services that domiot redirects to it. Each
service has an address and a port on the simulated network, the ones the
firmware knows (192.168.4.2:1883 for MQTT in the example), and domiot sends it
to a port of its own on 127.0.0.1, chosen per run. Two runs at once, or a
Mosquitto already running on the PC, never see each other's messages.

The redirect is DomIOT-qemu's ``guestfwd=...-redirect:`` rule: one host socket
per guest connection, TCP or UDP, and the only way out of a restricted network.

Services:

- MQTT: Mosquitto in Docker, one container per run, on a Docker network of the
  run (Home Assistant joins it in M2b). Without Docker, domiot's small built-in
  broker; with ``--broker none``, no broker at all (connections are refused).
- NTP: domiot answers with the simulated date, the scenario's ``start`` plus the
  virtual time of the request.
"""

from __future__ import annotations

import contextlib
import shutil
import socket
import struct
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

# The simulated network: QEMU's -nic net=, the host's address on it
NETWORK = "192.168.4.0/24"
HOST_ADDRESS = "192.168.4.2"
MQTT_PORT = 1883
NTP_PORT = 123

# Mosquitto, pinned by digest (2.1.4, Alpine): the same broker on every PC
MOSQUITTO_IMAGE = (
    "eclipse-mosquitto:2.1.4-alpine"
    "@sha256:fa12172a051310efe5bcb7a6a11b77bd5faacb82cbacd7742aa758bf024fd8e4"
)
MOSQUITTO_CONFIG = "listener 1883\nallow_anonymous true\npersistence false\n"

# Seconds between 1900 (NTP) and 1970 (Unix)
NTP_EPOCH_OFFSET = 2_208_988_800


class ServiceError(Exception):
    """A service of the run cannot start."""


@dataclass(frozen=True)
class Redirect:
    """What the firmware sends to guest_addr:guest_port goes to 127.0.0.1:host_port."""

    proto: str  # "tcp" or "udp"
    guest_port: int
    host_port: int
    guest_addr: str = HOST_ADDRESS

    def rule(self) -> str:
        return f"guestfwd={self.proto}:{self.guest_addr}:{self.guest_port}-redirect:127.0.0.1:{self.host_port}"


def nic(redirects: list[Redirect]) -> str:
    """QEMU's -nic: a closed network, with only these ways out."""
    rules = "".join(f",{r.rule()}" for r in redirects)
    return f"user,model=esp32c3_wifi,net={NETWORK},restrict=on{rules}"


# --- NTP ---------------------------------------------------------------------------


def ntp_reply(request: bytes, unix_ns: int) -> bytes | None:
    """An SNTP v4 server answer at unix_ns, or None for what is not a client request."""
    if len(request) < 48:
        return None
    mode, version = request[0] & 7, (request[0] >> 3) & 7
    if mode != 3 or not 1 <= version <= 4:
        return None
    seconds, rest = divmod(unix_ns, 10**9)
    stamp = struct.pack("!II", seconds + NTP_EPOCH_OFFSET, rest * 2**32 // 10**9)
    header = struct.pack(
        "!BBbbII4s",
        version << 3 | 4,  # leap 0, version of the request, mode 4 (server)
        1,  # stratum 1: a primary clock, the simulator's
        request[2],  # poll, as asked
        -20,  # precision: about a microsecond
        0,  # root delay
        0,  # root dispersion
        b"DOMI",  # reference identifier
    )
    # Reference, originate (the client's transmit time), receive and transmit
    return header + stamp + request[40:48] + stamp + stamp


class NtpServer:
    """Answers on 127.0.0.1 with the time that now_ns gives (Unix time in ns, or
    None while there is no answer to give)."""

    def __init__(self, now_ns: Callable[[], int | None]):
        self.now_ns = now_ns
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.answered = 0
        threading.Thread(target=self._serve, name="ntp", daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                request, peer = self.sock.recvfrom(512)
            except OSError:
                return
            try:
                now = self.now_ns()
            except (RuntimeError, OSError):  # the emulator went away: no answer
                now = None
            if now is None or (reply := ntp_reply(request, now)) is None:
                continue
            with contextlib.suppress(OSError):
                self.sock.sendto(reply, peer)
                self.answered += 1

    def close(self) -> None:
        self.sock.close()


# --- Mosquitto in Docker -------------------------------------------------------------


def docker() -> str | None:
    """The docker command when its engine answers and runs Linux containers (Docker
    Desktop's default; GitHub's Windows runners only run Windows ones), else None."""
    exe = shutil.which("docker")
    if exe is None:
        return None
    try:
        done = subprocess.run(
            [exe, "version", "--format", "{{.Server.Os}}"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return exe if done.returncode == 0 and done.stdout.strip() == "linux" else None


# Assist's speech services (M11): Wyoming servers of the Home Assistant project,
# pinned by digest; their models go in a Docker volume kept between runs
WHISPER_IMAGE = (
    "rhasspy/wyoming-whisper:3.12.0"
    "@sha256:02221f39679d361139c410a092641e0eade7e1f8692925825ffda2053b5453f3"
)
PIPER_IMAGE = (
    "rhasspy/wyoming-piper:2.5.6"
    "@sha256:a86442a16da39a9d791953905ca15957a577fcb5fb3b3fcf61bdb2a3ef8e790f"
)
VOICE_VOLUME = "domiot-voice-models"
WHISPER_PORT = 10300
PIPER_PORT = 10200
WHISPER_MODEL = "tiny-int8"
# A Piper voice per language, when the project names none
PIPER_VOICES = {
    "fr": "fr_FR-siwis-low", "en": "en_US-lessac-low", "de": "de_DE-thorsten-low",
    "es": "es_ES-davefx-medium", "it": "it_IT-paola-medium", "nl": "nl_NL-mls-medium",
}  # fmt: skip


class Speech:
    """Whisper (speech to text) and Piper (text to speech) in containers of the run,
    on its Docker network as "whisper" and "piper": Home Assistant's Assist uses
    them through the Wyoming integration. The models are downloaded on the first
    run (some 100 MB) into a volume that the next runs share."""

    def __init__(
        self,
        exe: str,
        name: str,
        network: str,
        language: str,
        voice: str | None = None,
        model: str = WHISPER_MODEL,
    ):
        self.exe = exe
        self.name = name
        self.network = network
        self.language = language
        self.voice = voice or PIPER_VOICES.get(language.split("-")[0].split("_")[0])
        if self.voice is None:
            raise ServiceError(
                f"no Piper voice known for {language!r}: name one in "
                "services.home_assistant.assist.voice (see the Piper voices list)"
            )
        self.model = model
        self.containers: list[str] = []

    def _docker(self, *args: str, timeout: float = 600, check: bool = True) -> str:
        try:
            done = subprocess.run(
                [self.exe, *args], capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            raise ServiceError(f"docker {args[0]} did not answer in {timeout:g} s") from None
        if check and done.returncode != 0:
            raise ServiceError(f"docker {args[0]} failed: {done.stderr.strip()[-500:]}")
        return done.stdout.strip()

    def _start(self, alias: str, image: str, port: int, *args: str) -> str:
        container = self._docker(
            "run", "--detach", "--rm", "--label", "domiot",
            "--name", f"{self.name}-{alias}", "--network", self.network,
            "--network-alias", alias, "--volume", f"{VOICE_VOLUME}:/data",
            image, "--uri", f"tcp://0.0.0.0:{port}", "--data-dir", "/data",
            "--download-dir", "/data", *args,
        )  # fmt: skip
        self.containers.append(container)
        return container

    def _wait(self, container: str, port: int, timeout: float) -> None:
        """Until the server listens: it first downloads its model, once."""
        probe = (
            "import socket,sys;s=socket.socket();s.settimeout(1);"
            f"sys.exit(s.connect_ex(('127.0.0.1',{port})))"
        )
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            done = subprocess.run(
                [self.exe, "exec", container, "python3", "-c", probe],
                capture_output=True, text=True, timeout=60, check=False,
            )  # fmt: skip
            if done.returncode == 0:
                return
            state = self._docker("inspect", "--format", "{{.State.Running}}", container,
                                 check=False, timeout=60)  # fmt: skip
            if state != "true":
                raise ServiceError(f"{container[:12]} stopped: {self.logs(container)[-500:]}")
            time.sleep(1)
        raise ServiceError(f"{container[:12]} did not listen in {timeout:g} s")

    def start(self, timeout: float = 900) -> None:
        self._docker("volume", "create", "--label", "domiot", VOICE_VOLUME, timeout=60)
        lang = self.language.split("-")[0].split("_")[0]
        whisper = self._start("whisper", WHISPER_IMAGE, WHISPER_PORT,
                              "--model", self.model, "--language", lang)  # fmt: skip
        piper = self._start("piper", PIPER_IMAGE, PIPER_PORT, "--voice", str(self.voice))
        self._wait(whisper, WHISPER_PORT, timeout)
        self._wait(piper, PIPER_PORT, timeout)

    def logs(self, container: str | None = None) -> str:
        names = [container] if container else self.containers
        return "\n".join(self._docker("logs", c, timeout=30, check=False) for c in names)

    def close(self) -> None:
        for container in self.containers:
            self._docker("rm", "--force", container, timeout=60, check=False)
        self.containers.clear()


class Mosquitto:
    """Mosquitto in a container of the run, published on 127.0.0.1 only, on a port
    that Docker picks; the container joins the run's Docker network as "mosquitto"."""

    def __init__(self, exe: str, run_id: str | None = None):
        self.exe = exe
        self.name = f"domiot-{run_id or uuid.uuid4().hex[:8]}"
        self.network = self.name
        self.container: str | None = None
        self.port = 0

    def _docker(self, *args: str, timeout: float = 300, check: bool = True) -> str:
        try:
            done = subprocess.run(
                [self.exe, *args], capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            raise ServiceError(f"docker {args[0]} did not answer in {timeout:g} s") from None
        if check and done.returncode != 0:
            raise ServiceError(f"docker {args[0]} failed: {done.stderr.strip()[-500:]}")
        return done.stdout.strip()

    def start(self) -> int:
        self._docker("network", "create", "--label", "domiot", self.network)
        # The configuration goes in through the command line: no file to share with
        # Docker Desktop, whose folder sharing differs between systems
        script = f"printf '{MOSQUITTO_CONFIG}' > /tmp/m.conf && exec mosquitto -c /tmp/m.conf"
        self.container = self._docker(
            "run", "--detach", "--rm", "--label", "domiot",
            "--name", f"{self.name}-mosquitto",
            "--network", self.network, "--network-alias", "mosquitto",
            "--publish", "127.0.0.1::1883",
            MOSQUITTO_IMAGE, "sh", "-c", script,
        )  # fmt: skip
        mapping = self._docker("port", self.container, "1883/tcp")
        # "127.0.0.1:49153" (one line per published address)
        try:
            self.port = int(mapping.splitlines()[0].rsplit(":", 1)[1])
        except (IndexError, ValueError):
            raise ServiceError(f"no port for Mosquitto: {mapping!r}") from None
        return self.port

    def logs(self) -> str:
        if self.container is None:
            return ""
        return self._docker("logs", self.container, timeout=30, check=False)

    def close(self) -> None:
        if self.container is not None:
            self._docker("rm", "--force", self.container, timeout=60, check=False)
            self.container = None
        self._docker("network", "rm", self.network, timeout=60, check=False)
