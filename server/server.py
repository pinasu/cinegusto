#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CineGusto - server per Raspberry Pi (pensato anche per il Pi 1 B+)
==================================================================

Un unico file, solo libreria standard di Python (>= 3.7): nessun "pip install".

Cosa fa:
  * serve l'app web (cartella public/)
  * fa da proxy verso l'API di TMDB aggiungendo la chiave, che quindi
    non arriva mai ai dispositivi, e tiene una cache in memoria delle risposte
  * conserva voti, lista "da vedere", film scartati e preferenze in
    data/state.json (scritture atomiche, salvataggio differito, backup giornalieri)
  * protegge tutto con una password opzionale (cookie firmato HMAC)

Configurazione tramite variabili d'ambiente: vedi README.md o .env.example.
"""

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import sys
import threading
import time
import gzip
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request, urlopen

VERSION = "1.0.0"

# --------------------------------------------------------------------------
# Configurazione
# --------------------------------------------------------------------------
BASE = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.abspath(os.environ.get("PUBLIC_DIR", os.path.join(BASE, "..", "public")))
DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", os.path.join(BASE, "..", "data")))
HOST = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
PORT = int(os.environ.get("PORT", "8080").strip() or "8080")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip("\r\n")  # \r: file .env salvati da Windows
ENV_TMDB_KEY = os.environ.get("TMDB_KEY", "").strip()
TMDB_API = os.environ.get("TMDB_API_BASE", "https://api.themoviedb.org/3").strip().rstrip("/")
SESSION_DAYS = int(os.environ.get("SESSION_DAYS", "365").strip() or "365")
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "14").strip() or "14")
CACHE_MB = float(os.environ.get("CACHE_MB", "16").strip() or "16")
LOG_REQUESTS = os.environ.get("LOG_REQUESTS", "0").strip() == "1"
SECURE_COOKIE = os.environ.get("SECURE_COOKIE", "0").strip() == "1"
# Nomi in più con cui aprire l'app (oltre a indirizzi IP, localhost e nome del Raspberry),
# separati da virgola; "*" disattiva il controllo. Vuota per impostazione predefinita.
ALLOWED_HOSTS = frozenset(h.lower().rstrip(".") for h in re.split(r"[,\s]+", os.environ.get("ALLOWED_HOSTS", "")) if h)

MAX_BODY = 4 * 1024 * 1024
COLLECTIONS = ("ratings", "watch", "dismissed", "settings")
COOKIE_NAME = "cg_session"



def own_host_names():
    """Nomi con cui il Raspberry è raggiungibile senza configurazione: localhost e il suo
    nome di rete, anche con .local (mDNS)."""
    names = {"localhost"}
    try:
        full = socket.gethostname().lower().rstrip(".")
    except OSError:
        full = ""
    for n in {full, full.split(".")[0]} - {""}:
        names.update((n, n + ".local"))
    return frozenset(names)


OWN_HOSTS = own_host_names()


def host_name(header):
    """Nome dall'intestazione Host senza porta né punto finale; None se è un indirizzo IP."""
    h = header.strip().lower()
    if h.startswith("["):  # IPv6: [::1]:8080
        h = h[1:].split("]", 1)[0]
    elif h.count(":") == 1:
        h = h.rsplit(":", 1)[0]
    h = h.rstrip(".")
    try:
        ipaddress.ip_address(h)
        return None
    except ValueError:
        return h


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("cinegusto")


def fsync_dir(path):
    """Rende permanente sul disco anche la rinomina (voce della cartella)."""
    if os.name != "posix":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path, data_bytes):
    """Scrive su file temporaneo, fa fsync e lo rinomina: il file non resta mai a metà.
    Poi fa fsync della cartella, perché dopo un'interruzione di corrente la rinomina
    potrebbe non risultare. Se la scrittura fallisce il file temporaneo viene tolto."""
    tmp = path + ".tmp"
    done = False
    try:
        with open(tmp, "wb") as f:
            f.write(data_bytes)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        done = True
    finally:
        if not done:
            try:
                os.remove(tmp)
            except OSError:
                pass
    fsync_dir(os.path.dirname(path))


