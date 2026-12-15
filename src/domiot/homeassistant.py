"""Home Assistant of one run, on the simulated clock (milestone M2b, ADR 0014).

The official Home Assistant image, unchanged, plus libfaketime and the
``domiot_clock`` custom component (data/home-assistant/): domiot builds that
image once per PC, then starts one container per run on the run's Docker
network, next to its Mosquitto, with a copy of the project's configuration.

- Its clock starts a few minutes before the scenario, so that Home Assistant is
  up when the scenario starts, and ticks at real speed from there.
- ``advance(t)`` moves the clock to the simulated time t, stopping at each of
  Home Assistant's timers (domiot_clock does that inside the container: one
  request per move, also through Docker Desktop). It never moves it back.
- domiot creates the owner (onboarding) and the MQTT integration, which Home
  Assistant only sets up through its interface, pointed at the run's Mosquitto.
- ``notifications()`` gives the persistent notifications created since the last
  call, with their simulated time.

Nothing of the user's own Home Assistant is touched, and the container is
published on 127.0.0.1 only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

from .services import ServiceError

# The official image, pinned by digest: the same Home Assistant on every PC
HA_VERSION = "2026.12.1"
HA_BASE = (
    f"homeassistant/home-assistant:{HA_VERSION}"
    "@sha256:fabc5f84d03dec802ed41cf744f6b66440d5b02a93ab5760d30e6b18d0abd630"
)
IMAGE_NAME = "domiot-home-assistant"
# Home Assistant's clock starts this long before the scenario: its start-up
LEAD_S = 300
CLIENT_ID = "http://domiot.invalid/"
# An access token lasts 30 minutes of Home Assistant's clock, and hours go by in
# seconds: domiot asks for a new one after this long (a refused one would leave a
# "Login attempt failed" notification)
TOKEN_S = 1200
# The MQTT integration: the run's Mosquitto, and the longest keep-alive (18 h). Home
# Assistant's clock jumps hours while Mosquitto's runs at real speed: with the usual
# 60 s, Home Assistant would give up waiting for a ping's answer after each jump,
# reconnect, and its MQTT entities would go unavailable and back.
MQTT_SETTINGS = {"broker": "mosquitto", "port": 1883, "keepalive": 65535}
# What Home Assistant itself publishes on the run's broker (its MQTT birth and last
# will): domiot does not count them as the firmware's messages
OWN_TOPICS = frozenset({"homeassistant/status"})
USER = "domiot"
# Home Assistant's listener for ESPHome devices that dial in (aioesphomeapi)
ESPHOME_DIAL_IN = 6054


@dataclass(frozen=True)
class StateChange:
    t_unix: float  # simulated
    entity_id: str
    old: str
    new: str


@dataclass(frozen=True)
class Notification:
    t_unix: float  # when Home Assistant created it, simulated
    notification_id: str
    title: str
    message: str


def _context() -> Path:
    return Path(str(resources.files("domiot") / "data" / "home-assistant"))


def image_tag(context: Path | None = None) -> str:
    """The image's tag: Home Assistant's version and a hash of what domiot adds,
    so that a new domiot builds a new image and two versions can live side by side."""
    context = context or _context()
    digest = hashlib.sha256(HA_BASE.encode())
    for path in sorted(
        p for p in context.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    ):
        digest.update(path.relative_to(context).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return f"{IMAGE_NAME}:{HA_VERSION}-{digest.hexdigest()[:12]}"


def _utc_text(unix_s: float) -> str:
    return datetime.fromtimestamp(unix_s, UTC).strftime("%Y-%m-%d %H:%M:%S")


def run_config(source: Path, target: Path, watch: list[str] | None = None) -> None:
    """Copy the project's configuration and load domiot_clock in it, with the
    entities whose state changes the run follows (besides ESPHome's)."""
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(".storage", "*.db*", "*.log*"))
    config = target / "configuration.yaml"
    text = config.read_text(encoding="utf-8") if config.exists() else "default_config:\n"
    if "domiot_clock:" not in text:
        text = (
            text.rstrip("\n")
            + "\n\n# Added by domiot run: the simulated clock (ADR 0014)\ndomiot_clock:\n"
        )
        if watch:
            text += "  watch:\n" + "".join(f"    - {json.dumps(e)}\n" for e in watch)
    config.write_text(text, encoding="utf-8")


