#!/bin/sh
# Holt neue Tagesdaten und baut Datenbank und Diagrammseite für alle Orte aus orte.json neu.
# Ohne Download, nur neu bauen:  ./aktualisieren.sh --offline
set -eu
cd "$(dirname "$0")"

if [ "${1:-}" != "--offline" ]; then
  frei=$(df -k . | awk 'NR==2 {print int($4 / 1048576)}')
  if [ "$frei" -lt 3 ]; then
    echo "Nur noch $frei GB frei, Download übersprungen. Bitte Platz schaffen oder --offline nutzen." >&2
    exit 1
  fi
  export GIT_TERMINAL_PROMPT=0
  git -C tankerkoenig-data fetch origin master
  # Neue Jahre ab 2026 automatisch einschließen, zum Beispiel prices/2027.
  for ordner in $(git -C tankerkoenig-data ls-tree --name-only origin/master prices/ stations/); do
    jahr=${ordner##*/}
    case $jahr in 20[0-9][0-9]) ;; *) continue ;; esac
    if [ "$jahr" -ge 2026 ] && ! git -C tankerkoenig-data sparse-checkout list | grep -qx "$ordner"; then
      git -C tankerkoenig-data sparse-checkout add "$ordner"
    fi
  done
  git -C tankerkoenig-data merge --ff-only origin/master
fi

.venv/bin/python build_db.py
.venv/bin/python build_charts.py

# Kopie für GitHub Pages; online geht sie erst mit Commit und Push.
mkdir -p docs
cp spritpreise.html docs/index.html
