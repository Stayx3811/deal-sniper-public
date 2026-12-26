"""Accessoire ou objet entier : la frontiere doit porter sur des mots entiers.

_is_accessory cherchait des sous-chaines. "etat impeccable" contenait donc
"cable" et "format standard" contenait "stand" : l'annonce passait pour un
accessoire, perdait sa cle modele, donc tout score de prix, et ne pouvait
plus declencher d'alerte. Sur Vinted, "impeccable" figure partout.

    python tests/test_accessoires.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sniper.normalize import model_key  # noqa: E402

# Titres qui DOIVENT garder une cle : l'objet entier est le sujet.
ENTIERS = [
    ("MacBook Pro 13 ecran impeccable", 700.0),
    ("MacBook Air M1 etat impeccable", 600.0),
    ("PS5 Slim etat impeccable", 420.0),
    ("ThinkPad X1 Carbon format standard", 400.0),
    ("Nintendo Switch OLED impeccable", 195.0),
    ("Dell XPS 15 pouces impeccable, facture incluse", 600.0),
    # Un accessoire offert ne change pas la nature de l'objet vendu.
    ("MacBook Air M1 avec housse offerte", 600.0),
    ("Switch OLED + 2 manettes", 210.0),
    ("PS5 Slim avec chargeur inclus", 420.0),
]

# Titres qui NE DOIVENT PAS avoir de cle : l'accessoire ou la piece est le sujet.
ACCESSOIRES = [
    ("Housse MacBook Pro 13", 15.0),
    ("Cable chargeur MacBook", 12.0),
    ("Manette DualSense PS5", 35.0),
    ("Carte mere MacBook 12'' 2015 EMC2746 A1534", 80.0),
    ("Dalle ecran MacBook Air 13", 55.0),
    ("MacBook Pro 13 trackpad d'origine", 40.0),
    ("Coque de protection Nintendo Switch", 9.0),
    ("Carte memoire PS Vita 16 Go", 25.0),
    ("Jeu Switch Mario Kart", 30.0),
]


def main() -> int:
    echecs = []
    for titre, prix in ENTIERS:
        if not model_key(titre, "", prix):
            echecs.append(("devait garder une cle", titre, prix, "aucune"))
    for titre, prix in ACCESSOIRES:
        if cle := model_key(titre, "", prix):
            echecs.append(("ne devait pas avoir de cle", titre, prix, cle))

    total = len(ENTIERS) + len(ACCESSOIRES)
    print(f"{total - len(echecs)}/{total} cas conformes")
    for attendu, titre, prix, cle in echecs:
        print(f"  ECHEC  {titre[:52]:52} {prix:8.2f} EUR")
        print(f"         {attendu} — obtenu : {cle}")
    return 1 if echecs else 0


if __name__ == "__main__":
    sys.exit(main())
