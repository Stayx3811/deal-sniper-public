"""Tableau de bord local : lance le robot et montre ce qu'il trouve.

    python -m sniper.tableau            # réglages réels
    python -m sniper.tableau --demo     # annonces inventées, sans Internet
"""
from __future__ import annotations

import argparse
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path

from dotenv import load_dotenv

from .bot import Sniper, load_config
from .demo import SourceDemo, configuration
from .diagnostic import annonce_test
from .local import Local
from .serveur import Erreur, Tableau

RACINE = Path(__file__).resolve().parent.parent
IMAGES = "'self' data: https://*.vinted.net https://*.ebayimg.com https://*.leboncoin.fr"
log = logging.getLogger("sniper")


class Journal(logging.Handler):
    """Garde les dernières lignes du journal pour les montrer dans la page."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lignes: deque[str] = deque(maxlen=200)
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.lignes.append(self.format(record))


class Robot:
    """Fait tourner les cycles dans un fil séparé, sur demande."""

    def __init__(self, cfg: dict, local: Local, *, demo: bool):
        self.cfg, self.local, self.demo = cfg, local, demo
        self.periode = max(20 if demo else 60, int(cfg.get("poll_seconds", 90)))
        self.actif = self.en_cycle = False
        self.dernier: float | None = None
        self.prochain: float | None = None
        self.bilan = ""
        self.erreur = ""
        self._reveil = threading.Event()
        self._verrou = threading.Lock()
        self._fil: threading.Thread | None = None

    def demarrer(self, *, boucle: bool = True) -> None:
        with self._verrou:
            if self._fil and self._fil.is_alive():
                if self.en_cycle and not boucle:
                    raise Erreur("Un passage est déjà en cours.")
                self.actif = self.actif or boucle
                self._reveil.set()
                return
            self.actif = boucle
            self._reveil.clear()
            self._fil = threading.Thread(target=self._tourner, name="robot", daemon=True)
            self._fil.start()

    def arreter(self) -> None:
        self.actif = False
        self.prochain = None
        self._reveil.set()

    def attendre(self, delai: float) -> None:
        if self._fil:
            self._fil.join(delai)

    def _tourner(self) -> None:
        # Le robot est construit ici : SQLite et les connexions réseau restent
        # ainsi dans un seul fil.
        sniper = Sniper(self.cfg, tableau=self.local, canaux=not self.demo,
                        vinted=SourceDemo() if self.demo else None)
        try:
            while True:
                self._passage(sniper)
                if not self.actif:
                    return
                self.prochain = time.time() + self.periode
                self._reveil.wait(self.periode)
                self._reveil.clear()
                if not self.actif:
                    return
        finally:
            sniper.close()
            self.prochain = None

    def _passage(self, sniper: Sniper) -> None:
        self.en_cycle, self.erreur = True, ""
        try:
            vues, alertes = sniper.cycle()
            detail = ", ".join(f"{k} {v}" for k, v in sorted(sniper.stats.items())) or "aucune source"
            self.bilan = f"{vues} annonces lues ({detail}), {alertes} alerte(s)"
            log.info("passage terminé : %s", self.bilan)
        except Exception as e:  # noqa: BLE001 - un passage raté ne doit pas tuer le robot
            self.erreur = str(e) or type(e).__name__
            log.exception("passage interrompu")
        finally:
            self.en_cycle, self.dernier = False, time.time()


def canaux() -> dict[str, bool]:
    """Ce qui est configuré dans .env. Les valeurs elles-mêmes ne sortent jamais."""
    def rempli(*noms: str) -> bool:
        return all((os.getenv(n) or "").strip() for n in noms)

    return {
        "discord": rempli("DISCORD_WEBHOOK_LOCAL") or rempli("DISCORD_WEBHOOK_FRANCE"),
        "ntfy": rempli("NTFY_TOPIC"),
        "mail": rempli("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "MAIL_TO"),
        "ebay": rempli("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET"),
        "leboncoin": rempli("LBC_IMAP_HOST", "LBC_IMAP_USER", "LBC_IMAP_PASS"),
    }


def construire(cfg: dict, dossier: Path, *, demo: bool) -> tuple[Tableau, Robot]:
    journal = Journal()
    logging.getLogger().addHandler(journal)
    local = Local(cfg, dossier)
    robot = Robot(cfg, local, demo=demo)

    def etat(_: dict) -> dict:
        return {
            "demo": demo, "actif": robot.actif, "en_cycle": robot.en_cycle,
            "dernier": robot.dernier, "prochain": robot.prochain, "periode": robot.periode,
            "bilan": robot.bilan, "erreur": robot.erreur, "chiffres": local.chiffres(),
            "canaux": {k: False for k in canaux()} if demo else canaux(),
            "journal": list(journal.lignes)[-60:],
        }

    def offres(a: dict) -> dict:
        try:
            minimum, limite = int(a.get("min") or 0), min(300, int(a.get("limite") or 60))
        except ValueError:
            raise Erreur("Filtre illisible.") from None
        return local.offres(tri=a.get("tri", "score"), source=a.get("source", ""), minimum=minimum,
                            texte=a.get("texte", ""), gardees=a.get("gardees") == "1", limite=limite)

    def demarrer(_: dict) -> dict:
        robot.demarrer()
        return {"message": "Surveillance lancée."}

    def arreter(_: dict) -> dict:
        robot.arreter()
        return {"message": "Surveillance arrêtée."}

    def passage(_: dict) -> dict:
        robot.demarrer(boucle=False)
        return {"message": "Passage lancé."}

    def marquer(a: dict) -> dict:
        try:
            trouve = local.marquer(str(a.get("uid")), str(a.get("champ")), bool(a.get("valeur")))
        except ValueError as e:
            raise Erreur(str(e)) from None
        if not trouve:
            raise Erreur("Cette annonce n'existe plus.", 404)
        return {}

    def reglages(a: dict) -> dict:
        try:
            return {"reglages": local.enregistrer(a), "message": "Réglages enregistrés."}
        except (ValueError, TypeError, AttributeError) as e:
            raise Erreur(str(e)) from None

    def tester(_: dict) -> dict:
        if demo:
            raise Erreur("Pas d'alerte en mode démonstration.")
        resultats = annonce_test(cfg)
        if not resultats:
            raise Erreur("Aucun canal configuré : remplissez le fichier .env, puis relancez.")
        return {"resultats": resultats}

    tableau = Tableau(
        RACINE / "web",
        lire={
            "/api/etat": etat,
            "/api/offres": offres,
            "/api/reglages": lambda _: {"reglages": local.fetch_filters()},
            "/api/cotes": lambda _: {"cotes": local.cotes()},
        },
        agir={
            "/api/demarrer": demarrer, "/api/arreter": arreter, "/api/passage": passage,
            "/api/marquer": marquer, "/api/reglages": reglages, "/api/tester": tester,
        },
        images=IMAGES,
    )
    return tableau, robot


def main() -> None:
    p = argparse.ArgumentParser(description="Tableau de bord de deal-sniper")
    p.add_argument("--demo", action="store_true", help="annonces inventées, sans Internet ni compte")
    p.add_argument("--auto", action="store_true", help="lance la surveillance dès l'ouverture")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--hote", default="127.0.0.1", help="adresse d'écoute (cette machine seule par défaut)")
    p.add_argument("--sans-navigateur", action="store_true", help="n'ouvre pas le navigateur")
    p.add_argument("--config", type=Path, default=RACINE / "config.yaml")
    a = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    os.chdir(RACINE)
    load_dotenv(RACINE / ".env")

    dossier = RACINE / "data"
    if a.demo:
        dossier = dossier / "demo"
        dossier.mkdir(parents=True, exist_ok=True)
        # La démonstration repart toujours de zéro.
        for reste in dossier.glob("*"):
            reste.unlink()
        cfg = configuration(load_config(RACINE / "config.example.yaml"), dossier)
    else:
        cfg = load_config(a.config)

    tableau, robot = construire(cfg, dossier, demo=a.demo)
    if a.demo or a.auto:
        robot.demarrer()
    tableau.servir(a.hote, a.port, navigateur=not a.sans_navigateur)
    robot.arreter()
    robot.attendre(10)


if __name__ == "__main__":
    main()
