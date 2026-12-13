#!/usr/bin/env bash
# Installiert den eigenständigen Smemo-Aufnahme-Client (Linux/macOS).
#
#   ./installer/install.sh [Quellordner]
#
# Richtet eine eigene Python-Umgebung im Benutzerprofil ein, installiert den
# Client hinein und legt einen Start-Eintrag an:
#   * Linux: ~/.local/share/applications/smemo-recorder.desktop
#   * macOS: ~/Applications/Smemo Aufnahme.command
# Zusätzlich: Symlink ~/.local/bin/smemo-recorder (falls das Verzeichnis existiert).
# Beim ersten Start fragt das Programm nach Server-Adresse und Zugang.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="${1:-$HERE/../client}"
EXTRAS="${SMEMO_EXTRAS:-mic,apps}"
PREFIX="${SMEMO_RECORDER_HOME:-$HOME/.local/share/SmemoRecorder}"

say() { printf '%s\n' "$*"; }
die() { printf 'FEHLER: %s\n' "$*" >&2; exit 1; }

[ -f "$SOURCE/pyproject.toml" ] || die "Client-Quelle nicht gefunden: $SOURCE"
SOURCE="$(cd "$SOURCE" && pwd)"

# Interpreter wirklich prüfen: Version 3.10+ UND vorhandenes venv-Modul.
find_python() {
  for candidate in ${PYTHON:+"$PYTHON"} python3 python python3.13 python3.12 \
                   python3.11 python3.10; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    version=$("$candidate" -c 'import sys, venv; print("%d.%d" % sys.version_info[:2])' 2>/dev/null) || continue
    case "$version" in
      3.1[0-9]|3.[2-9][0-9]) printf '%s' "$candidate"; return 0 ;;
    esac
  done
  return 1
}

PYTHON="$(find_python)" || die "Kein Python 3.10+ mit venv-Modul gefunden.
Hilfe:
  * Python 3.10+ installieren (z. B. 'sudo apt install python3 python3-venv'
    oder 'brew install python'), dann erneut starten.
  * Vorhandenen Interpreter erzwingen:  PYTHON=/pfad/zu/python3 ./installer/install.sh"
say "Python:     $($PYTHON --version 2>&1)"
say "Quelle:     $SOURCE"
say "Ziel:       $PREFIX"

mkdir -p "$PREFIX"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  say "Erzeuge Python-Umgebung …"
  "$PYTHON" -m venv "$PREFIX/venv"
fi
VENV_PY="$PREFIX/venv/bin/python"

say "Installiere Client (Extras: $EXTRAS) …"
"$VENV_PY" -m pip install --upgrade --quiet pip
"$VENV_PY" -m pip install --upgrade "$SOURCE[$EXTRAS]"
"$VENV_PY" -c 'import smemo_client.gui' || die "Client lässt sich nicht importieren."

# Aufnahmen verschlüsseln? (Frage des Installers; mit SMEMO_ENCRYPT_RECORDINGS
# vorab beantwortbar: 1 = ja, 0 = nein.)
ENCRYPT_SETTING="${SMEMO_ENCRYPT_RECORDINGS:-}"
case "$ENCRYPT_SETTING" in
  1|true|ja|yes|on) MODE=on ;;
  0|false|nein|no|off) MODE=off ;;
  "")
    if [ -t 0 ]; then
      printf 'Lokale Aufnahmen verschlüsseln (empfohlen auf geteilten Geräten)? (j/N) '
      read -r answer || answer=""
      case "$answer" in j|J|y|Y|ja|yes) MODE=on ;; *) MODE=off ;; esac
    else
      MODE=off
    fi
    ;;
  *) MODE=off ;;
esac
"$VENV_PY" -m smemo_client recordings encryption "$MODE" \
  || say "Hinweis: Einstellung konnte nicht gespeichert werden (später im Programm änderbar)."
if [ "$MODE" = "on" ]; then
  say "Aufnahmen:  verschlüsselt (Wiedergabe: smemo-client recordings open <datei>)"
else
  say "Aufnahmen:  unverschlüsselt (im Programm unter Einstellungen änderbar)"
fi

EXE="$PREFIX/venv/bin/smemo-recorder"
[ -x "$EXE" ] || die "Starten-Datei fehlt: $EXE"

# Logo mitnehmen (Fenster-Symbol steckt im Paket, Start-Eintrag braucht die Datei).
ICON="$PREFIX/smemo.png"
if [ -f "$SOURCE/smemo_client/assets/logo.png" ]; then
  cp "$SOURCE/smemo_client/assets/logo.png" "$ICON"
fi

case "$(uname -s)" in
  Linux)
    APPS="$HOME/.local/share/applications"
    mkdir -p "$APPS"
    cat > "$APPS/smemo-recorder.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Smemo Aufnahme
Comment=Aufnahme starten (Mikrofon + Systemton)
Exec=$EXE
Icon=$ICON
Terminal=false
Categories=AudioVideo;Audio;Utility;
EOF
    say "Startmenü:  $APPS/smemo-recorder.desktop"
    ;;
  Darwin)
    mkdir -p "$HOME/Applications"
    TARGET="$HOME/Applications/Smemo Aufnahme.command"
    cat > "$TARGET" <<EOF
#!/bin/bash
exec "$EXE" "\$@"
EOF
    chmod +x "$TARGET"
    say "Start:      $TARGET"
    ;;
esac

if [ -d "$HOME/.local/bin" ]; then
  ln -sf "$EXE" "$HOME/.local/bin/smemo-recorder"
  say "Kommando:   $HOME/.local/bin/smemo-recorder"
fi

say ""
say "Fertig. Starte „Smemo Aufnahme“ und trage beim ersten Start Server-Adresse,"
say "Zugangs-Token und – falls genutzt – Benutzerkonto ein."
