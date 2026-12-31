#!/usr/bin/env python3
"""Erzeugt deutschlandkarte.html: regionale Spritpreise als Zeitraffer, Woche für Woche.

Aufruf:  ../.venv/bin/python build_karte.py [Jahr]        (Standard: 2026)
         ../.venv/bin/python build_karte.py --nur-seite   (nur die Vorlage neu einsetzen)

Methode: Für jede Tankstelle wird stündlich von 6:30 bis 21:30 Uhr der gültige Preis abgelesen
(höchstens 7 Tage alt) und mit dem Durchschnitt aller Tankstellen im selben Moment verglichen.
Daraus entsteht je Woche und Tankstelle ein Mittelwert. Jedes Sechseck zeigt den gewichteten
Median der Tankstellen im Umkreis von 40 km, nahe Tankstellen zählen mehr.
Tankstellen, die im Jahresmittel über 25 ct teurer sind (praktisch nur Raststätten), fehlen.
"""
import datetime as dt
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "tankerkoenig-data"
CACHE = HERE / "karte_daten.json"
FUELS = ("e10", "e5", "diesel")
HEX = 25.0      # Breite eines Sechsecks in km
SIGMA = 14.0    # Glättung in km
REACH = 40.0    # weiter entfernte Tankstellen zählen nicht
MIN_ST = 5      # weniger Tankstellen im Umkreis: keine Angabe


# Winkeltreue Kegelprojektion, Ergebnis in km.
def _lcc():
    r = math.radians
    p1, p2, p0, l0, R = r(48.67), r(53.67), r(51.2), r(10.4), 6371.0
    tan = lambda p: math.tan(math.pi / 4 + p / 2)
    n = math.log(math.cos(p1) / math.cos(p2)) / math.log(tan(p2) / tan(p1))
    F = math.cos(p1) * tan(p1) ** n / n
    rho0 = R * F / tan(p0) ** n

    def f(lon, lat):
        rho, th = R * F / tan(r(lat)) ** n, n * (r(lon) - l0)
        return rho * math.sin(th), -(rho0 - rho * math.cos(th))
    return f


project = _lcc()


def load_states():
    out = {}
    for f in json.loads((HERE / "bundeslaender.geojson").read_text())["features"]:
        if f["properties"]["gf"] != 9:  # 9 = Landfläche, 8 = Gewässer
            continue
        rings = out.setdefault(f["properties"]["gen"], [])
        g = f["geometry"]
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            rings += [[project(*pt[:2]) for pt in ring] for ring in poly]
    return out


def inside(rings, x, y):
    hit = False
    for box, ring in rings:
        if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
            continue
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def boxed(rings):
    return [((min(p[0] for p in r), min(p[1] for p in r), max(p[0] for p in r), max(p[1] for p in r)), r) for r in rings]


def make_hexes(states):
    bs = {k: boxed(v) for k, v in states.items()}
    pts = [p for v in states.values() for r in v for p in r]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    R, out, row, y = HEX / math.sqrt(3), [], 0, y0
    while y < y1 + HEX:
        x = x0 + (HEX / 2 if row % 2 else 0)
        while x < x1 + HEX:
            probe = [(x, y)] + [(x + k * R * math.sin(a * math.pi / 6), y + k * R * math.cos(a * math.pi / 6))
                                for k in (0.45, 0.85) for a in range(12)]
            hits = Counter(s for px, py in probe for s, r in bs.items() if inside(r, px, py))
            if hits:
                out.append((round(x, 1), round(y, 1), hits.most_common(1)[0][0]))
            x += HEX
        y, row = y + 1.5 * R, row + 1
    return out


def city_key(c):
    c = c.lower().split(",")[0].split("/")[0].split("(")[0].strip()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        c = c.replace(a, b)
    return c.split(" - ")[0].split("-ot ")[0].strip()


def pretty(names):
    # bevorzugt Schreibweisen mit Umlaut und ohne Großbuchstaben
    best = max(names.items(), key=lambda kv: (not kv[0].isupper(), any(ch in "äöüßÄÖÜ" for ch in kv[0]), kv[1]))[0]
    best = best.split(",")[0].split("/")[0].split(" - ")[0].strip()
    return best.title() if best.isupper() or best.islower() else best


