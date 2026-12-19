# -*- coding: utf-8 -*-
"""Test del server (unittest, solo libreria standard, Python >= 3.7).

Esecuzione dalla cartella del progetto:   python3 -m unittest discover -s tests -v
Ogni test usa una DATA_DIR temporanea, una password fittizia e il finto TMDB.
"""
import ast
import base64
import errno
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import socket
import stat
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import (FAKE_V3_KEY, PASSWORD, ROOT, SERVER, FakeTMDB, ServerProcess, header_of,  # noqa: E402
                     load_server, raw_exchange, status_of)
from fake_tmdb import FAKE_V4_TOKEN  # noqa: E402

logging.getLogger("cinegusto").setLevel(logging.CRITICAL)


def read(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class BaseTMDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmdb = FakeTMDB.start()

    @classmethod
    def tearDownClass(cls):
        cls.tmdb.stop()

    def start(self, **kw):
        srv = ServerProcess(self.tmdb, **kw)
        self.addCleanup(srv.cleanup)
        return srv


# ---------------------------------------------------------------------------
# Compatibilità: Python 3.7 e sola libreria standard
# ---------------------------------------------------------------------------
class TestCompatibilita(unittest.TestCase):
    POST37 = {"removeprefix", "removesuffix", "cached_property", "prod", "isqrt", "file_digest", "BadGzipFile",
              "unparse", "pairwise", "batched", "to_thread", "zoneinfo", "tomllib", "graphlib", "UTC",
              "is_relative_to", "with_stem", "readlink", "bit_count", "shlex_join", "waitstatus_to_exitcode"}

    def test_sintassi_python37(self):
        for path in (SERVER, os.path.join(ROOT, "tests", "fake_tmdb.py"), os.path.join(ROOT, "tests", "helpers.py"),
                     os.path.join(ROOT, "tests", "fake_gemini.py"), os.path.join(ROOT, "tests", "test_gemini.py"),
                     os.path.abspath(__file__)):
            if sys.version_info >= (3, 8):
                ast.parse(read(path), filename=path, feature_version=(3, 7))
            else:  # feature_version esiste dalla 3.8; su Python 3.7 basta compilare il file
                ast.parse(read(path), filename=path)

    def test_nessuna_api_successiva_a_python37(self):
        tree = ast.parse(read(SERVER))
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                used.add(node.attr)
            elif isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    used.add(a.name.split(".")[0])
                if isinstance(node, ast.ImportFrom) and node.module:
                    used.add(node.module.split(".")[0])
            elif isinstance(node, ast.NamedExpr if hasattr(ast, "NamedExpr") else ()):
                self.fail("operatore := non disponibile in Python 3.7")
        self.assertEqual(used & self.POST37, set())

    def test_solo_libreria_standard(self):
        stdlib = {"base64", "errno", "gzip", "hashlib", "hmac", "http", "json", "logging", "os", "re", "secrets", "shutil",
                  "signal", "socket", "ipaddress", "stat", "sys", "threading", "time", "collections", "urllib", "io", "zlib", "email",
                  "unicodedata"}
        tree = ast.parse(read(SERVER))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.add(node.module.split(".")[0])
        self.assertEqual(mods - stdlib, set())


# ---------------------------------------------------------------------------
# HTTP: keep-alive, corpi rifiutati, input malformati, timeout
# ---------------------------------------------------------------------------
def post_raw(path, body, cookie=None, csrf=True, extra=b""):
    h = b"POST " + path.encode() + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
    if csrf:
        h += b"X-CineGusto: 1\r\n"
    if cookie:
        h += b"Cookie: " + cookie.encode() + b"\r\n"
    return h + b"Content-Length: " + str(len(body)).encode() + b"\r\n" + extra + b"\r\n" + body


HEALTH = b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"


class TestHTTP(BaseTMDB):
    def assert_keepalive_safe(self, srv, first, expected_status):
        r1, r2 = raw_exchange(srv.port, first, HEALTH)
        self.assertEqual(status_of(r1), expected_status)
        if (header_of(r1, "Connection") or "").lower() == "close":
            self.assertIn(r2, (None, b""), "dopo Connection: close il server deve chiudere")
        else:
            self.assertEqual(status_of(r2), 200, "la richiesta successiva sulla stessa connessione deve funzionare: %r" % (r2[:80] if r2 else r2))

    def test_corpo_non_letto_non_rovina_la_connessione(self):
        srv = self.start()
        ck = srv.login()
        body = json.dumps({"ops": [{"c": "watch", "k": "603", "v": {"id": 603, "title": "The Matrix"}}]}, separators=(",", ":")).encode()
        self.assert_keepalive_safe(srv, post_raw("/api/ops", body), 401)                     # sessione scaduta
        self.assert_keepalive_safe(srv, post_raw("/api/ops", body, ck, csrf=False), 403)     # senza intestazione CSRF
        self.assert_keepalive_safe(srv, post_raw("/api/nonesiste", body, ck), 404)
        self.assert_keepalive_safe(srv, post_raw("/api/logout", b'{"x":1}'), 200)
        big = post_raw("/api/ops", b'{"ops":[]}', ck).replace(b"Content-Length: 10", b"Content-Length: 9999999")
        self.assert_keepalive_safe(srv, big, 400)
        foreign = post_raw("/api/ops", body, ck).replace(b"Host: 127.0.0.1", b"Host: attaccante.example")
        self.assert_keepalive_safe(srv, foreign, 400)                                         # SEC-04

    def test_login_senza_password_configurata_non_rovina_la_connessione(self):
        srv = self.start(env={"APP_PASSWORD": ""})
        self.assert_keepalive_safe(srv, post_raw("/api/login", b'{"password":"x"}'), 200)

    def test_corpi_malformati_danno_400_senza_traceback(self):
        srv = self.start()
        srv.login()
        cases = [("/api/ops", "[]"), ("/api/ops", '"testo"'), ("/api/ops", "123"), ("/api/ops", '{"ops":"x"}'),
                 ("/api/ops", '{"ops":[1]}'), ("/api/ops", b"\xff\xfe"), ("/api/ops", "[" * 100000),
                 ("/api/login", '"testo"'), ("/api/login", "[]"), ("/api/config", "[]")]
        for path, body in cases:
            st, _, _ = srv.request("POST", path, body, auth=(path != "/api/login"))
            self.assertEqual(st, 400, "%s %r" % (path, body[:20]))
        self.assertNotIn("Traceback", srv.log())

    def test_connessioni_inattive_vengono_chiuse(self):
        mod = load_server()
        self.assertIsInstance(mod.Handler.timeout, (int, float), "serve un timeout sulle connessioni")
        self.assertLessEqual(mod.Handler.timeout, 120)
        # comportamento: con un timeout breve la connessione muta viene chiusa dal server
        from http.server import ThreadingHTTPServer

        class H(mod.Handler):
            timeout = 0.5
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        httpd.daemon_threads = True
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            s = socket.create_connection(("127.0.0.1", httpd.server_address[1]), timeout=5)
            t0 = time.time()
            self.assertEqual(s.recv(10), b"", "il server deve chiudere la connessione inattiva")
            self.assertLess(time.time() - t0, 4)
            s.close()
        finally:
            httpd.shutdown()
            httpd.server_close()


# ---------------------------------------------------------------------------
# Autenticazione e cookie
# ---------------------------------------------------------------------------
class TestAuth(BaseTMDB):
    def test_cookie_di_altre_app_non_nascondono_la_sessione(self):
        srv = self.start()
        ck = srv.login()
        for other in ['pref={"tema":"scuro"}', "x=[1, 2]", 'sel="a b"; y=1\\', "csrftoken=abc; theme=dark mode", "a=b,c", "solo"]:
            st, j = srv.json("GET", "/api/me", headers={"Cookie": other + "; " + ck}, auth=False)
            self.assertEqual(st, 200)
            self.assertTrue(j["logged_in"], other)
            st, j = srv.json("GET", "/api/me", headers={"Cookie": ck + "; " + other}, auth=False)
            self.assertTrue(j["logged_in"], other)

    def test_cookie_non_validi_rifiutati_senza_errori(self):
        srv = self.start()
        srv.login()
        bad = ["cg_session=1.\xe9", "cg_session=abc", "cg_session=", "cg_session=1.2.3", "cg_session=" + "9" * 5000,
               "cg_session=\xb2.abc", "cg_session=1." + "a" * 64]
        for c in bad:
            st, j = srv.json("GET", "/api/me", headers={"Cookie": c}, auth=False)
            self.assertEqual((st, j["logged_in"]), (200, False), c[:30])
            st, _ = srv.json("GET", "/api/state", headers={"Cookie": c}, auth=False)
            self.assertEqual(st, 401)
        self.assertNotIn("Traceback", srv.log())

    def test_accesso_e_attributi_del_cookie(self):
        srv = self.start(env={"SESSION_DAYS": "7"})
        st, h, _ = srv.request("POST", "/api/login", {"password": PASSWORD}, auth=False)
        self.assertEqual(st, 200)
        sc = h["set-cookie"]
        for part in ("cg_session=", "Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=604800"):
            self.assertIn(part, sc)
        self.assertNotIn("Secure", sc)
        self.assertEqual(srv.request("POST", "/api/login", {"password": "x"}, auth=False, headers={"X-CineGusto": "0"})[0], 403)
        codes = [srv.request("POST", "/api/login", {"password": "sbagliata"}, auth=False)[0] for _ in range(5)]
        self.assertEqual(codes, [401, 401, 401, 401, 429])
        st, h, body = srv.request("POST", "/api/login", {"password": PASSWORD}, auth=False)
        self.assertEqual(st, 429)
        self.assertTrue(int(h["retry-after"]) > 0)


# ---------------------------------------------------------------------------
# Persistenza: contenuti inattesi, errori di lettura, backup, fsync
# ---------------------------------------------------------------------------
class TestPersistenza(unittest.TestCase):
    def setUp(self):
        self.mod = load_server()
        self.data = self.mod.DATA_DIR
        self.addCleanup(shutil.rmtree, self.mod.TEST_TMP, True)

    def state_path(self):
        return os.path.join(self.data, "state.json")

    def corrupt_files(self):
        return [f for f in os.listdir(self.data) if ".corrupt-" in f]

    def test_contenuto_inatteso_non_impedisce_l_avvio(self):
        for content in ("[]", "null", '"testo"', "123"):
            for f in self.corrupt_files():
                os.remove(os.path.join(self.data, f))
            write(self.state_path(), content)
            st = self.mod.Store()
            self.assertEqual(st.state["ratings"], {}, content)
            self.assertEqual(len(self.corrupt_files()), 1, "il file originale va messo da parte: " + content)

    def test_campi_non_validi_salvano_il_resto(self):
        write(self.state_path(), json.dumps({"rev": None, "ratings": {"1": {"id": 1, "stars": 5}}, "watch": [], "settings": {"region": "IT"}}))
        st = self.mod.Store()
        self.assertEqual(st.state["rev"], 0)
        self.assertEqual(st.state["ratings"], {"1": {"id": 1, "stars": 5}})
        self.assertEqual(st.state["watch"], {})
        self.assertEqual(st.state["settings"], {"region": "IT"})
        self.assertEqual(len(self.corrupt_files()), 1, "una copia dell'originale resta da parte")
        st.flush()
        self.assertEqual(json.loads(read(self.state_path()))["ratings"]["1"]["stars"], 5)

    def test_bom_di_windows_accettato(self):
        with open(self.state_path(), "wb") as f:
            f.write(b"\xef\xbb\xbf" + json.dumps({"rev": 7, "dismissed": {"3": 1}}).encode())
        st = self.mod.Store()
        self.assertEqual((st.state["rev"], st.state["dismissed"]), (7, {"3": 1}))
        self.assertEqual(self.corrupt_files(), [])

    def test_config_inatteso_non_impedisce_l_avvio(self):
        write(os.path.join(self.data, "config.json"), "[]")
        cfg = self.mod.Config()
        self.assertEqual(cfg.tmdb_key(), "")
        self.assertEqual(cfg.key_source(), "")

    def test_json_danneggiato_messo_da_parte_e_ripartenza_vuota(self):
        write(self.state_path(), '{"rev": 3, "ratings": {"1": ')
        st = self.mod.Store()
        self.assertEqual(st.state["rev"], 0)
        self.assertEqual(len(self.corrupt_files()), 1)
        self.assertFalse(os.path.exists(self.state_path()))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "da root i permessi non bloccano la lettura")
    def test_file_illeggibile_non_riparte_vuoto(self):
        write(self.state_path(), json.dumps({"rev": 9, "ratings": {"5": {"stars": 4}}}))
        os.chmod(self.state_path(), 0)
        try:
            with self.assertRaises(SystemExit):
                self.mod.Store()
            self.assertEqual(self.corrupt_files(), [], "non va rinominato: non è danneggiato")
        finally:
            os.chmod(self.state_path(), stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(json.loads(read(self.state_path()))["rev"], 9)

    def test_se_non_si_puo_mettere_da_parte_non_riparte_vuoto(self):
        write(self.state_path(), "{danneggiato")
        real = os.replace

        def failing(a, b):
            if ".corrupt-" in b:
                raise OSError(errno.EROFS, "Read-only file system")
            return real(a, b)
        self.mod.os.replace = failing
        try:
            with self.assertRaises(SystemExit):
                self.mod.Store()
        finally:
            self.mod.os.replace = real
        self.assertEqual(read(self.state_path()), "{danneggiato")

    def test_scritture_serializzate(self):
        st = self.mod.Store()
        active = [0]
        peak = [0]
        real = self.mod.atomic_write

        def slow(path, data):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            time.sleep(0.3)
            try:
                return real(path, data)
            finally:
                active[0] -= 1
        self.mod.atomic_write = slow
        try:
            st.apply([{"c": "dismissed", "k": "1", "v": 1}])
            t = threading.Thread(target=st.flush)
            t.start()
            time.sleep(0.1)
            st.apply([{"c": "dismissed", "k": "2", "v": 1}])
            st.flush()
            t.join()
        finally:
            self.mod.atomic_write = real
        self.assertEqual(peak[0], 1, "due salvataggi contemporanei sullo stesso file temporaneo")
        self.assertEqual(json.loads(read(self.state_path()))["dismissed"], {"1": 1, "2": 1})

    def test_dopo_la_chiusura_le_modifiche_sono_rifiutate(self):
        st = self.mod.Store()
        st.apply([{"c": "dismissed", "k": "1", "v": 1}])
        st.close()
        self.assertEqual(json.loads(read(self.state_path()))["dismissed"], {"1": 1})
        with self.assertRaises(self.mod.StoreClosed):
            st.apply([{"c": "dismissed", "k": "2", "v": 1}])
        self.assertNotIn("2", st.state["dismissed"])

    def test_backup_atomico_e_errore_isolato(self):
        st = self.mod.Store()
        st.apply([{"c": "dismissed", "k": "1", "v": 1}])
        real = self.mod.atomic_write
        calls = []

        def failing(path, data):
            calls.append(path)
            if os.sep + "backups" + os.sep in path:
                with open(path + ".tmp", "wb") as f:
                    f.write(data[: len(data) // 2])
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, data)
        real_copy = shutil.copyfile

        def failing_copy(src, dst, *a, **k):
            with open(src, "rb") as f:
                d = f.read()
            with open(dst, "wb") as f:
                f.write(d[: len(d) // 2])
            raise OSError(errno.ENOSPC, "No space left on device")
        self.mod.atomic_write = failing
        self.mod.shutil.copyfile = failing_copy
        try:
            st.flush()
        finally:
            self.mod.atomic_write = real
            self.mod.shutil.copyfile = real_copy
        self.assertEqual(json.loads(read(self.state_path()))["dismissed"], {"1": 1}, "lo stato è salvato")
        self.assertFalse(st.dirty, "un backup non riuscito non deve far riscrivere lo stato")
        bdir = os.path.join(self.data, "backups")
        for f in os.listdir(bdir):
            if f.endswith(".json"):
                json.loads(read(os.path.join(bdir, f)))  # nessun backup a metà tenuto per buono
        # al salvataggio successivo il backup del giorno viene creato
        st.apply([{"c": "dismissed", "k": "2", "v": 1}])
        st.flush()
        name = time.strftime("state-%Y-%m-%d.json")
        self.assertEqual(json.loads(read(os.path.join(bdir, name)))["dismissed"], {"1": 1, "2": 1})

    def test_rotazione_backup(self):
        self.mod.BACKUP_KEEP = 3
        bdir = os.path.join(self.data, "backups")
        os.makedirs(bdir, exist_ok=True)
        for d in ("2020-01-01", "2020-01-02", "2020-01-03", "2020-01-04"):
            write(os.path.join(bdir, "state-%s.json" % d), "{}")
        write(os.path.join(bdir, "altro.txt"), "x")
        st = self.mod.Store()
        st.apply([{"c": "dismissed", "k": "1", "v": 1}])
        st.flush()
        left = sorted(os.listdir(bdir))
        self.assertEqual(left, ["altro.txt", "state-2020-01-03.json", "state-2020-01-04.json", time.strftime("state-%Y-%m-%d.json")])

    def test_scrittura_atomica_fa_fsync_della_cartella(self):
        fds = []
        real = os.fsync

        def spy(fd):
            fds.append(stat.S_ISDIR(os.fstat(fd).st_mode))
            return real(fd)
        self.mod.os.fsync = spy
        try:
            self.mod.atomic_write(os.path.join(self.data, "x.json"), b"{}")
        finally:
            self.mod.os.fsync = real
        self.assertIn(False, fds, "fsync del file")
        if os.name == "posix":
            self.assertIn(True, fds, "fsync della cartella dopo la rinomina")

    def test_scrittura_fallita_non_lascia_file_temporanei(self):
        target = os.path.join(self.data, "y.json")
        real = os.fsync

        def boom(fd):
            raise OSError(errno.ENOSPC, "No space left on device")
        self.mod.os.fsync = boom
        try:
            with self.assertRaises(OSError):
                self.mod.atomic_write(target, b"{}" * 100)
        finally:
            self.mod.os.fsync = real
        self.assertEqual([f for f in os.listdir(self.data) if f.startswith("y.json")], [])

    def test_compatibilita_file_esistenti(self):
        # stato salvato dalla versione precedente
        old = {"rev": 41, "ratings": {"27205": {"id": 27205, "title": "Inception", "stars": 5, "at": 1}},
               "watch": {"603": {"id": 603, "title": "Matrix", "at": 2}}, "dismissed": {"11": 1},
               "settings": {"region": "IT", "providers": [8, 119], "onlyMine": True, "provInit": True}}
        write(self.state_path(), json.dumps(old, ensure_ascii=False, separators=(",", ":")))
        st = self.mod.Store()
        self.assertEqual(st.state, old)
        self.assertEqual(self.corrupt_files(), [])
        # backup giornaliero copiato come state.json (procedura del README)
        st.apply([{"c": "dismissed", "k": "12", "v": 1}])
        st.flush()
        bk = os.path.join(self.data, "backups", time.strftime("state-%Y-%m-%d.json"))
        shutil.copyfile(bk, self.state_path())
        self.assertEqual(self.mod.Store().state["rev"], 42)
        # backup esportato dall'app usato per errore come state.json: i dati restano
        exp = {"app": "CineGusto", "v": 1, "exported": "2026-01-01T00:00:00Z", "settings": old["settings"],
               "ratings": old["ratings"], "watch": {}, "dismissed": {}}
        write(self.state_path(), json.dumps(exp))
        st = self.mod.Store()
        self.assertEqual(st.state["ratings"], old["ratings"])


# ---------------------------------------------------------------------------
# Arresto: i dati confermati ai dispositivi non si perdono
# ---------------------------------------------------------------------------
class TestArresto(BaseTMDB):
    def test_sigterm_durante_una_scrittura_lenta(self):
        srv = self.start(slow_fsync=1.5)
        srv.login()
        st, j = srv.json("POST", "/api/ops", {"ops": [{"c": "dismissed", "k": "111", "v": 1}]})
        self.assertEqual((st, j["rev"]), (200, 1))
        time.sleep(3.4)                     # il salvataggio periodico è in corso (fsync lento)
        self.assertEqual(srv.stop(signal.SIGTERM), 0)
        again = self.start(data_dir=srv.data)
        again.login()
        st, state = again.json("GET", "/api/state")
        self.assertEqual(state["dismissed"], {"111": 1}, "modifica confermata al client e poi persa")
        self.assertEqual(state["rev"], 1)

    def test_sigterm_salva_subito(self):
        srv = self.start()
        srv.login()
        srv.json("POST", "/api/ops", {"ops": [{"c": "watch", "k": "603", "v": {"id": 603}}]})
        self.assertEqual(srv.stop(signal.SIGTERM), 0)
        self.assertEqual(json.loads(read(os.path.join(srv.data, "state.json")))["watch"], {"603": {"id": 603}})


# ---------------------------------------------------------------------------
# Proxy TMDB
# ---------------------------------------------------------------------------
DETAIL = "/api/tmdb/movie/%d?append_to_response=credits%%2Ckeywords%%2Cwatch%%2Fproviders%%2Crecommendations%%2Csimilar%%2Cvideos&language=it-IT"


class TestProxyTMDB(BaseTMDB):
    def setUp(self):
        self.tmdb.reset_stats()

    def test_lista_bianca(self):
        srv = self.start()
        srv.login()
        for p in ("/api/tmdb/configuration", "/api/tmdb/genre/movie/list", "/api/tmdb/search/movie?query=a",
                  "/api/tmdb/search/keyword?query=a", "/api/tmdb/discover/movie?page=2", "/api/tmdb/watch/providers/movie",
                  "/api/tmdb/movie/5", "/api/tmdb/movie/5/watch/providers", "/api/tmdb/movie/5/recommendations", DETAIL % 6):
            self.assertEqual(srv.request("GET", p)[0], 200, p)
        for p in ("/api/tmdb/account", "/api/tmdb/movie/5/account_states", "/api/tmdb/tv/1", "/api/tmdb/movie/abc",
                  "/api/tmdb/movie/5?append_to_response=images", "/api/tmdb/movie/5?append_to_response=credits,account_states",
                  "/api/tmdb/../../etc/passwd", "/api/tmdb/configuration%0A"):
            st, j = srv.json("GET", p)
            self.assertEqual((st, j.get("error")), (404, "path_not_allowed"), p)

    def test_chiave_mai_dal_client_e_mai_nei_log(self):
        srv = self.start(env={"TMDB_API_BASE": self.tmdb.base_url + "\r"})   # riga .env salvata da Windows
        srv.login()
        st, _, _ = srv.request("GET", "/api/tmdb/configuration?api_key=chiave-del-client")
        self.assertEqual(st, 200)
        self.assertTrue(all("chiave-del-client" not in p for p in self.tmdb.stats["paths"]))
        st, _, _ = srv.request("GET", "/api/me")
        self.assertNotIn(FAKE_V3_KEY, srv.log())
        for resp in (srv.request("GET", "/api/me")[2], srv.request("GET", "/api/state")[2]):
            self.assertNotIn(FAKE_V3_KEY.encode(), resp)

    def test_token_v4_in_intestazione(self):
        srv = self.start(env={"TMDB_KEY": FAKE_V4_TOKEN})
        srv.login()
        self.assertEqual(srv.request("GET", "/api/tmdb/configuration")[0], 200)
        self.assertTrue(all("api_key" not in p for p in self.tmdb.stats["paths"]))

    def test_errori_tmdb_tradotti(self):
        srv = self.start()
        srv.login()
        self.tmdb.force(401)
        self.assertEqual(srv.json("GET", "/api/tmdb/configuration?a=1")[1]["error"], "tmdb_401")
        self.assertEqual(srv.json("GET", "/api/tmdb/movie/404404")[1]["error"], "tmdb_404")
        self.tmdb.force(500)
        self.assertEqual(srv.json("GET", "/api/tmdb/configuration?a=2"), (502, {"error": "tmdb_http_500"}))
        self.tmdb.force(429)
        self.assertEqual(srv.request("GET", "/api/tmdb/configuration?a=3")[0], 200, "dopo un 429 ritenta")
        down = self.start(env={"TMDB_API_BASE": "http://127.0.0.1:9/3"})
        down.login()
        self.assertEqual(down.json("GET", "/api/tmdb/configuration"), (504, {"error": "tmdb_unreachable"}))
        nokey = self.start(env={"TMDB_KEY": ""})
        nokey.login()
        self.assertEqual(nokey.json("GET", "/api/tmdb/configuration"), (428, {"error": "nokey"}))

    def test_risposte_compresse_da_tmdb_e_in_cache(self):
        srv = self.start()
        srv.login()
        st, h, body = srv.request("GET", DETAIL % 77, gzip_ok=True)
        self.assertEqual(st, 200)
        self.assertIn("gzip", self.tmdb.stats["accept_encoding"][-1], "il proxy deve chiedere risposte compresse a TMDB")
        self.assertEqual(h.get("content-encoding"), "gzip")
        compressed = json.loads(gzip.decompress(body).decode())
        st, h, plain = srv.request("GET", DETAIL % 77)          # client senza gzip
        self.assertNotIn("content-encoding", h)
        self.assertEqual(json.loads(plain.decode()), compressed)
        self.assertEqual(self.tmdb.stats["requests"], 1, "la seconda richiesta arriva dalla cache")

    def test_tmdb_senza_compressione(self):
        plain = FakeTMDB.start(gzip_enabled=False)
        self.addCleanup(plain.stop)
        srv = ServerProcess(plain)
        self.addCleanup(srv.cleanup)
        srv.login()
        st, h, body = srv.request("GET", DETAIL % 5, gzip_ok=True)
        self.assertEqual((st, h.get("content-encoding")), (200, "gzip"))
        st, h, body2 = srv.request("GET", DETAIL % 5)
        self.assertEqual(json.loads(gzip.decompress(body).decode()), json.loads(body2.decode()))
        st, h, small = srv.request("GET", "/api/tmdb/configuration", gzip_ok=True)
        self.assertEqual((st, h.get("content-encoding")), (200, None))
        self.assertIn("images", json.loads(small.decode()))

    def test_indirizzo_tmdb_non_valido_senza_chiave_nel_log(self):
        srv = self.start(env={"TMDB_API_BASE": self.tmdb.base_url.replace("/3", "/ 3")})
        srv.login()
        self.assertEqual(srv.json("GET", "/api/tmdb/configuration"), (502, {"error": "tmdb_config"}))
        self.assertNotIn(FAKE_V3_KEY, srv.log())
        self.assertNotIn("Traceback", srv.log())

    def test_cache_contiene_piu_schede(self):
        srv = self.start(env={"CACHE_MB": "2"})
        srv.login()
        for i in range(40):                      # circa 4,5 MB di schede non compresse
            self.assertEqual(srv.request("GET", DETAIL % (1000 + i), gzip_ok=True)[0], 200)
        n = self.tmdb.stats["requests"]
        for i in range(40):
            srv.request("GET", DETAIL % (1000 + i), gzip_ok=True)
        self.assertEqual(self.tmdb.stats["requests"], n, "con 2 MB di cache le 40 schede devono restare in memoria")


# ---------------------------------------------------------------------------
# File statici e CSP
# ---------------------------------------------------------------------------
class TestStatici(BaseTMDB):
    def test_csp_con_impronta_dello_script(self):
        srv = self.start()
        st, h, body = srv.request("GET", "/")
        html = body.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        digest = base64.b64encode(hashlib.sha256(scripts[0].encode("utf-8")).digest()).decode()
        csp = h["content-security-policy"]
        self.assertIn("'sha256-%s'" % digest, csp)
        for d in ("default-src 'self'", "img-src 'self' data: https://image.tmdb.org", "connect-src 'self'",
                  "frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'"):
            self.assertIn(d, csp)

    def test_csp_con_fine_riga_windows(self):
        mod = load_server()
        pub = os.path.join(mod.TEST_TMP, "public")
        shutil.copytree(os.path.join(ROOT, "public"), pub)
        p = os.path.join(pub, "index.html")
        with open(p, "rb") as f:
            raw = f.read()
        with open(p, "wb") as f:
            f.write(raw.replace(b"\n", b"\r\n"))
        st = mod.Static(pub)
        csp = st.csp
        html = raw.decode("utf-8")
        script = re.findall(r"<script>(.*?)</script>", html, re.S)[0]
        digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode()
        self.assertIn("'sha256-%s'" % digest, csp, "il browser normalizza CRLF in LF prima di calcolare l'impronta")

    def test_intestazioni_e_cache(self):
        srv = self.start()
        st, h, body = srv.request("GET", "/", gzip_ok=True)
        self.assertEqual((st, h["content-encoding"], h["cache-control"]), (200, "gzip", "no-cache"))
        for k, v in (("x-content-type-options", "nosniff"), ("x-frame-options", "DENY"), ("referrer-policy", "same-origin")):
            self.assertEqual(h[k], v)
        st2, h2, _ = srv.request("GET", "/", headers={"If-None-Match": h["etag"]})
        self.assertEqual(st2, 304)
        st3, h3, _ = srv.request("GET", "/icon-192.png")
        self.assertEqual((st3, h3["cache-control"]), (200, "public, max-age=86400"))
        self.assertEqual(srv.request("GET", "/nonesiste.js")[0], 404)

    def test_stato_via_http_compresso_e_non(self):
        srv = self.start()
        srv.login()
        srv.json("POST", "/api/ops", {"ops": [{"c": "ratings", "k": str(i), "v": {"id": i, "title": "Film %d" % i, "stars": 4}} for i in range(300)]})
        a = srv.request("GET", "/api/state", gzip_ok=True)
        self.assertEqual(a[1].get("content-encoding"), "gzip")
        srv.json("POST", "/api/ops", {"ops": [{"c": "dismissed", "k": "9", "v": 1}]})
        c = json.loads(gzip.decompress(srv.request("GET", "/api/state", gzip_ok=True)[2]).decode())
        self.assertEqual((c["rev"], c["dismissed"], len(c["ratings"])), (2, {"9": 1}, 300))
        plain = json.loads(srv.request("GET", "/api/state")[2].decode())
        self.assertEqual(plain, c)


class TestStatoCompresso(unittest.TestCase):
    def test_stato_compresso_riusato_finche_non_cambia(self):
        mod = load_server()
        self.addCleanup(shutil.rmtree, mod.TEST_TMP, True)
        st = mod.Store()
        st.apply([{"c": "ratings", "k": str(i), "v": {"id": i, "stars": 4}} for i in range(300)])
        calls = []
        real = st.dump
        st.dump = lambda: calls.append(1) or real()
        a = st.dump_gzip()
        b = st.dump_gzip()
        self.assertEqual(len(calls), 1, "stato invariato: niente nuova serializzazione e compressione")
        self.assertIs(a, b)
        st.apply([{"c": "dismissed", "k": "9", "v": 1}])
        c = json.loads(gzip.decompress(st.dump_gzip()).decode())
        self.assertEqual((c["rev"], c["dismissed"]), (2, {"9": 1}))
        self.assertEqual(len(calls), 2)


# ---------------------------------------------------------------------------
# Variabili d'ambiente: nomi e valori predefiniti invariati e documentati
# ---------------------------------------------------------------------------
class TestConfigurazione(unittest.TestCase):
    VARS = {"APP_PASSWORD", "TMDB_KEY", "PORT", "SESSION_DAYS", "BACKUP_KEEP", "CACHE_MB", "LOG_REQUESTS",
            "SECURE_COOKIE", "HOST", "DATA_DIR", "PUBLIC_DIR", "TMDB_API_BASE", "ALLOWED_HOSTS",
            "GEMINI_KEY", "GEMINI_MODEL", "GEMINI_API_BASE", "RECS_HOUR", "RECS_DAYS", "RECS_CHECK_SECONDS"}

    def test_valori_predefiniti(self):
        saved = os.environ.copy()
        for k in self.VARS:
            os.environ.pop(k, None)
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("cg_defaults", SERVER)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertEqual((mod.HOST, mod.PORT, mod.SESSION_DAYS, mod.BACKUP_KEEP, mod.CACHE_MB, mod.LOG_REQUESTS, mod.SECURE_COOKIE),
                         ("0.0.0.0", 8080, 365, 14, 16.0, False, False))
        self.assertEqual(mod.TMDB_API, "https://api.themoviedb.org/3")
        self.assertEqual(mod.DATA_DIR, os.path.abspath(os.path.join(ROOT, "data")))
        self.assertEqual(mod.APP_PASSWORD, "")
        self.assertEqual(mod.ALLOWED_HOSTS, frozenset())

    def test_variabili_documentate(self):
        used = set(re.findall(r'os\.environ\.get\("([A-Z_]+)"', read(SERVER)))
        self.assertEqual(used, self.VARS)
        readme = read(os.path.join(ROOT, "README.md"))
        for v in used | {"TZ"}:
            self.assertIn("`%s`" % v, readme, v)
        example = read(os.path.join(ROOT, ".env.example"))
        for v in ("APP_PASSWORD", "TMDB_KEY", "PORT", "TZ", "SESSION_DAYS", "BACKUP_KEEP", "CACHE_MB", "LOG_REQUESTS", "SECURE_COOKIE", "HOST", "ALLOWED_HOSTS",
                  "GEMINI_KEY", "GEMINI_MODEL"):
            self.assertRegex(example, r"(?m)^#? ?%s=" % v, v)


# ---------------------------------------------------------------------------
# SEC-04: intestazione Host (DNS rebinding)
# ---------------------------------------------------------------------------
class TestHost(BaseTMDB):
    def get(self, srv, path, host, auth=True):
        return srv.request("GET", path, headers={"Host": host}, auth=auth)

    def test_nome_sconosciuto_rifiutato_anche_senza_password(self):
        srv = self.start(env={"APP_PASSWORD": ""})
        for path in ("/", "/api/state", "/api/me", "/api/tmdb/configuration"):
            st, h, body = self.get(srv, path, "attaccante.example:%d" % srv.port)
            self.assertEqual(st, 400, path)
            self.assertIn("ALLOWED_HOSTS", body.decode("utf-8"), path)
        st, h, body = srv.request("POST", "/api/ops", {"ops": [{"c": "ratings", "k": "1", "v": None}]},
                                  headers={"Host": "attaccante.example"})
        self.assertEqual(st, 400)
        self.assertEqual(srv.json("GET", "/api/state")[1]["rev"], 0)
        log = srv.log()
        self.assertIn("attaccante.example", log)
        self.assertEqual(log.count("attaccante.example"), 1)  # una sola riga per nome

    def test_indirizzi_ip_e_nomi_del_raspberry_accettati(self):
        import socket
        srv = self.start()
        name = socket.gethostname().lower()
        for host in ("127.0.0.1:%d" % srv.port, "192.168.1.20", "[::1]:%d" % srv.port, "localhost",
                     "LOCALHOST:%d" % srv.port, name, name + ".local", name + ".local.:%d" % srv.port):
            self.assertEqual(self.get(srv, "/api/me", host)[0], 200, host)

    def test_richiesta_senza_host_accettata(self):
        srv = self.start()
        resp, _ = raw_exchange(srv.port, b"GET /api/health HTTP/1.0\r\n\r\n", b"")
        self.assertEqual(status_of(resp), 200, resp[:40])

    def test_nomi_aggiunti_in_allowed_hosts(self):
        srv = self.start(env={"ALLOWED_HOSTS": " cinegusto.casa, Film.Lan "})
        self.assertEqual(self.get(srv, "/", "cinegusto.casa:%d" % srv.port)[0], 200)
        self.assertEqual(self.get(srv, "/", "film.lan")[0], 200)
        self.assertEqual(self.get(srv, "/", "altro.lan")[0], 400)

    def test_asterisco_disattiva_il_controllo(self):
        srv = self.start(env={"ALLOWED_HOSTS": "*"})
        self.assertEqual(self.get(srv, "/", "qualsiasi.example")[0], 200)


if __name__ == "__main__":
    unittest.main()
