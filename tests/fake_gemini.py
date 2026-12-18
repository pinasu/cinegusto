#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Finto server Gemini per i test (solo libreria standard). Non contatta mai internet.

Risponde a POST /v1beta/models/<modello>:generateContent come l'API vera
(candidates[0].content.parts[0].text con il JSON richiesto dallo schema):
  * schema con "analisi": un'analisi per ogni "[id N]" presente nel testo;
  * schema con "suggerimenti": titoli di film finti che il finto TMDB riconosce
    ("Film N <parola>", anno giusto), più uno inventato che va scartato.

Chiave accettata: FAKE_GEMINI_KEY nell'intestazione x-goog-api-key; le altre
ricevono 400 API_KEY_INVALID, come l'API vera. /__control/force imposta i prossimi
codici di risposta (per esempio 429).
"""
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_tmdb import movie_summary  # noqa: E402

FAKE_GEMINI_KEY = "AIzaFAKE-chiave-di-prova-0123456789"
SUGGESTED = [7001, 7002, 7003, 7004, 7005]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path == "/__control/force":
            q = dict(parse_qsl(u.query))
            self.server.force.extend(int(x) for x in q.get("statuses", "").split(",") if x)
            return self._send(200, {"ok": True})
        self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n).decode("utf-8"))
        st = self.server
        with st.lock:
            st.calls.append({"path": self.path, "key_in_url": "key=" in self.path, "body": req})
            forced = st.force.pop(0) if st.force else None
        if forced:
            return self._send(forced, {"error": {"code": forced, "status": "RESOURCE_EXHAUSTED" if forced == 429 else "ERR"}})
        if self.headers.get("x-goog-api-key") != FAKE_GEMINI_KEY:
            return self._send(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                              "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}})
        if not re.match(r"^/v1beta/models/[\w.-]+:generateContent$", self.path):
            return self._send(404, {"error": {"code": 404}})
        prompt = req["contents"][0]["parts"][0]["text"]
        props = req["generationConfig"]["responseSchema"]["properties"]
        if "analisi" in props:
            out = {"analisi": [{"id": int(i), "nucleo": "Il film %s parla di memoria e perdita." % i,
                                "temi": ["memoria", "elaborazione del lutto", "senso di colpa"],
                                "atmosfera": ["malinconica", "ipnotica"], "ritmo": "lento"}
                               for i in re.findall(r"\[id (\d+)\]", prompt)]}
        else:
            src = [int(i) for i in re.findall(r"\[id (\d+)\]", prompt)] or [0]
            out = {"suggerimenti": []}
            for k, mid in enumerate(SUGGESTED):
                m = movie_summary(mid)
                out["suggerimenti"].append({"titolo": m["title"], "anno": int(m["release_date"][:4]),
                                            "da_id": src[k % len(src)], "motivo": "Stessa malinconia sul tempo che passa."})
            out["suggerimenti"].append({"titolo": "Un film che non esiste affatto", "anno": 1999, "da_id": src[0],
                                        "motivo": "Inventato."})
        text = json.dumps(out)
        self._send(200, {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
                         "usageMetadata": {"totalTokenCount": 123}})


class FakeGemini(object):
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.calls = []
        self.httpd.force = []
        self.httpd.lock = threading.Lock()
        self.port = self.httpd.server_address[1]
        self.base_url = "http://127.0.0.1:%d/v1beta" % self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @classmethod
    def start(cls):
        s = cls()
        s.thread.start()
        return s

    @property
    def calls(self):
        with self.httpd.lock:
            return list(self.httpd.calls)

    def force(self, *statuses):
        with self.httpd.lock:
            self.httpd.force.extend(statuses)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Finto Gemini per i test")
    ap.add_argument("--port", type=int, default=8766)
    a = ap.parse_args()
    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    httpd.daemon_threads = True
    httpd.calls, httpd.force, httpd.lock = [], [], threading.Lock()
    httpd.serve_forever()
