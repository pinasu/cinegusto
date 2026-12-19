# -*- coding: utf-8 -*-
"""Test dell'integrazione facoltativa con Gemini (finto server Gemini e finto TMDB).

Esecuzione dalla cartella del progetto:   python3 -m unittest discover -s tests -v
"""
import json
import logging
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import FakeTMDB, ServerProcess, load_server  # noqa: E402
from fake_gemini import FAKE_GEMINI_KEY, SUGGESTED, FakeGemini  # noqa: E402

logging.getLogger("cinegusto").setLevel(logging.CRITICAL)

def rating(r):
    return {"id": r["id"], "title": r["title"], "date": r["year"] + "-01-01", "stars": r["stars"], "note": r["note"],
            "poster": "", "g": [18], "at": 1}


def seed(srv, rated, extra=()):
    ops = [{"c": "ratings", "k": str(r["id"]), "v": rating(r)} for r in rated] + list(extra)
    st, j = srv.json("POST", "/api/ops", {"ops": ops})
    assert st == 200, j


def wait_recs(srv, cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        st, j = srv.json("GET", "/api/recs")
        if st == 200 and cond(j):
            return j
        time.sleep(0.2)
    raise AssertionError("consigli non pronti: %r" % (j,))


RATED = [{"id": 101, "title": "Solaris", "year": "1972", "stars": 5, "note": "il lutto"},
         {"id": 102, "title": "Arrival", "year": "2016", "stars": 4, "note": ""},
         {"id": 103, "title": "Stalker", "year": "1979", "stars": 5, "note": ""},
         {"id": 104, "title": "Brutto", "year": "2001", "stars": 1, "note": ""}]


class BaseGemini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmdb = FakeTMDB.start()
        cls.gem = FakeGemini.start()

    @classmethod
    def tearDownClass(cls):
        cls.tmdb.stop()
        cls.gem.stop()

    def start(self, key=FAKE_GEMINI_KEY, **env):
        e = {"GEMINI_API_BASE": self.gem.base_url}
        if key is not None:
            e["GEMINI_KEY"] = key
        e.update(env)
        srv = ServerProcess(self.tmdb, env=e)
        self.addCleanup(srv.cleanup)
        srv.login()
        return srv


class TestGeminiSpento(BaseGemini):
    def test_senza_chiave_tutto_funziona_e_l_ia_risulta_spenta(self):
        srv = self.start(key="")
        st, me = srv.json("GET", "/api/me")
        self.assertEqual((st, me["ai"], me["ai_model"]), (200, False, None))
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [101]})
        self.assertEqual((st, j["error"]), (409, "ai_off"))
        # senza chiave "Per te" non propone film
        seed(srv, RATED)
        st, j = srv.json("GET", "/api/recs")
        self.assertEqual((st, j["enabled"], j["items"]), (200, False, []))

    def test_serve_l_accesso(self):
        srv = self.start()
        srv.cookie = None
        st, j = srv.json("GET", "/api/recs")
        self.assertEqual((st, j["error"]), (401, "auth"))
        st, me = srv.json("GET", "/api/me")
        self.assertIsNone(me["ai"])


