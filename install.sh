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

# Si controlla lo stesso Python che usa il servizio (ExecStart=/usr/bin/python3),
# non quello che capita per primo nel PATH
PY=/usr/bin/python3
if [ ! -x "$PY" ]; then
  echo "== Installo Python 3 (sul Pi 1 può richiedere qualche minuto)…"
  apt-get update && apt-get install -y python3
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)'; then
  echo "Serve Python 3.7 o più recente in $PY (trovato: $("$PY" --version))"; exit 1
fi
echo "== $("$PY" --version)"

# I file passati da Windows possono avere fine riga CRLF: li converto
for f in "$SRC/.env" "$SRC/.env.example" "$SRC/deploy/cinegusto.service"; do
  [ -f "$f" ] && sed -i 's/\r$//' "$f"
done

echo "== Copio i file in $DEST…"
mkdir -p "$DEST/data"
if [ "$SRC" != "$DEST" ]; then
  # Prima la copia completa in una cartella temporanea, poi la sostituzione con
  # rinomine: un errore a metà copia (disco pieno, connessione SSH persa) lascia
  # intatta la versione installata.
  rm -rf "$DEST"/.aggiornamento.*          # resti di un aggiornamento interrotto
  NEW="$(mktemp -d "$DEST/.aggiornamento.XXXXXX")"
  ripristina() {                           # errore o interruzione: torna alla versione installata
    for d in server public; do
      if [ ! -d "$DEST/$d" ] && [ -d "$NEW/$d.vecchia" ]; then mv "$NEW/$d.vecchia" "$DEST/$d"; fi
    done
    rm -rf "$NEW"
  }
  trap ripristina EXIT
  cp -R "$SRC/server" "$SRC/public" "$NEW/"
  for d in server public; do
    if [ -d "$DEST/$d" ]; then mv "$DEST/$d" "$NEW/$d.vecchia"; fi
    mv "$NEW/$d" "$DEST/$d"
  done
  trap - EXIT
  rm -rf "$NEW"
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

# Valore di una variabile di .env ("" se manca: con set -e e pipefail un grep senza
# risultati farebbe uscire lo script in silenzio)
env_val() { grep -E "^$1=" "$DEST/.env" | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true; }
PORT_VAL="$(env_val PORT)"; PORT_VAL="${PORT_VAL:-8080}"
HOST_VAL="$(env_val HOST)"   # con un HOST specifico il server non risponde su 127.0.0.1
case "$HOST_VAL" in ""|0.0.0.0) CHECK_HOST=127.0.0.1; SHOW_HOST="" ;; *) CHECK_HOST="$HOST_VAL"; SHOW_HOST="$HOST_VAL" ;; esac

# Sul Pi 1 Python impiega qualche secondo a partire
printf "== Attendo l'avvio"
for _ in $(seq 1 30); do
  if "$PY" -c "import urllib.request,sys;urllib.request.urlopen('http://$CHECK_HOST:$PORT_VAL/api/health',timeout=2)" 2>/dev/null; then
    echo " ok"
    IP="${SHOW_HOST:-$(hostname -I | awk '{print $1}')}"
    echo
    echo "CineGusto è attivo. Aprilo da un dispositivo della tua rete:  http://${IP}:${PORT_VAL}"
    exit 0
  fi
  printf "."; sleep 1
done
echo
echo "Il servizio non risponde ancora. Controlla i log con:  journalctl -u cinegusto -n 50"
exit 1
