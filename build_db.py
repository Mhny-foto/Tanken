#!/usr/bin/env python3
"""Baut spritpreise.duckdb aus den Tankerkönig-CSVs, nur für die Orte in orte.json.

Aufruf:  .venv/bin/python build_db.py && .venv/bin/python build_charts.py
Die CSV-Dateien werden nur gelesen; die Datenbank wird jedes Mal neu erstellt.
"""
import json
import os
from pathlib import Path

import duckdb

BASE = Path(__file__).resolve().parent
DATA = BASE / "tankerkoenig-data"
DB = BASE / "spritpreise.duckdb"

orte = json.loads((BASE / "orte.json").read_text())

tmp = DB.with_suffix(".tmp")
tmp.unlink(missing_ok=True)
con = duckdb.connect(str(tmp))
con.execute("SET threads=6; SET memory_limit='6GB'; SET TimeZone='Europe/Berlin'")

con.execute("CREATE TABLE places (place_id INTEGER, name VARCHAR, lat DOUBLE, lon DOUBLE, km DOUBLE)")
con.executemany("INSERT INTO places VALUES (?, ?, ?, ?, ?)",
                [(i, o["name"], o["lat"], o["lon"], o["km"]) for i, o in enumerate(orte)])

# Neuester bekannter Stand je Tankstelle, danach Umkreisfilter (Haversine).
con.execute(f"""
CREATE TEMP TABLE latest AS
WITH s AS (
  SELECT uuid::UUID AS uuid, trim(name) AS name, nullif(trim(brand), '') AS brand,
         trim(street) AS street, trim(house_number) AS house_number, post_code, trim(city) AS city,
         latitude::DOUBLE AS latitude, longitude::DOUBLE AS longitude, openingtimes_json,
         regexp_extract(filename, '(\\d{{4}}-\\d\\d-\\d\\d)-stations', 1)::DATE AS last_seen
  FROM read_csv('{DATA}/stations/*/*/*-stations.csv', header=true, all_varchar=true,
                delim=',', quote='"', escape='"', filename=true)
)
SELECT unnest(max_by(s, last_seen)) FROM s GROUP BY s.uuid
""")
# Eine Tankstelle kann zu mehreren Orten gehören, wenn sich Umkreise überschneiden.
con.execute("""
CREATE TABLE station_places AS
SELECT * EXCLUDE (km) FROM (
  SELECT l.uuid AS station_uuid, p.place_id, p.km,
         2 * 6371 * asin(sqrt(pow(sin(radians(l.latitude - p.lat) / 2), 2)
           + cos(radians(p.lat)) * cos(radians(l.latitude)) * pow(sin(radians(l.longitude - p.lon) / 2), 2))) AS distance_km
  FROM latest l, places p)
WHERE distance_km <= km
ORDER BY place_id, distance_km
""")
con.execute("CREATE TABLE stations AS SELECT * FROM latest WHERE uuid IN (SELECT station_uuid FROM station_places)")

# *_change: 0 = unverändert, 1 = geändert, 2 = entfallen, 3 = neu.
# Preise <= 0 sind keine echten Preise und werden NULL.
con.execute(f"""
CREATE TABLE prices AS
SELECT p.date::TIMESTAMPTZ AS ts, p.station_uuid::UUID AS station_uuid,
       CASE WHEN p.diesel > 0 THEN p.diesel END AS diesel,
       CASE WHEN p.e5 > 0 THEN p.e5 END AS e5,
       CASE WHEN p.e10 > 0 THEN p.e10 END AS e10,
       p.dieselchange AS diesel_change, p.e5change AS e5_change, p.e10change AS e10_change
FROM read_csv('{DATA}/prices/*/*/*-prices.csv', header=true, delim=',',
  columns={{'date':'VARCHAR','station_uuid':'VARCHAR','diesel':'DECIMAL(6,3)','e5':'DECIMAL(6,3)',
           'e10':'DECIMAL(6,3)','dieselchange':'UTINYINT','e5change':'UTINYINT','e10change':'UTINYINT'}}) p
WHERE p.station_uuid IN (SELECT uuid::VARCHAR FROM stations)
ORDER BY station_uuid, ts
""")
for name, n in con.execute("SELECT name, count(station_uuid) FROM places LEFT JOIN station_places USING (place_id) GROUP BY ALL ORDER BY min(place_id)").fetchall():
    print(f"{name}: {n} Tankstellen")
n_s = con.execute("SELECT count(*) FROM stations").fetchone()[0]
n_p, lo, hi = con.execute("SELECT count(*), min(ts)::VARCHAR, max(ts)::VARCHAR FROM prices").fetchone()
con.close()
os.replace(tmp, DB)
print(f"{n_s} Tankstellen, {n_p} Preismeldungen, {lo} bis {hi}, {DB.stat().st_size / 1e6:.1f} MB")
