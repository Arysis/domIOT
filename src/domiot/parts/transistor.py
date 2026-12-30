"""A transistor used as a switch: its base or gate on the pin, the load on its collector or
drain. An NPN or an N-channel one conducts while the pin is high, a PNP or a P-channel one
while it is low. It is on or off, or follows the PWM: domIOT computes no gain."""

from __future__ import annotations

from . import Env, load

ACTIVE_LOW = ("pnp", "pmos")


class Model(load.Model):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.active_low = part.get("kind", "npn") in ACTIVE_LOW
