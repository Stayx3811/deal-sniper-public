"""Moteur de scoring : transforme une annonce en note /100.

Le prix seul ne fait pas une bonne affaire. Une annonce tres en dessous du
marche est au moins aussi souvent une arnaque qu'une aubaine. Le score
combine donc la decote avec la fiabilite du vendeur, le serieux de
l'annonce, et une liste de signaux d'alerte qui peuvent annuler le tout.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .models import Listing
from .normalize import clean, model_key
from .store import Store

log = logging.getLogger(__name__)

# Defauts materiels : l'objet vaut une fraction de sa cote, la decote est illusoire.
DEFECTS = [
    "pour piece", "pour pieces", "piece detachee", " hs ", "hors service",
    "ne s'allume pas", "ne sallume pas", "ne demarre pas", "ne charge pas",
    "ecran casse", "ecran fissure", "vitre cassee", "dalle cassee",
    "ne fonctionne pas", "en panne", "defectueux", "a reparer",
    "batterie a changer", "batterie morte", "touches manquantes",
    "incomplet", "sans chargeur", "oxyde", "tombe dans l'eau",
]
# Verrouillages : revente impossible, l'annonce n'a aucune valeur.
LOCKS = [
    "bloque icloud", "verrouille icloud", "compte icloud", "icloud locked",
    "bloque operateur", "sim locked", "bloque google", "verrouillage frp",
    "compte verrouille", "mot de passe oublie", "password oublie",
    "je ne connais pas le mot de passe", "kenne ich nicht mehr",
]
# Tentatives de sortir de la plateforme : signature classique d'arnaque.
SCAM = [
    "whatsapp", "telegram", "hors vinted", "hors site", "paypal entre amis",
    "paypal amis", "virement direct", "western union", "contactez moi par mail",
]
# Un vocabulaire precis denote un vendeur qui connait son materiel.
QUALITY = [
    "facture", "garantie", "sous garantie", "boite d'origine", "boite origine",
    "complet", "etat neuf", "comme neuf", "jamais servi", "peu servi",
    "cycles", "sante batterie", "reconditionne", "teste", "testee",
    "fonctionne parfaitement", "chargeur inclus", "numero de serie", "upgrade",
]


# Les listes ci-dessus sont comparees a du texte dont les accents ont ete
# retires : elles doivent rester sans accents. Ce dictionnaire ne sert qu'a
# reafficher proprement le mot-cle trouve dans l'alerte.
_LABELS = {
    "pour piece": "vendu pour pièces",
    "pour pieces": "vendu pour pièces",
    "piece detachee": "pièce détachée",
    "hs": "annoncé HS",
    "hors service": "hors service",
    "ne s'allume pas": "ne s'allume pas",
    "ne sallume pas": "ne s'allume pas",
    "ne demarre pas": "ne démarre pas",
    "ne charge pas": "ne charge pas",
    "ecran casse": "écran cassé",
    "ecran fissure": "écran fissuré",
    "vitre cassee": "vitre cassée",
    "dalle cassee": "dalle cassée",
    "ne fonctionne pas": "ne fonctionne pas",
    "en panne": "en panne",
    "defectueux": "défectueux",
    "a reparer": "à réparer",
    "batterie a changer": "batterie à changer",
    "batterie morte": "batterie morte",
    "touches manquantes": "touches manquantes",
    "incomplet": "incomplet",
    "sans chargeur": "sans chargeur",
    "oxyde": "oxydé",
    "tombe dans l'eau": "tombé dans l'eau",
    "bloque icloud": "bloqué iCloud",
    "verrouille icloud": "verrouillé iCloud",
    "compte icloud": "compte iCloud lié",
    "icloud locked": "verrouillé iCloud",
    "bloque operateur": "bloqué opérateur",
    "sim locked": "bloqué opérateur",
    "bloque google": "bloqué compte Google",
    "verrouillage frp": "verrouillage FRP",
    "compte verrouille": "compte verrouillé",
    "mot de passe oublie": "mot de passe oublié",
    "password oublie": "mot de passe oublié",
    "je ne connais pas le mot de passe": "le vendeur n'a pas le mot de passe",
    "kenne ich nicht mehr": "le vendeur n'a pas le mot de passe",
    "paypal entre amis": "PayPal entre amis",
    "paypal amis": "PayPal entre amis",
    "virement direct": "virement direct demandé",
    "western union": "Western Union",
    "contactez moi par mail": "contact par mail demandé",
    "hors vinted": "transaction hors Vinted",
    "hors site": "transaction hors plateforme",
}


def _pretty(keyword: str) -> str:
    return _LABELS.get(keyword, keyword)


def _has(text: str, needles: list[str]) -> list[str]:
    return [n.strip() for n in needles if n in text]


def _description_points(listing: Listing, text: str) -> tuple[int, list[str]]:
    """Jusqu'a 12 points pour une annonce qui dit vraiment ce qu'elle vend."""
    pts, why = 0, []
    n = len(listing.description.strip())
    if n >= 400:
        pts, label = 7, "description très détaillée"
    elif n >= 180:
        pts, label = 5, "description détaillée"
    elif n >= 60:
        pts, label = 3, "description correcte"
    else:
        label = ""
    if label:
        why.append(label)

    if found := _has(text, QUALITY):
        pts += min(5, len(found) * 2)
        why.append("mentions rassurantes : " + ", ".join(found[:3]))
    return pts, why


def _seller_points(listing: Listing) -> tuple[int, list[str]]:
    """Jusqu'a 15 points. Un vendeur sans historique reste suspect."""
    r, n = listing.seller_rating, listing.seller_reviews or 0
    if r is None:
        return 3, ["vendeur sans note connue"]
    if n == 0:
        return 1, ["aucune évaluation"]

    if r >= 4.8:
        pts = 10
    elif r >= 4.5:
        pts = 8
    elif r >= 4.0:
        pts = 5
    elif r >= 3.0:
        pts = 1
    else:
        return -10, [f"vendeur mal noté ({r}/5 sur {n} avis)"]

    if n >= 100:
        pts += 5
    elif n >= 30:
        pts += 3
    elif n >= 10:
        pts += 1
    return pts, [f"vendeur {r}/5 sur {n} avis"]