def aside_name(path):
    """Nome libero per mettere da parte un file danneggiato: <file>.corrupt-<ora>."""
    base = name = path + ".corrupt-%d" % int(time.time())
    n = 1
    while os.path.exists(name):
        n += 1
        name = "%s-%d" % (base, n)
    return name


def stop_startup(path, e):
    """Errore di lettura (permessi, scheda SD): il file non va toccato né sostituito
    con uno vuoto, che al primo salvataggio cancellerebbe i dati. Meglio non partire:
    systemd riprova ogni 5 secondi e il motivo resta nel log."""
    log.error("Non riesco a leggere %s (%s): CineGusto non parte per non sovrascriverlo.", path, e)
    if isinstance(e, PermissionError) and hasattr(os, "getuid"):
        log.error("Soluzione: sudo chown -R %d:%d %s", os.getuid(), os.getgid(), DATA_DIR)
    raise SystemExit(1)


def read_json(path, default):
    """Legge un file JSON che deve contenere un oggetto. Se manca restituisce default;
    se è danneggiato (o non è un oggetto) lo rinomina in .corrupt-<ora> e restituisce
    default; se non si riesce a leggerlo o a rinominarlo ferma l'avvio."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return default
    except OSError as e:
        stop_startup(path, e)
    try:
        data = json.loads(raw.decode("utf-8-sig"))  # -sig: accetta il BOM di alcuni editor
        if not isinstance(data, dict):
            raise ValueError("contenuto inatteso: %s invece di un oggetto JSON" % type(data).__name__)
        return data
    except (ValueError, RecursionError) as e:
        bad = aside_name(path)
        log.error("File %s danneggiato (%s): lo rinomino in %s e riparto", path, e, os.path.basename(bad))
        try:
            os.replace(path, bad)
        except OSError as e2:
            stop_startup(path, e2)
        return default


def as_rev(v):
    """Numero di revisione valido (intero >= 0) oppure None."""
    try:
        r = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return r if r >= 0 else None


# --------------------------------------------------------------------------
# Dati dell'utente
# --------------------------------------------------------------------------
class StoreClosed(Exception):
    """Il server si sta arrestando: le modifiche non verrebbero più salvate."""


class Store:
    """Stato condiviso tra i dispositivi. Le modifiche arrivano come piccole
    operazioni (imposta/elimina una voce), così due dispositivi non si
    sovrascrivono a vicenda."""

    def __init__(self):
        self.lock = threading.RLock()
        # Un solo salvataggio alla volta: quello finale dell'arresto deve attendere
        # quello periodico eventualmente in corso, non saltarlo.
        self.flush_lock = threading.Lock()
        self.closed = False
        self._gz = None  # (rev, stato compresso) per GET /api/state
        self.path = os.path.join(DATA_DIR, "state.json")
        self.backup_dir = os.path.join(DATA_DIR, "backups")
        os.makedirs(self.backup_dir, exist_ok=True)
        st = read_json(self.path, {})
        bad = []
        rev = as_rev(st.get("rev", 0))
        if rev is None:
            bad.append("rev")
        self.state = {"rev": rev or 0}
        for c in COLLECTIONS:
            v = st.get(c)
            if not isinstance(v, dict):
                if v is not None:
                    bad.append(c)
                v = {}
            self.state[c] = v
        if bad:
            # si tiene quello che è valido, ma prima si mette da parte una copia intera
            keep = aside_name(self.path)
            log.error("state.json: valori non validi in %s, li azzero (copia dell'originale in %s)",
                      ", ".join(bad), os.path.basename(keep))
            try:
                shutil.copyfile(self.path, keep)
            except OSError as e:
                stop_startup(self.path, e)
        self.dirty = False

    def dump(self):
        with self.lock:
            return json.dumps(self.state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def dump_gzip(self):
        """Stato compresso, riusato finché il rev non cambia: ogni dispositivo lo chiede
        a ogni apertura dell'app e sul Pi 1 serializzare e comprimere qualche centinaio
        di voti costa secondi di CPU. Occupa circa un quarto della dimensione del JSON."""
        with self.lock:
            rev = self.state["rev"]
            if self._gz is not None and self._gz[0] == rev:
                return self._gz[1]
            data = self.dump()
        gz = gzip.compress(data, 5)
        with self.lock:
            if self.state["rev"] == rev:
                self._gz = (rev, gz)
        return gz

    def apply(self, ops):
        if not isinstance(ops, list) or len(ops) > 5000:
            raise ValueError("ops deve essere una lista (max 5000)")
        clean = []
        for op in ops:
            if not isinstance(op, dict):
                raise ValueError("operazione non valida")
            c, k = op.get("c"), op.get("k")
            if c not in COLLECTIONS or not isinstance(k, str) or not (0 < len(k) <= 64):
                raise ValueError("collezione o chiave non valida")
            clean.append((c, k, op.get("v")))
        with self.lock:
            if self.closed:
                raise StoreClosed()
            for c, k, v in clean:
                if v is None:
                    self.state[c].pop(k, None)
                else:
                    self.state[c][k] = v
            self.state["rev"] += 1
            self.dirty = True
            return self.state["rev"]

    def flush(self):
        with self.flush_lock:
            with self.lock:
                if not self.dirty:
                    return
                data = self.dump()
                self.dirty = False
            try:
                atomic_write(self.path, data)
            except OSError as e:
                log.error("Salvataggio non riuscito: %s", e)
                with self.lock:
                    self.dirty = True
                return
            self._daily_backup(data)

    def close(self):
        """Arresto: da qui in poi le modifiche sono rifiutate (il client le tiene in
        coda e le rimanda dopo il riavvio), poi salva quelle in sospeso."""
        with self.lock:
            self.closed = True
        self.flush()

    def _daily_backup(self, data):
        """Primo salvataggio del giorno: copia in backups/ (scrittura atomica degli stessi
        dati appena salvati, così un disco pieno non lascia un backup a metà). Un errore
        qui non tocca state.json, già salvato: si riprova al salvataggio successivo."""
        name = time.strftime("state-%Y-%m-%d.json")
        dest = os.path.join(self.backup_dir, name)
        if os.path.exists(dest):
            return
        try:
            atomic_write(dest, data)
            files = sorted(f for f in os.listdir(self.backup_dir) if f.startswith("state-") and f.endswith(".json"))
        except OSError as e:
            log.error("Backup giornaliero non riuscito: %s", e)
            return
        for old in files[:-BACKUP_KEEP] if BACKUP_KEEP > 0 else []:
            try:
                os.remove(os.path.join(self.backup_dir, old))
            except OSError:
                pass


# --------------------------------------------------------------------------
# Configurazione salvata (chiave TMDB inserita dall'app) e segreto dei cookie
# --------------------------------------------------------------------------
class Config:
    def __init__(self):
        self.path = os.path.join(DATA_DIR, "config.json")
        self.lock = threading.Lock()
        self.data = read_json(self.path, {})
        sp = os.path.join(DATA_DIR, "secret.key")
        try:
            with open(sp, "rb") as f:
                self.secret = f.read().strip()
        except FileNotFoundError:
            self.secret = b""
        except OSError as e:
            stop_startup(sp, e)
        if not self.secret:  # mancante o vuoto: le sessioni vanno firmate con un segreto vero
            self.secret = secrets.token_hex(32).encode()
            atomic_write(sp, self.secret)
            try:
                os.chmod(sp, 0o600)
            except OSError:
                pass

    def _file_key(self):
        k = self.data.get("tmdb_key")
        return k if isinstance(k, str) else ""

    def tmdb_key(self):
        return ENV_TMDB_KEY or self._file_key()

    def key_source(self):
        if ENV_TMDB_KEY:
            return "env"
        return "file" if self._file_key() else ""

    def set_tmdb_key(self, key):
        with self.lock:
            if key:
                self.data["tmdb_key"] = key
            else:
                self.data.pop("tmdb_key", None)
            atomic_write(self.path, json.dumps(self.data, indent=1).encode())
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass


# --------------------------------------------------------------------------
# Autenticazione
# --------------------------------------------------------------------------
TOKEN_RE = re.compile(r"([0-9]{1,12})\.([0-9a-f]{64})\Z")


class Auth:
    """Cookie = "<timestamp>.<firma>". La firma usa il segreto del server e
    un'impronta della password: cambiando password tutte le sessioni decadono."""

    def __init__(self, secret):
        self.secret = secret
        self.pw_fp = hashlib.sha256(("cg|" + APP_PASSWORD).encode()).hexdigest()
        self.fails = {}
        self.lock = threading.Lock()

    @property
    def required(self):
        return bool(APP_PASSWORD)

    def _sig(self, ts):
        return hmac.new(self.secret, (ts + "|" + self.pw_fp).encode(), hashlib.sha256).hexdigest()

    def make_token(self):
        ts = str(int(time.time()))
        return ts + "." + self._sig(ts)

    def valid(self, token):
        if not self.required:
            return True
        # solo cifre ASCII e firma esadecimale: str.isdigit() accetta anche "²" e
        # compare_digest solleva TypeError con caratteri non ASCII
        m = TOKEN_RE.match(token or "")
        if not m:
            return False
        ts, sig = m.groups()
        if not hmac.compare_digest(sig, self._sig(ts)):
            return False
        return time.time() - int(ts) < SESSION_DAYS * 86400

    def check_password(self, ip, pw):
        """Restituisce (ok, secondi_di_attesa). Dopo 5 errori blocca l'IP
        per un tempo che raddoppia a ogni errore (max 15 minuti)."""
        now = time.time()
        with self.lock:
            n, until = self.fails.get(ip, (0, 0))
            if until > now:
                return False, int(until - now) + 1
        ok = hmac.compare_digest(hashlib.sha256(pw.encode()).digest(), hashlib.sha256(APP_PASSWORD.encode()).digest())
        with self.lock:
            if ok:
                self.fails.pop(ip, None)
                return True, 0
            n += 1
            wait = min(900, 30 * 2 ** (n - 5)) if n >= 5 else 0
            self.fails[ip] = (n, now + wait)
            if len(self.fails) > 1000:
                self.fails.clear()
            return False, wait


