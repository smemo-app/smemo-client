#!/usr/bin/env bash
# Startet das gebaute Linux-Paket ohne Bildschirm (Xvfb) und prueft das Protokoll.
#
#   ./packaging/smoke-test.sh [Pfad/zur/App]
#
# Ein sofortiger Absturz deutet auf fehlende Bibliotheken im Paket hin.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(dirname "$here")"
app="${1:-$repo/dist/SmemoAufnahme/SmemoAufnahme}"

[ -x "$app" ] || { echo "FEHLER: $app fehlt (zuerst packaging/build.py ausfuehren)" >&2; exit 1; }
command -v xvfb-run >/dev/null 2>&1 || {
    echo "FEHLER: xvfb-run fehlt (sudo apt-get install -y xvfb)" >&2
    exit 1
}

package_dir="$(dirname "$app")"
log="$package_dir/data/client.log"
rm -f "$log"

xvfb-run -a "$app" &
pid=$!
for _ in $(seq 1 20); do
    sleep 1
    kill -0 "$pid" 2>/dev/null || break
done

if [ -f "$log" ]; then
    echo "--- client.log ---"
    cat "$log"
fi

alive=0
if kill -0 "$pid" 2>/dev/null; then
    alive=1
    kill "$pid" 2>/dev/null || true
fi
wait "$pid" 2>/dev/null || true

[ "$alive" -eq 1 ] || { echo "FEHLER: Programm sofort beendet (siehe Protokoll oben)." >&2; exit 1; }
echo "Smoke-Test ok: $app laeuft."
