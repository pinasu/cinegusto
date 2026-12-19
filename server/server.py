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
  * con GEMINI_KEY chiede a Gemini di cosa parlano davvero i film che ami e, di
    notte, film affini per temi e atmosfera, verificati uno a uno su TMDB e
    salvati in data/recs.json (sono i consigli di "Per te")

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
import unicodedata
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
# Gemini (facoltativo): analisi dei temi dei film e consigli "per affinità profonda"
GEMINI_KEY = os.environ.get("GEMINI_KEY", "").strip()
# Vuota (predefinito): il server sceglie da solo il modello Flash stabile più recente tra
# quelli che la chiave può usare, così un modello ritirato da Google non blocca l'app.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "").strip()
GEMINI_API = os.environ.get("GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
# Consigli notturni: alle RECS_HOUR (ora locale, vedi TZ), al massimo ogni RECS_DAYS giorni
# e solo se nel frattempo hai dato 4 o 5 stelle a film nuovi. Se entro un'ora non riesce,
# restano i consigli precedenti. RECS_CHECK_SECONDS: ogni quanto il server controlla.
RECS_HOUR = min(23, max(0, int(os.environ.get("RECS_HOUR", "3").strip() or "3")))
RECS_DAYS = max(1, int(os.environ.get("RECS_DAYS", "2").strip() or "2"))
RECS_CHECK_SECONDS = max(1, int(os.environ.get("RECS_CHECK_SECONDS", "60").strip() or "60"))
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
# Gemini (facoltativo): di cosa parla davvero un film, e film affini
# --------------------------------------------------------------------------
# Le parole chiave di TMDB descrivono soprattutto l'ambientazione (Solaris: "spazio",
# "stazione spaziale"). Un modello linguistico coglie il nucleo (lutto, memoria, rimorso)
# e propone film che lo condividono anche in tutt'altro contesto. Ogni titolo proposto
# viene cercato su TMDB: quelli che non esistono, o che non si riconoscono con certezza,
# vengono scartati, quindi l'app mostra solo film veri, con locandina e piattaforme.

class AIError(Exception):
    def __init__(self, status, code):
        Exception.__init__(self, code)
        self.status, self.code = status, code


def norm_title(s):
    """Titolo confrontabile: minuscolo, senza accenti, punteggiatura né articoli iniziali."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"&", " and ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"^(the|a|an|il|lo|la|i|gli|le|un|una|uno|l) ", "", s)


def clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def str_list(v, n, size):
    out = []
    for x in v if isinstance(v, list) else []:
        x = clip(x, size)
        if x and x.lower() not in (o.lower() for o in out):
            out.append(x)
    return out[:n]


def parallel(items, fn, workers=4):
    """fn su ogni elemento, al massimo `workers` alla volta; un errore dà None."""
    out = [None] * len(items)
    idx = [0]
    lock = threading.Lock()

    def run():
        while True:
            with lock:
                i = idx[0]
                idx[0] += 1
            if i >= len(items):
                return
            try:
                out[i] = fn(items[i])
            except Exception:
                out[i] = None

    ts = [threading.Thread(target=run, daemon=True) for _ in range(min(workers, len(items)))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


ANALYSIS_SCHEMA = {
    "type": "OBJECT",
    "properties": {"analisi": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "INTEGER"},
            "nucleo": {"type": "STRING"},
            "temi": {"type": "ARRAY", "items": {"type": "STRING"}},
            "atmosfera": {"type": "ARRAY", "items": {"type": "STRING"}},
            "ritmo": {"type": "STRING", "enum": ["lento", "medio", "serrato"]},
        },
        "required": ["id", "nucleo", "temi", "atmosfera", "ritmo"]}}},
    "required": ["analisi"],
}
SUGGEST_SCHEMA = {
    "type": "OBJECT",
    "properties": {"suggerimenti": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {
            "titolo": {"type": "STRING"},
            "anno": {"type": "INTEGER"},
            "da_id": {"type": "INTEGER"},
            "motivo": {"type": "STRING"},
        },
        "required": ["titolo", "anno", "da_id", "motivo"]}}},
    "required": ["suggerimenti"],
}
SYSTEM_PROMPT = (
    "Sei un critico cinematografico colto e preciso. Guardi oltre il genere e l'ambientazione: "
    "ti interessa di cosa parla davvero un film (temi umani, domande, emozioni), la sua atmosfera "
    "e il suo ritmo. Citi solo film realmente esistenti, con titolo e anno corretti. "
    "Scrivi in italiano. Rispondi solo con il JSON richiesto.")


class Gemini:
    """Client minimo dell'API Gemini (generateContent con risposta JSON) più due cache:
    le analisi dei film su disco (data/ai.json: un film si analizza una volta sola) e i
    consigli in memoria per 12 ore (il piano gratuito ha pochi messaggi al giorno)."""

    MAX_FILMS = 3000
    BATCH = 10
    REC_TTL = 12 * 3600

    def __init__(self, tmdb):
        self.tmdb = tmdb
        self.path = os.path.join(DATA_DIR, "ai.json")
        self.lock = threading.Lock()
        self.call_lock = threading.Lock()  # una richiesta a Gemini alla volta
        data = read_json(self.path, {})
        films = data.get("films")
        self.films = films if isinstance(films, dict) else {}
        self.recs = OrderedDict()

    @property
    def enabled(self):
        return bool(GEMINI_KEY)

    # --- scelta del modello --------------------------------------------------
    # Google ritira i modelli in fretta (gemini-2.5-flash nel dicembre 2026). Senza
    # GEMINI_MODEL il server chiede l'elenco dei modelli disponibili per la chiave e usa
    # il Flash stabile più recente (es. gemini-3.8-flash); se un giorno sparisce, sceglie
    # di nuovo. Con GEMINI_MODEL usa quello indicato e basta.
    MODEL_RE = re.compile(r"^gemini-(\d+(?:\.\d+)?)-flash(-lite)?$")
    auto_model = None
    auto_t = 0.0

    def current_model(self):
        """Modello in uso, oppure None se è automatico e non ancora scelto."""
        return GEMINI_MODEL or self.auto_model

    def model(self):
        if GEMINI_MODEL:
            return GEMINI_MODEL
        if self.auto_model and time.time() - self.auto_t < 86400:
            return self.auto_model
        names = self._list_models()
        ranked = []
        for n in names:
            m = self.MODEL_RE.match(n)
            if m:
                ranked.append(((1 if not m.group(2) else 0, float(m.group(1))), n))  # Flash prima di Flash-Lite
        ranked.sort(reverse=True)
        self.candidates = [n for _, n in ranked]
        best = ranked[0] if ranked else None
        if not best:
            log.error("Gemini: nessun modello Flash disponibile per questa chiave (trovati: %s). "
                      "Indica un modello con GEMINI_MODEL nel file .env", ", ".join(names[:15]) or "nessuno")
            raise AIError(502, "ai_model")
        if best[1] != self.auto_model:
            log.info("Gemini: scelto in automatico il modello %s (disponibili: %s)", best[1], ", ".join(self.candidates[:6]))
        self.auto_model, self.auto_t = best[1], time.time()
        return best[1]

    candidates = []

    def fallback_model(self, tried):
        """Un altro modello Flash disponibile (in ordine di preferenza), se c'è."""
        for n in self.candidates:
            if n not in tried:
                return n
        return None

    def _list_models(self):
        names, token = [], ""
        for _ in range(5):
            url = "%s/models?pageSize=1000%s" % (GEMINI_API, "&pageToken=" + token if token else "")
            req = Request(url, headers={"x-goog-api-key": GEMINI_KEY, "User-Agent": "CineGusto/" + VERSION})
            try:
                with urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode("utf-8"))
            except HTTPError as e:
                try:
                    detail = e.read()[:2000].decode("utf-8", "replace")
                except Exception:
                    detail = ""
                if e.code in (401, 403) or "API_KEY_INVALID" in detail or "API key not valid" in detail:
                    raise AIError(502, "ai_key")
                if e.code == 429:
                    raise AIError(429, "ai_quota")
                log.warning("Gemini: elenco dei modelli non disponibile (HTTP %d)", e.code)
                raise AIError(502, "ai_http_%d" % e.code)
            except (http.client.InvalidURL, ValueError):
                log.error("Richiesta a Gemini non valida: controlla GEMINI_API_BASE")
                raise AIError(502, "ai_config")
            except (URLError, OSError, http.client.HTTPException) as e:
                log.warning("Gemini non raggiungibile: %s", getattr(e, "reason", None) or type(e).__name__)
                raise AIError(504, "ai_unreachable")
            for m in data.get("models") or []:
                if isinstance(m, dict) and "generateContent" in (m.get("supportedGenerationMethods") or []):
                    n = str(m.get("name") or "")
                    names.append(n[len("models/"):] if n.startswith("models/") else n)
            token = data.get("nextPageToken") or ""
            if not token:
                break
        return names

    # --- chiamata all'API --------------------------------------------------
    def _generate(self, prompt, schema, temperature):
        if not self.enabled:
            raise AIError(409, "ai_off")
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema,
                                 "temperature": temperature, "maxOutputTokens": 8192},
        }).encode("utf-8")
        # la chiave va nell'intestazione, mai nell'indirizzo: così non finisce nei log
        headers = {"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY,
                   "User-Agent": "CineGusto/" + VERSION}
        if not self.call_lock.acquire(timeout=150):
            raise AIError(503, "ai_busy")
        try:
            model = self.model()
            url = "%s/models/%s:generateContent" % (GEMINI_API, model)
            retried_404 = False
            tried = [model]
            for attempt in range(4):
                try:
                    with urlopen(Request(url, data=body, headers=headers, method="POST"), timeout=120) as r:
                        raw = r.read()
                    break
                except HTTPError as e:
                    try:
                        detail = e.read()[:2000].decode("utf-8", "replace")
                    except Exception:
                        detail = ""
                    if e.code in (500, 502, 503, 504):
                        # 503 = Gemini sovraccarico: col piano gratuito succede spesso e passa
                        # in pochi secondi. Si riprova con attese crescenti; in automatico,
                        # all'ultimo tentativo si passa a un altro modello Flash disponibile.
                        if attempt < 2:
                            log.info("Gemini %s: HTTP %d (sovraccarico?), riprovo tra %ds", model, e.code, 3 * (attempt + 1))
                            time.sleep(3 * (attempt + 1))
                            continue
                        if attempt == 2 and not GEMINI_MODEL:
                            alt = self.fallback_model(tried)
                            if alt:
                                log.info("Gemini %s ancora sovraccarico: provo %s", model, alt)
                                model = alt
                                tried.append(alt)
                                url = "%s/models/%s:generateContent" % (GEMINI_API, model)
                                continue
                        log.warning("Gemini: errore HTTP %d dopo %d tentativi", e.code, attempt + 1)
                        raise AIError(503, "ai_overloaded")
                    if e.code == 429:
                        raise AIError(429, "ai_quota")
                    if e.code in (401, 403) or "API_KEY_INVALID" in detail or "API key not valid" in detail:
                        raise AIError(502, "ai_key")
                    if e.code == 404 and not GEMINI_MODEL and not retried_404:
                        # il modello scelto in automatico è stato ritirato: se ne sceglie un altro
                        retried_404 = True
                        self.auto_model = None
                        model = self.model()
                        tried.append(model)
                        url = "%s/models/%s:generateContent" % (GEMINI_API, model)
                        continue
                    if e.code == 404:
                        log.error("Gemini: modello %r non disponibile per questa chiave. Togli GEMINI_MODEL dal "
                                  "file .env per sceglierlo in automatico", model)
                        raise AIError(502, "ai_model")
                    log.warning("Gemini: errore HTTP %d", e.code)
                    raise AIError(502, "ai_http_%d" % e.code)
                except (http.client.InvalidURL, ValueError):
                    log.error("Richiesta a Gemini non valida: controlla GEMINI_API_BASE e GEMINI_MODEL")
                    raise AIError(502, "ai_config")
                except (URLError, OSError, http.client.HTTPException) as e:
                    if attempt == 0:
                        time.sleep(1)
                        continue
                    log.warning("Gemini non raggiungibile: %s", getattr(e, "reason", None) or type(e).__name__)
                    raise AIError(504, "ai_unreachable")
            else:
                raise AIError(503, "ai_overloaded")
        finally:
            self.call_lock.release()
        try:
            data = json.loads(raw.decode("utf-8"))
            cand = (data.get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
            out = json.loads(text)
        except (ValueError, AttributeError, IndexError, TypeError):
            reason = ""
            try:
                reason = cand.get("finishReason") or (data.get("promptFeedback") or {}).get("blockReason") or ""
            except Exception:
                pass
            log.warning("Gemini: risposta non utilizzabile (%s)", reason or "JSON non valido")
            raise AIError(502, "ai_bad_response")
        usage = data.get("usageMetadata") or {}
        log.info("Gemini %s: %s token", model, usage.get("totalTokenCount", "?"))
        if not isinstance(out, dict):
            raise AIError(502, "ai_bad_response")
        return out

    # --- dati TMDB per l'analisi ------------------------------------------
    def _tmdb_json(self, path, query):
        body, gz = self.tmdb.fetch(path, query)
        return json.loads((gzip.decompress(body) if gz else body).decode("utf-8"))

    def _facts(self, mid):
        d = self._tmdb_json("/movie/%d" % mid, [("language", "it-IT"), ("append_to_response", "credits,keywords")])
        year = str(d.get("release_date") or "")[:4]
        return {
            "id": mid, "title": clip(d.get("title"), 120), "original": clip(d.get("original_title"), 120), "year": year,
            "genres": [clip(g.get("name"), 30) for g in d.get("genres") or [] if isinstance(g, dict)][:4],
            "director": [clip(c.get("name"), 60) for c in (d.get("credits") or {}).get("crew") or []
                         if isinstance(c, dict) and c.get("job") == "Director"][:2],
            "keywords": [clip(k.get("name"), 40) for k in (d.get("keywords") or {}).get("keywords") or [] if isinstance(k, dict)][:12],
            "overview": clip(d.get("overview"), 700),
        }

    # --- analisi -------------------------------------------------------------
    def cached(self, ids):
        with self.lock:
            return {str(i): self.films[str(i)] for i in ids if str(i) in self.films}

    def analyze(self, ids):
        """Analisi dei film indicati: quelle già fatte dalla cache, le altre con Gemini
        (a gruppi di BATCH film per richiesta). Restituisce {id: analisi}."""
        have = self.cached(ids)
        missing = [i for i in ids if str(i) not in have]
        if not missing:
            return have
        if not self.enabled:
            raise AIError(409, "ai_off")
        facts = [f for f in parallel(missing, self._facts) if f]
        for start in range(0, len(facts), self.BATCH):
            group = facts[start:start + self.BATCH]
            lines = []
            for f in group:
                lines.append("[id %d] %s%s (%s)%s%s\n  Generi: %s. Parole chiave TMDB: %s.\n  Trama: %s" % (
                    f["id"], f["title"], " / " + f["original"] if f["original"] and f["original"] != f["title"] else "",
                    f["year"] or "anno ignoto", " — regia di " if f["director"] else "", ", ".join(f["director"]),
                    ", ".join(f["genres"]) or "-", ", ".join(f["keywords"]) or "-", f["overview"] or "-"))
            prompt = (
                "Per ciascuno di questi film descrivi di cosa parla DAVVERO, al di là del genere e "
                "dell'ambientazione (esempio: Solaris non parla di spazio ma di lutto, memoria e senso di colpa).\n"
                "Per ogni film:\n"
                "- nucleo: una frase (max 160 caratteri) sul cuore del film;\n"
                "- temi: da 3 a 6 temi profondi, 1-3 parole ciascuno, minuscoli (es. \"elaborazione del lutto\");\n"
                "- atmosfera: da 2 a 4 aggettivi o brevi espressioni sul tono (es. \"malinconica\", \"ipnotica\");\n"
                "- ritmo: lento, medio o serrato.\n"
                "Usa lo stesso id indicato tra parentesi quadre. Se un film non lo conosci bene, basati sulla trama.\n\n"
                + "\n\n".join(lines))
            out = self._generate(prompt, ANALYSIS_SCHEMA, 0.3)
            now = int(time.time())
            known = set(f["id"] for f in group)
            by_id = {f["id"]: f for f in group}
            new = {}
            for a in out.get("analisi") or []:
                if not isinstance(a, dict):
                    continue
                try:
                    mid = int(a.get("id"))
                except (TypeError, ValueError):
                    continue
                if mid not in known:
                    continue
                item = {"title": by_id[mid]["title"], "year": by_id[mid]["year"],
                        "nucleo": clip(a.get("nucleo"), 220), "temi": str_list(a.get("temi"), 6, 40),
                        "atmosfera": str_list(a.get("atmosfera"), 4, 30),
                        "ritmo": a.get("ritmo") if a.get("ritmo") in ("lento", "medio", "serrato") else "",
                        "t": now}
                if item["nucleo"] and item["temi"]:
                    new[str(mid)] = item
            if new:
                self._save(new)
                have.update(new)
        return have

    def _save(self, new):
        with self.lock:
            self.films.update(new)
            if len(self.films) > self.MAX_FILMS:
                for k in sorted(self.films, key=lambda k: self.films[k].get("t", 0))[:len(self.films) - self.MAX_FILMS]:
                    del self.films[k]
            data = json.dumps({"v": 1, "films": self.films}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            try:
                atomic_write(self.path, data)
            except OSError as e:
                log.error("Salvataggio delle analisi non riuscito: %s", e)

    # --- consigli --------------------------------------------------------------
    def recommend(self, rated, exclude, fresh=False, count=24, proposed=None):
        """rated: [{id, title, year, stars, note}] dei film votati. Restituisce film
        proposti da Gemini e verificati su TMDB, ciascuno con il film amato da cui nasce."""
        liked = sorted((r for r in rated if r["stars"] >= 4), key=lambda r: -r["stars"])[:30]
        if len(liked) < 1:
            raise AIError(400, "ai_need_likes")
        disliked = [r for r in rated if r["stars"] <= 2][:25]
        key = hashlib.sha256(json.dumps([sorted((r["id"], r["stars"], r["note"]) for r in rated),
                                         sorted(exclude)]).encode()).hexdigest()
        now = time.time()
        with self.lock:
            hit = self.recs.get(key)
            if hit and not fresh and hit[0] > now:
                return hit[1]
        an = self.analyze([r["id"] for r in liked])
        lines = []
        for r in liked:
            a = an.get(str(r["id"])) or {}
            s = "[id %d] %s (%s), voto %d/5" % (r["id"], r["title"], r["year"] or "?", r["stars"])
            if a:
                s += "\n  Nucleo: %s\n  Temi: %s. Atmosfera: %s. Ritmo: %s." % (
                    a.get("nucleo", ""), ", ".join(a.get("temi", [])), ", ".join(a.get("atmosfera", [])), a.get("ritmo") or "-")
            if r["note"]:
                s += "\n  Nota personale: %s" % r["note"]
            lines.append(s)
        seen = ["%s (%s)" % (r["title"], r["year"] or "?") for r in rated][:200]
        prompt = (
            "Questi sono i film che mi sono piaciuti, con di cosa parlano davvero:\n\n" + "\n\n".join(lines) +
            ("\n\nFilm che NON mi sono piaciuti (evita film simili a questi): " +
             "; ".join("%s (%s)" % (r["title"], r["year"] or "?") for r in disliked) if disliked else "") +
            "\n\nFilm che ho già visto (non proporli): " + "; ".join(seen) +
            ("\n\nFilm che mi hai già proposto (non riproporli): " + "; ".join(proposed[:300]) if proposed else "") +
            "\n\nProponimi %d film che condividono il NUCLEO di quelli che amo (temi, domande, atmosfera), "
            "anche con generi e ambientazioni del tutto diversi: per esempio da Solaris possono nascere "
            "Arrival ma anche Eternal Sunshine of the Spotless Mind. Mescola titoli noti e meno ovvi, epoche "
            "e paesi diversi, e distribuisci i suggerimenti su più film tra quelli che amo.\n"
            "Per ciascuno:\n"
            "- titolo: il titolo originale esatto;\n"
            "- anno: l'anno di uscita;\n"
            "- da_id: l'id del film amato da cui nasce il suggerimento;\n"
            "- motivo: una frase in italiano (max 120 caratteri) sul legame profondo, senza nominare il film "
            "amato e senza parlare di genere o ambientazione.\n"
            "Solo film realmente esistenti, nessun film già visto." % count)
        out = self._generate(prompt, SUGGEST_SCHEMA, 0.8)
        by_id = dict((r["id"], r) for r in liked)
        skip = set(exclude) | set(r["id"] for r in rated)
        sugg = []
        for s in out.get("suggerimenti") or []:
            if not isinstance(s, dict) or not clip(s.get("titolo"), 150):
                continue
            try:
                year = int(s.get("anno") or 0)
            except (TypeError, ValueError):
                year = 0
            try:
                src = int(s.get("da_id") or 0)
            except (TypeError, ValueError):
                src = 0
            sugg.append({"titolo": clip(s.get("titolo"), 150), "anno": year,
                         "from": by_id.get(src, {}).get("title", ""), "from_id": src if src in by_id else 0,
                         "motivo": clip(s.get("motivo"), 160)})
        found = parallel(sugg[:count + 6], self._verify)
        items, ids = [], set()
        for s, m in zip(sugg, found):
            if not m or m["id"] in skip or m["id"] in ids:
                continue
            ids.add(m["id"])
            m.update({"why": s["motivo"], "from": s["from"], "from_id": s["from_id"]})
            items.append(m)
        log.info("Gemini: %d film proposti, %d verificati su TMDB", len(sugg), len(items))
        with self.lock:
            self.recs[key] = (now + self.REC_TTL, items)
            while len(self.recs) > 20:
                self.recs.popitem(last=False)
        return items

    def _verify(self, s):
        """Il film proposto esiste? Lo si cerca su TMDB e lo si accetta solo se titolo e
        anno corrispondono (anno con tolleranza di un anno, per le uscite a cavallo)."""
        res = self._tmdb_json("/search/movie", [("query", s["titolo"]), ("language", "it-IT")]).get("results") or []
        want = norm_title(s["titolo"])
        best, best_score = None, 0
        for m in res[:10]:
            if not isinstance(m, dict) or not isinstance(m.get("id"), int):
                continue
            titles = {norm_title(m.get("title")), norm_title(m.get("original_title"))}
            try:
                y = int(str(m.get("release_date") or "")[:4])
            except ValueError:
                y = 0
            dy = abs(y - s["anno"]) if y and s["anno"] else 9
            if want in titles:
                score = 4 if dy == 0 else 3 if dy == 1 else 1 if not s["anno"] else 0
            elif want and any(t and (want in t or t in want) for t in titles) and dy == 0:
                score = 2
            else:
                score = 0
            if score > best_score or (score == best_score and score and (m.get("vote_count") or 0) > (best.get("vote_count") or 0)):
                best, best_score = m, score
        if not best or best_score < 2:
            return None
        return dict((k, best.get(k)) for k in ("id", "title", "release_date", "poster_path", "genre_ids",
                                                 "vote_average", "vote_count", "popularity"))


# --------------------------------------------------------------------------
# Consigli di "Per te": generati di notte da Gemini e salvati su disco
# --------------------------------------------------------------------------
RECS_RETRY = 600          # dopo un errore si riprova ogni 10 minuti...
RECS_WINDOW = 3600        # ...ma solo entro un'ora: poi restano i consigli precedenti
RECS_MIN_LIKED = 3
RECS_COUNT = 40
RECS_MAX_ITEMS = 300


def hour_start(now):
    """Inizio dell'ora locale in corso (timestamp)."""
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, 0, 0, t.tm_wday, t.tm_yday, t.tm_isdst))


