"""Le robot : un cycle interroge les sources, note les annonces et alerte.

Un cycle : interroger chaque source, écarter ce qui a déjà été vu, enregistrer
les prix, noter ce qui reste en comparant à la médiane du modèle, puis envoyer
les bonnes affaires sur les canaux configurés.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .filtres import passes_filters
from .models import Listing
from .normalize import (
    clean, is_console_listing, is_flipper_listing, is_flipper_query,
    model_key, sale_is_print, search_category, search_floor,
)
from .notify.channels import DiscordNotifier, MailNotifier, NtfyNotifier
from .scoring import score_listing
from .sources.ebay import EbaySource
from .sources.leboncoin_mail import LeboncoinMailSource
from .sources.vinted import TropDeRequetes, VintedSource
from .store import Store

log = logging.getLogger("sniper")

SOURCES = ("vinted", "ebay")


def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(
            f"Configuration absente : {path}\n"
            "Copiez config.example.yaml en config.yaml, ou lancez lancer.py."
        )
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def is_local(listing: Listing, geo: dict) -> bool:
    """Vrai si l'annonce est dans la zone choisie dans config.yaml.

    Sans localisation, on répond non : mieux vaut une annonce dans le salon
    général qu'une fausse promesse de proximité.
    """
    prefixes = tuple(str(p) for p in geo.get("postal_prefixes") or [])
    if listing.postal_code and prefixes and listing.postal_code.startswith(prefixes):
        return True
    if not listing.location:
        return False
    haystack = clean(listing.location)
    return any(clean(city) in haystack for city in geo.get("cities") or [])


def normalize_sources(value) -> list[str]:
    """Liste de sources, quel que soit le format saisi (liste, JSON ou CSV)."""
    if value is None or value == "":
        return list(SOURCES)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = value.split(",")
    if isinstance(value, str):
        value = [value]
    out = [str(v).strip().lower() for v in value if str(v).strip()]
    return out or list(SOURCES)


class Sniper:
    """Assemble les sources, la notation, les canaux et le stockage.

    tableau  : objet qui fournit les réglages et reçoit les annonces notées
               (voir local.py). Sans lui, le robot suit config.yaml seul.
    vinted   : remplace la source Vinted ; sert au mode démonstration.
    """

    def __init__(self, cfg: dict, *, dry_run: bool = False, tableau=None, vinted=None,
                 canaux: bool = True):
        self.cfg = cfg
        self.dry_run = dry_run
        self.geo = cfg.get("geo") or {}
        self.scoring_cfg = cfg.get("scoring") or {}
        self.thresholds = cfg.get("thresholds") or {}
        self.store = Store(cfg.get("db_path", "data/sniper.db"))

        vinted_cfg = cfg.get("vinted") or {}
        self.vinted = vinted or VintedSource(
            per_page=int(vinted_cfg.get("per_page", 96)),
            pages=int(vinted_cfg.get("pages", 2)),
        )
        self.ebay = self._build_ebay() if canaux else None
        self.leboncoin = self._build_leboncoin() if canaux else None
        self.discord_local = self._webhook("DISCORD_WEBHOOK_LOCAL") if canaux else None
        self.discord_france = self._webhook("DISCORD_WEBHOOK_FRANCE") if canaux else None
        self.ntfy = self._build_ntfy() if canaux else None
        self.mail = self._build_mail() if canaux else None

        self.tableau = tableau
        self.filters: dict = {}
        self._next_prune = 0.0
        # eBay a son propre rythme : son quota (5 000 appels par jour) ne tient
        # pas un cycle de 90 s sur plusieurs recherches.
        self.ebay_period = int(cfg.get("ebay_poll_seconds", 300))
        self._ebay_last = 0.0
        # Compteurs du dernier cycle, par source.
        self.stats: dict[str, int] = {}

    # --- Dépendances optionnelles -----------------------------------------

    @staticmethod
    def _webhook(var: str) -> DiscordNotifier | None:
        url = os.getenv(var, "").strip()
        return DiscordNotifier(url) if url.startswith("https://") else None

    @staticmethod
    def _build_ntfy() -> NtfyNotifier | None:
        topic = os.getenv("NTFY_TOPIC", "").strip()
        return NtfyNotifier(topic, os.getenv("NTFY_SERVER") or "https://ntfy.sh") if topic else None

    def _build_ebay(self) -> EbaySource | None:
        cid, secret = os.getenv("EBAY_CLIENT_ID"), os.getenv("EBAY_CLIENT_SECRET")
        if not (cid and secret):
            return None
        return EbaySource(cid, secret, postal_code=str(self.geo.get("postal_code") or "75001"))

    def _build_leboncoin(self) -> LeboncoinMailSource | None:
        lbc = self.cfg.get("leboncoin") or {}
        acces = [os.getenv(f"LBC_IMAP_{n}") for n in ("HOST", "USER", "PASS")]
        if not lbc.get("enabled") or not all(acces):
            return None
        return LeboncoinMailSource(*acces, lbc.get("folder", "INBOX"))

    @staticmethod
    def _build_mail() -> MailNotifier | None:
        host, user, pwd, to = (os.getenv(n) for n in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "MAIL_TO"))
        if not all((host, user, pwd, to)):
            return None
        return MailNotifier(host, int(os.getenv("SMTP_PORT") or "587"), user, pwd, to)

    # --- Collecte ----------------------------------------------------------

    def _searches(self) -> list[dict]:
        """Recherches à effectuer : celles du tableau de bord si elles existent."""
        keywords = self.filters.get("keywords")
        if keywords is None:
            return self.cfg.get("searches") or []
        return [
            {
                "query": k["keyword"],
                "category": k.get("category", "auto"),
                "sources": normalize_sources(k.get("sources")),
                "min_price": self._floor(k),
                "max_price": k.get("budget_max") or self.filters.get("budget_max"),
            }
            for k in keywords
            if k.get("enabled", True)
        ]

    @staticmethod
    def _floor(keyword: dict) -> float:
        """Prix plancher : celui saisi (zéro compris), sinon déduit du mot-clé.

        « PS5 » cherche la console, pas les jeux qui portent son nom.
        """
        saisi = keyword.get("min_price")
        if saisi is not None and saisi != "":
            return float(saisi)
        return search_floor(keyword.get("keyword", ""))

    def collect(self) -> list[Listing]:
        found: list[Listing] = []
        self.stats = {}
        ebay_due = bool(self.ebay) and time.time() - self._ebay_last >= self.ebay_period
        if ebay_due:
            self._ebay_last = time.time()
        vinted_libre = True

        for search in self._searches():
            query = search.get("query")
            if not query:
                continue
            wanted = normalize_sources(search.get("sources", ["vinted"]))

            if "vinted" in wanted and vinted_libre:
                try:
                    found += self._count("vinted", self._bound(self.vinted.search(query), search))
                except TropDeRequetes as e:
                    vinted_libre = False
                    log.warning("%s : les autres recherches attendront le prochain cycle", e)
                except Exception as e:  # noqa: BLE001 - une source cassée ne doit pas tout arrêter
                    log.error("Vinted a échoué sur « %s » : %s", query, e)

            if "ebay" in wanted and ebay_due:
                try:
                    found += self._count("ebay", self._bound(self.ebay.search(query), search))
                except Exception as e:  # noqa: BLE001
                    log.error("eBay a échoué sur « %s » : %s", query, e)

        if self.leboncoin:
            try:
                found += self._count("leboncoin", self.leboncoin.fetch())
            except Exception as e:  # noqa: BLE001
                log.error("Leboncoin (IMAP) a échoué : %s", e)
        return found

    def _count(self, source: str, listings: list[Listing]) -> list[Listing]:
        self.stats[source] = self.stats.get(source, 0) + len(listings)
        return listings

    @staticmethod
    def _bound(listings: list[Listing], search: dict) -> list[Listing]:
        lo = float(search.get("min_price") or 0)
        hi = float(search.get("max_price") or 10**9)
        query = search.get("query", "")
        console_only = search_category(query, search.get("category", "auto")) == "console"
        flipper = is_flipper_query(query)
        matched = []
        for listing in listings:
            if not lo <= listing.total_price <= hi or sale_is_print(listing.title, tags=listing.tags):
                continue
            if console_only and not is_console_listing(listing.title, listing.total_price, query):
                continue
            if flipper and not is_flipper_listing(listing.title):
                continue
            listing.watch_flipper = listing.watch_flipper or flipper
            matched.append(listing)
        return matched

    # --- Notation ----------------------------------------------------------

    def noter(self, listings: list[Listing]) -> list[Listing]:
        """Note les annonces jamais vues, en trois temps.

        1. Tous les prix du lot entrent dans l'historique. Une annonce n'est
           jamais comparée à elle-même (voir Store.reference_price), mais elle
           l'est aux autres du lot : la note a donc un sens dès le premier
           passage, au lieu de demander plusieurs jours d'historique.
        2. Chaque annonce reçoit une première note.
        3. Seules les meilleures décotes sont ouvertes pour lire la description
           et la réputation du vendeur. Ouvrir chaque page (2 Mo chez Vinted)
           faisait répondre « trop de requêtes » dès le premier cycle.
        """
        nouvelles = []
        for listing in listings:
            if sale_is_print(listing.title, listing.description, listing.tags):
                continue
            if self.store.is_new(listing):
                listing.model_key = model_key(listing.title, listing.description, listing.total_price)
                self.store.record_price(listing)
                nouvelles.append(listing)

        for listing in nouvelles:
            score_listing(listing, self.store, self.scoring_cfg)

        plancher = float(self.scoring_cfg.get("enrich_above_discount", 5))
        candidates = [
            l for l in nouvelles
            if l.watch_flipper or (l.discount_pct is not None and l.discount_pct >= plancher)
        ]
        candidates.sort(key=lambda l: (not l.watch_flipper, -(l.discount_pct or 0)))
        ecartees = self._enrichir(candidates[: int(self.scoring_cfg.get("enrich_max", 12))])
        return [l for l in nouvelles if l.uid not in ecartees]

    def _enrichir(self, candidates: list[Listing]) -> set[str]:
        """Complète les annonces choisies. Renvoie celles à écarter après lecture."""
        ecartees: set[str] = set()
        pause = float(self.scoring_cfg.get("enrich_pause", 1.5))
        for rang, listing in enumerate(candidates):
            source = {"vinted": self.vinted, "ebay": self.ebay}.get(listing.source)
            if not source:
                continue
            if rang and pause:
                time.sleep(pause)
            try:
                source.enrich(listing)
            except TropDeRequetes as e:
                log.warning("%s : détails remis au prochain cycle", e)
                break
            except Exception as e:  # noqa: BLE001
                log.debug("détail indisponible : %s", e)
                continue
            if sale_is_print(listing.title, listing.description, listing.tags):
                ecartees.add(listing.uid)
                continue
            score_listing(listing, self.store, self.scoring_cfg)
            self.store.rename_price(listing)
        return ecartees

    # --- Alertes -----------------------------------------------------------

    def _threshold(self, channel: str) -> int:
        """Seuil du tableau de bord s'il existe, sinon celui de config.yaml."""
        cle = {"discord": "min_score", "ntfy": "min_score_push", "mail": "min_score_mail"}[channel]
        if (value := self.filters.get(cle)) is not None:
            return int(value)
        return int(self.thresholds.get(channel, {"discord": 55, "ntfy": 70, "mail": 85}[channel]))

    def route(self, listing: Listing) -> list[str]:
        """Envoie l'annonce sur les canaux que sa note justifie."""
        sent: list[str] = []
        score = listing.score
        local = is_local(listing, self.geo)

        if self.filters:
            if not self.filters.get("alerts_enabled", True):
                return sent
            keep, why = passes_filters(listing, self.filters)
            if not keep:
                log.debug("écartée par les filtres (%s) : %s", why, listing.title[:40])
                return sent

        # Sans cote, un Flipper authentique peut quand même être une nouvelle
        # annonce à examiner. La note et la cote affichées restent inchangées.
        limite = datetime.now(timezone.utc) - timedelta(hours=24)
        recent = listing.posted_at is None or listing.posted_at >= limite
        discovery = (
            listing.source == "vinted" and listing.watch_flipper and recent
            and listing.reference_price is None and listing.score >= 20
            and not listing.red_flags and is_flipper_listing(listing.title)
        )
        if discovery:
            listing.reasons.append("nouveau Flipper Zero à examiner, cote encore indisponible")

        if score >= self._threshold("discord") or discovery:
            if local and self.discord_local:
                if self.dry_run or self.discord_local.send(listing):
                    sent.append("discord/local")
            general = not local or not self.discord_local or self.geo.get("france_includes_local")
            if general and self.discord_france:
                if self.dry_run or self.discord_france.send(listing):
                    sent.append("discord/france")
        if score >= self._threshold("ntfy") and self.ntfy:
            if self.dry_run or self.ntfy.send(listing):
                sent.append("ntfy")
        if score >= self._threshold("mail") and self.mail:
            if self.dry_run or self.mail.send(listing):
                sent.append("mail")

        if sent:
            self.store.mark_alerted(listing)
        return sent

    # --- Cycle -------------------------------------------------------------

    def cycle(self) -> tuple[int, int]:
        """Un passage complet. Renvoie (annonces vues, alertes envoyées)."""
        # Les réglages sont relus à chaque cycle : un changement s'applique au
        # passage suivant, sans redémarrage.
        if self.tableau:
            if (filters := self.tableau.fetch_filters()) is not None:
                self.filters = filters
            if time.monotonic() >= self._next_prune:
                self.tableau.prune()
                self._next_prune = time.monotonic() + 3600

        premier = self.store.is_empty()
        raw = self.collect()
        # La recherche spécialisée prime si une annonce revient sur plusieurs mots-clés.
        raw.sort(key=lambda listing: not listing.watch_flipper)
        notees = self.noter(raw)

        alerted = 0
        for listing in notees:
            # Au premier passage, tout est nouveau : alerter enverrait d'un
            # coup des dizaines d'annonces parfois anciennes.
            channels = [] if premier else self.route(listing)
            if channels:
                alerted += 1
                log.info(
                    "ALERTE %s/100 | %s | %.2f EUR | %s | %s -> %s",
                    listing.score, listing.title[:90], listing.total_price,
                    listing.model_key or "sans clé", listing.source, ", ".join(channels),
                )
        if premier and notees:
            log.info("premier passage : %s annonces notées, aucune alerte envoyée", len(notees))

        if self.tableau and notees:
            self.tableau.push_offers([(l, is_local(l, self.geo)) for l in notees])
        return len(raw), alerted

    def close(self) -> None:
        for objet in (self.vinted, self.ebay, self.discord_local, self.discord_france, self.ntfy):
            if objet:
                objet.close()
        self.store.close()
