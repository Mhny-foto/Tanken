#!/usr/bin/env python3
"""Erzeugt spritpreise.html aus spritpreise.duckdb.  Aufruf: .venv/bin/python build_charts.py

Methode: Für jede Tankstelle wird alle 30 Minuten (xx:15, xx:45) der gerade gültige Preis
abgelesen. So zählt jede Tankstelle gleich, egal wie oft sie ihren Preis ändert.
Ein Preis gilt höchstens 7 Tage ohne neue Meldung. Jeder Ort aus orte.json und jedes Jahr
wird für sich ausgewertet.
Tankstellen, die typischerweise über 25 ct teurer sind als der Median am Ort (praktisch
nur Autobahn-Raststätten), stehen in der Tabelle, zählen aber nicht zum Durchschnitt.
Weicht ein Preis über 40 ct vom üblichen Abstand der Tankstelle ab, gilt er als Tippfehler.
"""
import html as htmllib
import itertools
import json
from pathlib import Path

import duckdb

BASE = Path(__file__).resolve().parent
CUT = "2026-04-01"  # ab hier praktisch nur noch eine Erhöhung am Tag, um 12 Uhr
con = duckdb.connect(str(BASE / "spritpreise.duckdb"), read_only=True)
con.execute("SET threads=6; SET memory_limit='6GB'; SET TimeZone='Europe/Berlin'")
con.execute("""
CREATE TEMP TABLE grid AS
WITH p AS (SELECT station_uuid, ts::TIMESTAMP AS t, diesel, e5, e10 FROM prices),
b AS (SELECT min(t)::DATE AS lo, max(t)::DATE AS hi FROM p),
g AS (SELECT s.station_uuid, x.t FROM (SELECT DISTINCT station_uuid FROM p) s,
      (SELECT unnest(generate_series(lo + INTERVAL 15 MINUTE, hi + INTERVAL 1425 MINUTE, INTERVAL 30 MINUTE)) AS t FROM b) x)
SELECT g.station_uuid, g.t, p.diesel::DOUBLE AS diesel, p.e5::DOUBLE AS e5, p.e10::DOUBLE AS e10
FROM g ASOF JOIN p ON g.station_uuid = p.station_uuid AND g.t >= p.t
WHERE g.t - p.t <= INTERVAL 7 DAY
""")


def rows(q):
    return con.execute(q).fetchall()


years = [y for (y,) in rows("SELECT DISTINCT year(t) FROM grid ORDER BY 1")]
data = {"cut": CUT, "years": years, "places": []}
# Vorausgewählt ist das neueste Jahr, sobald es 30 Tage Daten hat.
full = [y for (y,) in rows("SELECT year(t) FROM grid GROUP BY 1 HAVING count(DISTINCT t::DATE) >= 30 ORDER BY 1")]
data["year"] = full[-1] if full else years[-1]
for pid, name, km in rows("SELECT place_id, name, km FROM places ORDER BY place_id"):
    place = {"name": name, "km": km, "years": {y: {} for y in years}}
    data["places"].append(place)
    for year, f in itertools.product(years, ("e10", "e5", "diesel")):
        start = CUT if CUT.startswith(str(year)) else f"{year}-01-01"
        con.execute(f"""
        CREATE OR REPLACE TEMP TABLE a AS
        WITH m AS (SELECT station_uuid, t, {f} AS p, {f} - median({f}) OVER (PARTITION BY t) AS dev
                   FROM grid JOIN station_places USING (station_uuid) WHERE place_id = {pid} AND year(t) = {year} AND {f} IS NOT NULL),
        o AS (SELECT station_uuid, median(dev) AS usual FROM m GROUP BY 1)
        SELECT station_uuid, t, t::DATE AS d, hour(t) * 2 + minute(t) // 30 AS slot, p, usual > 0.25 AS pricey,
               avg(p) FILTER (usual <= 0.25) OVER (PARTITION BY t) AS region
        FROM m JOIN o USING (station_uuid) WHERE abs(dev - usual) <= 0.40""")
        con.execute("CREATE OR REPLACE TEMP TABLE v AS SELECT * FROM a WHERE NOT pricey")
        prof = rows(f"""
        WITH x AS (SELECT *, p - avg(p) OVER (PARTITION BY station_uuid, d) AS dev, count(*) OVER (PARTITION BY station_uuid, d) AS n FROM v)
        SELECT slot, 100 * avg(dev) FILTER (d < '{start}'), 100 * avg(dev) FILTER (d >= '{start}') FROM x WHERE n = 48 GROUP BY 1 ORDER BY 1""")
        days = rows("""
        WITH s AS (SELECT d, slot, avg(p) AS p FROM v GROUP BY ALL)
        SELECT d::VARCHAR, avg(p), min(p) FILTER (slot BETWEEN 12 AND 43), max(p) FILTER (slot BETWEEN 12 AND 43) FROM s GROUP BY 1 ORDER BY 1""")
        # Vergleich nur 6 bis 22 Uhr und nur mit dem Durchschnitt desselben Moments.
        rank = rows(f"""
        WITH n AS (SELECT count(DISTINCT t) AS total FROM v WHERE d >= '{start}' AND slot BETWEEN 12 AND 43)
        SELECT s.name, s.brand, concat_ws(' ', s.street, s.house_number), s.post_code, s.city, round(sp.distance_km, 1),
               100 * avg(v.p - v.region) AS diff, avg(v.p), any_value(v.pricey)
        FROM a v JOIN stations s ON s.uuid = v.station_uuid JOIN station_places sp ON sp.station_uuid = s.uuid AND sp.place_id = {pid}, n
        WHERE v.d >= '{start}' AND v.slot BETWEEN 12 AND 43
        GROUP BY ALL HAVING count(*) >= 0.9 * any_value(n.total) ORDER BY diff""")
        place["years"][year][f] = {
            "profile": [[r[0], None if r[1] is None else round(r[1], 2), round(r[2], 2)] for r in prof],
            "year": [[r[0]] + [round(x, 4) for x in r[1:]] for r in days],
            "rank": [[htmllib.unescape(x) if isinstance(x, str) else x for x in r[:6]] + [round(r[6], 2), round(r[7], 3), r[8]] for r in rank],
        }
html = (BASE / "charts_template.html").read_text()
payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
(BASE / "spritpreise.html").write_text(html.replace("/*DATA*/null", payload))
for pl in data["places"]:
    for y, fuels in pl["years"].items():
        for f, x in fuels.items():
            top = x["rank"][0] if x["rank"] else None
            print(pl["name"], y, f, "|", len(x["year"]), "Tage |", len(x["rank"]), "Tankstellen | günstigste:", top and (top[0], top[6]))