class HomeAssistant:
    """One container of the run. ``exe``: the docker command; ``network``: the run's
    Docker network, where Mosquitto answers as "mosquitto"."""

    def __init__(self, exe: str, name: str, network: str, say: Any = print):
        self.exe = exe
        self.name = f"{name}-home-assistant"
        self.network = network
        self.say = say
        self.container: str | None = None
        self.url = ""
        self.token = ""
        self.refresh = ""
        self.seen = 0  # notifications already handed over
        self.states_seen = 0  # state changes already handed over
        self.watch: list[str] = []  # entities followed besides ESPHome's (ha_state)
        self.dial_in_port = 0
        self.stop_names: Counter[str] = Counter()  # the timers Home Assistant's clock stopped at
        self.clock = 0.0  # Home Assistant's time at the last move
        self.token_at = 0.0  # Home Assistant's time when the access token was issued

    # --- Docker ---------------------------------------------------------------------

    def _docker(self, *args: str, timeout: float = 600, check: bool = True) -> str:
        try:
            done = subprocess.run(
                [self.exe, *args], capture_output=True, text=True, timeout=timeout, check=False,
                encoding="utf-8", errors="replace",
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            raise ServiceError(f"docker {args[0]} did not answer in {timeout:g} s") from None
        if check and done.returncode != 0:
            raise ServiceError(f"docker {args[0]} failed: {done.stderr.strip()[-800:]}")
        return done.stdout.strip()

    def image(self) -> str:
        """domiot's Home Assistant image, built on the first run that needs it."""
        if forced := os.environ.get("DOMIOT_HA_IMAGE"):  # an image built by hand
            return forced
        tag = image_tag()
        if self._docker("image", "inspect", "--format", "{{.Id}}", tag, check=False, timeout=60):
            return tag
        self.say(
            f"Building {tag} (once per PC; the first time Docker also downloads "
            f"Home Assistant {HA_VERSION}, about 700 MB)..."
        )
        with tempfile.TemporaryDirectory(prefix="domiot-ha-image-") as tmp:
            context = Path(tmp) / "context"
            shutil.copytree(_context(), context, ignore=shutil.ignore_patterns("__pycache__"))
            # A file checked out on Windows may end its lines with CRLF: not for sh
            script = context / "domiot-ha"
            script.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
            self._docker(
                "build", "--build-arg", f"HA_IMAGE={HA_BASE}", "--label", "domiot",
                "--tag", tag, str(context), timeout=1800,
            )  # fmt: skip
        return tag

    def start(self, config: Path, start_unix: float, timeout: float = 300) -> None:
        """Start the container with a copy of ``config``, its clock at
        ``start_unix`` minus LEAD_S, then onboard and set up MQTT."""
        tag = self.image()
        self.container = self._docker(
            "create", "--label", "domiot", "--name", self.name,
            "--network", self.network, "--publish", "127.0.0.1::8123",
            # Where ESPHome devices dial in (api: outgoing_connection)
            "--publish", f"127.0.0.1::{ESPHOME_DIAL_IN}",
            "--env", f"DOMIOT_START={_utc_text(start_unix - LEAD_S)}",
            tag,
        )  # fmt: skip
        # The configuration goes in with docker cp, not a shared folder: Docker
        # Desktop's folder sharing is slow and differs between systems
        with tempfile.TemporaryDirectory(prefix="domiot-ha-config-") as tmp:
            copy = Path(tmp) / "config"
            run_config(config, copy, self.watch)
            self._docker("cp", f"{copy}{Path('/')}.", f"{self.container}:/config")
        self._docker("start", self.container)
        mapping = self._docker("port", self.container, "8123/tcp")
        try:
            port = int(mapping.splitlines()[0].rsplit(":", 1)[1])
        except (IndexError, ValueError):
            raise ServiceError(f"no port for Home Assistant: {mapping!r}") from None
        self.url = f"http://127.0.0.1:{port}"
        mapping = self._docker("port", self.container, f"{ESPHOME_DIAL_IN}/tcp")
        try:
            self.dial_in_port = int(mapping.splitlines()[0].rsplit(":", 1)[1])
        except (IndexError, ValueError):
            raise ServiceError(f"no dial-in port for Home Assistant: {mapping!r}") from None
        self._wait_up(timeout)
        self._onboard()
        self._mqtt()

    def logs(self) -> str:
        if self.container is None:
            return ""
        return self._docker("logs", self.container, timeout=60, check=False)

    def save_log(self, path: Path) -> None:
        """Home Assistant's own log, next to the run's log."""
        if self.container is None:
            return
        with contextlib.suppress(ServiceError):
            self._docker(
                "cp", f"{self.container}:/config/home-assistant.log", str(path), timeout=60
            )

    def close(self) -> None:
        if self.container is not None:
            self._docker("rm", "--force", "--volumes", self.container, timeout=120, check=False)
            self.container = None

    # --- HTTP -----------------------------------------------------------------------

    def _call(
        self, method: str, path: str, body: Any = None, form: bool = False, auth: bool = True,
        timeout: float = 600,
    ) -> Any:  # fmt: skip
        headers = {}
        data = None
        if body is not None:
            if form:
                data = urllib.parse.urlencode(body).encode()
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
        if auth and self.refresh and self.clock - self.token_at > TOKEN_S:
            self._refresh()
        for attempt in range(2):
            if auth:
                headers["Authorization"] = f"Bearer {self.token}"
            request = urllib.request.Request(self.url + path, data, headers, method=method)
            try:
                with _opener.open(request, timeout=timeout) as answer:
                    raw = answer.read()
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as exc:
                # An access token lasts 30 minutes of Home Assistant's clock: hours
                # go by in seconds here
                if exc.code == 401 and auth and attempt == 0 and self.refresh:
                    self._refresh()
                    continue
                detail = exc.read().decode("utf-8", "replace")[:300]
                raise ServiceError(
                    f"Home Assistant: {method} {path}: {exc.code} {detail}"
                ) from None
        raise AssertionError("unreachable")

    def _wait_up(self, timeout: float) -> None:
        end = time.monotonic() + timeout
        while True:
            with contextlib.suppress(OSError, ServiceError, ValueError):
                if self._call("GET", "/api/onboarding", auth=False, timeout=5) is not None:
                    return
            if time.monotonic() > end:
                raise ServiceError(
                    f"Home Assistant did not answer within {timeout:g} s. "
                    f"Its last lines:\n{self.logs()[-1500:]}"
                )
            state = self._docker("inspect", "--format", "{{.State.Status}}", self.name, check=False)
            if state not in ("running", "created"):
                raise ServiceError(
                    f"Home Assistant stopped. Its last lines:\n{self.logs()[-1500:]}"
                )
            time.sleep(0.5)

    def _onboard(self) -> None:
        """Create the owner (a password nobody needs: the container is thrown away)."""
        user = {
            "client_id": CLIENT_ID, "name": "domIOT", "username": USER,
            "password": secrets.token_urlsafe(16), "language": "en",
        }  # fmt: skip
        code = self._call("POST", "/api/onboarding/users", user, auth=False)["auth_code"]
        grant = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID}
        tokens = self._call("POST", "/auth/token", grant, form=True, auth=False)
        self.token, self.refresh = tokens["access_token"], tokens["refresh_token"]
        # The API answers before every integration is set up: domiot_clock too
        end = time.monotonic() + 120
        while True:
            try:
                self.clock = self.token_at = self.now()
                return
            except ServiceError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.5)

    def _refresh(self) -> None:
        grant = {
            "grant_type": "refresh_token", "refresh_token": self.refresh, "client_id": CLIENT_ID,
        }  # fmt: skip
        self.token = self._call("POST", "/auth/token", grant, form=True, auth=False)["access_token"]
        self.token_at = self.clock

    def _mqtt(self) -> None:
        """The MQTT integration, on the run's Mosquitto (its configuration flow, as
        the user interface does it)."""
        flow = self._call("POST", "/api/config/config_entries/flow", {"handler": "mqtt"})
        for _ in range(5):
            if flow.get("type") == "create_entry":
                self._call("POST", "/api/domiot/mqtt", {})  # domiot's sync messages
                return
            if flow.get("type") != "form":
                raise ServiceError(f"Home Assistant's MQTT set-up: {flow}")
            answer = _fill(flow.get("data_schema") or [], MQTT_SETTINGS)
            flow = self._call("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", answer)
        raise ServiceError(f"Home Assistant's MQTT set-up did not finish: {flow}")

    # --- The clock ------------------------------------------------------------------

    def now(self) -> float:
        return float(self._call("GET", "/api/domiot/clock")["now"])

    def advance(self, to_unix: float, sync: int = 0, quiet: bool = False) -> int:
        """Move the clock to to_unix (never back), after Home Assistant got domiot's
        sync message number ``sync`` (broker.Subscriber.sync); the number of stops.
        ``quiet``: the chip sleeps, first let Home Assistant finish with the ESPHome
        devices that were connected (what they sent before going to sleep)."""
        body = {"to": to_unix, "sync": sync, "quiet": quiet}
        done = self._call("POST", "/api/domiot/advance", body)
        for name, count in done.get("stops") or []:
            self.stop_names[str(name)] += int(count)
        self.clock = float(done["now"])
        return int(done["steps"])

    def add_esphome(self, mac: str, name: str, title: str, noise_psk: str) -> None:
        """The ESPHome integration for one device, as if it had been added from the
        user interface. The device dials in (api: outgoing_connection): Home
        Assistant cannot reach it on the closed network."""
        body = {"mac": mac, "name": name, "title": title, "noise_psk": noise_psk}
        self._call("POST", "/api/domiot/esphome", body)

    def add_assist(self, language: str, stt: tuple[str, int], tts: tuple[str, int]) -> dict:
        """Assist on the run's Whisper and Piper (M11): their Wyoming entries, then
        the preferred pipeline on them, in ``language``."""
        body = {"language": language, "stt": list(stt), "tts": list(tts)}
        return dict(self._call("POST", "/api/domiot/assist", body))

    def states(self) -> list[StateChange]:
        """The state changes of devices' entities (ESPHome) since the last call."""
        items = self._call("GET", f"/api/domiot/states?since={self.states_seen}")
        self.states_seen += len(items)
        return [
            StateChange(
                float(item["time"]), str(item["entity_id"]),
                str(item.get("old") or ""), str(item.get("new") or ""),
            )
            for item in items
        ]  # fmt: skip

    def notifications(self) -> list[Notification]:
        """The persistent notifications created or updated since the last call."""
        items = self._call("GET", f"/api/domiot/notifications?since={self.seen}")
        self.seen += len(items)
        return [
            Notification(
                float(item["time"]),
                str(item.get("notification_id") or ""),
                str(item.get("title") or ""),
                str(item.get("message") or ""),
            )
            for item in items
        ]


def _fill(schema: list[dict], values: dict[str, Any]) -> dict[str, Any]:
    """An answer to a configuration flow's form: the values given, else each
    required field's default, a boolean false, the first choice of a list."""
    answer: dict[str, Any] = {}
    for field in schema:
        name = str(field.get("name"))
        if field.get("type") == "expandable":  # a section: a dictionary of its own
            answer[name] = _fill(field.get("schema") or [], values)
        elif name in values:
            answer[name] = values[name]
        elif "default" in field:
            answer[name] = field["default"]
        elif field.get("required"):
            selector = field.get("selector") or {}
            if "boolean" in selector:
                answer[name] = False
            elif options := (selector.get("select") or {}).get("options"):
                first = options[0]
                answer[name] = first["value"] if isinstance(first, dict) else first
    return answer


# Never through a proxy: Home Assistant is on 127.0.0.1
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
