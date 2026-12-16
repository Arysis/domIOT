"""domIOT: Home Assistant on the simulated clock (ADR 0014).

Home Assistant runs under libfaketime, whose clock follows a file
(``FAKETIME_TIMESTAMP_FILE``). This component writes that file itself, inside the
container, so that the orchestrator only sends one request per move, also through
Docker Desktop on Windows, where a shared file would be slow:

- ``POST /api/domiot/advance {"to": unix_seconds, "sync": n}`` moves the clock to
  ``to``, timer by timer: never past Home Assistant's next timer, and after each
  move it lets Home Assistant run what became due. It never moves the clock back.
  With ``sync``, it first waits until Home Assistant's MQTT client has received
  domiot's n-th sync message: by then it has received every message that the
  firmware sent before it, which it handles before the clock moves on.
- ``POST /api/domiot/mqtt``: subscribe to domiot's sync messages, once MQTT is set up.
- ``GET /api/domiot/clock``: the time now and of the next timer.
- ``GET /api/domiot/notifications?since=N``: the persistent notifications created
  or updated since the N-th one, with their simulated time.
- ``POST /api/domiot/esphome {"mac", "name", "title", "noise_psk"}``: the ESPHome
  integration for one device, as the user interface would add it (M7). The device
  dials in (``api: outgoing_connection``) on port 6054.
- ``POST /api/domiot/assist {"stt": [host, port], "tts": [host, port], "language"}``:
  the Wyoming speech-to-text and text-to-speech services of the run, as the user
  interface would add them, and the preferred Assist pipeline on them (M11).
- ``GET /api/domiot/states?since=N``: the state changes of ESPHome entities (and of
  those listed under ``domiot_clock: watch:``) since
  the N-th one, with their simulated time.

Between two moves the clock ticks at real speed ("@" timestamps of libfaketime),
as it does while the chip is awake and talks to Home Assistant.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import HomeAssistantView
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant, callback

DOMAIN = "domiot_clock"
SYNC_TOPIC = "domiot-run/sync"  # broker.Subscriber.SYNC_TOPIC
SYNC_WAIT_S = 5.0
QUIET_WAIT_S = 3.0
_LOGGER = logging.getLogger(__name__)
CLOCK_FILE = os.environ.get("FAKETIME_TIMESTAMP_FILE", "/tmp/domiot/faketime")
# A move lets Home Assistant run at most this many loop turns before the next one
SETTLE_TURNS = 50
STUCK_TURNS = 200
# Housekeeping timers that come back every few seconds and change nothing a
# scenario can see: the clock does not stop for each of them, they run at the next
# stop, at most LAZY_S (5 minutes) late: on a grid of LAZY_S of the simulated clock,
# so that they all run at the same stop. Any other timer stops the clock exactly (automations
# with for:, time triggers, sun, delays, debouncers...). Without this list, 12
# simulated hours take 57,000 stops instead of about 1,300.
LAZY_S = float(os.environ.get("DOMIOT_HA_LAZY_S", "300"))
LAZY = (
    "Recorder commit",  # every commit_interval (5 s by default)
    "DeviceTracker.async_update_stale",  # every 5 s
    "AsyncEngine._async_cache_cleanup",  # zeroconf, every 10 s
    "Store._async_schedule_callback_delayed_write",  # .storage files
    "_StoreManager._async_cleanup",
    "RequestHandler._process_keepalive",  # HTTP keep-alive of domiot's own requests
    "Connector._cleanup",  # aiohttp's idle connections
    "_async_misc",  # MQTT client housekeeping, every second (pings: Mosquitto runs on real time)
    "Server._monitor_api",  # go2rtc, every 10 s
    "sleep in Server._watchdog",  # go2rtc's process watchdog
    "timeout in Server._watchdog",
    "TimeoutHandle.",  # aiohttp's client timeouts: they only fire for a request that hangs
    # The sun's elevation and azimuth attributes, every few minutes; sunrise and sunset
    # triggers have timers of their own, which still stop the clock exactly
    "Sun.update_sun_position",
    "EntityPlatform._async_handle_interval_callback",  # polled entities (scan_interval)
    "Recorder queue watcher",  # every 5 min, like the four below
    "Recorder._async_five_minute_tasks",
    "update tokens",  # cameras and images
    "BluetoothManager._async_check_unavailable",
    # ESPHome: Home Assistant tries to reach a device on its own every 15 to 60 s,
    # in vain on the closed network; the device dials in when it is awake
    "ReconnectLogic.",
    "ZeroconfWake.",
)


def write_clock(unix_s: float) -> None:
    """Move libfaketime's clock to unix_s; it ticks on from there."""
    text = datetime.fromtimestamp(unix_s, UTC).strftime("@%Y-%m-%d %H:%M:%S.%f\n")
    tmp = CLOCK_FILE + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(text)
    os.replace(tmp, CLOCK_FILE)  # never a half-written file for the other threads


