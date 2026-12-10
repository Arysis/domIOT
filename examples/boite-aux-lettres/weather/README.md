# Weather of the example

`pvgis.csv`: hourly irradiance on the panel's plane for 2020, from PVGIS 5.3
(radiation database PVGIS-SARAH3), downloaded on 2026-12-10 from
<https://re.jrc.ec.europa.eu/api/v5_3/seriescalc?lat=45&lon=0.5&startyear=2020&endyear=2020&angle=30&aspect=0&outputformat=csv>
(latitude 45, longitude 0.5, tilt 30°, facing south). `python tools/fetch_pvgis.py
examples/boite-aux-lettres` downloads it again.

PVGIS © European Union, 2001-2026. Reuse is authorised provided the source is
acknowledged (Commission Decision 2011/833/EU).