def compute(year):
    con = duckdb.connect()
    con.execute("SET threads=6; SET memory_limit='6GB'; SET TimeZone='Europe/Berlin'")
    days = sorted(dt.date.fromisoformat(p.name[:10]) for p in DATA.glob(f"prices/{year}/*/*-prices.csv"))
    have = set(days)
    weeks = []
    d = dt.date(year, 1, 1)
    while all(d + dt.timedelta(i) in have for i in range(7)):
        weeks.append(d)
        d += dt.timedelta(7)
    path = lambda kind, x: f"{DATA}/{kind}/{x:%Y/%m}/{x}-{kind}.csv"

    st_files = [path("stations", w) for w in weeks] + [path("stations", days[-1])]
    raw = con.execute(f"""
      SELECT uuid, max_by(latitude::DOUBLE, filename), max_by(longitude::DOUBLE, filename),
             max_by(left(post_code, 2), filename), max_by(trim(city), filename)
      FROM read_csv({st_files}, header=true, all_varchar=true, delim=',', quote='"', escape='"', filename=true)
      GROUP BY 1 ORDER BY 1""").fetchall()
    st = []
    for u, la, lo, plz, city in raw:
        if la and lo and 47 < la < 55.2 and 5.7 < lo < 15.2:
            st.append((u, *project(lo, la), plz, city or ""))
    # Falsche Koordinaten: mehr als 150 km von der Mitte des eigenen PLZ-Gebiets entfernt.
    med = lambda v: sorted(v)[len(v) // 2]
    grp = defaultdict(list)
    for s in st:
        grp[s[3]].append(s)
    mid = {k: (med([s[1] for s in v]), med([s[2] for s in v])) for k, v in grp.items() if len(v) >= 20}
    n0 = len(st)
    st = [s for s in st if s[3] not in mid or math.dist(s[1:3], mid[s[3]]) < 150]
    print(f"{len(st)} Tankstellen, {n0 - len(st)} mit unplausiblen Koordinaten ausgelassen, {len(weeks)} volle Wochen", flush=True)
    con.execute("CREATE TABLE st (id INTEGER, uuid VARCHAR, x DOUBLE, y DOUBLE)")
    csv = HERE / ".st.tmp"
    csv.write_text("".join(f"{i},{s[0]},{s[1]:.3f},{s[2]:.3f}\n" for i, s in enumerate(st)))
    con.execute(f"COPY st FROM '{csv}' (HEADER false)")
    csv.unlink()

    con.execute("CREATE TABLE wk (w INTEGER, id INTEGER, fuel VARCHAR, dev DOUBLE, price DOUBLE, n INTEGER)")
    for w, start in enumerate(weeks):
        files = [path("prices", start + dt.timedelta(i)) for i in range(-7, 7) if start + dt.timedelta(i) in have]
        con.execute(f"""
        CREATE OR REPLACE TEMP TABLE p AS
        SELECT s.id, r.date::TIMESTAMPTZ::TIMESTAMP AS t, r.diesel, r.e5, r.e10
        FROM read_csv({files}, header=true, delim=',', columns={{'date':'VARCHAR','station_uuid':'VARCHAR','diesel':'FLOAT',
          'e5':'FLOAT','e10':'FLOAT','dieselchange':'UTINYINT','e5change':'UTINYINT','e10change':'UTINYINT'}}) r
        JOIN st s ON s.uuid = r.station_uuid""")
        con.execute(f"""
        INSERT INTO wk
        WITH slots AS (SELECT TIMESTAMP '{start} 06:30:00' + to_days(d::INT) + to_hours(h) AS t FROM range(7) a(d), range(16) b(h)),
        g AS (SELECT x.id, x.t, p.diesel, p.e5, p.e10
              FROM (SELECT id, t FROM (SELECT DISTINCT id FROM p), slots) x
              ASOF JOIN p ON x.id = p.id AND x.t >= p.t WHERE x.t - p.t <= INTERVAL 7 DAY),
        l AS (UNPIVOT g ON e10, e5, diesel INTO NAME fuel VALUE v),
        m AS (SELECT *, v - median(v) OVER (PARTITION BY fuel, t) AS dm FROM l WHERE v > 0),
        o AS (SELECT *, median(dm) OVER (PARTITION BY fuel, id) AS usual FROM m)
        SELECT {w}, id, fuel, avg(dm), avg(v), count(*) FROM o WHERE abs(dm - usual) <= 0.40 AND abs(usual) <= 0.80
        GROUP BY id, fuel HAVING count(*) >= 90""")
    # Raststätten raus; danach auf den Durchschnitt der übrigen Tankstellen beziehen.
    con.execute("""
    CREATE TABLE good AS
    WITH u AS (SELECT id, fuel, median(dev) AS usual FROM wk GROUP BY ALL)
    SELECT wk.w, wk.id, wk.fuel, 100 * (dev - avg(dev) OVER (PARTITION BY w, fuel)) AS dev, price
    FROM wk JOIN u USING (id, fuel) WHERE usual <= 0.25""")
    print("ausgeschlossen (teuer):", con.execute(
        "SELECT fuel, count(*) FROM (SELECT id, fuel FROM wk GROUP BY ALL HAVING median(dev) > 0.25) GROUP BY 1 ORDER BY 1").fetchall(), flush=True)

    states = load_states()
    hexes = make_hexes(states)
    con.execute("CREATE TABLE hx (h INTEGER, x DOUBLE, y DOUBLE)")
    con.executemany("INSERT INTO hx VALUES (?, ?, ?)", [(i, a, b) for i, (a, b, _) in enumerate(hexes)])
    con.execute(f"""CREATE TABLE near AS SELECT h, id, exp(-(pow(st.x - hx.x, 2) + pow(st.y - hx.y, 2)) / {2 * SIGMA ** 2}) AS k
                    FROM hx, st WHERE pow(st.x - hx.x, 2) + pow(st.y - hx.y, 2) <= {REACH ** 2}""")

    by_hex = defaultdict(list)
    for h, i, k in con.execute("SELECT h, id, k FROM near WHERE k > 0.3").fetchall():
        by_hex[h].append(st[i][4])
    names = []
    for h, (_, _, land) in enumerate(hexes):
        g = defaultdict(Counter)
        for c in by_hex[h]:
            if c:
                g[city_key(c)][c] += 1
        names.append(pretty(max(g.values(), key=lambda c: sum(c.values()))) if g else land)

    out = {"year": year, "weeks": [str(w) for w in weeks], "hexw": HEX,
           "hex": [[x, y, names[i], s] for i, (x, y, s) in enumerate(hexes)], "fuels": {}}
    # Auf 0,5 km gerundet, damit gemeinsame Grenzen deckungsgleich bleiben.
    out["states"] = []
    for name, rings in states.items():
        rs = []
        for r in rings:
            q = []
            for x, y in r:
                pt = [round(x * 2) / 2, round(y * 2) / 2]
                if not q or q[-1] != pt:
                    q.append(pt)
            if len(q) > 3:
                rs.append([v for pt in q for v in pt])
        out["states"].append([name, rs])

    state_of = {}
    bs = {k: boxed(v) for k, v in states.items()}
    for i, s in enumerate(st):
        state_of[i] = next((k for k, r in bs.items() if inside(r, s[1], s[2])), None)
    con.execute("CREATE TABLE land (id INTEGER, land VARCHAR)")
    csv.write_text("".join(f"{i},{v}\n" for i, v in state_of.items() if v))
    con.execute(f"COPY land FROM '{csv}' (HEADER false)")
    csv.unlink()

    for f in FUELS:
        nat = con.execute("SELECT w, avg(price), count(*) FROM good WHERE fuel = ? GROUP BY 1 ORDER BY 1", [f]).fetchall()
        rows = con.execute(f"""
        WITH j AS (SELECT n.h, g.w, g.dev, n.k,
                     sum(n.k) OVER (PARTITION BY n.h, g.w ORDER BY g.dev, g.id) AS c,
                     sum(n.k) OVER (PARTITION BY n.h, g.w) AS total, count(*) OVER (PARTITION BY n.h, g.w) AS cnt
                   FROM good g JOIN near n USING (id) WHERE g.fuel = '{f}')
        SELECT h, w, min(dev) FILTER (c >= total / 2) FROM j WHERE cnt >= {MIN_ST} GROUP BY 1, 2""").fetchall()
        grid = [[None] * len(weeks) for _ in hexes]
        for h, w, v in rows:
            grid[h][w] = round(v * 10)  # Zehntel-Cent
        land = {}
        for name, w, v in con.execute("SELECT land, w, avg(dev) FROM good JOIN land USING (id) WHERE fuel = ? GROUP BY ALL", [f]).fetchall():
            land.setdefault(name, [None] * len(weeks))[w] = round(v * 10)
        out["fuels"][f] = {"nat": [round(r[1], 4) for r in nat], "n": max(r[2] for r in nat), "dev": grid, "land": land}
    return out


def report(d):
    for f, x in d["fuels"].items():
        v = sorted(abs(a) / 10 for r in x["dev"] for a in r if a is not None)
        full = [r for r in x["dev"] if None not in r]
        def corr(a, b):
            p, q = [r[a] for r in full], [r[b] for r in full]
            mp, mq = sum(p) / len(p), sum(q) / len(q)
            return sum((i - mp) * (j - mq) for i, j in zip(p, q)) / math.sqrt(sum((i - mp) ** 2 for i in p) * sum((j - mq) ** 2 for j in q))
        print(f"{f}: {x['n']} Tankstellen, {len(d['hex'])} Felder, {len(full)} lückenlos | Betrag p50/p95/p99/max "
              f"{v[len(v)//2]}/{v[int(len(v)*.95)]}/{v[int(len(v)*.99)]}/{v[-1]} ct | Korrelation 1. und letzte Woche {corr(0, -1):.2f}")


if __name__ == "__main__":
    if "--nur-seite" in sys.argv:
        data = json.loads(CACHE.read_text())
    else:
        data = compute(int(sys.argv[1]) if len(sys.argv) > 1 else 2026)
        CACHE.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        report(data)
    tpl = HERE / "karte_vorlage.html"
    if tpl.exists():
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        page = tpl.read_text().replace("/*DATA*/null", payload)
        (HERE / "deutschlandkarte.html").write_text(page)
        # Kopie für GitHub Pages; online geht sie erst mit Commit und Push.
        web = HERE.parent / "docs" / "deutschlandkarte"
        web.mkdir(parents=True, exist_ok=True)
        (web / "index.html").write_text(page)