class TestAnalisi(BaseGemini):
    def test_analisi_salvate_e_riusate(self):
        srv = self.start()
        st, me = srv.json("GET", "/api/me")
        self.assertEqual((me["ai"], me["ai_model"]), (True, "auto"))  # non ancora scelto
        n0 = len(self.gem.generations)
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [201, 202, "x", -3]})
        self.assertEqual(st, 200)
        self.assertEqual(sorted(j["analyses"]), ["201", "202"])
        a = j["analyses"]["201"]
        self.assertIn("memoria", a["temi"])
        self.assertEqual(a["ritmo"], "lento")
        self.assertTrue(a["nucleo"] and a["title"])
        self.assertEqual(len(self.gem.generations), n0 + 1)  # due film, una sola richiesta
        # la seconda volta arrivano dalla cache, senza chiamare Gemini
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [201]})
        self.assertEqual((st, len(self.gem.generations)), (200, n0 + 1))
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [201, 999], "cached_only": True})
        self.assertEqual(sorted(j["analyses"]), ["201"])
        with open(os.path.join(srv.data, "ai.json"), encoding="utf-8") as f:
            self.assertIn("201", json.load(f)["films"])
        # la chiave va nell'intestazione, mai nell'indirizzo né nel log
        self.assertFalse(any(c["key_in_url"] for c in self.gem.calls))
        self.assertNotIn(FAKE_GEMINI_KEY, srv.log())

    def test_analisi_sopravvivono_al_riavvio(self):
        srv = self.start()
        srv.json("POST", "/api/ai/analyze", {"ids": [301]})
        srv.stop()
        srv2 = ServerProcess(self.tmdb, env={"GEMINI_KEY": FAKE_GEMINI_KEY, "GEMINI_API_BASE": self.gem.base_url},
                             data_dir=srv.data)
        self.addCleanup(srv2.cleanup)
        srv2.login()
        n0 = len(self.gem.generations)
        st, j = srv2.json("POST", "/api/ai/analyze", {"ids": [301]})
        self.assertEqual((st, "301" in j["analyses"], len(self.gem.generations)), (200, True, n0))


class TestModello(BaseGemini):
    def test_scelta_automatica_del_flash_stabile_piu_recente(self):
        srv = self.start()
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [501]})
        self.assertEqual(st, 200)
        self.assertTrue(self.gem.generations[-1]["path"].startswith("/v1beta/models/gemini-3.8-flash:generateContent"))
        st, me = srv.json("GET", "/api/me")
        self.assertEqual(me["ai_model"], "gemini-3.8-flash")
        self.assertIn("scelto in automatico il modello gemini-3.8-flash", srv.log())

    def test_modello_ritirato_sostituito_da_solo(self):
        srv = self.start()
        srv.json("POST", "/api/ai/analyze", {"ids": [502]})
        self.gem.retire("gemini-3.8-flash")
        self.addCleanup(self.gem.restore)
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [503]})
        self.assertEqual(st, 200)
        self.assertTrue(self.gem.generations[-1]["path"].startswith("/v1beta/models/gemini-3.5-flash:generateContent"))

    def test_modello_indicato_ritirato(self):
        srv = self.start(GEMINI_MODEL="gemini-2.5-flash")
        st, me = srv.json("GET", "/api/me")
        self.assertEqual(me["ai_model"], "gemini-2.5-flash")
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [504]})
        self.assertEqual((st, j["error"]), (502, "ai_model"))
        self.assertIn("Togli GEMINI_MODEL", srv.log())

    def test_modello_indicato_disponibile(self):
        srv = self.start(GEMINI_MODEL="gemini-3.5-flash")
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [505]})
        self.assertEqual(st, 200)
        self.assertTrue(self.gem.generations[-1]["path"].startswith("/v1beta/models/gemini-3.5-flash:generateContent"))


class TestSovraccarico(BaseGemini):
    """Gemini risponde 503 quando è sovraccarico: col piano gratuito succede spesso."""

    def test_503_passeggero_si_riprova(self):
        srv = self.start(GEMINI_MODEL="gemini-3.8-flash")
        n0 = len(self.gem.generations)
        self.gem.force(503, 503)
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [601]})
        self.assertEqual(st, 200)
        self.assertEqual(len(self.gem.generations), n0 + 3)

    def test_503_persistente_errore_chiaro(self):
        srv = self.start(GEMINI_MODEL="gemini-3.8-flash")
        self.gem.force(503, 503, 503)
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [602]})
        self.assertEqual((st, j["error"]), (503, "ai_overloaded"))

    def test_503_persistente_in_automatico_cambia_modello(self):
        srv = self.start()
        self.gem.force(503, 503, 503)
        st, j = srv.json("POST", "/api/ai/analyze", {"ids": [603]})
        self.assertEqual(st, 200)
        paths = [c["path"] for c in self.gem.generations[-4:]]
        self.assertEqual(paths[:3], ["/v1beta/models/gemini-3.8-flash:generateContent"] * 3)
        self.assertEqual(paths[3], "/v1beta/models/gemini-3.5-flash:generateContent")


