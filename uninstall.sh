#!/usr/bin/env bash
if grep -q $'\r' "$0"; then sed -i 's/\r$//' "$0"; exec bash "$0" "$@"; fi #
# Disinstalla CineGusto. Uso:  sudo bash uninstall.sh            (tiene i dati)
#                              sudo bash uninstall.sh --tutto    (cancella anche dati e configurazione,
#                                                                 dopo averne salvato una copia nella home)
set -euo pipefail
DEST=/opt/cinegusto
if [ "$(id -u)" -ne 0 ]; then echo "Esegui con sudo:  sudo bash $0"; exit 1; fi
systemctl disable --now cinegusto 2>/dev/null || true
rm -f /etc/systemd/system/cinegusto.service
systemctl daemon-reload
if [ "${1:-}" = "--tutto" ]; then
  # Rete di sicurezza: prima di cancellare, copia di dati e .env nella home di chi ha lanciato sudo
  CASA="$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)"; CASA="${CASA:-/root}"
  COPIA="$CASA/cinegusto-dati-$(date +%Y-%m-%d-%H%M%S).tar.gz"
  COSA=""
  for f in data .env; do if [ -e "$DEST/$f" ]; then COSA="$COSA $f"; fi; done
  if [ -n "$COSA" ]; then
    # shellcheck disable=SC2086  # COSA contiene solo "data" e/o ".env"
    if ! (umask 077; tar -czf "$COPIA" -C "$DEST" $COSA); then
      rm -f "$COPIA"
      echo "Non riesco a salvare la copia di sicurezza in $COPIA: non cancello nulla."
      echo "Il servizio è fermo; dati e configurazione sono ancora in $DEST."
      exit 1
    fi
    if [ -n "${SUDO_USER:-}" ]; then chown "$SUDO_USER": "$COPIA" 2>/dev/null || true; fi
    echo "Copia di sicurezza di dati e configurazione: $COPIA"
    echo "Contiene la password: cancellala quando non ti serve più."
  fi
  rm -rf "$DEST"
  echo "CineGusto rimosso, compresi dati e configurazione."
else
  rm -rf "$DEST/server" "$DEST/public"
  echo "Servizio rimosso. Dati e configurazione restano in $DEST (data/ e .env)."
  echo "Per cancellare anche quelli:  sudo bash $0 --tutto"
fi