def _freshness_points(listing: Listing) -> tuple[int, list[str]]:
    """Jusqu'a 10 points. Les bonnes affaires partent vite : l'age compte."""
    if not listing.posted_at:
        return 4, []
    age_min = (datetime.now(timezone.utc) - listing.posted_at).total_seconds() / 60
    if age_min <= 5:
        return 10, ["publiée il y a moins de 5 min"]
    if age_min <= 20:
        return 8, ["publiée il y a moins de 20 min"]
    if age_min <= 120:
        return 5, []
    if age_min <= 1440:
        return 2, []
    return 0, []


def _seeded_price(model_key: str, cfg: dict) -> tuple[float | None, str]:
    """Cote saisie a la main dans la configuration, pour l'amorcage.

    La correspondance se fait par prefixe de cle, du plus precis au plus
    general : une cote donnee pour "apple|macbook-pro|m1pro" couvre toutes
    ses declinaisons de stockage tant que l'historique est insuffisant.
    """
    seeds = cfg.get("reference_prices") or {}
    if not (model_key and seeds):
        return None, ""

    segments = model_key.split("|")
    for depth in range(len(segments), 1, -1):
        key = "|".join(segments[:depth])
        if (value := seeds.get(key)) is not None:
            try:
                return float(value), key
            except (TypeError, ValueError):
                log.warning("cote de reference illisible pour %s : %r", key, value)
                return None, ""
    return None, ""