def recs_due(now, liked, meta, has_items):
    """Decide se generare i consigli adesso. Restituisce (motivo, inizio, fine finestra) o None.

    - "first": non ci sono ancora consigli: il primo lotto si prepara subito (una volta);
    - "night": è l'ora RECS_HOUR, sono passati almeno RECS_DAYS giorni dall'ultimo
      aggiornamento riuscito e da allora hai amato (4-5 stelle) film nuovi;
    - "retry": il tentativo è fallito ma l'ora concessa non è ancora finita.
    """
    if len(liked) < RECS_MIN_LIKED:
        return None
    ws, wu = meta.get("window_start") or 0, meta.get("window_until") or 0
    if ws <= now < wu:
        if meta.get("state") == "error" and now - (meta.get("attempt") or 0) >= RECS_RETRY:
            return ("retry", ws, wu)
        return None
    last_ok = meta.get("last_ok") or 0
    if not last_ok and not has_items and not meta.get("first_tried"):
        return ("first", now, now + RECS_WINDOW)
    if time.localtime(now).tm_hour != RECS_HOUR:
        return None
    night = hour_start(now)
    if ws == night:
        return None  # stanotte già tentato
    if last_ok:
        if now - last_ok < RECS_DAYS * 86400 - 2 * 3600:
            return None
        if not set(liked) - set(meta.get("liked") or []):
            return None  # nessun film nuovo che possa dare consigli nuovi
    return ("night", night, night + RECS_WINDOW)


