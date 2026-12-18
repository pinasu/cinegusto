# -*- coding: utf-8 -*-
"""Test dell'integrazione facoltativa con Gemini (finto server Gemini e finto TMDB).

Esecuzione dalla cartella del progetto:   python3 -m unittest discover -s tests -v
"""
import json
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import FakeTMDB, ServerProcess, load_server  # noqa: E402
from fake_gemini import FAKE_GEMINI_KEY, SUGGESTED, FakeGemini  # noqa: E402

logging.getLogger("cinegusto").setLevel(logging.CRITICAL)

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
        st, j = srv.json("POST", "/api/ai/recommend", {"rated": RATED})
        self.assertEqual((st, j["error"]), (409, "ai_off"))

    def test_serve_l_accesso(self):
        srv = self.start()
        srv.cookie = None
        st, j = srv.json("POST", "/api/ai/recommend", {"rated": RATED})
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


class TestConsigli(BaseGemini):
    def test_solo_film_verificati_su_tmdb(self):
        srv = self.start()
        st, j = srv.json("POST", "/api/ai/recommend", {"rated": RATED, "exclude": [SUGGESTED[1]]})
        self.assertEqual(st, 200)
        ids = [m["id"] for m in j["items"]]
        # il titolo inventato è scartato, quello escluso (già in lista o scartato) non torna
        self.assertEqual(ids, [i for i in SUGGESTED if i != SUGGESTED[1]])
        m = j["items"][0]
        self.assertTrue(m["why"] and m["title"].startswith("Film %d" % m["id"]))
        self.assertIn(m["from"], ("Solaris", "Arrival", "Stalker"))
        self.assertIn(m["from_id"], (101, 102, 103))
        # nel testo inviato a Gemini: film amati con la loro analisi, la nota, i film da evitare
        prompt = self.gem.generations[-1]["body"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Solaris (1972), voto 5/5", prompt)
        self.assertIn("Nota personale: il lutto", prompt)
        self.assertIn("NON mi sono piaciuti", prompt)
        self.assertIn("Brutto (2001)", prompt)
        self.assertNotIn("[id 104]", prompt)

    def test_consigli_in_cache_finche_i_voti_non_cambiano(self):
        srv = self.start()
        srv.json("POST", "/api/ai/recommend", {"rated": RATED})
        n0 = len(self.gem.generations)
        srv.json("POST", "/api/ai/recommend", {"rated": RATED})
        self.assertEqual(len(self.gem.generations), n0)
        srv.json("POST", "/api/ai/recommend", {"rated": RATED, "fresh": True})
        self.assertEqual(len(self.gem.generations), n0 + 1)
        changed = [dict(r, stars=3) if r["id"] == 102 else r for r in RATED]
        srv.json("POST", "/api/ai/recommend", {"rated": changed})
        self.assertEqual(len(self.gem.generations), n0 + 2)

    def test_servono_film_amati(self):
        srv = self.start()
        st, j = srv.json("POST", "/api/ai/recommend", {"rated": [dict(RATED[3])]})
        self.assertEqual((st, j["error"]), (400, "ai_need_likes"))

    def test_errori_tradotti(self):
        srv = self.start()
        self.gem.force(429)
        st, j = srv.json("POST", "/api/ai/recommend", {"rated": RATED, "fresh": True})
        self.assertEqual((st, j["error"]), (429, "ai_quota"))
        srv2 = self.start(key="chiave-sbagliata")
        st, j = srv2.json("POST", "/api/ai/analyze", {"ids": [401]})
        self.assertEqual((st, j["error"]), (502, "ai_key"))
        self.assertNotIn("chiave-sbagliata", srv2.log())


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
