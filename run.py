#!/usr/bin/env python3
"""Le robot en ligne de commande, sans tableau de bord.

    python run.py --once --dry-run     # un passage à blanc
    python run.py                      # surveillance continue (serveur, NAS...)
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

from sniper import diagnostic
from sniper.bot import Sniper, load_config
from sniper.normalize import model_key

RACINE = Path(__file__).resolve().parent
log = logging.getLogger("sniper")


def surveiller(sniper: Sniper) -> None:
    """Enchaîne les passages jusqu'à Ctrl+C ou un arrêt du service."""
    fin = threading.Event()
    for nom in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK n'existe que sous Windows
        if hasattr(signal, nom):
            signal.signal(getattr(signal, nom), lambda *_: fin.set())

    periode = max(60, int(sniper.cfg.get("poll_seconds", 90)))
    purge = time.time()
    log.info("démarrage, un passage toutes les %s s", periode)
    while not fin.is_set():
        debut = time.time()
        try:
            vues, alertes = sniper.cycle()
            log.info("passage terminé : %s annonces, %s alerte(s)", vues, alertes)
        except Exception:  # noqa: BLE001 - un passage raté ne doit pas tout arrêter
            log.exception("passage interrompu")
        if time.time() - purge > 86400:
            sniper.store.purge()
            purge = time.time()
        # Attente découpée : sous Windows, un signal n'interrompt pas wait().
        while not fin.is_set() and time.time() - debut < periode:
            fin.wait(1)
    log.info("arrêt propre")


def main() -> int:
    p = argparse.ArgumentParser(description="Veille d'annonces informatiques sous-cotées")
    p.add_argument("--config", type=Path, default=RACINE / "config.yaml")
    p.add_argument("--once", action="store_true", help="un seul passage, puis sortie")
    p.add_argument("--dry-run", action="store_true", help="note les annonces sans rien envoyer")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--key", metavar="TITRE", help="affiche la clé modèle d'un titre")
    p.add_argument("--price", type=float, metavar="EUR", help="prix total, avec --key")
    p.add_argument("--test-notify", action="store_true", help="envoie une annonce fictive sur chaque canal")
    p.add_argument("--test-ebay", action="store_true", help="vérifie l'accès à eBay, étape par étape")
    p.add_argument("--dump-lbc", action="store_true", help="montre ce qui est lu dans les alertes Leboncoin")
    a = p.parse_args()

    if a.key:
        print(model_key(a.key, "", a.price) or "(titre non reconnu : aucune clé)")
        return 0

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    for bavard in ("httpx", "httpcore", "hpack"):
        logging.getLogger(bavard).setLevel(logging.WARNING)
    os.chdir(RACINE)
    load_dotenv(RACINE / ".env")
    cfg = load_config(a.config)

    for demande, outil in ((a.test_notify, diagnostic.test_notify), (a.test_ebay, diagnostic.test_ebay),
                           (a.dump_lbc, diagnostic.dump_leboncoin)):
        if demande:
            return outil(cfg)

    sniper = Sniper(cfg, dry_run=a.dry_run)
    try:
        if a.once:
            vues, alertes = sniper.cycle()
            log.info("passage unique : %s annonces, %s alerte(s)", vues, alertes)
        else:
            surveiller(sniper)
    finally:
        sniper.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