def _lazy(handle: asyncio.TimerHandle) -> bool:
    text = repr(handle._callback) + " " + timer_name(handle)  # type: ignore[attr-defined]
    return any(name in text for name in LAZY)


def earliest(
    loop: asyncio.AbstractEventLoop, lazy: bool = False
) -> tuple[float, asyncio.TimerHandle] | None:
    """Wall time (simulated) of the event loop's earliest timer, and the timer; with
    lazy, a housekeeping timer counts LAZY_S later than it is due."""
    # _scheduled is private to asyncio, unchanged for ten years: tested in domIOT's CI
    now, wall = loop.time(), time.time()

    def due(h: asyncio.TimerHandle) -> float:
        at = wall + (h.when() - now)
        if lazy and _lazy(h):
            # On a grid of LAZY_S: the housekeeping timers wait for the same stop
            # instead of one stop each, a few seconds apart
            at = math.ceil(at / LAZY_S) * LAZY_S
        return at

    pending = [(due(h), h) for h in loop._scheduled if not h.cancelled()]  # type: ignore[attr-defined]
    if not pending:
        return None
    return min(pending, key=lambda item: item[0])


def next_timer(loop: asyncio.AbstractEventLoop) -> float | None:
    found = earliest(loop)
    return None if found is None else found[0]


def timer_name(handle: asyncio.TimerHandle) -> str:
    """What a timer runs, shortly: 'Recorder._async_five_minute_tasks'."""
    callback = handle._callback  # type: ignore[attr-defined]
    args = handle._args  # type: ignore[attr-defined]
    name = getattr(callback, "__name__", "")
    if name == "_set_result_unless_cancelled" and args:  # asyncio.sleep: who sleeps
        for item in getattr(args[0], "_callbacks", None) or []:
            task = getattr(item[0], "__self__", None)
            if isinstance(task, asyncio.Task):
                return "sleep in " + getattr(task.get_coro(), "__qualname__", "?")
    if name == "_weakref_handle" and args:  # aiohttp: (weakref to an object, method name)
        obj = args[0][0]() if args[0] else None
        return f"{type(obj).__qualname__}.{args[0][1]}" if obj is not None else name
    target = getattr(callback, "__self__", None)
    if isinstance(target, asyncio.Timeout):  # asyncio.timeout: whose task waits
        task = getattr(target, "_task", None)
        coro = task.get_coro() if isinstance(task, asyncio.Task) else None
        return "timeout in " + getattr(coro, "__qualname__", "?")
    if target is None and hasattr(callback, "job"):  # a time tracker called directly
        target = callback
    if job_name := getattr(target, "job_name", None):  # track_time_interval
        return str(job_name)
    if hasattr(target, "job"):  # HA's time trackers wrap the job they run
        target = target.job
    func = getattr(target, "target", None) or getattr(callback, "__func__", callback)
    return getattr(func, "__qualname__", None) or repr(callback)[:80]


async def settle(loop: asyncio.AbstractEventLoop) -> None:
    """Let the loop run what is ready or due, a few turns at most."""
    for _ in range(SETTLE_TURNS):
        await asyncio.sleep(0)
        ready = len(loop._ready)  # type: ignore[attr-defined]
        nxt = next_timer(loop)
        if ready == 0 and (nxt is None or nxt > time.time()):
            return