def _price_points(
    listing: Listing, store: Store, cfg: dict
) -> tuple[int, list[str], list[str]]:
    """Jusqu'a 55 points sur la decote face a la mediane observee."""
    reasons: list[str] = []
    flags: list[str] = []
    min_samples = cfg.get("min_samples", 5)
    ref = store.reference_price(
        listing.model_key,
        days=cfg.get("history_days", 60),
        min_samples=min_samples,
        exclude=listing.uid,
    )
    listing.reference_price = ref.price

    reference = ref.price
    reference_key = ref.key
    seeded = False

    if not reference or reference <= 0:
        # Amorcage : tant que l'historique est trop mince, on accepte une cote
        # saisie a la main. Cela rend le bot utile des le premier jour.
        reference, reference_key = _seeded_price(listing.model_key, cfg)
        seeded = reference is not None

    if not reference or reference <= 0:
        # Sans reference fiable, on ne pretend pas juger le prix.
        reasons.append(
            f"pas encore de référence de prix ({ref.samples}/{min_samples} annonces)"
        )
        return 0, reasons, flags

    listing.reference_price = reference
    discount = (reference - listing.total_price) / reference * 100
    listing.discount_pct = round(discount, 1)

    if discount >= 60:
        # Trop beau : au-dela, c'est presque toujours une arnaque.
        pts = 25
        flags.append(f"prix anormalement bas ({discount:.0f}% sous la médiane)")
    elif discount >= 45:
        pts = 55
    elif discount >= 30:
        pts = 45
    elif discount >= 20:
        pts = 33
    elif discount >= 10:
        pts = 20
    elif discount >= 0:
        pts = 8
    else:
        pts = 0

    if discount >= 10:
        if seeded:
            source = f"cote de référence saisie pour {reference_key}"
        elif reference_key == listing.model_key:
            source = f"{ref.samples} annonces du même modèle"
        else:
            # Si la comparaison a du s'elargir, on le dit : l'ecart est alors
            # moins significatif qu'une comparaison a modele strictement egal.
            source = f"{ref.samples} annonces, regroupé sur {reference_key}"
        reasons.append(
            f"{discount:.0f} % sous la référence ({listing.total_price:.0f} € "
            f"contre {reference:.0f} €, {source})"
        )
    return pts, reasons, flags


def score_listing(listing: Listing, store: Store, cfg: dict) -> Listing:
    """Remplit model_key, reference_price, discount_pct, score, reasons, red_flags."""
    text = " " + clean(f"{listing.title} {listing.description}") + " "
    # Le prix tranche console / jeu quand le titre ne le dit pas :
    # voir console_nature() dans normalize.py.
    listing.model_key = model_key(
        listing.title, listing.description, listing.total_price
    )

    flags = [f"défaut signalé : {_pretty(d)}" for d in _has(text, DEFECTS)[:3]]
    flags += [f"matériel verrouillé : {_pretty(x)}" for x in _has(text, LOCKS)[:2]]
    flags += [f"sortie de plateforme : {_pretty(s)}" for s in _has(text, SCAM)[:2]]

    price_pts, reasons, price_flags = _price_points(listing, store, cfg)
    flags += price_flags

    # Le prix barre du vendeur est un indice secondaire, jamais une preuve.
    if listing.original_price and listing.original_price > listing.total_price:
        drop = (listing.original_price - listing.total_price) / listing.original_price * 100
        if drop >= 15:
            price_pts += 5
            reasons.append(f"baisse de {drop:.0f} % sur le prix initial du vendeur")

    seller_pts, seller_why = _seller_points(listing)
    desc_pts, desc_why = _description_points(listing, text)
    fresh_pts, fresh_why = _freshness_points(listing)

    n_photos = len(listing.photos)
    if n_photos >= 5:
        photo_pts, photo_why = 8, ["photos nombreuses"]
    elif n_photos >= 3:
        photo_pts, photo_why = 6, ["plusieurs photos"]
    elif n_photos >= 1:
        photo_pts, photo_why = 3, []
    else:
        photo_pts, photo_why = 0, []
        flags.append("aucune photo")

    reasons += photo_why + seller_why + desc_why + fresh_why
    total = price_pts + seller_pts + desc_pts + fresh_pts + photo_pts

    # Un verrouillage disqualifie ; chaque autre signal d'alerte coute cher.
    if any(f.startswith("matériel verrouillé") for f in flags):
        total = min(total, 15)
    total -= 12 * len(flags)

    listing.score = max(0, min(100, int(round(total))))
    listing.reasons = reasons
    listing.red_flags = flags
    return listing
