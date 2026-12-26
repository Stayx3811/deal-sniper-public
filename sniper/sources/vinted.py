"""Source Vinted.

Vinted n'a pas d'API publique documentee. Le site s'appuie sur un jeton
anonyme depose en cookie a la premiere visite du catalogue, puis envoye en
bearer sur api.vinted.fr. C'est ce que fait ce module.

Important : l'ancienne route /api/v2/catalog/items, utilisee par la plupart
des projets GitHub, renvoie 404 depuis septembre 2026. La route vivante est
api.vinted.fr/svc-catalogue/items (verifie le 17/10/2026).

Ces endpoints ne sont pas contractuels : ils peuvent changer sans preavis.
Le module journalise clairement une rupture plutot que de la masquer.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone

import httpx

from ..models import Listing
from ..normalize import is_flipper_query

log = logging.getLogger(__name__)

BASE_WEB = "https://www.vinted.fr"
BASE_API = "https://api.vinted.fr"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


# Le tokeniseur de Vinted ne coupe pas les noms colles. Mesure du 08/11/2026 :
# "psvita" rend "Mando Wii y Nunchuck" et "Rayman Origins",
# tandis que "ps vita" rend "PS vita en boite" et "PlayStation vita slim".
# On ecrit donc la forme espacee, sans toucher au mot-cle enregistre.
_ESPACEMENTS = {
    "psvita": "ps vita",
    "playstationvita": "playstation vita",
    "ps4": "ps4",          # deja compris, liste ici pour memoire
    "ps5": "ps5",
    "nintendoswitch": "nintendo switch",
    "switcholed": "switch oled",
    "switchlite": "switch lite",
    "xboxseriesx": "xbox series x",
    "xboxseriess": "xbox series s",
    "steamdeck": "steam deck",
    "macbookpro": "macbook pro",
    "macbookair": "macbook air",
}


def normalise_query(query: str) -> str:
    """Forme que Vinted comprend, a partir du mot-cle enregistre."""
    if is_flipper_query(query):
        return "flipper zero"
    return _ESPACEMENTS.get(query.strip().lower().replace(" ", ""), query)


class TropDeRequetes(RuntimeError):
    """Vinted demande de ralentir (HTTP 429)."""


class VintedSource:
    name = "vinted"

    def __init__(
        self,
        timeout: float = 20.0,
        *,
        per_page: int = 96,
        pages: int = 2,
        page_pause: float = 1.5,
    ):
        # 40 resultats sur une seule page ne montraient qu un cinquieme de ce
        # que Vinted expose : l API en rend 96 par page, et la page 2 en rend
        # autant. D ou le defaut a 96 x 2.
        self.per_page = max(1, min(96, per_page))
        self.pages = max(1, pages)
        self.page_pause = page_pause
        self.client = httpx.Client(
            http2=True,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"},
        )
        self._token: str | None = None

    def close(self) -> None:
        self.client.close()

    # --- Session ---------------------------------------------------------

    def _refresh_token(self) -> str:
        """Une visite du catalogue suffit a obtenir un jeton anonyme."""
        self.client.cookies.clear()
        r = self.client.get(f"{BASE_WEB}/catalog", headers={"Accept": "text/html"})
        r.raise_for_status()
        token = self.client.cookies.get("access_token_web")
        if not token:
            raise RuntimeError("Vinted n'a pas delivre de cookie access_token_web")
        self._token = token
        log.debug("jeton Vinted renouvele")
        return token

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        """GET authentifie, avec une seule tentative de renouvellement."""
        r = None
        for attempt in (1, 2):
            token = self._token or self._refresh_token()
            r = self.client.get(
                url,
                params=params,
                headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            )
            if r.status_code in (401, 403) and attempt == 1:
                log.info("jeton Vinted expire (HTTP %s), renouvellement", r.status_code)
                self._token = None
                continue
            break
        return r

    # --- Recherche -------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        per_page: int | None = None,
        pages: int | None = None,
        **extra,
    ) -> list[Listing]:
        """Annonces de plusieurs pages, dedupliquees.

        Une page suffisait tant que le bot n avait que des recherches larges ;
        sur un mot-cle populaire comme "ps5", les 40 premiers resultats ne
        couvrent qu une poignee de minutes de publications.
        """
        per_page = per_page or self.per_page
        pages = pages or self.pages
        cherchee = normalise_query(query)
        if cherchee != query:
            log.debug("requete Vinted reecrite : %r -> %r", query, cherchee)

        # Un appelant qui impose sa page veut cette page-la, et elle seule.
        if "page" in extra:
            return self._search_page(cherchee, per_page, int(extra.pop("page")), extra)

        vus: set[str] = set()
        out: list[Listing] = []
        for page in range(1, pages + 1):
            lot = self._search_page(cherchee, per_page, page, extra)
            for listing in lot:
                if listing.source_id not in vus:
                    vus.add(listing.source_id)
                    out.append(listing)
            # Page incomplete : il n y a plus rien derriere, inutile d insister.
            if len(lot) < per_page:
                break
            if page < pages:
                time.sleep(self.page_pause)
        return out

    def _search_page(
        self, query: str, per_page: int, page: int, extra: dict
    ) -> list[Listing]:
        params = {
            "page": page,
            "per_page": per_page,
            "order": "newest_first",
            "search_text": query,
            **extra,
        }
        r = self._get(f"{BASE_API}/svc-catalogue/items", params)
        if r.status_code == 404:
            log.error(
                "svc-catalogue/items renvoie 404 : Vinted a probablement change "
                "de route. Le connecteur Vinted doit etre mis a jour."
            )
            return []
        if r.status_code == 429:
            raise TropDeRequetes("Vinted demande de ralentir")
        if r.status_code != 200:
            log.warning("Vinted a repondu HTTP %s pour '%s'", r.status_code, query)
            return []

        try:
            items = r.json().get("items", [])
        except json.JSONDecodeError:
            log.warning("reponse Vinted illisible pour '%s'", query)
            return []

        out = []
        for raw in items:
            try:
                out.append(self._parse(raw))
            except (KeyError, TypeError, ValueError) as e:
                log.debug("annonce Vinted ignoree (%s)", e)
        return out

    def _parse(self, raw: dict) -> Listing:
        raw_price = raw["price"]
        price = float(raw_price["amount"] if isinstance(raw_price, dict) else raw_price)
        total = raw.get("total_item_price")
        total = total.get("amount") if isinstance(total, dict) else total
        fee = raw.get("service_fee")
        fees = float((fee.get("amount") if isinstance(fee, dict) else fee) or 0)
        if total:
            fees = round(float(total) - price, 2)
        posted_at = None
        timestamp = raw.get("created_at_ts") or raw.get("created_at")
        if timestamp:
            try:
                posted_at = (datetime.fromtimestamp(float(timestamp), timezone.utc)
                             if str(timestamp).isdigit()
                             else datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")))
                if posted_at.tzinfo is None:
                    posted_at = posted_at.replace(tzinfo=timezone.utc)
            except (ValueError, OSError, OverflowError):
                pass

        photos = [p["url"] for p in (raw.get("photos") or []) if p.get("url")]
        if not photos and (p := (raw.get("photo") or {}).get("url")):
            photos = [p]

        box = raw.get("item_box") or {}
        url = raw.get("url", "")
        return Listing(
            source=self.name,
            source_id=str(raw["id"]),
            title=raw.get("title") or box.get("first_line", ""),
            price=price,
            description=str(raw.get("description") or ""),
            posted_at=posted_at,
            tags=" ".join(tag if isinstance(tag, str) else str(tag.get("name") or "")
                          for tag in (raw.get("tags") or []) if isinstance(tag, (str, dict))),
            fees=max(0.0, fees),
            url=url if url.startswith("http") else f"{BASE_WEB}{url}",
            photos=photos,
            seller_name=(raw.get("user") or {}).get("login", ""),
            condition=box.get("second_line", ""),
        )

    # --- Enrichissement --------------------------------------------------

    _RE_REPUTATION = re.compile(r'\\?"feedback_reputation\\?":\s*([0-9.]+)')
    _RE_FEEDBACK_N = re.compile(r'\\?"feedback_count\\?":\s*(\d+)')
    _RE_JSONLD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)

    def enrich(self, listing: Listing) -> Listing:
        """Ajoute description et reputation vendeur depuis la page de l'annonce.

        Le listing du catalogue ne porte ni l'un ni l'autre. La page fait
        environ 2 Mo : a reserver aux annonces deja jugees interessantes.
        """
        try:
            r = self.client.get(listing.url, headers={"Accept": "text/html"})
            if r.status_code == 429:
                raise TropDeRequetes("Vinted demande de ralentir")
            if r.status_code != 200:
                return listing
            html = r.text
        except httpx.HTTPError as e:
            log.debug("enrichissement Vinted impossible : %s", e)
            return listing

        if m := self._RE_REPUTATION.search(html):
            # Vinted exprime la reputation sur 0..1 ; on la ramene sur 5.
            listing.seller_rating = round(min(1.0, float(m.group(1))) * 5, 2)
        if m := self._RE_FEEDBACK_N.search(html):
            listing.seller_reviews = int(m.group(1))

        if m := self._RE_JSONLD.search(html):
            try:
                data = json.loads(m.group(1))
                listing.description = data.get("description") or listing.description
                img = data.get("image")
                if img and img not in listing.photos:
                    listing.photos.insert(0, img)
            except json.JSONDecodeError:
                pass
        return listing
