#!/usr/bin/env bash
if grep -q $'\r' "$0"; then sed -i 's/\r$//' "$0"; exec bash "$0" "$@"; fi #
# ------------------------------------------------------------------
#  CineGusto - installazione e aggiornamento sul Raspberry Pi
#  Uso:   sudo bash install.sh [utente]        (utente predefinito: dietpi)
#  Rilanciarlo aggiorna l'app: dati (data/) e configurazione (.env)
#  già installati in /opt/cinegusto NON vengono toccati.
# ------------------------------------------------------------------
set -euo pipefail

DEST=/opt/cinegusto
SRC="$(cd "$(dirname "$0")" && pwd)"
RUN_USER="${1:-dietpi}"

if [ "$(id -u)" -ne 0 ]; then echo "Esegui con sudo:  sudo bash $0"; exit 1; fi
if ! id "$RUN_USER" >/dev/null 2>&1; then echo "L'utente '$RUN_USER' non esiste. Indicane un altro: sudo bash $0 nomeutente"; exit 1; fi
for f in server/server.py public/index.html deploy/cinegusto.service .env.example; do
  [ -f "$SRC/$f" ] || { echo "Manca $f: lancia lo script dalla cartella cinegusto completa."; exit 1; }
done

echo "== Raspberry: $(tr -d '\0' 2>/dev/null < /proc/device-tree/model || echo sconosciuto) ($(uname -m))"

if ! command -v python3 >/dev/null 2>&1; then
  echo "== Installo Python 3 (sul Pi 1 può richiedere qualche minuto)…"
  apt-get update && apt-get install -y python3
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)'; then
  echo "Serve Python 3.7 o più recente (trovato: $(python3 --version))"; exit 1
fi
echo "== $(python3 --version)"

# I file passati da Windows possono avere fine riga CRLF: li converto
for f in "$SRC/.env" "$SRC/.env.example" "$SRC/deploy/cinegusto.service"; do
  [ -f "$f" ] && sed -i 's/\r$//' "$f"
done

echo "== Copio i file in $DEST…"
mkdir -p "$DEST/data"
if [ "$SRC" != "$DEST" ]; then
  rm -rf "$DEST/server" "$DEST/public"
  cp -r "$SRC/server" "$SRC/public" "$DEST/"
  cp "$SRC/.env.example" "$DEST/.env.example"
  [ -f "$SRC/README.md" ] && cp "$SRC/README.md" "$DEST/README.md"
fi

if [ -f "$DEST/.env" ]; then
  sed -i 's/\r$//' "$DEST/.env"
  echo "== Configurazione esistente mantenuta: $DEST/.env"
elif [ -f "$SRC/.env" ]; then
  cp "$SRC/.env" "$DEST/.env"
  echo "== Configurazione copiata dal tuo file .env"
else
  cp "$SRC/.env.example" "$DEST/.env"
  echo "== Creato $DEST/.env dal modello"
fi
if grep -q '^APP_PASSWORD=cambiami$' "$DEST/.env"; then
  echo ">>> ATTENZIONE: la password è ancora 'cambiami'. Cambiala con:  sudo nano $DEST/.env"
fi

chown -R "$RUN_USER":"$RUN_USER" "$DEST/data"
chown root:"$RUN_USER" "$DEST/.env"
chmod 640 "$DEST/.env"

echo "== Installo il servizio systemd…"
sed -e "s/^User=.*/User=$RUN_USER/" -e "s/^Group=.*/Group=$RUN_USER/" \
  "$SRC/deploy/cinegusto.service" > /etc/systemd/system/cinegusto.service
systemctl daemon-reload
systemctl enable cinegusto >/dev/null 2>&1
systemctl restart cinegusto

# Sul Pi 1 Python impiega qualche secondo a partire
PORT_VAL="$(grep -E '^PORT=' "$DEST/.env" | tail -1 | cut -d= -f2)"; PORT_VAL="${PORT_VAL:-8080}"
printf "== Attendo l'avvio"
for i in $(seq 1 30); do
  if python3 -c "import urllib.request,sys;urllib.request.urlopen('http://127.0.0.1:$PORT_VAL/api/health',timeout=2)" 2>/dev/null; then
    echo " ok"
    IP="$(hostname -I | awk '{print $1}')"
    echo
    echo "CineGusto è attivo. Aprilo da un dispositivo della tua rete:  http://${IP}:${PORT_VAL}"
    exit 0
  fi
  printf "."; sleep 1
done
echo
echo "Il servizio non risponde ancora. Controlla i log con:  journalctl -u cinegusto -n 50"
exit 1
