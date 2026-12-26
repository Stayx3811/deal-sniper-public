"""Mode démonstration : des annonces inventées, sans aucun accès à Internet.

Elles passent par le même chemin que les vraies (tri, notation, stockage) : ce
que montre la démonstration est donc bien le comportement du programme. Les
textes, les vendeurs et les prix sont fictifs.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from .models import Listing

# mot-clé -> (titres possibles, prix habituel)
CATALOGUE = {
    "macbook air": [("MacBook Air M1 256 Go", 560), ("MacBook Air 13 M1 8 Go 256 Go", 570), ("MacBook Air M2 256 Go", 780)],
    "thinkpad": [("Lenovo ThinkPad X1 Carbon", 430), ("ThinkPad X1 Carbon i7 16 Go", 455), ("ThinkPad T14 Ryzen 5", 360)],
    "steam deck": [("Steam Deck 512 Go", 330), ("Valve Steam Deck 512 Go", 340)],
    "switch oled": [("Console Nintendo Switch OLED", 190), ("Nintendo Switch OLED blanche", 195)],
    "raspberry pi": [("Raspberry Pi 5 8 Go", 72), ("Raspberry Pi 4 4 Go", 42)],
    "dell xps": [("Dell XPS 15 pouces", 590), ("Dell XPS 13 9310", 480)],
}
SUITES = ["", " très bon état", " avec facture", " comme neuf", " peu servi", " complet en boîte"]
SOIGNEES = [
    "Acheté neuf, vendu avec facture et boîte d'origine. Testé, fonctionne parfaitement, chargeur "
    "inclus. Peu servi, toujours rangé dans sa housse. Remise en main propre ou envoi suivi sous "
    "24 heures. Photos supplémentaires sur demande, je réponds vite.",
    "Matériel complet et testé, très bon état général, une micro-rayure sous la coque. Facture "
    "disponible, encore sous garantie quelques mois. Envoi soigné le jour même.",
]
COURTES = ["Fonctionne bien, voir photos.", "Vends car double emploi.", "Bon état, prix ferme."]
DEFAUTS = [
    "Écran fissuré, le reste fonctionne. Vendu en l'état.",
    "Ne s'allume pas, vendu pour pièces.",
    "Je n'ai plus le mot de passe, compte verrouillé.",
]
VENDEURS = [("atelier_nord", 4.9, 214), ("lucie_tech", 4.8, 61), ("garage73", 4.6, 18),
            ("vide_grenier", 4.1, 9), ("nouveau_compte", 0.0, 0)]
ETATS = ["Très bon état", "Bon état", "Neuf sans étiquette", "Satisfaisant"]


class SourceDemo:
    """Se comporte comme une source : une recherche, puis un détail."""

    name = "vinted"

    def __init__(self, graine: int = 7):
        self.alea = random.Random(graine)
        self.numero = 1000
        self.passages: dict[str, int] = {}

    def close(self) -> None:
        pass

    def search(self, query: str, **_) -> list[Listing]:
        modeles = CATALOGUE.get(query.lower())
        if not modeles:
            return []
        premier = query not in self.passages
        self.passages[query] = self.passages.get(query, 0) + 1
        return [self._annonce(modeles) for _ in range(16 if premier else self.alea.randint(0, 2))]

    def _annonce(self, modeles: list[tuple[str, int]]) -> Listing:
        a = self.alea
        titre, prix = a.choice(modeles)
        # Une annonce sur six est nettement sous le prix habituel.
        facteur = a.uniform(0.55, 0.72) if a.random() < 0.17 else a.uniform(0.92, 1.16)
        self.numero += 1
        montant = round(prix * facteur)
        return Listing(
            source=self.name,
            source_id=str(self.numero),
            title=titre + a.choice(SUITES),
            price=montant,
            fees=round(montant * 0.05 + 0.7, 2),
            url=f"https://example.com/annonce/{self.numero}",
            photos=["demo"] * a.randint(1, 6),
            seller_name=a.choice(VENDEURS)[0],
            condition=a.choice(ETATS),
            posted_at=datetime.now(timezone.utc) - timedelta(minutes=a.randint(1, 900)),
        )

    def enrich(self, listing: Listing) -> Listing:
        a = self.alea
        listing.seller_rating, listing.seller_reviews = next(
            (note, avis) for nom, note, avis in VENDEURS if nom == listing.seller_name
        )
        listing.description = a.choices(
            [a.choice(SOIGNEES), a.choice(COURTES), a.choice(DEFAUTS)], weights=[6, 3, 2]
        )[0]
        return listing


def configuration(cfg: dict, dossier) -> dict:
    """Configuration de la démonstration : sa propre base, ses propres recherches."""
    return {
        **cfg,
        "db_path": str(dossier / "demo.db"),
        "poll_seconds": 20,
        "leboncoin": {"enabled": False},
        "scoring": {**(cfg.get("scoring") or {}), "enrich_pause": 0, "enrich_max": 30},
        "searches": [{"query": q, "sources": ["vinted"]} for q in CATALOGUE],
    }
