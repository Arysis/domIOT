"""Tell the domIOT orchestrator when Home Assistant's next timer is due.

Spike only. The websocket command ``domiot/next_timer`` returns the wall-clock
time (Unix seconds, on the simulated clock) of the earliest timer of HA's event
loop, so that the orchestrator can move the clock to it and never past it.
"""

import time

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback


@websocket_api.websocket_command({vol.Required("type"): "domiot/next_timer"})
@callback
def ws_next_timer(hass, connection, msg):
    loop = hass.loop
    # _scheduled is private to asyncio, but has not changed in ten years
    pending = [h.when() for h in loop._scheduled if not h.cancelled()]
    when = min(pending) if pending else None
    connection.send_result(
        msg["id"],
        {
            "now": time.time(),
            "next": None if when is None else time.time() + (when - loop.time()),
            "count": len(pending),
        },
    )


async def async_setup(hass: HomeAssistant, config) -> bool:
    websocket_api.async_register_command(hass, ws_next_timer)
    return True