class Clock:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.lock = asyncio.Lock()
        self.notifications: list[dict[str, Any]] = []
        self.sync_seen = 0
        self.sync_event = asyncio.Event()
        self.subscribed = False
        self.states: list[dict[str, Any]] = []
        self.watch: set[str] = set()  # entities whose changes count, besides ESPHome's

    async def subscribe(self) -> None:
        if self.subscribed:
            return
        from homeassistant.components import mqtt  # loaded with its configuration entry

        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            raise RuntimeError("MQTT is not available")
        await mqtt.async_subscribe(self.hass, SYNC_TOPIC, self.on_sync)
        self.subscribed = True

    @callback
    def on_sync(self, message: Any) -> None:
        try:
            self.sync_seen = max(self.sync_seen, int(message.payload or 0))
        except ValueError:
            return
        self.sync_event.set()

    async def wait_sync(self, n: int) -> bool:
        end = time.monotonic() + SYNC_WAIT_S
        while self.sync_seen < n:
            self.sync_event.clear()
            left = end - time.monotonic()
            if left <= 0:
                _LOGGER.warning("domiot_clock: sync message %s did not come", n)
                return False
            try:
                await asyncio.wait_for(self.sync_event.wait(), left)
            except TimeoutError:
                pass
        await settle(self.hass.loop)  # what came with it
        return True

    async def wait_esphome_quiet(self) -> None:
        """Until no ESPHome device is connected: a device closes its connection
        when it goes to sleep, after what it sent (at most QUIET_WAIT_S)."""
        end = time.monotonic() + QUIET_WAIT_S
        while time.monotonic() < end:
            entries = self.hass.config_entries.async_entries("esphome")
            if not any(getattr(getattr(e, "runtime_data", None), "available", False)
                       for e in entries):  # fmt: skip
                break
            await asyncio.sleep(0.02)
        await settle(self.hass.loop)

    async def advance(self, to: float, sync: int = 0, quiet: bool = False) -> dict[str, Any]:
        loop = self.hass.loop
        if sync and self.subscribed:
            await self.wait_sync(sync)
        if quiet:
            await self.wait_esphome_quiet()
        steps = 0
        stops: Counter[str] = Counter()
        stuck: Counter[str] = Counter()
        async with self.lock:
            while (now := time.time()) < to:
                found = earliest(loop, lazy=True)
                step = to if found is None else min(max(found[0], now), to)
                if step > now:
                    write_clock(step)
                    steps += 1
                    stuck.clear()
                    if found is not None and step < to:
                        stops[timer_name(found[1])] += 1
                elif found is not None:
                    # A timer already due that the loop does not run: let it be
                    # late rather than spin for ever
                    name = timer_name(found[1])
                    stuck[name] += 1
                    if stuck[name] > STUCK_TURNS:
                        _LOGGER.warning("domiot_clock: %s stays due, the clock moves on", name)
                        write_clock(min(now + 1.0, to))
                        stuck.clear()
                await settle(loop)
        # The timers that cost the most stops: what to add to LAZY when it is slow
        return {"now": time.time(), "steps": steps, "stops": stops.most_common(5)}

    @callback
    def on_notifications(self, update_type: Any, notifications: dict[str, Any]) -> None:
        if update_type not in ("added", "updated"):  # a StrEnum
            return
        for item in notifications.values():
            created = item.get("created_at")
            self.notifications.append(
                {
                    "notification_id": item.get("notification_id"),
                    "title": item.get("title"),
                    "message": item.get("message"),
                    "created_at": created.isoformat() if created else None,
                    "time": time.time(),
                }
            )

    @callback
    def on_state(self, event: Any) -> None:
        """A state change of an ESPHome entity, or of one the project watches
        (``domiot_clock: watch:``), not its attributes alone."""
        entity_id = event.data.get("entity_id", "")
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is None or (old is not None and old.state == new.state):
            return
        from homeassistant.helpers import entity_registry as er

        if entity_id not in self.watch:
            entry = er.async_get(self.hass).async_get(entity_id)
            if entry is None or entry.platform != "esphome":
                return
        self.states.append(
            {
                "entity_id": entity_id,
                "old": None if old is None else old.state,
                "new": new.state,
                "time": time.time(),
            }
        )

    async def add_esphome(self, body: dict[str, Any]) -> dict[str, Any]:
        """The ESPHome entry of one device, as its configuration flow makes it."""
        from types import MappingProxyType

        from homeassistant.config_entries import SOURCE_USER, ConfigEntry
        from homeassistant.helpers.device_registry import format_mac

        mac = format_mac(str(body["mac"]))
        for entry in self.hass.config_entries.async_entries("esphome"):
            if entry.unique_id == mac:
                return {"entry_id": entry.entry_id, "state": str(entry.state)}
        entry = ConfigEntry(
            data={
                # Home Assistant cannot reach the device: it dials in
                "host": "127.0.0.1",
                "port": 6053,
                "password": "",
                "noise_psk": str(body.get("noise_psk") or ""),
                "device_name": str(body["name"]),
            },
            discovery_keys=MappingProxyType({}),
            domain="esphome",
            minor_version=1,
            options={"allow_service_calls": False},
            source=SOURCE_USER,
            subentries_data=None,
            title=str(body.get("title") or body["name"]),
            unique_id=mac,
            version=1,
        )
        await self.hass.config_entries.async_add(entry)
        return {"entry_id": entry.entry_id, "state": str(entry.state)}

    async def add_assist(self, body: dict[str, Any]) -> dict[str, Any]:
        """Wyoming STT and TTS, then the preferred pipeline on them, in the language."""
        from homeassistant.components.assist_pipeline.pipeline import (
            async_get_pipeline,
            async_update_pipeline,
        )
        from homeassistant.config_entries import SOURCE_USER
        from homeassistant.helpers import entity_registry as er

        language = str(body.get("language") or self.hass.config.language)
        engines: dict[str, str] = {}
        for kind in ("stt", "tts"):
            host, port = body[kind]
            entry = next(
                (e for e in self.hass.config_entries.async_entries("wyoming")
                 if e.data.get("host") == host and int(e.data.get("port", 0)) == int(port)),
                None,
            )  # fmt: skip
            if entry is None:
                result = await self.hass.config_entries.flow.async_init(
                    "wyoming", context={"source": SOURCE_USER},
                    data={"host": str(host), "port": int(port)},
                )  # fmt: skip
                entry = result.get("result")
                if entry is None:
                    raise web.HTTPBadGateway(
                        text=f"Wyoming {host}:{port}: {result.get('errors') or result}"
                    )
            found: list[str] = []
            end = time.monotonic() + 60
            while not found and time.monotonic() < end:  # the entry sets its entities up
                await asyncio.sleep(0.1)
                found = [
                    e.entity_id
                    for e in er.async_entries_for_config_entry(
                        er.async_get(self.hass), entry.entry_id
                    )
                    if e.domain == kind
                ]
            if not found:
                raise web.HTTPBadGateway(text=f"Wyoming {host}:{port} gave no {kind} entity")
            engines[kind] = found[0]
        # Piper's languages are fr_FR and the like: the first one of the language
        from homeassistant.components.tts.const import DATA_COMPONENT

        entity = self.hass.data[DATA_COMPONENT].get_entity(engines["tts"])
        choices = list(getattr(entity, "supported_languages", None) or [])
        tts_language = next(
            (c for c in choices if c.replace("-", "_").split("_")[0] == language), language
        )
        pipeline = async_get_pipeline(self.hass)
        await async_update_pipeline(
            self.hass, pipeline, language=language, conversation_language=language,
            stt_engine=engines["stt"], stt_language=language,
            tts_engine=engines["tts"], tts_language=tts_language,
        )  # fmt: skip
        return {"pipeline": pipeline.id, **engines, "tts_language": tts_language}