# --------------------------------------------------------------------------
# Proxy verso TMDB con cache in memoria (LRU limitata in MB)
# --------------------------------------------------------------------------
ALLOWED_TMDB = re.compile(
    r"^/(?:movie/\d+(?:/(?:watch/providers|recommendations|similar|credits|keywords|videos))?"
    r"|search/(?:movie|keyword)|discover/movie|watch/providers/movie|genre/movie/list|configuration)$"
)
# sottorisorse che l'app chiede insieme alla scheda di un film (append_to_response)
ALLOWED_APPEND = {"credits", "keywords", "watch/providers", "recommendations", "similar", "videos"}


class TMDBError(Exception):
    def __init__(self, status, code):
        Exception.__init__(self, code)
        self.status, self.code = status, code


class TMDBProxy:
    """Le risposte vengono chieste a TMDB compresse (gzip) e restano compresse in
    cache: la cache contiene circa 5 volte più schede e le risposte ai browser
    non vanno ricompresse a ogni richiesta."""

    def __init__(self, config):
        self.config = config
        self.cache = OrderedDict()
        self.size = 0
        self.max = int(CACHE_MB * 1024 * 1024)
        self.lock = threading.Lock()

    @staticmethod
    def ttl(path):
        if "watch/providers" in path and path.startswith("/movie/"):
            return 6 * 3600
        if path.startswith("/search"):
            return 3600
        if path in ("/watch/providers/movie", "/genre/movie/list", "/configuration"):
            return 24 * 3600
        return 6 * 3600

    def clear(self):
        with self.lock:
            self.cache.clear()
            self.size = 0

    def _get_cached(self, k):
        with self.lock:
            hit = self.cache.get(k)
            if hit and hit[0] > time.time():
                self.cache.move_to_end(k)
                return hit[1], hit[2]
            if hit:
                self.size -= len(hit[1])
                del self.cache[k]
        return None

    def _put(self, k, body, gz, ttl):
        if len(body) > self.max // 4:
            return
        with self.lock:
            if k in self.cache:
                self.size -= len(self.cache[k][1])
            self.cache[k] = (time.time() + ttl, body, gz)
            self.size += len(body)
            while self.size > self.max and self.cache:
                _, old = self.cache.popitem(last=False)
                self.size -= len(old[1])

    def fetch(self, path, query, key=None, use_cache=True):
        """Restituisce (corpo, compresso): compresso=True se il corpo è in gzip."""
        if not ALLOWED_TMDB.match(path):
            raise TMDBError(404, "path_not_allowed")
        for a, b in query:
            if a == "append_to_response" and not set(b.split(",")) <= ALLOWED_APPEND:
                raise TMDBError(404, "path_not_allowed")
        key = key or self.config.tmdb_key()
        if not key:
            raise TMDBError(428, "nokey")
        params = sorted((a, b) for a, b in query if a.lower() != "api_key")
        ck = path + "?" + urlencode(params)
        if use_cache:
            hit = self._get_cached(ck)
            if hit is not None:
                return hit
        headers = {"Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": "CineGusto/" + VERSION}
        if len(key) > 60:  # token v4 "di accesso in lettura"
            headers["Authorization"] = "Bearer " + key
        else:  # chiave API v3
            params = params + [("api_key", key)]
        url = TMDB_API + path + ("?" + urlencode(params) if params else "")
        for attempt in range(3):
            try:
                with urlopen(Request(url, headers=headers), timeout=15) as r:
                    body = r.read()
                    enc = (r.headers.get("Content-Encoding") or "identity").strip().lower()
                break
            except HTTPError as e:
                if e.code == 429 and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if e.code == 401:
                    raise TMDBError(502, "tmdb_401")
                if e.code == 404:
                    raise TMDBError(404, "tmdb_404")
                raise TMDBError(502, "tmdb_http_%d" % e.code)
            except (http.client.InvalidURL, ValueError):
                # URL o intestazione non validi: il messaggio dell'eccezione conterrebbe
                # l'indirizzo completo con la chiave, quindi non va nel log
                log.error("Richiesta a TMDB non valida: controlla TMDB_API_BASE e TMDB_KEY")
                raise TMDBError(502, "tmdb_config")
            except (URLError, OSError, http.client.HTTPException) as e:
                if attempt < 1:
                    time.sleep(1)
                    continue
                # solo il motivo (es. "Connection refused"), mai l'URL che contiene la chiave
                log.warning("TMDB non raggiungibile: %s", getattr(e, "reason", None) or type(e).__name__)
                raise TMDBError(504, "tmdb_unreachable")
        if enc not in ("gzip", "identity"):
            raise TMDBError(502, "tmdb_encoding")
        gz = enc == "gzip"
        if not gz and len(body) > 1024:
            body, gz = gzip.compress(body, 6), True
        if use_cache:
            self._put(ck, body, gz, self.ttl(path))
        return body, gz


