"""Critères choisis dans le tableau de bord, appliqués au moment d'alerter."""
from __future__ import annotations

from .models import Listing


def passes_filters(listing: Listing, filters: dict) -> tuple[bool, str]:
    """Applique les critères du tableau de bord. Renvoie (garde, raison du rejet).

    Ces criteres s'appliquent au moment d'alerter, pas a la collecte : la
    note du vendeur n'est connue qu'apres enrichissement, et on veut malgre
    tout enregistrer l'annonce dans l'historique de prix.
    """
    budget = filters.get("budget_max")
    if budget is not None and listing.total_price > float(budget):
        return False, (
            f"au-dessus du budget ({listing.total_price:.0f} > {float(budget):.0f} EUR)"
        )

    min_rating = filters.get("seller_min_rating")
    if (
        min_rating is not None
        and listing.seller_rating is not None
        and listing.seller_rating < float(min_rating)
    ):
        return False, f"vendeur sous la note minimale ({listing.seller_rating})"

    min_reviews = filters.get("seller_min_reviews")
    if (
        min_reviews is not None
        and listing.seller_reviews is not None
        and listing.seller_reviews < int(min_reviews)
    ):
        return False, f"vendeur sous le minimum d'avis ({listing.seller_reviews})"

    # Un pays inconnu n'est jamais ecarte : Vinted ne le communique presque
    # jamais, le filtre viderait sinon tout le flux.
    if filters.get("exclude_non_french") and listing.country:
        if listing.country.upper() != "FR":
            return False, f"vendeur hors France ({listing.country})"

    return True, ""
