# -*- coding: utf-8 -*-
"""Strumenti comuni ai test (solo libreria standard, compatibili con Python 3.7).

Nessun test usa data/ reale o .env: DATA_DIR è sempre una cartella temporanea,
APP_PASSWORD è fittizia e TMDB_API_BASE punta al finto TMDB locale.
"""
import http.client
import importlib.util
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
SERVER = os.path.join(ROOT, "server", "server.py")
PUBLIC = os.path.join(ROOT, "public")
PASSWORD = "password-di-prova"
PY = os.environ.get("PYTHON", sys.executable)

sys.path.insert(0, HERE)
from fake_tmdb import FAKE_V3_KEY, FakeTMDB  # noqa: E402,F401

# Avvia server.py dopo aver applicato rallentamenti o guasti simulati (solo test)
WRAPPER = r'''
import errno, importlib.util, os, shutil, sys, time
spec = importlib.util.spec_from_file_location("cgserver", os.environ["CG_SERVER_PY"])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
delay = float(os.environ.get("CG_SLOW_FSYNC", "0") or 0)
if delay:
    real = os.fsync
    def slow(fd):
        time.sleep(delay); real(fd)
    os.fsync = slow
m.main()
'''


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


_counter = [0]


def load_server(**env):
    """Importa server.py come modulo nuovo, con le variabili d'ambiente date."""
    data = tempfile.mkdtemp(prefix="cg-unit-")
    base = {"DATA_DIR": os.path.join(data, "data"), "PUBLIC_DIR": PUBLIC, "APP_PASSWORD": PASSWORD, "TMDB_KEY": ""}
    base.update(env)
    saved = os.environ.copy()
    os.environ.update({k: str(v) for k, v in base.items()})
    try:
        _counter[0] += 1
        spec = importlib.util.spec_from_file_location("cg_server_%d" % _counter[0], SERVER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    os.makedirs(base["DATA_DIR"], exist_ok=True)
    mod.TEST_TMP = data
    return mod


class ServerProcess(object):
    """server.py in un processo separato, come lo avvia systemd."""

    def __init__(self, tmdb=None, env=None, data_dir=None, slow_fsync=0, wait=True):
        self.tmp = tempfile.mkdtemp(prefix="cg-proc-")
        self.data = data_dir or os.path.join(self.tmp, "data")
        self.port = free_port()
        e = {"PATH": os.environ.get("PATH", ""), "DATA_DIR": self.data, "PUBLIC_DIR": PUBLIC,
             "APP_PASSWORD": PASSWORD, "TMDB_KEY": FAKE_V3_KEY,
             "TMDB_API_BASE": tmdb.base_url if tmdb else "http://127.0.0.1:9/3",
             "HOST": "127.0.0.1", "PORT": str(self.port), "PYTHONDONTWRITEBYTECODE": "1"}
        if env:
            e.update(env)
        self.logf = open(os.path.join(self.tmp, "server.log"), "w+")
        if slow_fsync:
            wrapper = os.path.join(self.tmp, "wrapper.py")
            with open(wrapper, "w") as f:
                f.write(WRAPPER)
            e.update({"CG_SERVER_PY": SERVER, "CG_SLOW_FSYNC": str(slow_fsync)})
            cmd = [PY, wrapper]
        else:
            cmd = [PY, SERVER]
        self.proc = subprocess.Popen(cmd, env=e, stdout=self.logf, stderr=subprocess.STDOUT)
        self.cookie = None
        if wait:
            self.wait_ready()

    def wait_ready(self, timeout=15):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                return False
            try:
                if self.request("GET", "/api/health", auth=False)[0] == 200:
                    return True
            except OSError:
                time.sleep(0.05)
        return False

    def request(self, method, path, body=None, headers=None, auth=True, gzip_ok=False):
        h = {}
        if method == "POST":
            h["X-CineGusto"] = "1"
            h["Content-Type"] = "application/json"
        if gzip_ok:
            h["Accept-Encoding"] = "gzip"
        if auth and self.cookie:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        if body is not None and not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            data = r.read()
            return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data
        finally:
            c.close()

    def json(self, method, path, body=None, **kw):
        st, h, data = self.request(method, path, body, **kw)
        try:
            return st, json.loads(data.decode("utf-8"))
        except ValueError:
            return st, data

    def login(self):
        st, h, _ = self.request("POST", "/api/login", {"password": PASSWORD}, auth=False)
        assert st == 200, st
        self.cookie = h["set-cookie"].split(";")[0]
        return self.cookie

    def log(self):
        self.logf.flush()
        with open(self.logf.name, encoding="utf-8", errors="replace") as f:
            return f.read()

    def stop(self, sig=None):
        if self.proc.poll() is None:
            if sig is None:
                self.proc.terminate()
            else:
                self.proc.send_signal(sig)
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        self.logf.close()
        return self.proc.returncode

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


def raw_exchange(port, first, second, timeout=4):
    """Invia una richiesta, legge la risposta completa, poi ne invia un'altra sulla
    stessa connessione (come fa il browser con il keep-alive). Restituisce
    (prima_risposta, seconda_risposta_o_None_se_la_connessione_è_stata_chiusa)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(first)
        resp1 = _read_response(s)
        try:
            s.sendall(second)
            resp2 = _read_response(s)
        except (OSError, socket.timeout):
            resp2 = None
        return resp1, resp2
    finally:
        s.close()


def _read_response(s):
    buf = b""
    while b"\r\n\r\n" not in buf:
        ch = s.recv(65536)
        if not ch:
            return None if not buf else buf
        buf += ch
    head, rest = buf.split(b"\r\n\r\n", 1)
    n = 0
    for line in head.split(b"\r\n")[1:]:
        k, _, v = line.partition(b":")
        if k.strip().lower() == b"content-length":
            n = int(v.strip())
    while len(rest) < n:
        ch = s.recv(65536)
        if not ch:
            break
        rest += ch
    return head + b"\r\n\r\n" + rest


def status_of(resp):
    return int(resp.split(b" ", 2)[1]) if resp else None


def header_of(resp, name):
    if not resp:
        return None
    for line in resp.split(b"\r\n\r\n", 1)[0].split(b"\r\n")[1:]:
        k, _, v = line.partition(b":")
        if k.strip().lower() == name.lower().encode():
            return v.strip().decode()
    return None
