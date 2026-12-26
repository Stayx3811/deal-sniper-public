"""Source eBay, via l'API Browse officielle.

Contrairement a Vinted et Leboncoin, eBay fournit une API publique,
documentee et gratuite. C'est la seule des trois sources qui ne risque pas
de casser du jour au lendemain.

Compte developpeur : https://developer.ebay.com -> Application Keysets.
Quota par defaut : environ 5 000 appels par jour. A un appel par recherche
et par cycle, 8 recherches toutes les 90 s font 7 680 appels : le quota
saute en milieu de journee. D'ou `ebay_poll_seconds` dans config.yaml.
"""
from __future__ import annotations

import base64
import html
import logging
import re
import time
from datetime import datetime
from urllib.parse import quote

import httpx

from ..models import Listing

log = logging.getLogger(__name__)

OAUTH_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_URL = "https://api.ebay.com/buy/browse/v1/item/"
SCOPE = "https://api.ebay.com/oauth/api_scope"

# Le filtre `conditions` n'accepte que NEW, USED et UNSPECIFIED. Les valeurs
# CERTIFIED_REFURBISHED / SELLER_REFURBISHED n'existent que dans les reponses,
# pas dans les filtres : il faut passer par les identifiants numeriques.
#   2000-2030 reconditionne (certifie, excellent, tres bon, bon)
#   2500 reconditionne vendeur, 3000 occasion, 4000-6000 occasion tres bon/bon/correct
USED_CONDITION_IDS = "2000|2010|2020|2030|2500|3000|4000|5000|6000"


class EbayAuthError(RuntimeError):
    """Identifiants refuses par eBay : inutile de reessayer a chaque recherche."""


def _ebay_error(r: httpx.Response) -> str:
    """Message d'erreur lisible extrait de la reponse eBay."""
    try:
        payload = r.json()
    except ValueError:
        return r.text[:200]
    if errors := payload.get("errors"):
        e = errors[0]
        return f"{e.get('errorId', '?')} {e.get('message', '')}".strip()
    if desc := payload.get("error_description") or payload.get("error"):
        return str(desc)
    return r.text[:200]


