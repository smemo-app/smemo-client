#!/usr/bin/env bash
# Entfernt den eigenständigen Smemo-Aufnahme-Client (Linux/macOS).
#
#   ./installer/uninstall.sh          # Zugangsdaten bleiben
#   ./installer/uninstall.sh --purge  # Zugangsdaten und Aufnahmen löschen
set -euo pipefail

PREFIX="${SMEMO_RECORDER_HOME:-$HOME/.local/share/SmemoRecorder}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/smemo"
PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

rm -f "$HOME/.local/share/applications/smemo-recorder.desktop" && \
  printf 'Entfernt: %s\n' "$HOME/.local/share/applications/smemo-recorder.desktop" || true
rm -f "$HOME/Applications/Smemo Aufnahme.command" || true
rm -f "$HOME/.local/bin/smemo-recorder" || true

if [ -d "$PREFIX" ]; then
  printf 'Lösche %s …\n' "$PREFIX"
  rm -rf "$PREFIX"
fi

if [ "$PURGE" = "1" ] && [ -d "$CONFIG_DIR" ]; then
  printf 'Lösche Zugangsdaten/Aufnahmen: %s\n' "$CONFIG_DIR"
  rm -rf "$CONFIG_DIR"
elif [ -d "$CONFIG_DIR" ]; then
  printf 'Zugangsdaten bleiben: %s (--purge löscht sie auch)\n' "$CONFIG_DIR"
fi

printf 'Deinstallation abgeschlossen.\n'
