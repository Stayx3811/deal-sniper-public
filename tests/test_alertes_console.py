"""Ce qui doit sonner, et ce qui doit se taire.

Le test precedent verifie le classement console / jeu. Celui-ci verifie la
consequence : avec un vendeur impeccable et une annonce soignee -- donc tous
les points hors prix -- un jeu ne doit toujours pas franchir le seuil
Discord, une console au prix du marche non plus, et une console reellement
sous-cotee doit le franchir.

    python tests/test_alertes_console.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sniper.models import Listing  # noqa: E402
from sniper.scoring import score_listing  # noqa: E402
from sniper.store import Store  # noqa: E402

# Seuil Discord par defaut (thresholds.discord dans config.example.yaml).
SEUIL = 55

# (nature attendue, titre, prix total)
#   "affaire" = doit alerter ; "jeu" et "marche" = doivent se taire.
CAS: list[tuple[str, str, float]] = [
    ("jeu", "GTA V - Grand Theft Auto 5 - PS4 - FR", 10.10),
    ("jeu", "Star wars outlaws PS5", 16.45),
    ("jeu", "Videogioco PS5", 12.22),
    ("jeu", "PS5 - Astrobot", 21.70),
    ("jeu", "2 jeux de Playstation 4", 12.25),
    ("jeu", "Caricatori per ps5", 13.30),
    ("jeu", "Cuffie gaming pc xbox ps5", 21.70),
    # Consoles au prix du marche : correctes, mais pas des affaires.
    ("marche", "Xbox Series S 512 Go + manette", 189.70),
    ("marche", "PS5 Slim 1 To comme neuve", 430.00),
    ("marche", "Nintendo Switch OLED", 195.00),
    # Consoles sous-cotees : ce que le bot doit enfin remonter.
    ("affaire", "PS5 Digital Edition 825 Go", 280.00),
    ("affaire", "PlayStation 5 Slim avec lecteur de disque", 300.00),
    ("affaire", "Console PS5 complete", 290.00),
    ("affaire", "Nintendo Switch OLED", 125.00),
    ("affaire", "Xbox Series X 1 To", 190.00),
    ("affaire", "PlayStation 4 Pro 1 To", 70.00),
    ("affaire", "PS Vita slim", 80.00),
]


def annonce(titre: str, prix: float) -> Listing:
    """Annonce irreprochable partout sauf sur le prix.

    Tous les points hors prix sont donnes : si un jeu franchit malgre tout le
    seuil, c'est que la cote de sa famille est de nouveau polluee.
    """
    return Listing(
        source="vinted",
        source_id=titre,
        title=titre,
        price=prix,
        url="",
        description=(
            "Vendue avec boite d'origine et facture, testee, fonctionne "
            "parfaitement. Peu servi, etat impeccable. Envoi rapide et "
            "soigne, chargeur inclus."
        ),
        photos=["1", "2", "3", "4", "5"],
        seller_name="vendeur",
        seller_rating=4.8,
        seller_reviews=120,
        posted_at=datetime.now(timezone.utc) - timedelta(minutes=10),
    )


def main() -> int:
    racine = Path(__file__).resolve().parent.parent
    cfg = yaml.safe_load((racine / "config.example.yaml").read_text(encoding="utf-8"))
    scoring_cfg = cfg["scoring"]

    chemin = Path(tempfile.mkdtemp()) / "test.db"
    store = Store(chemin)
    anomalies = []
    try:
        for attendu, titre, prix in CAS:
            listing = annonce(titre, prix)
            score_listing(listing, store, scoring_cfg)
            alerte = listing.score >= SEUIL
            if (attendu == "affaire") != alerte:
                anomalies.append((attendu, titre, prix, listing.score, listing.model_key))
    finally:
        store.close()
        os.unlink(chemin)

    print(f"{len(CAS) - len(anomalies)}/{len(CAS)} cas conformes")
    for attendu, titre, prix, score, cle in anomalies:
        attendu_txt = "devait alerter" if attendu == "affaire" else "devait se taire"
        print(f"  ECHEC  {titre[:50]:50} {prix:8.2f} EUR  score {score}")
        print(f"         {attendu_txt} (seuil {SEUIL}) — cle : {cle or 'aucune'}")
    return 1 if anomalies else 0


if __name__ == "__main__":
    sys.exit(main())
