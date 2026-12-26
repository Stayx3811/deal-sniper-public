"""Representation commune a toutes les plateformes."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Listing:
    source: str                      # vinted | ebay | leboncoin
    source_id: str
    title: str
    price: float                     # prix affiche, EUR
    url: str

    description: str = ""
    # Prix barre / prix d'achat initial annonce par le vendeur, si dispo.
    original_price: float | None = None
    # Frais (protection acheteur Vinted, port...) pour un cout reel comparable.
    fees: float = 0.0

    photos: list[str] = field(default_factory=list)
    seller_name: str = ""
    seller_rating: float | None = None   # 0..5
    seller_reviews: int | None = None
    location: str = ""
    postal_code: str = ""
    # Code pays ISO a deux lettres, quand la source le communique. Vinted ne
    # le donne presque jamais : vide signifie "inconnu", pas "etranger".
    country: str = ""
    condition: str = ""
    posted_at: datetime | None = None
    captured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    # Renseigné par la source ou par la recherche avant le scoring.
    tags: str = ""
    watch_flipper: bool = False

    # Rempli par le moteur de scoring.
    model_key: str = ""
    reference_price: float | None = None
    discount_pct: float | None = None
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    red_flags: list[str] = field(default_factory=list)

    @property
    def uid(self) -> str:
        return hashlib.sha1(f"{self.source}:{self.source_id}".encode()).hexdigest()[:16]

    @property
    def total_price(self) -> float:
        """Cout reel pour l'acheteur, seule base de comparaison honnete."""
        return round(self.price + self.fees, 2)
