# Tanken

Wertet historische Spritpreise für ausgewählte Orte aus und erzeugt eine eigenständige
HTML-Seite: Tagesverlauf, günstigste Tankstellen, Jahresverlauf und Ortsvergleich für
E10, Super E5 und Diesel.

## Einrichten

Benötigt Git, Python 3.9 oder neuer und rund 10 GB Platz pro Jahr an Rohdaten.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
git clone --depth 1 --filter=blob:none --sparse https://data.tankerkoenig.de/tankerkoenig-organization/tankerkoenig-data.git
git -C tankerkoenig-data sparse-checkout set prices/2026 stations/2026
```

## Benutzen

```bash
./aktualisieren.sh            # neue Tagesdaten holen, dann alles neu bauen
./aktualisieren.sh --offline  # nur neu bauen
```

Danach `spritpreise.html` im Browser öffnen. Dieselbe Seite liegt als `docs/index.html` im
Repository und erscheint nach Commit und Push unter <https://mhny-foto.github.io/Tanken/>. Die Orte stehen mit Koordinaten und Umkreis
in `orte.json`.

## Dateien

| Datei | Aufgabe |
|---|---|
| `orte.json` | Orte mit Mittelpunkt und Umkreis in km |
| `build_db.py` | baut `spritpreise.duckdb` aus den CSV-Dateien |
| `build_charts.py` | berechnet die Auswertung und schreibt `spritpreise.html` |
| `charts_template.html` | Vorlage der Seite |

## Daten

Daten: [Tankerkönig](https://www.tankerkoenig.de), Lizenz
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.de). Die Rohdaten
sind nicht Teil dieses Repositorys.
