"""Shared by the two spike scripts: start Home Assistant on a fake clock."""

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime

import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
FAKETIME_FILE = os.path.join(HERE, "faketime.txt")
LIBFAKETIME = "/usr/lib/x86_64-linux-gnu/faketime/libfaketimeMT.so.1"
URL = "http://127.0.0.1:8123"
CLIENT = URL + "/"


def set_time(ts: float) -> None:
    """Move the simulated clock to ``ts`` (Unix seconds); it keeps ticking from there."""
    text = datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    with open(FAKETIME_FILE, "w") as f:
        f.write(f"@{text}\n")


def start_hass(log_name: str) -> subprocess.Popen:
    env = dict(
        os.environ,
        TZ="UTC",
        LD_PRELOAD=LIBFAKETIME,
        FAKETIME_TIMESTAMP_FILE=FAKETIME_FILE,
        FAKETIME_NO_CACHE="1",
    )
    hass = os.path.join(os.path.dirname(sys.executable), "hass")
    log = open(os.path.join(HERE, log_name), "w")  # noqa: SIM115 - closed with the process
    return subprocess.Popen(
        [hass, "-c", os.path.join(HERE, "config")], env=env, stdout=log, stderr=subprocess.STDOUT
    )


async def onboard(http: aiohttp.ClientSession) -> str:
    """Wait for HA, create its owner and return an access token."""
    while True:
        try:
            async with http.get(URL + "/api/onboarding") as r:
                if r.status == 200:
                    break
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(0.5)
    user = {
        "client_id": CLIENT,
        "name": "spike",
        "username": "spike",
        "password": "spike-password-1",
        "language": "en",
    }
    async with http.post(URL + "/api/onboarding/users", json=user) as r:
        code = (await r.json())["auth_code"]
    grant = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT}
    async with http.post(URL + "/auth/token", data=grant) as r:
        return (await r.json())["access_token"]


class Socket:
    """Home Assistant's websocket API. Any message also wakes HA's event loop."""

    def __init__(self, ws):
        self.ws = ws
        self.n = 0

    @classmethod
    async def open(cls, http: aiohttp.ClientSession, token: str) -> "Socket":
        ws = await http.ws_connect(URL + "/api/websocket")
        await ws.receive_json()
        await ws.send_json({"type": "auth", "access_token": token})
        await ws.receive_json()
        return cls(ws)

    async def call(self, **msg):
        self.n += 1
        await self.ws.send_json({"id": self.n, **msg})
        while True:
            reply = await self.ws.receive_json()
            if reply.get("id") == self.n:
                return reply.get("result", reply)  # a ping gets a pong, not a result

    async def turn_on(self, entity_id: str) -> None:
        await self.call(
            type="call_service",
            domain="input_boolean",
            service="turn_on",
            target={"entity_id": entity_id},
        )

    async def states(self) -> dict:
        return {s["entity_id"]: s for s in await self.call(type="get_states")}

    async def notifications(self) -> dict:
        items = await self.call(type="persistent_notification/get")
        return {n["notification_id"]: n["message"] for n in items}