class AdvanceView(HomeAssistantView):
    url = "/api/domiot/advance"
    name = "api:domiot:advance"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def post(self, request: web.Request) -> web.Response:
        body = await request.json()
        to, sync = float(body["to"]), int(body.get("sync", 0))
        return self.json(await self.clock.advance(to, sync, bool(body.get("quiet"))))


class MqttView(HomeAssistantView):
    url = "/api/domiot/mqtt"
    name = "api:domiot:mqtt"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def post(self, request: web.Request) -> web.Response:
        await self.clock.subscribe()
        return self.json({"topic": SYNC_TOPIC})


class ClockView(HomeAssistantView):
    url = "/api/domiot/clock"
    name = "api:domiot:clock"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def get(self, request: web.Request) -> web.Response:
        return self.json({"now": time.time(), "next": next_timer(self.clock.hass.loop)})


class NotificationsView(HomeAssistantView):
    url = "/api/domiot/notifications"
    name = "api:domiot:notifications"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def get(self, request: web.Request) -> web.Response:
        since = int(request.query.get("since", "0"))
        return self.json(self.clock.notifications[since:])


class EsphomeView(HomeAssistantView):
    url = "/api/domiot/esphome"
    name = "api:domiot:esphome"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def post(self, request: web.Request) -> web.Response:
        return self.json(await self.clock.add_esphome(await request.json()))


class AssistView(HomeAssistantView):
    url = "/api/domiot/assist"
    name = "api:domiot:assist"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def post(self, request: web.Request) -> web.Response:
        return self.json(await self.clock.add_assist(await request.json()))


class StatesView(HomeAssistantView):
    url = "/api/domiot/states"
    name = "api:domiot:states"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def get(self, request: web.Request) -> web.Response:
        since = int(request.query.get("since", "0"))
        return self.json(self.clock.states[since:])


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    clock = Clock(hass)
    clock.watch = {str(e) for e in ((config.get(DOMAIN) or {}).get("watch") or [])}
    persistent_notification.async_register_callback(hass, clock.on_notifications)
    hass.bus.async_listen(EVENT_STATE_CHANGED, clock.on_state)
    views = (
        AdvanceView(clock), MqttView(clock), ClockView(clock), NotificationsView(clock),
        EsphomeView(clock), StatesView(clock), AssistView(clock),
    )  # fmt: skip
    for view in views:
        hass.http.register_view(view)
    hass.data[DOMAIN] = clock
    return True
