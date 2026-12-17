#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Misure di riferimento (baseline) per CineGusto, solo libreria standard.

Avvia il finto TMDB e server.py con DATA_DIR in una cartella temporanea e una
password fittizia, poi registra: risposte degli endpoint, dimensione di
index.html (normale e gzip), memoria (RSS) e tempo CPU del server durante un
carico realistico (stato con N film votati, richieste TMDB con e senza cache).

Uso:   python3 tests/measure.py [--python /usr/bin/python3] [--ratings 500] [--json out.json]

Non tocca data/ né .env: tutto avviene in cartelle temporanee, su 127.0.0.1.
Le misure sono del PC su cui gira: per il Pi 1 vanno considerate solo come
confronto relativo tra versioni.
"""

import argparse
import gzip
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from fake_tmdb import FAKE_V3_KEY, FakeTMDB, movie_detail  # noqa: E402

PASSWORD = "password-di-prova"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Client:
    def __init__(self, port):
        self.port = port
        self.cookie = None

    def req(self, method, path, body=None, headers=None, raw=False):
        h = {"Accept-Encoding": "gzip"}
        if self.cookie:
            h["Cookie"] = self.cookie
        if method == "POST":
            h["X-CineGusto"] = "1"
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        t0 = time.perf_counter()
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        payload = r.read()
        dt = time.perf_counter() - t0
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        wire = len(payload)
        if hdrs.get("content-encoding") == "gzip":
            payload = gzip.decompress(payload)
        sc = hdrs.get("set-cookie")
        if sc and sc.startswith("cg_session=") and "Max-Age=0" not in sc:
            self.cookie = sc.split(";")[0]
        if raw:
            return r.status, hdrs, payload, wire, dt
        try:
            obj = json.loads(payload.decode()) if payload else None
        except ValueError:
            obj = payload[:80].decode("utf-8", "replace")
        return r.status, hdrs, obj, wire, dt


def proc_stats(pid):
    out = {}
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith(("VmRSS", "VmHWM", "Threads")):
                    k, v = line.split(":", 1)
                    out[k] = v.strip()
        with open("/proc/%d/stat" % pid) as f:
            parts = f.read().rsplit(")", 1)[1].split()
        tck = os.sysconf("SC_CLK_TCK")
        out["cpu_s"] = round((int(parts[11]) + int(parts[12])) / tck, 2)
    except OSError:
        pass
    return out


def slim(m):
    return {"id": m["id"], "title": m["title"], "date": m.get("release_date") or "", "poster": m.get("poster_path") or "",
            "g": m.get("genre_ids") or [], "va": m.get("vote_average") or 0, "vc": m.get("vote_count") or 0}


def fake_rating(mid, i):
    """Voce di "ratings" come la costruisce l'app (rate() + compact())."""
    d = movie_detail(mid, ["credits", "keywords", "recommendations", "similar"])
    dirs = [[c["id"], c["name"]] for c in d["credits"]["crew"] if c["job"] == "Director"][:2]
    return {"id": mid, "title": d["title"], "date": d["release_date"], "poster": d["poster_path"],
            "g": [g["id"] for g in d["genres"]], "stars": 1 + (i % 5), "at": 1700000000000 + i * 1000,
            "d": {"g": [g["id"] for g in d["genres"]], "kw": [[k["id"], k["name"]] for k in d["keywords"]["keywords"][:20]],
                  "dir": dirs, "cast": [[c["id"], c["name"]] for c in d["credits"]["cast"][:6]],
                  "rec": [slim(m) for m in d["recommendations"]["results"][:20]],
                  "sim": [slim(m) for m in d["similar"]["results"][:12]], "rt": d["runtime"]}}


def summarize(status, hdrs, obj, wire, dt, keep=("content-type", "content-encoding", "cache-control", "etag", "vary", "retry-after", "connection")):
    s = {"status": status, "ms": round(dt * 1000, 1), "bytes_wire": wire}
    for k in keep:
        if k in hdrs:
            s[k] = hdrs[k]
    if "set-cookie" in hdrs:
        s["set-cookie"] = "cg_session=<valore>; " + hdrs["set-cookie"].split(";", 1)[1].strip()
    if "content-security-policy" in hdrs:
        s["csp"] = hdrs["content-security-policy"]
    if isinstance(obj, (dict, list)) and len(json.dumps(obj)) < 300:
        s["body"] = obj
    return s


