"""Moteur, réglages, démonstration et serveur local. Aucun accès à Internet."""
from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RACINE), str(RACINE / "tests")]

import test_accessoires  # noqa: E402
import test_alertes_console  # noqa: E402
import test_console_nature  # noqa: E402
from sniper.bot import Sniper, load_config  # noqa: E402
from sniper.demo import SourceDemo, configuration  # noqa: E402
from sniper.local import Local  # noqa: E402
from sniper.models import Listing  # noqa: E402
from sniper.sources.vinted import TropDeRequetes  # noqa: E402
from sniper.tableau import construire  # noqa: E402

EXEMPLE = load_config(RACINE / "config.example.yaml")


class CasReels(unittest.TestCase):
    """Les listes d'annonces réelles, chacune dans son fichier."""

    def test_listes(self):
        for module in (test_accessoires, test_alertes_console, test_console_nature):
            with self.subTest(module.__name__):
                self.assertEqual(module.main(), 0)


class AvecDossier(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.dossier = Path(self._temp.name)
        self.cfg = configuration(EXEMPLE, self.dossier)

    def tearDown(self):
        self._temp.cleanup()


class Moteur(AvecDossier):
    def robot(self, source, **options) -> Sniper:
        sniper = Sniper(self.cfg, vinted=source, canaux=False, **options)
        self.addCleanup(sniper.close)
        return sniper

    def tearDown(self):
        self.doCleanups()  # ferme la base avant de supprimer le dossier (Windows)
        super().tearDown()

    def test_premier_passage_note_sans_alerter(self):
        local = Local(self.cfg, self.dossier)
        sniper = self.robot(SourceDemo(), tableau=local)
        vues, alertes = sniper.cycle()
        self.assertEqual((vues, alertes), (96, 0))
        offres = local.offres(limite=200)
        self.assertEqual(offres["total"], 96)
        notes = [o["score"] for o in offres["offres"]]
        self.assertEqual(notes, sorted(notes, reverse=True))
        self.assertGreaterEqual(notes[0], 55)

    def test_deuxieme_passage_ne_renote_pas(self):
        class Fixe(SourceDemo):
            def search(self, query, **_):
                self.alea.seed(query)
                self.numero = sum(map(ord, query)) * 100
                self.passages.clear()
                return super().search(query)

        sniper = self.robot(Fixe(), tableau=Local(self.cfg, self.dossier))
        sniper.cycle()
        avant = sniper.store.db.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
        sniper.cycle()
        apres = sniper.store.db.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
        self.assertEqual(avant, apres)

    def test_429_arrete_les_details_et_les_recherches(self):
        class Bloquee(SourceDemo):
            details = recherches = 0

            def enrich(self, listing):
                self.details += 1
                raise TropDeRequetes("trop de requêtes")

        source = Bloquee()
        sniper = self.robot(source)
        self.assertEqual(sniper.cycle()[0], 96)
        self.assertEqual(source.details, 1)

        class Fermee(SourceDemo):
            recherches = 0

            def search(self, query, **_):
                self.recherches += 1
                raise TropDeRequetes("trop de requêtes")

        fermee = Fermee()
        self.robot(fermee).cycle()
        self.assertEqual(fermee.recherches, 1)

    def test_les_details_sont_plafonnes(self):
        class Comptee(SourceDemo):
            details = 0

            def enrich(self, listing):
                self.details += 1
                return super().enrich(listing)

        self.cfg["scoring"]["enrich_max"] = 3
        source = Comptee()
        self.robot(source).cycle()
        self.assertEqual(source.details, 3)

    def test_une_annonce_ne_se_compare_pas_a_elle_meme(self):
        sniper = self.robot(SourceDemo())
        lot = [
            Listing(source="vinted", source_id=str(i), title="MacBook Air M1 256 Go", price=p, url="")
            for i, p in enumerate([600, 600, 600, 600, 600, 300])
        ]
        notees = {l.source_id: l for l in sniper.noter(lot)}
        self.assertEqual(notees["5"].reference_price, 600)
        self.assertAlmostEqual(notees["5"].discount_pct, 50, places=0)


class Reglages(AvecDossier):
    def test_aller_retour(self):
        local = Local(self.cfg, self.dossier)
        self.assertEqual(len(local.fetch_filters()["keywords"]), 6)
        local.enregistrer({"min_score": 60, "keywords": [
            {"keyword": "  thinkpad   x1 ", "sources": ["vinted"], "min_price": "150,5", "budget_max": ""}]})
        relu = Local(self.cfg, self.dossier).fetch_filters()
        self.assertEqual(relu["min_score"], 60)
        self.assertEqual(relu["keywords"][0]["keyword"], "thinkpad x1")
        self.assertEqual(relu["keywords"][0]["min_price"], 150.5)
        self.assertIsNone(relu["keywords"][0]["budget_max"])

    def test_refus(self):
        local = Local(self.cfg, self.dossier)
        base = {"keyword": "thinkpad", "sources": ["vinted"]}
        for mauvais in (
            {"min_score": 140}, {"min_score": "abc"}, {"seller_min_rating": 9},
            {"keywords": [{**base, "keyword": "x"}]}, {"keywords": [base, base]},
            {"keywords": [{**base, "sources": ["autre"]}]},
            {"keywords": [{**base, "min_price": 500, "budget_max": 100}]},
        ):
            with self.subTest(mauvais), self.assertRaises(ValueError):
                local.enregistrer(mauvais)
        self.assertFalse((self.dossier / "reglages.json").exists())


class Serveur(AvecDossier):
    def setUp(self):
        super().setUp()
        self.tableau, self.robot = construire(self.cfg, self.dossier, demo=True)
        self.serveur = self.tableau.ouvrir("127.0.0.1", 0)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.port = self.serveur.server_address[1]

    def tearDown(self):
        self.robot.arreter()
        self.robot.attendre(10)
        self.serveur.shutdown()
        self.serveur.server_close()
        super().tearDown()

    def appel(self, methode, chemin, corps=None, **entetes):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(methode, chemin, json.dumps(corps) if corps is not None else None, entetes)
        r = c.getresponse()
        texte = r.read()
        c.close()
        return r.status, texte

    def agir(self, chemin, corps=None):
        code, texte = self.appel("POST", chemin, corps or {}, **{"X-Tableau": self.tableau.jeton})
        return code, json.loads(texte)

    def test_protections(self):
        self.assertEqual(self.appel("GET", "/api/etat", Host="site-inconnu.test")[0], 421)
        self.assertEqual(self.appel("POST", "/api/passage", {})[0], 403)
        self.assertEqual(self.appel("GET", "/../config.example.yaml")[0], 404)
        self.assertEqual(self.appel("GET", "/%2e%2e/run.py")[0], 404)

    def test_page_et_fichiers(self):
        code, page = self.appel("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(self.tableau.jeton.encode(), page)
        for fichier in ("app.js", "app.css", "base.js", "base.css", "icones.js", "polices/inter.woff2"):
            with self.subTest(fichier):
                self.assertEqual(self.appel("GET", f"/{fichier}")[0], 200)

    def test_parcours(self):
        self.assertEqual(self.agir("/api/passage")[0], 200)
        fin = time.time() + 20
        while time.time() < fin:
            etat = json.loads(self.appel("GET", "/api/etat")[1])
            if etat["dernier"] and not etat["en_cycle"]:
                break
            time.sleep(0.1)
        self.assertEqual(etat["erreur"], "")
        self.assertEqual(etat["chiffres"]["vues_24h"], 96)

        offres = json.loads(self.appel("GET", "/api/offres?texte=thinkpad&min=40")[1])["offres"]
        self.assertTrue(offres)
        self.assertTrue(all("thinkpad" in o["title"].lower() and o["score"] >= 40 for o in offres))

        uid = offres[0]["uid"]
        self.assertEqual(self.agir("/api/marquer", {"uid": uid, "champ": "kept", "valeur": True})[0], 200)
        gardees = json.loads(self.appel("GET", "/api/offres?gardees=1")[1])
        self.assertEqual([o["uid"] for o in gardees["offres"]], [uid])
        self.assertEqual(self.agir("/api/marquer", {"uid": uid, "champ": "score", "valeur": 1})[0], 400)
        self.assertEqual(self.agir("/api/reglages", {"min_score": 999})[0], 400)
        self.assertEqual(self.agir("/api/tester")[0], 400)


if __name__ == "__main__":
    unittest.main()
