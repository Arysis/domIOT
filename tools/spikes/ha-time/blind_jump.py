"""Spike A1: jump the clock of a real Home Assistant, then wake it up.

Checks that a `for: 12:00:00` automation, a time condition (08:00-22:00 in
Paris) and the history all follow the simulated clock.
"""

import asyncio
import time
from datetime import UTC, datetime

import aiohttp
from common import Socket, onboard, set_time, start_hass


def utc(*args) -> float:
    return datetime(*args, tzinfo=UTC).timestamp()


async def main() -> None:
    set_time(utc(2027, 1, 11, 6, 0))  # 07:00 in Paris
    t0 = time.time()
    hass = start_hass("blind_jump.log")
    try:
        async with aiohttp.ClientSession() as http:
            ha = await Socket.open(http, await onboard(http))
            print(f"HA up after {time.time() - t0:.1f} s real")
            await ha.turn_on("input_boolean.porte")
            set_time(utc(2027, 1, 11, 18, 0, 20))  # 12 h later, plus 15 s
            await asyncio.sleep(1)
            await ha.call(type="ping")  # wakes HA's event loop: overdue timers run
            await asyncio.sleep(1)
            states = await ha.states()
            print("door open at", states["input_boolean.porte"]["last_changed"])
            print(
                "for: 12 h fired at", states["automation.porte_12h"]["attributes"]["last_triggered"]
            )

            set_time(utc(2027, 1, 11, 22, 30))  # 23:30 in Paris: no notification
            await ha.turn_on("input_boolean.courrier")
            await ha.call(
                type="call_service",
                domain="input_boolean",
                service="turn_off",
                target={"entity_id": "input_boolean.courrier"},
            )
            set_time(utc(2027, 1, 12, 9, 15))  # 10:15 in Paris: notification
            await ha.turn_on("input_boolean.courrier")
            await asyncio.sleep(1)
            notes = sorted(k for k in await ha.notifications() if k.startswith("courrier"))
            print("mail notifications (HHMM, Paris):", notes)
            print(f"27 simulated hours in {time.time() - t0:.1f} s real")
    finally:
        hass.terminate()
        hass.wait(timeout=60)


asyncio.run(main())
