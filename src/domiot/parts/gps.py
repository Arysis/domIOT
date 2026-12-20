"""GPS module (u-blox NEO-6M and the like) on a UART at 9600 baud: once a second, a
GGA and a RMC sentence at ``latitude``, ``longitude`` and ``altitude``, with a fix
of ``satellites``. The sentences carry the scenario's date and time; the emulator
repeats them between two pauses of the run, so their time moves by pauses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from . import Env, UartPart


def checksum(body: str) -> str:
    value = 0
    for char in body:
        value ^= ord(char)
    return f"{value:02X}"


def sentence(body: str) -> str:
    return f"${body}*{checksum(body)}\r\n"


def _angle(value: float, width: int, signs: str) -> tuple[str, str]:
    sign = signs[0] if value >= 0 else signs[1]
    value = abs(value)
    degrees = int(value)
    minutes = (value - degrees) * 60
    return f"{degrees:0{width}d}{minutes:07.4f}", sign


class Model(UartPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.lat = float(part.get("latitude", 45.0))
        self.lon = float(part.get("longitude", 0.5))
        self.alt = float(part.get("altitude", 50))
        self.sats = int(part.get("satellites", 8))

    def when(self, t_ns: int) -> datetime:
        start = self.env.world.start or datetime(2027, 1, 1, tzinfo=UTC)
        return (start + timedelta(microseconds=t_ns // 1000)).astimezone(UTC)

    def sentences(self, t_ns: int) -> str:
        now = self.when(t_ns)
        hms = now.strftime("%H%M%S") + ".00"
        lat, ns = _angle(self.lat, 2, "NS")
        lon, ew = _angle(self.lon, 3, "EW")
        gga = f"GPGGA,{hms},{lat},{ns},{lon},{ew},1,{self.sats:02d},0.9,{self.alt:.1f},M,47.0,M,,"
        rmc = f"GPRMC,{hms},A,{lat},{ns},{lon},{ew},0.00,0.00,{now.strftime('%d%m%y')},,,A"
        return sentence(gga) + sentence(rmc)

    def device(self, t_ns: int) -> dict[str, Any]:
        # The time to the second: the tables change (and are sent) at most once a second
        t_s = t_ns - t_ns % 10**9
        return {"stream": self.sentences(t_s).encode().hex(), "period_ms": 1000}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"latitude": self.lat, "longitude": self.lon}

    def text(self) -> str:
        return f"fix {self.lat:.5f}, {self.lon:.5f}"
