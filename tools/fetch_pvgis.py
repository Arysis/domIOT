#!/usr/bin/env python3
"""Save a project's PVGIS hourly irradiance, for the energy model (M3b, ADR 0003).

Downloads one year of hourly data from PVGIS (the European Commission's Joint
Research Centre, https://re.jrc.ec.europa.eu/pvg_tools/) for the scenario's location
and the panel's tilt and azimuth, and saves it as the project's weather/pvgis.csv,
unchanged: its header names the place, the plane and the radiation database. domiot
run reads G(i), the irradiance on the panel's plane, hour by hour; the scenario's
weather actions (cloudy, overcast) scale it. The file stays in the project, so runs
and the CI never depend on the service.

Usage: fetch_pvgis.py PROJECT [--scenario NAME] [--year 2020]
"""

import argparse
import sys
import urllib.request
from pathlib import Path

from domiot import units, yaml12

API = "https://re.jrc.ec.europa.eu/api/v5_3/seriescalc"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument(
        "--scenario", help="the scenario whose location to use (default: the first)"
    )
    parser.add_argument("--year", type=int, default=2020, help="PVGIS year (2005 to 2023)")
    args = parser.parse_args()
    project = yaml12.load((args.project / "domiot.yaml").read_text(encoding="utf-8"))
    scenarios = sorted((args.project / "scenarios").glob("*.yaml"))
    if args.scenario:
        scenarios = [args.project / "scenarios" / f"{args.scenario}.yaml"]
    location = None
    for path in scenarios:
        location = (yaml12.load(path.read_text(encoding="utf-8")) or {}).get("location")
        if location:
            break
    if not location:
        print("no scenario gives a location: {lat: ..., lon: ...}", file=sys.stderr)
        return 1
    panel = next((p for p in project.get("parts") or [] if p.get("type") == "solar_panel"), {})
    tilt = float(units.parse(str(panel.get("tilt", "30 deg"))).to("deg"))
    # domIOT: 180 deg = south; PVGIS: 0 = south, 90 = west, -90 = east
    azimuth = float(units.parse(str(panel.get("azimuth", "180 deg"))).to("deg")) - 180
    url = (
        f"{API}?lat={location['lat']}&lon={location['lon']}&startyear={args.year}"
        f"&endyear={args.year}&angle={tilt:g}&aspect={azimuth:g}&outputformat=csv"
    )
    print(f"GET {url}")
    with urllib.request.urlopen(url, timeout=60) as answer:
        data = answer.read()
    if b"G(i)" not in data:
        print(data[:500].decode("utf-8", "replace"), file=sys.stderr)
        return 1
    out = args.project / "weather" / "pvgis.csv"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(data)
    print(f"saved {out} ({len(data.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