class Recs:
    """Lotti di consigli di Gemini salvati in data/recs.json. I nuovi si aggiungono ai
    precedenti; un consiglio sparisce quando il film viene votato, scartato o messo in
    "Da vedere". Un aggiornamento fallito non tocca quelli già salvati."""

    def __init__(self, ai, store, tmdb):
        self.ai, self.store, self.tmdb = ai, store, tmdb
        self.path = os.path.join(DATA_DIR, "recs.json")
        self.lock = threading.Lock()
        data = read_json(self.path, {})
        items = data.get("items")
        meta = data.get("meta")
        self.items = items if isinstance(items, dict) else {}
        self.meta = meta if isinstance(meta, dict) else {}
        if self.meta.get("state") == "running":
            self.meta["state"] = "error"
            self.meta["error"] = "interrupted"
        self.running = False

    def _save(self):
        data = json.dumps({"v": 1, "items": self.items, "meta": self.meta}, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
        try:
            atomic_write(self.path, data)
        except OSError as e:
            log.error("Salvataggio dei consigli non riuscito: %s", e)

    def _snapshot(self):
        st = json.loads(self.store.dump().decode("utf-8"))
        ratings = st.get("ratings") if isinstance(st.get("ratings"), dict) else {}
        rated = []
        for k, r in ratings.items():
            if not isinstance(r, dict) or not str(k).isdigit() or r.get("stars") not in (1, 2, 3, 4, 5):
                continue
            rated.append({"id": int(k), "stars": r["stars"], "title": clip(r.get("title"), 120),
                          "year": clip(str(r.get("date") or "")[:4], 4), "note": clip(r.get("note"), 300)})
        hidden = set(int(k) for k in list(st.get("dismissed") or {}) + list(st.get("watch") or {}) if str(k).isdigit())
        hidden |= set(r["id"] for r in rated)
        settings = st.get("settings") if isinstance(st.get("settings"), dict) else {}
        region = settings.get("region") if isinstance(settings.get("region"), str) and re.match(r"^[A-Z]{2}$", settings.get("region")) else "IT"
        return rated, hidden, region

    @staticmethod
    def liked_ids(rated):
        return sorted(r["id"] for r in rated if r["stars"] >= 4)

    def tick(self, now=None):
        """Chiamata periodicamente: se è il momento, avvia la generazione in sottofondo."""
        if not self.ai.enabled or self.running:
            return None
        now = now or time.time()
        rated, hidden, region = self._snapshot()
        with self.lock:
            due = recs_due(now, self.liked_ids(rated), self.meta, bool(self.items))
            if not due:
                return None
            reason, ws, wu = due
            self.meta.update({"window_start": ws, "window_until": wu, "state": "running", "attempt": now})
            if reason == "first":
                self.meta["first_tried"] = True
            self.running = True
            self._save()
        threading.Thread(target=self._run, args=(reason, wu), daemon=True).start()
        return reason

    def _run(self, reason, deadline):
        log.info("Consigli: aggiornamento %s avviato", {"first": "iniziale", "night": "notturno", "retry": "(nuovo tentativo)"}[reason])
        try:
            rated, hidden, region = self._snapshot()
            with self.lock:
                current = dict(self.items)
            proposed = ["%s (%s)" % (m.get("title"), str(m.get("release_date") or "")[:4]) for m in current.values()]
            items = self.ai.recommend(rated, sorted(hidden | set(int(k) for k in current)), fresh=True,
                                      count=RECS_COUNT, proposed=proposed)
            if time.time() > deadline:
                raise AIError(504, "recs_late")

            def prov(m):
                d = self.ai._tmdb_json("/movie/%d/watch/providers" % m["id"], [])
                r = (d.get("results") or {}).get(region) or {}
                return sorted(set(p.get("provider_id") for k in ("flatrate", "free", "ads") for p in r.get(k) or []
                                  if isinstance(p, dict) and isinstance(p.get("provider_id"), int)))

            provs = parallel(items, prov)
            if time.time() > deadline:
                raise AIError(504, "recs_late")
            now = time.time()
            rated, hidden, _ = self._snapshot()
            with self.lock:
                added = 0
                for i, (m, pv) in enumerate(zip(items, provs)):
                    if str(m["id"]) in self.items or m["id"] in hidden:
                        continue
                    m.update({"added": int(now), "rank": i, "region": region, "prov": pv})
                    self.items[str(m["id"])] = m
                    added += 1
                self._prune(hidden)
                self.meta.update({"state": "ok", "error": "", "last_ok": int(now), "liked": self.liked_ids(rated), "added": added})
                self._save()
            log.info("Consigli: %d nuovi film salvati (%d in tutto)", added, len(self.items))
        except Exception as e:
            code = getattr(e, "code", None) or type(e).__name__
            with self.lock:
                self.meta.update({"state": "error", "error": str(code), "attempt": time.time()})
                self._save()
            log.warning("Consigli: aggiornamento non riuscito (%s), restano quelli precedenti", code)
        finally:
            self.running = False

    def _prune(self, hidden):
        for k in [k for k in self.items if int(k) in hidden]:
            del self.items[k]
        if len(self.items) > RECS_MAX_ITEMS:
            for k in sorted(self.items, key=lambda k: (self.items[k].get("added", 0), -self.items[k].get("rank", 0)))[:len(self.items) - RECS_MAX_ITEMS]:
                del self.items[k]

    def view(self):
        rated, hidden, region = self._snapshot()
        with self.lock:
            items = [m for k, m in self.items.items() if int(k) not in hidden]
            meta = dict(self.meta)
        items.sort(key=lambda m: (-m.get("added", 0), m.get("rank", 0)))
        liked = self.liked_ids(rated)
        return {
            "enabled": self.ai.enabled, "items": items, "last_ok": meta.get("last_ok") or 0,
            "state": "running" if self.running else meta.get("state") or "", "error": meta.get("error") or "",
            "liked": len(liked), "new_liked": len(set(liked) - set(meta.get("liked") or [])) if meta.get("last_ok") else len(liked),
            "min_liked": RECS_MIN_LIKED, "hour": RECS_HOUR, "days": RECS_DAYS,
        }


def int_list(v, n):
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, int) and not isinstance(x, bool) and 0 < x < 10 ** 10:
            out.append(x)
    return out[:n]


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
                    "ai": APP.ai.enabled if self.authed() else None,
                    "ai_model": ((APP.ai.current_model() or "auto") if APP.ai.enabled else None) if self.authed() else None,
                    "version": VERSION})
            if path.startswith("/api/"):
                if not self.authed():
                    return self.send_json(401, {"error": "auth"})
                if path == "/api/recs":
                    return self.send_json(200, APP.recs.view())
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
                if APP.ai.enabled and not APP.recs.meta.get("last_ok"):
                    # ancora nessun consiglio: il primo lotto parte appena ci sono abbastanza voti
                    threading.Thread(target=APP.recs.tick, daemon=True).start()
                return self.send_json(200, {"ok": True, "rev": rev})
            if path == "/api/ai/analyze":
                body = self.read_json_body()
                ids = int_list(body.get("ids"), 40)
                if body.get("cached_only") is True:
                    return self.send_json(200, {"analyses": APP.ai.cached(ids)})
                try:
                    return self.send_json(200, {"analyses": APP.ai.analyze(ids)})
                except (AIError, TMDBError) as e:
                    return self.send_json(e.status, {"error": e.code})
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


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Un telefono che va in stand-by chiude le sue connessioni senza avvisare:
        # non è un errore del server e non va scritto nel log come tale.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, socket.timeout)):
            return
        ThreadingHTTPServer.handle_error(self, request, client_address)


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
    APP.ai = Gemini(APP.tmdb)
    APP.recs = Recs(APP.ai, APP.store, APP.tmdb)

    stop = threading.Event()

    def flusher():
        while not stop.wait(3):
            APP.store.flush()

    threading.Thread(target=flusher, daemon=True).start()

    def recs_clock():
        while not stop.wait(RECS_CHECK_SECONDS):
            try:
                APP.recs.tick()
            except Exception:
                log.exception("Consigli: errore nel controllo periodico")

    if APP.ai.enabled:
        threading.Thread(target=recs_clock, daemon=True).start()

    httpd = Server((HOST, PORT), Handler)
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
    if APP.ai.enabled:
        log.info("Gemini attivo (%s): consigli per temi e atmosfera.", GEMINI_MODEL or "modello scelto in automatico")
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        stop.set()
        APP.store.close()  # attende un salvataggio in corso e salva il resto
        httpd.server_close()
        log.info("Arrestato.")


if __name__ == "__main__":
    main()
