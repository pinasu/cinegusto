#!/usr/bin/env bash
if grep -q $'\r' "$0"; then sed -i 's/\r$//' "$0"; exec bash "$0" "$@"; fi #
# Disinstalla CineGusto. Uso:  sudo bash uninstall.sh            (tiene i dati)
#                              sudo bash uninstall.sh --tutto    (cancella anche dati e configurazione)
set -euo pipefail
DEST=/opt/cinegusto
if [ "$(id -u)" -ne 0 ]; then echo "Esegui con sudo:  sudo bash $0"; exit 1; fi
systemctl disable --now cinegusto 2>/dev/null || true
rm -f /etc/systemd/system/cinegusto.service
systemctl daemon-reload
if [ "${1:-}" = "--tutto" ]; then
  rm -rf "$DEST"
  echo "CineGusto rimosso, compresi dati e configurazione."
else
  rm -rf "$DEST/server" "$DEST/public"
  echo "Servizio rimosso. Dati e configurazione restano in $DEST (data/ e .env)."
  echo "Per cancellare anche quelli:  sudo bash $0 --tutto"
fi
