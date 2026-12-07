"""Spike A2: move the clock to Home Assistant's next timer, never past it.

The domiot_clock custom component reports the next timer of HA's event loop;
the orchestrator sets the simulated clock to it, which also wakes HA, and
repeats. Measures how late a `for: 12:00:00` automation fires and how long
12 simulated hours take.
"""

import asyncio
import time
from collections import Counter
from datetime import UTC, datetime

import aiohttp
from common import Socket, onboard, set_time, start_hass


async def main() -> None:
    set_time(datetime(2027, 1, 11, 6, 0, tzinfo=UTC).timestamp())
    hass = start_hass("step_to_timers.log")
    try:
        async with aiohttp.ClientSession() as http:
            ha = await Socket.open(http, await onboard(http))
            await ha.turn_on("input_boolean.porte")
            await asyncio.sleep(0.2)
            on = datetime.fromisoformat((await ha.states())["input_boolean.porte"]["last_changed"])
            due = on.timestamp() + 12 * 3600
            steps, t0, lengths = 0, time.time(), Counter()
            while True:
                info = await ha.call(type="domiot/next_timer")
                if info["now"] >= due + 60:
                    break
                step_to = min(max(info["next"] or due + 60, info["now"]), due + 60)
                lengths[round(step_to - info["now"])] += 1
                set_time(step_to)
                steps += 1
            fired = (await ha.states())["automation.porte_12h"]["attributes"]["last_triggered"]
            late_ms = (datetime.fromisoformat(fired).timestamp() - due) * 1000
            print(
                f"door open at {on.isoformat()}, for: 12 h fired at {fired}: {late_ms:.1f} ms late"
            )
            print(f"12 h in {steps} steps, {time.time() - t0:.1f} s real")
            print("most common steps (s):", lengths.most_common(6))
    finally:
        hass.terminate()
        hass.wait(timeout=60)


asyncio.run(main())