def run(python, n_ratings, n_tmdb):
    tmdb = FakeTMDB.start()
    tmp = tempfile.mkdtemp(prefix="cinegusto-measure-")
    port = free_port()
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")}
    env.update({"DATA_DIR": os.path.join(tmp, "data"), "PUBLIC_DIR": os.path.join(ROOT, "public"),
                "APP_PASSWORD": PASSWORD, "TMDB_KEY": FAKE_V3_KEY, "TMDB_API_BASE": tmdb.base_url,
                "HOST": "127.0.0.1", "PORT": str(port), "TZ": "Europe/Rome", "PYTHONDONTWRITEBYTECODE": "1"})
    logf = open(os.path.join(tmp, "server.log"), "w+")
    t_start = time.perf_counter()
    p = subprocess.Popen([python, os.path.join(ROOT, "server", "server.py")], env=env, stdout=logf, stderr=subprocess.STDOUT)
    res = {"python": subprocess.check_output([python, "--version"]).decode().strip(), "endpoints": {}}
    try:
        c = Client(port)
        for _ in range(200):
            try:
                if c.req("GET", "/api/health")[0] == 200:
                    break
            except OSError:
                time.sleep(0.05)
        res["startup_s"] = round(time.perf_counter() - t_start, 2)
        res["mem_idle"] = proc_stats(p.pid)
        E = res["endpoints"]
        anon = Client(port)
        E["GET /api/health"] = summarize(*anon.req("GET", "/api/health"))
        E["GET /api/me (anonimo)"] = summarize(*anon.req("GET", "/api/me"))
        E["GET /api/state (anonimo)"] = summarize(*anon.req("GET", "/api/state"))
        E["POST /api/login senza X-CineGusto"] = summarize(*anon.req("POST", "/api/login", {"password": "x"}, headers={"X-CineGusto": "0"}))
        E["POST /api/login password errata"] = summarize(*anon.req("POST", "/api/login", {"password": "sbagliata"}))
        E["POST /api/login corretta"] = summarize(*c.req("POST", "/api/login", {"password": PASSWORD}))
        E["GET /api/me (collegato)"] = summarize(*c.req("GET", "/api/me"))
        E["GET /api/state (vuoto)"] = summarize(*c.req("GET", "/api/state"))
        E["POST /api/ops valido"] = summarize(*c.req("POST", "/api/ops", {"ops": [{"c": "watch", "k": "603", "v": {"id": 603, "title": "Matrix", "at": 1}},
                                                                                {"c": "settings", "k": "region", "v": "IT"}]}))
        E["POST /api/ops collezione non valida"] = summarize(*c.req("POST", "/api/ops", {"ops": [{"c": "altro", "k": "1", "v": 1}]}))
        E["POST /api/ops corpo non JSON"] = summarize(*c.req("POST", "/api/ops", b"{non json"))
        E["POST /api/ops elimina"] = summarize(*c.req("POST", "/api/ops", {"ops": [{"c": "watch", "k": "603", "v": None}]}))
        E["POST /api/config con chiave in .env"] = summarize(*c.req("POST", "/api/config", {"tmdb_key": "abc"}))
        E["GET /api/tmdb/configuration"] = summarize(*c.req("GET", "/api/tmdb/configuration"))
        E["GET /api/tmdb/account (fuori lista)"] = summarize(*c.req("GET", "/api/tmdb/account"))
        E["GET /api/tmdb/movie/404404 (404 TMDB)"] = summarize(*c.req("GET", "/api/tmdb/movie/404404"))
        E["GET /api/nonesiste"] = summarize(*c.req("GET", "/api/nonesiste"))
        st, h, body, wire, dt = c.req("GET", "/", raw=True)
        E["GET / (gzip)"] = summarize(st, h, None, wire, dt)
        st2, h2, body2, wire2, dt2 = c.req("GET", "/index.html", headers={"Accept-Encoding": "identity"}, raw=True)
        E["GET /index.html (senza gzip)"] = summarize(st2, h2, None, wire2, dt2)
        E["GET / con If-None-Match"] = summarize(*c.req("GET", "/", headers={"If-None-Match": h.get("etag", "")}, raw=True))
        for f in ("/manifest.webmanifest", "/favicon.svg", "/icon-192.png", "/nonesiste.js"):
            E["GET " + f] = summarize(*c.req("GET", f, raw=True))
        res["index_html"] = {"raw_bytes": len(body2), "gzip_bytes_wire": wire,
                             "gzip9_locale": len(gzip.compress(body2, 9))}

        # --- carico: stato con n_ratings film votati --------------------------
        t0 = time.perf_counter()
        batch = []
        for i in range(n_ratings):
            mid = 1000 + i * 7
            batch.append({"c": "ratings", "k": str(mid), "v": fake_rating(mid, i)})
            if len(batch) == 100:
                c.req("POST", "/api/ops", {"ops": batch})
                batch = []
        if batch:
            c.req("POST", "/api/ops", {"ops": batch})
        res["load_ratings_s"] = round(time.perf_counter() - t0, 2)
        time.sleep(3.5)  # lascia scrivere il file (scrittura differita ogni 3 s)
        st, h, obj, wire, dt = c.req("GET", "/api/state")
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
        res["state"] = {"ratings": len(obj["ratings"]), "json_bytes": len(raw), "gzip_wire_bytes": wire, "get_ms": round(dt * 1000, 1)}
        times = [c.req("GET", "/api/state")[4] for _ in range(10)]
        res["state"]["get_ms_avg10"] = round(sum(times) / len(times) * 1000, 1)
        sp = os.path.join(tmp, "data", "state.json")
        res["state"]["file_bytes"] = os.path.getsize(sp) if os.path.exists(sp) else None

        # --- carico: proxy TMDB, prima senza cache poi con cache ---------------
        cpu0 = proc_stats(p.pid).get("cpu_s", 0)
        tmdb.reset_stats()
        app = "credits,keywords,watch/providers,recommendations,similar,videos"
        q = "?append_to_response=%s&include_video_language=it,en&language=it-IT" % app.replace("/", "%2F")
        t0 = time.perf_counter()
        wire_total = 0
        for i in range(n_tmdb):
            st, h, b, wire, dt = c.req("GET", "/api/tmdb/movie/%d%s" % (5000 + i, q), raw=True)
            wire_total += wire
        miss_s = time.perf_counter() - t0
        cpu1 = proc_stats(p.pid).get("cpu_s", 0)
        t0 = time.perf_counter()
        for i in range(n_tmdb):
            c.req("GET", "/api/tmdb/movie/%d%s" % (5000 + i, q), raw=True)
        hit_s = time.perf_counter() - t0
        cpu2 = proc_stats(p.pid).get("cpu_s", 0)
        res["tmdb"] = {"requests": n_tmdb, "miss_total_s": round(miss_s, 2), "hit_total_s": round(hit_s, 2),
                       "cpu_miss_s": round(cpu1 - cpu0, 2), "cpu_hit_s": round(cpu2 - cpu1, 2),
                       "wire_bytes_to_browser": wire_total, "upstream_requests": tmdb.stats["requests"],
                       "upstream_bytes": tmdb.stats["bytes"],
                       "upstream_accept_encoding": sorted(set(tmdb.stats["accept_encoding"]))}
        res["mem_after_load"] = proc_stats(p.pid)
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        tmdb.stop()
        logf.seek(0)
        res["server_log_tail"] = [l.rstrip() for l in logf.readlines()[-6:]]
        logf.close()
        res["exit_code"] = p.returncode
        shutil.rmtree(tmp, ignore_errors=True)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--ratings", type=int, default=500)
    ap.add_argument("--tmdb", type=int, default=150)
    ap.add_argument("--json", help="salva il risultato in questo file")
    a = ap.parse_args()
    out = run(a.python, a.ratings, a.tmdb)
    txt = json.dumps(out, indent=1, ensure_ascii=False)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            f.write(txt)
    print(txt)