class EbaySource:
    name = "ebay"

    def __init__(self, client_id: str, client_secret: str, marketplace: str = "EBAY_FR",
                 postal_code: str = "75001"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.postal_code = postal_code
        self.client = httpx.Client(timeout=20.0)
        self._token: str | None = None
        self._expires_at: float = 0.0
        # Dernier etat connu, lu par --test-ebay et par le journal du cycle.
        self.last_status: str = "jamais interroge"

    def close(self) -> None:
        self.client.close()

    def _access_token(self) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token

        basic = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode()
        ).decode()
        r = self.client.post(
            OAUTH_URL,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials", "scope": SCOPE},
        )
        if r.status_code != 200:
            # 401 invalid_client : cle Sandbox au lieu de Production, cle mal
            # copiee, ou keyset Production encore desactive par eBay (tant que
            # la notification "Marketplace Account Deletion" n'est pas reglee).
            raise EbayAuthError(f"OAuth eBay HTTP {r.status_code} : {_ebay_error(r)}")
        payload = r.json()
        self._token = payload["access_token"]
        self._expires_at = time.time() + int(payload.get("expires_in", 7200))
        return self._token

    def search(
        self, query: str, *, limit: int = 50, category_ids: str = "", **extra
    ) -> list[Listing]:
        params: dict[str, str | int] = {
            "q": query,
            "limit": limit,
            "sort": "newlyListed",
            # Occasions et reconditionnes : le neuf au prix du neuf n'a pas d'interet.
            "filter": (
                "buyingOptions:{FIXED_PRICE},"
                f"conditionIds:{{{USED_CONDITION_IDS}}},"
                # Sans cela, EBAY_FR remonte des vendeurs chinois ou americains
                # qui n'expedient pas en France.
                "deliveryCountry:FR"
            ),
            **extra,
        }
        if category_ids:
            params["category_ids"] = category_ids

        try:
            token = self._access_token()
            r = self.client.get(
                SEARCH_URL,
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
                    # Le code postal sert au calcul des frais de port.
                    "X-EBAY-C-ENDUSERCTX": f"contextualLocation=country=FR,zip={self.postal_code}",
                },
            )
        except EbayAuthError as e:
            self.last_status = str(e)
            log.error("%s", e)
            return []
        except httpx.HTTPError as e:
            self.last_status = f"injoignable : {e}"
            log.warning("eBay injoignable : %s", e)
            return []

        if r.status_code == 429:
            self.last_status = "quota journalier atteint (HTTP 429)"
            log.warning("quota eBay atteint, on patiente jusqu'au prochain cycle")
            return []
        if r.status_code != 200:
            self.last_status = f"HTTP {r.status_code} : {_ebay_error(r)}"
            log.warning(
                "eBay a repondu HTTP %s pour '%s' : %s",
                r.status_code, query, _ebay_error(r),
            )
            return []

        payload = r.json()
        # Avertissements non bloquants (filtre ignore, etc.) : eBay renvoie 200
        # mais signale qu'une partie de la requete n'a pas ete comprise.
        for w in payload.get("warnings") or []:
            log.warning("eBay (avertissement) : %s", w.get("message", w))

        out = []
        for raw in payload.get("itemSummaries", []):
            try:
                out.append(self._parse(raw))
            except (KeyError, TypeError, ValueError) as e:
                log.debug("annonce eBay ignoree (%s)", e)
        self.last_status = f"OK, {len(out)} annonce(s) pour '{query}'"
        return out

    def enrich(self, listing: Listing) -> None:
        """Ajoute la description complete, absente des resultats de recherche.

        Sans elle, une annonce eBay perd jusqu'a 12 points face a une annonce
        Vinted enrichie, et passe rarement le seuil du dashboard. Un appel
        de plus au quota : on ne le paie que pour les annonces prometteuses.
        """
        r = self.client.get(
            ITEM_URL + quote(listing.source_id, safe=""),
            headers={
                "Authorization": f"Bearer {self._access_token()}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            },
        )
        if r.status_code != 200:
            log.debug("detail eBay indisponible (%s) : %s", r.status_code, _ebay_error(r))
            return
        item = r.json()
        text = item.get("description") or item.get("shortDescription") or ""
        # La description eBay est du HTML libre : on n'en garde que le texte.
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            listing.description = text[:4000]
        extra = [
            i["imageUrl"] for i in (item.get("additionalImages") or []) if i.get("imageUrl")
        ]
        for url in extra:
            if url not in listing.photos:
                listing.photos.append(url)

    def _parse(self, raw: dict) -> Listing:
        price = float(raw["price"]["value"])

        # Le port s'ajoute au prix : sans lui la comparaison serait faussee.
        fees = 0.0
        for opt in raw.get("shippingOptions") or []:
            cost = (opt.get("shippingCost") or {}).get("value")
            if cost is not None:
                fees = float(cost)
                break

        seller = raw.get("seller") or {}
        rating = None
        if (pct := seller.get("feedbackPercentage")) is not None:
            # eBay note en pourcentage de satisfaction ; on ramene sur 5.
            rating = round(float(pct) / 20, 2)

        loc = raw.get("itemLocation") or {}
        location = ", ".join(
            p for p in (loc.get("city"), loc.get("stateOrProvince")) if p
        )

        posted = None
        if ts := raw.get("itemCreationDate"):
            try:
                posted = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                posted = None

        photos = []
        if img := (raw.get("image") or {}).get("imageUrl"):
            photos.append(img)
        photos += [
            i["imageUrl"] for i in (raw.get("additionalImages") or []) if i.get("imageUrl")
        ]

        original = None
        if mp := raw.get("marketingPrice"):
            if v := (mp.get("originalPrice") or {}).get("value"):
                original = float(v)

        return Listing(
            source=self.name,
            source_id=str(raw["itemId"]),
            title=raw.get("title", ""),
            price=price,
            fees=fees,
            original_price=original,
            url=raw.get("itemWebUrl", ""),
            description=raw.get("shortDescription", ""),
            photos=photos,
            seller_name=seller.get("username", ""),
            seller_rating=rating,
            seller_reviews=seller.get("feedbackScore"),
            location=location,
            postal_code=loc.get("postalCode") or "",
            country=(loc.get("country") or "").upper(),
            condition=raw.get("condition", ""),
            posted_at=posted,
        )