class TestConnessioniChiuse(BaseGemini):
    def test_telefono_che_chiude_la_connessione_non_sporca_il_log(self):
        import socket
        import struct
        import time
        srv = self.start()
        for _ in range(3):
            s = socket.create_connection(("127.0.0.1", srv.port))
            s.sendall(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n")  # richiesta lasciata a metà
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            s.close()  # chiusura brusca (RST), come un telefono che va in stand-by
        time.sleep(0.5)
        st, j = srv.json("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertNotIn("Traceback", srv.log())


class TestConsigliNotturni(BaseGemini):
    """I consigli di "Per te" li prepara il server con Gemini e li salva in data/recs.json."""

    def start(self, key=FAKE_GEMINI_KEY, **env):
        env.setdefault("RECS_CHECK_SECONDS", "1")
        return BaseGemini.start(self, key=key, **env)

    def test_primo_lotto_appena_ci_sono_tre_film_amati(self):
        srv = self.start()
        st, j = srv.json("GET", "/api/recs")
        self.assertEqual((j["enabled"], j["items"], j["last_ok"]), (True, [], 0))
        seed(srv, RATED, [{"c": "dismissed", "k": str(SUGGESTED[1]), "v": 1}])
        j = wait_recs(srv, lambda j: j["last_ok"] and j["state"] == "ok")
        ids = [m["id"] for m in j["items"]]
        # solo film verificati su TMDB (quello inventato è scartato), niente film scartati
        self.assertEqual(sorted(ids), sorted(i for i in SUGGESTED if i != SUGGESTED[1]))
        m = j["items"][0]
        self.assertTrue(m["why"] and m["from"] in ("Solaris", "Arrival", "Stalker"))
        self.assertEqual(m["region"], "IT")
        self.assertIsInstance(m["prov"], list)
        self.assertEqual((j["new_liked"], j["liked"], j["hour"], j["days"]), (0, 3, 3, 2))
        # nel testo inviato a Gemini: film amati con analisi e nota, film da evitare
        prompt = self.gem.generations[-1]["body"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Solaris (1972), voto 5/5", prompt)
        self.assertIn("Nota personale: il lutto", prompt)
        self.assertIn("Brutto (2001)", prompt)
        self.assertIn("Proponimi 40 film", prompt)
        # un film votato o messo in "Da vedere" non è più un consiglio
        srv.json("POST", "/api/ops", {"ops": [{"c": "watch", "k": str(ids[0]), "v": {"id": ids[0], "title": "x", "at": 1}}]})
        st, j = srv.json("GET", "/api/recs")
        self.assertNotIn(ids[0], [m["id"] for m in j["items"]])
        # salvati su disco: dopo un riavvio ci sono ancora, e il primo lotto non si rifà
        srv.stop()
        srv2 = ServerProcess(self.tmdb, env={"GEMINI_KEY": FAKE_GEMINI_KEY, "GEMINI_API_BASE": self.gem.base_url,
                                             "RECS_CHECK_SECONDS": "1"}, data_dir=srv.data)
        self.addCleanup(srv2.cleanup)
        srv2.login()
        n0 = len(self.gem.generations)
        time.sleep(2.5)
        st, j2 = srv2.json("GET", "/api/recs")
        self.assertEqual(len(j2["items"]), len(ids) - 1)
        self.assertEqual(len(self.gem.generations), n0)

    def test_con_meno_di_tre_film_amati_niente(self):
        srv = self.start()
        seed(srv, RATED[:2])
        time.sleep(2.5)
        st, j = srv.json("GET", "/api/recs")
        self.assertEqual((j["items"], j["last_ok"], j["state"]), ([], 0, ""))

    def test_primo_lotto_fallito_riprova_poi_errore_chiaro(self):
        srv = self.start()
        self.gem.force(429)
        seed(srv, RATED)
        j = wait_recs(srv, lambda j: j["state"] == "error")
        self.assertEqual((j["error"], j["items"]), ("ai_quota", []))


class FakeStore(object):
    def __init__(self, ratings=None, watch=None, dismissed=None):
        self.st = {"rev": 1, "ratings": ratings or {}, "watch": watch or {}, "dismissed": dismissed or {},
                   "settings": {"region": "IT"}}

    def dump(self):
        return json.dumps(self.st).encode("utf-8")


class FakeAI(object):
    enabled = True

    def __init__(self, items=None, error=None, delay=0):
        self.items, self.error, self.delay, self.calls = items or [], error, delay, []

    def recommend(self, rated, exclude, fresh=False, count=24, proposed=None):
        self.calls.append({"exclude": exclude, "proposed": proposed, "count": count})
        time.sleep(self.delay)
        if self.error:
            raise self.error
        return [dict(m) for m in self.items]

    def _tmdb_json(self, path, query):
        return {"results": {"IT": {"flatrate": [{"provider_id": 8}], "rent": [{"provider_id": 2}]}}}


def liked_ratings(ids, stars=5):
    return dict((str(i), {"id": i, "title": "Film %d" % i, "date": "2000-01-01", "stars": stars, "note": ""}) for i in ids)


class TestQuandoAggiornare(unittest.TestCase):
    """recs_due: la regola "di notte, ogni due giorni, solo con film nuovi, entro un'ora"."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_server(TZ="Europe/Rome")

    def at(self, day, hour, minute=0):
        return time.mktime((2026, 12, day, hour, minute, 0, 0, 0, -1))

    def test_regole(self):
        due, H = self.mod.recs_due, 3600
        L3 = [1, 2, 3]
        self.assertIsNone(due(self.at(10, 15), [1, 2], {}, False), "meno di 3 film amati")
        self.assertEqual(due(self.at(10, 15), L3, {}, False)[0], "first", "primo lotto subito")
        tried = {"first_tried": True, "window_start": self.at(10, 15), "window_until": self.at(10, 16), "state": "error",
                 "attempt": self.at(10, 15, 50)}
        self.assertIsNone(due(self.at(10, 17), L3, tried, False), "primo lotto fallito: si aspetta la notte")
        self.assertEqual(due(self.at(11, 3, 5), L3, tried, False)[0], "night", "...e di notte si riprova")
        ok = {"last_ok": self.at(10, 3, 10), "liked": L3, "window_start": self.at(10, 3), "window_until": self.at(10, 4), "state": "ok"}
        self.assertIsNone(due(self.at(11, 3, 5), L3 + [4], ok, True), "è passato un giorno solo")
        self.assertIsNone(due(self.at(12, 3, 5), L3, ok, True), "due giorni ma nessun film nuovo amato")
        r = due(self.at(12, 3, 5), L3 + [4], ok, True)
        self.assertEqual((r[0], r[1], r[2]), ("night", self.at(12, 3), self.at(12, 4)), "due giorni e un film nuovo")
        self.assertIsNone(due(self.at(12, 14), L3 + [4], ok, True), "solo di notte")
        self.assertEqual(due(self.at(15, 3, 30), L3 + [4], ok, True)[0], "night", "anche più tardi di due giorni")
        night = {"last_ok": self.at(10, 3, 10), "liked": L3, "window_start": self.at(12, 3), "window_until": self.at(12, 4),
                 "state": "error", "attempt": self.at(12, 3, 5)}
        self.assertIsNone(due(self.at(12, 3, 10), L3 + [4], night, True), "errore: si aspettano 10 minuti")
        self.assertEqual(due(self.at(12, 3, 16), L3 + [4], night, True)[0], "retry", "poi si riprova")
        self.assertIsNone(due(self.at(12, 4, 1), L3 + [4], night, True), "dopo un'ora basta")
        self.assertIsNone(due(self.at(12, 3, 59), L3 + [4], dict(night, state="running"), True), "in corso")
        self.assertEqual(due(self.at(13, 3, 1), L3 + [4], night, True)[0], "night", "la notte dopo si riprova")
        self.assertEqual(H, 3600)


class TestGenerazione(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_server(TZ="Europe/Rome")

    def recs(self, ai, store, items=None):
        r = self.mod.Recs(ai, store, None)
        r.items = dict((str(m["id"]), m) for m in (items or []))
        r.meta = {"last_ok": 1, "liked": [1, 2, 3]}
        return r

    def test_i_nuovi_si_aggiungono_ai_vecchi(self):
        old = [{"id": 50, "title": "Vecchio", "release_date": "1990-01-01", "added": 1, "rank": 0}]
        ai = FakeAI(items=[{"id": 60, "title": "Nuovo", "release_date": "2001-01-01"}, {"id": 50, "title": "Vecchio"},
                           {"id": 1, "title": "Già votato"}])
        r = self.recs(ai, FakeStore(ratings=liked_ratings([1, 2, 3, 4])), old)
        r._run("night", time.time() + 3600)
        self.assertEqual(sorted(r.items), ["50", "60"])
        self.assertEqual(r.items["60"]["prov"], [8])
        self.assertEqual((r.meta["state"], r.meta["liked"], r.meta["added"]), ("ok", [1, 2, 3, 4], 1))
        self.assertIn(50, ai.calls[0]["exclude"])            # i già proposti non vanno riproposti
        self.assertIn("Vecchio (1990)", ai.calls[0]["proposed"])
        self.assertEqual(ai.calls[0]["count"], 40)

    def test_errore_restano_i_vecchi(self):
        old = [{"id": 50, "title": "Vecchio", "added": 1, "rank": 0}]
        r = self.recs(FakeAI(error=self.mod.AIError(503, "ai_overloaded")), FakeStore(ratings=liked_ratings([1, 2, 3, 4])), old)
        r._run("night", time.time() + 3600)
        self.assertEqual(sorted(r.items), ["50"])
        self.assertEqual((r.meta["state"], r.meta["error"], r.meta["last_ok"]), ("error", "ai_overloaded", 1))

    def test_oltre_l_ora_restano_i_vecchi(self):
        old = [{"id": 50, "title": "Vecchio", "added": 1, "rank": 0}]
        ai = FakeAI(items=[{"id": 60, "title": "Nuovo"}], delay=0.2)
        r = self.recs(ai, FakeStore(ratings=liked_ratings([1, 2, 3, 4])), old)
        r._run("night", time.time() + 0.1)               # la finestra finisce mentre Gemini risponde
        self.assertEqual(sorted(r.items), ["50"])
        self.assertEqual((r.meta["state"], r.meta["error"]), ("error", "recs_late"))

    def test_aggiornamento_interrotto_da_un_riavvio(self):
        mod = self.mod
        r = mod.Recs(FakeAI(), FakeStore(), None)
        r.meta = {"state": "running"}
        r._save()
        r2 = mod.Recs(FakeAI(), FakeStore(), None)
        self.assertEqual((r2.meta["state"], r2.meta["error"]), ("error", "interrupted"))


class TestTitoli(unittest.TestCase):
    def test_confronto_titoli(self):
        mod = load_server()
        n = mod.norm_title
        self.assertEqual(n("The Matrix"), n("matrix"))
        self.assertEqual(n("Amélie"), n("Amelie"))
        self.assertEqual(n("Eternal Sunshine of the Spotless Mind!"), "eternal sunshine of the spotless mind")
        self.assertEqual(n("La grande bellezza"), "grande bellezza")


if __name__ == "__main__":
    unittest.main()
