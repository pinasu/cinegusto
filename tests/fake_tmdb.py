#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Finto server TMDB per i test e le misure (solo libreria standard).

Risponde agli stessi percorsi usati da CineGusto sotto /3/ con dati sintetici
ma deterministici e di dimensioni realistiche (cast, troupe, 40 paesi di
disponibilità, trame...). Non contatta mai internet.

Uso come programma:  python3 tests/fake_tmdb.py --port 8765
Uso nei test:        srv = FakeTMDB.start(); ...; srv.stop()

Chiavi accettate: FAKE_V3_KEY (in query come api_key) oppure FAKE_V4_TOKEN
(intestazione Authorization: Bearer). Qualsiasi altra chiave riceve 401.
"""

import argparse
import gzip
import json
import random
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

FAKE_V3_KEY = "0123456789abcdef0123456789abcdef"
FAKE_V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "a" * 120 + ".firma"

GENRES = [28, 12, 16, 35, 80, 99, 18, 10751, 14, 36, 27, 10402, 9648, 10749, 878, 10770, 53, 10752, 37]
GENRE_NAMES = {28: "Azione", 12: "Avventura", 16: "Animazione", 35: "Commedia", 80: "Crime", 99: "Documentario",
               18: "Dramma", 10751: "Famiglia", 14: "Fantasy", 36: "Storia", 27: "Horror", 10402: "Musica",
               9648: "Mistero", 10749: "Romance", 878: "Fantascienza", 10770: "televisione film", 53: "Thriller",
               10752: "Guerra", 37: "Western"}
PROVIDERS = [(8, "Netflix"), (119, "Amazon Prime Video"), (337, "Disney Plus"), (39, "NOW"), (350, "Apple TV Plus"),
             (531, "Paramount Plus"), (222, "Rai Play"), (359, "Mediaset Infinity"), (2, "Apple TV"),
             (3, "Google Play Movies"), (35, "Rakuten TV"), (40, "Chili"), (109, "Timvision"), (188, "YouTube Premium")]
REGIONS = ["IT", "CH", "US", "GB", "FR", "DE", "ES", "AT", "BE", "NL", "PT", "IE", "SE", "NO", "DK", "FI", "PL",
           "CZ", "HU", "RO", "BG", "GR", "TR", "CA", "MX", "BR", "AR", "CL", "CO", "PE", "AU", "NZ", "JP", "KR",
           "IN", "ZA", "SG", "HK", "TW", "PH"]
WORDS = ("amore notte segreto viaggio città guerra fratello destino ombra memoria tempo isola fuga verità "
         "famiglia sogno sangue strada mare cielo fuoco silenzio ritorno promessa").split()


def _rng(*seed):
    return random.Random("|".join(str(s) for s in seed))


def _sentence(r, n):
    return " ".join(r.choice(WORDS) for _ in range(n)).capitalize() + "."


def movie_summary(mid):
    r = _rng("m", mid)
    return {
        "adult": False, "backdrop_path": "/bd%d.jpg" % mid, "genre_ids": r.sample(GENRES, r.randint(1, 3)),
        "id": mid, "original_language": "en", "original_title": "Original %d" % mid,
        "overview": _sentence(r, r.randint(25, 45)), "popularity": round(r.uniform(5, 300), 3),
        "poster_path": "/p%d.jpg" % mid, "release_date": "%d-%02d-%02d" % (r.randint(1950, 2025), r.randint(1, 12), r.randint(1, 28)),
        "title": "Film %d %s" % (mid, r.choice(WORDS)), "video": False,
        "vote_average": round(r.uniform(4.5, 8.8), 3), "vote_count": r.randint(20, 30000),
    }


def related(mid, kind, n=20):
    r = _rng(kind, mid)
    return {"page": 1, "results": [movie_summary(r.randint(1, 900000)) for _ in range(n)], "total_pages": 2, "total_results": 40}


def credits(mid):
    r = _rng("c", mid)
    cast = [{"adult": False, "gender": r.randint(0, 2), "id": r.randint(1, 3000000), "known_for_department": "Acting",
             "name": "Attore %d" % r.randint(1, 99999), "original_name": "Actor", "popularity": r.uniform(1, 50),
             "profile_path": "/a%d.jpg" % r.randint(1, 10 ** 6), "cast_id": i, "character": "Personaggio %d" % i,
             "credit_id": "%024x" % r.getrandbits(96), "order": i} for i in range(r.randint(30, 70))]
    jobs = ["Director", "Producer", "Writer", "Editor", "Sound", "Art", "Camera", "Costume", "Lighting", "Visual Effects"]
    crew = [{"adult": False, "gender": r.randint(0, 2), "id": r.randint(1, 3000000), "known_for_department": "Crew",
             "name": "Tecnico %d" % r.randint(1, 99999), "original_name": "Crew", "popularity": r.uniform(1, 20),
             "profile_path": None, "credit_id": "%024x" % r.getrandbits(96), "department": "Dept",
             "job": jobs[0] if i == 0 else r.choice(jobs[1:])} for i in range(r.randint(80, 220))]
    return {"id": mid, "cast": cast, "crew": crew}


def keywords(mid):
    r = _rng("k", mid)
    return {"id": mid, "keywords": [{"id": r.randint(1, 300000), "name": "tema %s %d" % (r.choice(WORDS), i)} for i in range(r.randint(5, 30))]}


def videos(mid):
    r = _rng("v", mid)
    res = [{"iso_639_1": r.choice(["it", "en"]), "iso_3166_1": "IT", "name": "Video %d" % i, "key": "k%dX%d" % (mid, i),
            "site": "YouTube", "size": 1080, "type": r.choice(["Trailer", "Teaser", "Clip", "Featurette"]),
            "official": True, "published_at": "2020-01-01T00:00:00.000Z", "id": "%024x" % r.getrandbits(96)}
           for i in range(r.randint(2, 18))]
    return {"id": mid, "results": res}


def watch_providers(mid):
    r = _rng("w", mid)
    out = {}
    for reg in REGIONS:
        def pick(k):
            return [{"logo_path": "/l%d.jpg" % pid, "provider_id": pid, "provider_name": name, "display_priority": i}
                    for i, (pid, name) in enumerate(r.sample(PROVIDERS, k))]
        entry = {"link": "https://www.themoviedb.org/movie/%d/watch?locale=%s" % (mid, reg)}
        if r.random() < 0.7:
            entry["flatrate"] = pick(r.randint(1, 3))
        entry["rent"] = pick(r.randint(1, 4))
        entry["buy"] = pick(r.randint(1, 4))
        out[reg] = entry
    return {"id": mid, "results": out}


def movie_detail(mid, append):
    d = movie_summary(mid)
    r = _rng("d", mid)
    d.pop("genre_ids")
    d.update({"belongs_to_collection": None, "budget": r.randint(0, 2 * 10 ** 8), "homepage": "",
              "genres": [{"id": g, "name": GENRE_NAMES[g]} for g in r.sample(GENRES, r.randint(1, 4))],
              "imdb_id": "tt%07d" % mid, "origin_country": ["US"],
              "production_companies": [{"id": r.randint(1, 9999), "logo_path": None, "name": "Studio %d" % i, "origin_country": "US"} for i in range(3)],
              "production_countries": [{"iso_3166_1": "US", "name": "United States of America"}],
              "revenue": r.randint(0, 10 ** 9), "runtime": r.randint(80, 180),
              "spoken_languages": [{"english_name": "English", "iso_639_1": "en", "name": "English"}],
              "status": "Released", "tagline": _sentence(r, 6)})
    for part in append:
        if part == "credits":
            d["credits"] = {k: v for k, v in credits(mid).items() if k != "id"}
        elif part == "keywords":
            d["keywords"] = {"keywords": keywords(mid)["keywords"]}
        elif part == "watch/providers":
            d["watch/providers"] = {"results": watch_providers(mid)["results"]}
        elif part in ("recommendations", "similar"):
            d[part] = related(mid, part)
        elif part == "videos":
            d["videos"] = {"results": videos(mid)["results"]}
    return d


def search_results(query, page):
    r = _rng("s", query, page)
    res = [movie_summary(r.randint(1, 900000)) for _ in range(20)]
    # "Film 123 ..." (titolo di un film finto, usato dal finto Gemini): il film è il primo risultato
    m = re.match(r"Film (\d+)\b", query)
    if m and page == 1:
        res = [movie_summary(int(m.group(1)))] + res[:19]
    return {"page": page, "results": res, "total_pages": 5, "total_results": 100}


def keyword_search(query):
    r = _rng("ks", query)
    res = [{"id": r.randint(1, 300000), "name": query}] + [{"id": r.randint(1, 300000), "name": "%s %s" % (query, r.choice(WORDS))} for _ in range(9)]
    return {"page": 1, "results": res, "total_pages": 1, "total_results": len(res)}


def provider_list(region):
    res = []
    for i, (pid, name) in enumerate(PROVIDERS):
        res.append({"display_priorities": {region or "IT": i}, "display_priority": i, "logo_path": "/l%d.jpg" % pid,
                    "provider_name": name, "provider_id": pid})
    return {"results": res}


class FakeTMDBHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # silenzioso
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        st = self.server.stats
        enc = "gzip" in self.headers.get("Accept-Encoding", "") and self.server.gzip_enabled
        if enc:
            body = gzip.compress(body, 6)
        with st["lock"]:
            st["bytes"] += len(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if enc:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        st = self.server.stats
        u = urlsplit(self.path)
        q = dict(parse_qsl(u.query))
        with st["lock"]:
            st["requests"] += 1
            st["paths"].append(self.path)
            st["accept_encoding"].append(self.headers.get("Accept-Encoding", ""))
            control = u.path.startswith("/__control/")
            forced = self.server.force_status.pop(0) if self.server.force_status and not control else None
        if u.path == "/__control/force":  # solo test: i prossimi N codici di risposta
            self.server.force_status.extend(int(x) for x in q.get("statuses", "").split(",") if x)
            return self._send(200, {"ok": True})
        if forced:
            return self._send(forced, {"status_code": 25, "status_message": "forced %d" % forced})
        auth = self.headers.get("Authorization", "")
        if q.get("api_key") != FAKE_V3_KEY and auth != "Bearer " + FAKE_V4_TOKEN:
            return self._send(401, {"status_code": 7, "status_message": "Invalid API key", "success": False})
        p = u.path
        if not p.startswith("/3/"):
            return self._send(404, {"status_code": 34})
        p = p[2:]
        parts = p.strip("/").split("/")
        try:
            if p == "/configuration":
                return self._send(200, {"images": {"base_url": "http://image.tmdb.org/t/p/", "secure_base_url": "https://image.tmdb.org/t/p/"}, "change_keys": ["adult", "title"]})
            if p == "/genre/movie/list":
                return self._send(200, {"genres": [{"id": g, "name": GENRE_NAMES[g]} for g in GENRES]})
            if p == "/watch/providers/movie":
                return self._send(200, provider_list(q.get("watch_region")))
            if p == "/search/movie":
                return self._send(200, search_results(q.get("query", ""), int(q.get("page", "1"))))
            if p == "/search/keyword":
                return self._send(200, keyword_search(q.get("query", "")))
            if p == "/discover/movie":
                key = json.dumps(sorted(q.items()))
                return self._send(200, search_results(key, int(q.get("page", "1"))))
            if parts[0] == "movie" and len(parts) >= 2 and parts[1].isdigit():
                mid = int(parts[1])
                sub = "/".join(parts[2:])
                if mid == 404404:
                    return self._send(404, {"status_code": 34, "status_message": "not found"})
                if not sub:
                    app = [a for a in q.get("append_to_response", "").split(",") if a]
                    return self._send(200, movie_detail(mid, app))
                if sub == "watch/providers":
                    return self._send(200, watch_providers(mid))
                if sub in ("recommendations", "similar"):
                    return self._send(200, related(mid, sub))
                if sub == "credits":
                    return self._send(200, credits(mid))
                if sub == "keywords":
                    return self._send(200, keywords(mid))
                if sub == "videos":
                    return self._send(200, videos(mid))
        except ValueError:
            return self._send(400, {"status_code": 22})
        return self._send(404, {"status_code": 34, "status_message": "The resource you requested could not be found."})


class FakeTMDB:
    """Avvia il finto TMDB in un thread. base_url va in TMDB_API_BASE."""

    def __init__(self, port=0, gzip_enabled=True):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), FakeTMDBHandler)
        self.httpd.daemon_threads = True
        self.httpd.gzip_enabled = gzip_enabled
        self.httpd.force_status = []
        self.httpd.stats = {"lock": threading.Lock(), "requests": 0, "bytes": 0, "paths": [], "accept_encoding": []}
        self.port = self.httpd.server_address[1]
        self.base_url = "http://127.0.0.1:%d/3" % self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @classmethod
    def start(cls, port=0, gzip_enabled=True):
        srv = cls(port, gzip_enabled)
        srv.thread.start()
        return srv

    @property
    def stats(self):
        return self.httpd.stats

    def force(self, *statuses):
        """Le prossime richieste ricevono questi codici HTTP, in ordine."""
        self.httpd.force_status.extend(statuses)

    def reset_stats(self):
        st = self.httpd.stats
        with st["lock"]:
            st["requests"] = 0
            st["bytes"] = 0
            del st["paths"][:]
            del st["accept_encoding"][:]

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Finto TMDB per provare CineGusto senza internet")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-gzip", action="store_true", help="non comprimere mai le risposte")
    a = ap.parse_args()
    s = FakeTMDB(a.port, not a.no_gzip)
    print("Finto TMDB su %s  (TMDB_KEY=%s)" % (s.base_url, FAKE_V3_KEY))
    try:
        s.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