# --------------------------------------------------------------------------
# File statici (tenuti in memoria, anche compressi)
# --------------------------------------------------------------------------
MIME = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".webmanifest": "application/manifest+json", ".png": "image/png",
    ".svg": "image/svg+xml", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
}


class Static:
    def __init__(self, root):
        self.files = {}
        for name in os.listdir(root):
            p = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            if os.path.isfile(p) and ext in MIME:
                with open(p, "rb") as f:
                    raw = f.read()
                gz = gzip.compress(raw, 6) if ext in (".html", ".js", ".css", ".json", ".webmanifest", ".svg") else None
                etag = '"%s"' % hashlib.sha1(raw).hexdigest()[:16]
                self.files["/" + name] = (MIME[ext], raw, gz, etag)
        if "/index.html" not in self.files:
            raise SystemExit("public/index.html mancante in %s" % root)
        self.csp = page_csp(self.files["/index.html"][1])

    def get(self, path):
        if path == "/":
            path = "/index.html"
        return path, self.files.get(path)


CSP = ("default-src 'self'; img-src 'self' data: https://image.tmdb.org; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
       "script-src 'self' %s; connect-src 'self'; manifest-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
INLINE_SCRIPT = re.compile(rb"<script>(.*?)</script>", re.S)


def page_csp(html):
    """CSP della pagina. Lo script in linea è autorizzato dalla sua impronta SHA-256:
    i browser che la supportano ignorano allora 'unsafe-inline' (lasciato solo per
    quelli molto vecchi), quindi un attributo onerror="…" iniettato non viene eseguito.
    Il browser calcola l'impronta dopo aver convertito i fine riga CRLF in LF."""
    text = html.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    srcs = ["'sha256-%s'" % base64.b64encode(hashlib.sha256(js).digest()).decode("ascii")
            for js in INLINE_SCRIPT.findall(text)]
    return CSP % " ".join(srcs + ["'unsafe-inline'"])


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "CineGusto/" + VERSION
    protocol_version = "HTTP/1.1"
    # Una connessione ferma (telefono in standby, client lento) non tiene occupato un
    # thread per sempre: dopo 60 secondi senza attività viene chiusa.
    timeout = 60

    # --- utilità ---------------------------------------------------------
    def log_message(self, fmt, *args):
        if LOG_REQUESTS:
            log.info("%s %s", self.client_address[0], fmt % args)

    def parse_request(self):
        # per ogni richiesta: intestazioni della precedente (stessa connessione) non valgono
        self.body_read = False
        self.headers = None
        return BaseHTTPRequestHandler.parse_request(self)

    def body_length(self):
        """Lunghezza del corpo se leggibile (da 0 a MAX_BODY), altrimenti None."""
        if self.headers.get("Transfer-Encoding"):
            return None
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        return n if 0 <= n <= MAX_BODY else None

    def discard_body(self):
        """Con il keep-alive un corpo non letto (richiesta rifiutata prima di leggerlo)
        verrebbe preso per l'inizio della richiesta successiva. Lo si legge e scarta;
        se è troppo grande o di lunghezza ignota si chiude la connessione dopo la
        risposta. Restituisce True se la connessione va chiusa."""
        if getattr(self, "body_read", True) or getattr(self, "headers", None) is None:
            return False
        self.body_read = True
        n = self.body_length()
        try:
            while n:
                chunk = self.rfile.read(min(n, 65536))
                if not chunk:
                    break
                n -= len(chunk)
        except OSError:
            n = None
        return n is None

    def send_response(self, code, message=None):
        must_close = self.discard_body()
        BaseHTTPRequestHandler.send_response(self, code, message)
        if must_close:
            self.send_header("Connection", "close")

    def _common_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")

    def send_bytes(self, status, body, ctype="application/json", extra=None, compressible=True, gzipped=False):
        """gzipped=True: body è già compresso (risposte TMDB in cache, stato)."""
        accepts = "gzip" in self.headers.get("Accept-Encoding", "")
        gz = gzipped
        if gz and not accepts:
            body, gz = gzip.decompress(body), False
        elif not gz and compressible and len(body) > 1024 and accepts:
            body, gz = gzip.compress(body, 5), True
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self._common_headers()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, obj, extra=None):
        hdr = {"Cache-Control": "no-store"}
        hdr.update(extra or {})
        self.send_bytes(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra=hdr)

    def tokens(self):
        """Valori del cookie di sessione. Lettura diretta invece di SimpleCookie, che
        scarta l'intera intestazione (e quindi la sessione) se un cookie di un'altra
        app sullo stesso indirizzo contiene JSON, spazi o virgolette."""
        out = []
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, sep, value = part.partition("=")
            if sep and name.strip() == COOKIE_NAME:
                out.append(value.strip().strip('"'))
        return out

    def authed(self):
        return not APP.auth.required or any(APP.auth.valid(t) for t in self.tokens())

    def client_ip(self):
        return self.client_address[0]

    def read_json_body(self):
        n = self.body_length()
        if not n:
            raise ValueError("corpo assente o troppo grande")
        self.body_read = True
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw.decode("utf-8"))
        except RecursionError:
            raise ValueError("JSON troppo annidato")
        if not isinstance(body, dict):
            raise ValueError("il corpo deve essere un oggetto JSON")
        return body

    # SEC-04: con il "DNS rebinding" un sito esterno fa puntare un suo nome all'IP del
    # Raspberry e, per il browser, diventa la stessa origine dell'app. Il nome resta però
    # nell'intestazione Host: si accettano solo indirizzi IP, i nomi del Raspberry e
    # quelli elencati in ALLOWED_HOSTS.
    REJECTED_HOSTS = set()

    def host_ok(self, path):
        raw = self.headers.get("Host")
        if not raw or "*" in ALLOWED_HOSTS:
            return True
        name = host_name(raw)
        if name is None or name in OWN_HOSTS or name in ALLOWED_HOSTS:
            return True
        rej = Handler.REJECTED_HOSTS
        if name not in rej and len(rej) < 100:  # una riga di log per nome, senza riempire il disco
            rej.add(name)
            log.warning("Rifiutata una richiesta da %s con il nome %r. Se è un nome che usi tu, "
                        "aggiungilo ad ALLOWED_HOSTS nel file .env e riavvia", self.client_ip(), name[:200])
        msg = ("Nome non riconosciuto. Apri CineGusto con l'indirizzo IP del Raspberry oppure "
               "aggiungi questo nome alla riga ALLOWED_HOSTS del file .env e riavvia il servizio.")
        if path.startswith("/api/"):
            self.send_json(400, {"error": "host_not_allowed", "detail": msg})
        else:
            self.send_bytes(400, msg.encode("utf-8"), "text/plain; charset=utf-8", extra={"Cache-Control": "no-store"})
        return False

    def cookie_header(self, value, max_age):
        parts = ["%s=%s" % (COOKIE_NAME, value), "Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=%d" % max_age]
        if SECURE_COOKIE:
            parts.append("Secure")
        return "; ".join(parts)

    # --- GET -------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        try:
            if not self.host_ok(path):
                return
            if path == "/api/health":
                return self.send_json(200, {"ok": True, "version": VERSION})
            if path == "/api/me":
                return self.send_json(200, {
                    "auth_required": APP.auth.required, "logged_in": self.authed(),
                    "has_key": bool(APP.config.tmdb_key()) if self.authed() else None,
                    "key_source": APP.config.key_source() if self.authed() else None,
                    "version": VERSION})
            if path.startswith("/api/"):
                if not self.authed():
                    return self.send_json(401, {"error": "auth"})
                if path == "/api/state":
                    return self.send_bytes(200, APP.store.dump_gzip(), extra={"Cache-Control": "no-store"}, gzipped=True)
                if path.startswith("/api/tmdb/"):
                    tpath = path[len("/api/tmdb"):]
                    try:
                        body, gz = APP.tmdb.fetch(tpath, parse_qsl(url.query, keep_blank_values=False))
                    except TMDBError as e:
                        return self.send_json(e.status, {"error": e.code})
                    return self.send_bytes(200, body, extra={"Cache-Control": "private, max-age=300"}, gzipped=gz)
                return self.send_json(404, {"error": "not_found"})
            # file statici
            name, f = APP.static.get(path)
            if not f:
                return self.send_bytes(404, b"Not found", "text/plain; charset=utf-8", compressible=False)
            ctype, raw, gz, etag = f
            hdr = {"ETag": etag, "Cache-Control": "no-cache" if name == "/index.html" else "public, max-age=86400"}
            if name == "/index.html":
                hdr["Content-Security-Policy"] = APP.static.csp
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                for k, v in hdr.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            use_gz = gz is not None and "gzip" in self.headers.get("Accept-Encoding", "")
            body = gz if use_gz else raw
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if use_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self._common_headers()
            for k, v in hdr.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("Errore su GET %s", path)
            try:
                self.send_json(500, {"error": "server"})
            except Exception:
                pass

    # --- POST ------------------------------------------------------------
    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            if not self.host_ok(path):
                return
            # protezione CSRF: un sito esterno non può aggiungere questa intestazione
            if self.headers.get("X-CineGusto") != "1":
                return self.send_json(403, {"error": "csrf"})
            if path == "/api/login":
                if not APP.auth.required:
                    return self.send_json(200, {"ok": True})
                body = self.read_json_body()
                ok, wait = APP.auth.check_password(self.client_ip(), str(body.get("password", "")))
                if ok:
                    log.info("Accesso riuscito da %s", self.client_ip())
                    return self.send_json(200, {"ok": True}, {"Set-Cookie": self.cookie_header(APP.auth.make_token(), SESSION_DAYS * 86400)})
                if wait:
                    log.warning("Troppi tentativi da %s: blocco %ss", self.client_ip(), wait)
                    return self.send_json(429, {"error": "too_many", "retry_after": wait}, {"Retry-After": str(wait)})
                time.sleep(0.8)
                return self.send_json(401, {"error": "wrong_password"})
            if path == "/api/logout":
                return self.send_json(200, {"ok": True}, {"Set-Cookie": self.cookie_header("", 0)})
            if not self.authed():
                return self.send_json(401, {"error": "auth"})
            if path == "/api/ops":
                body = self.read_json_body()
                try:
                    rev = APP.store.apply(body.get("ops"))
                except StoreClosed:
                    return self.send_json(503, {"error": "shutting_down"}, {"Retry-After": "10"})
                return self.send_json(200, {"ok": True, "rev": rev})
            if path == "/api/config":
                body = self.read_json_body()
                if ENV_TMDB_KEY:
                    return self.send_json(409, {"error": "key_in_env"})
                key = str(body.get("tmdb_key", "")).strip()
                if key:
                    if len(key) > 1000 or not re.match(r"^[A-Za-z0-9._\-]+$", key):
                        return self.send_json(400, {"error": "key_format"})
                    try:
                        APP.tmdb.fetch("/configuration", [], key=key, use_cache=False)
                    except TMDBError as e:
                        return self.send_json(e.status, {"error": e.code})
                APP.config.set_tmdb_key(key)
                APP.tmdb.clear()
                log.info("Chiave TMDB %s dall'app", "aggiornata" if key else "rimossa")
                return self.send_json(200, {"ok": True, "has_key": bool(key)})
            return self.send_json(404, {"error": "not_found"})
        except ValueError as e:
            return self.send_json(400, {"error": "bad_request", "detail": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("Errore su POST %s", path)
            try:
                self.send_json(500, {"error": "server"})
            except Exception:
                pass


class App:
    pass


APP = App()


def main():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        probe = os.path.join(DATA_DIR, ".write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        log.error("La cartella dati %s non è scrivibile (%s).", DATA_DIR, e)
        log.error("Soluzione: sudo chown -R %d:%d %s", os.getuid(), os.getgid(), DATA_DIR)
        sys.exit(1)

    APP.store = Store()
    APP.config = Config()
    APP.auth = Auth(APP.config.secret)
    APP.tmdb = TMDBProxy(APP.config)
    APP.static = Static(PUBLIC_DIR)

    stop = threading.Event()

    def flusher():
        while not stop.wait(3):
            APP.store.flush()

    threading.Thread(target=flusher, daemon=True).start()

    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True

    def shutdown(signum, frame):
        # Qui solo segnalazioni: il salvataggio finale avviene nel "finally" di
        # main(), dopo l'uscita da serve_forever.
        log.info("Arresto in corso, salvo i dati…")
        stop.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    log.info("CineGusto %s in ascolto su http://%s:%d", VERSION, HOST, PORT)
    log.info("Dati in %s", DATA_DIR)
    if not APP_PASSWORD:
        log.warning("APP_PASSWORD non impostata: chiunque sulla rete può aprire l'app.")
    if not APP.config.tmdb_key():
        log.warning("Chiave TMDB non ancora configurata: inseriscila dalle Impostazioni dell'app o in .env (TMDB_KEY).")
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        stop.set()
        APP.store.close()  # attende un salvataggio in corso e salva il resto
        httpd.server_close()
        log.info("Arrestato.")


if __name__ == "__main__":
    main()
