"""Réglages et annonces du tableau de bord, gardés sur cette machine.

Les réglages sont dans un fichier JSON, les annonces dans la même base SQLite
que l'historique de prix. Rien n'est envoyé ailleurs.
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import time
from pathlib import Path

from .bot import SOURCES, normalize_sources
from .models import Listing

GARDE_HEURES = 72

_SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
    uid         TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    total_price REAL NOT NULL,
    fees        REAL NOT NULL,
    reference   REAL,
    discount    REAL,
    score       INTEGER NOT NULL,
    seller      TEXT,
    rating      REAL,
    reviews     INTEGER,
    location    TEXT,
    condition   TEXT,
    photo       TEXT,
    description TEXT,
    model_key   TEXT,
    reasons     TEXT NOT NULL,
    flags       TEXT NOT NULL,
    is_local    INTEGER NOT NULL,
    posted_at   REAL,
    found_at    REAL NOT NULL,
    kept        INTEGER NOT NULL DEFAULT 0,
    hidden      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_offers_found ON offers(found_at);
"""

TRIS = {
    "score": "score DESC, found_at DESC",
    "recent": "found_at DESC, score DESC",
    "decote": "discount IS NULL, discount DESC",
    "prix": "total_price ASC",
}


class Local:
    def __init__(self, cfg: dict, dossier: Path):
        self.cfg = cfg
        self.db_path = Path(cfg.get("db_path", "data/sniper.db"))
        self.fichier = dossier / "reglages.json"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        dossier.mkdir(parents=True, exist_ok=True)
        with self._base() as db:
            db.executescript(_SCHEMA)

    def _base(self) -> "_Connexion":
        return _Connexion(self.db_path)

    # --- Réglages -----------------------------------------------------------

    def _defauts(self) -> dict:
        """Réglages de départ, repris de config.yaml."""
        seuils = self.cfg.get("thresholds") or {}
        return {
            "keywords": [
                {
                    "keyword": s["query"],
                    "sources": normalize_sources(s.get("sources", ["vinted"])),
                    "min_price": s.get("min_price"),
                    "budget_max": s.get("max_price"),
                    "enabled": True,
                }
                for s in self.cfg.get("searches") or []
                if s.get("query")
            ],
            "alerts_enabled": True,
            "min_score": int(seuils.get("discord", 55)),
            "min_score_push": int(seuils.get("ntfy", 70)),
            "min_score_mail": int(seuils.get("mail", 85)),
            "seller_min_rating": None,
            "seller_min_reviews": None,
            "exclude_non_french": False,
        }

    def fetch_filters(self) -> dict:
        try:
            return {**self._defauts(), **json.loads(self.fichier.read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            return self._defauts()

    def enregistrer(self, brut: dict) -> dict:
        """Contrôle puis enregistre des réglages. ValueError si l'un est absurde."""
        reglages = self.fetch_filters()
        if "keywords" in brut:
            reglages["keywords"] = _mots_cles(brut["keywords"])
        for cle in ("min_score", "min_score_push", "min_score_mail"):
            if cle in brut:
                reglages[cle] = int(_borne(brut[cle], 0, 100, "Le seuil"))
        if "seller_min_rating" in brut:
            v = brut["seller_min_rating"]
            reglages["seller_min_rating"] = None if v in (None, "") else _borne(v, 0, 5, "La note du vendeur")
        if "seller_min_reviews" in brut:
            v = brut["seller_min_reviews"]
            reglages["seller_min_reviews"] = None if v in (None, "") else int(_borne(v, 0, 10**6, "Le nombre d'avis"))
        for cle in ("alerts_enabled", "exclude_non_french"):
            if cle in brut:
                reglages[cle] = bool(brut[cle])

        # Écriture dans un fichier voisin puis remplacement : une coupure au
        # mauvais moment ne laisse jamais un fichier à moitié écrit.
        provisoire = self.fichier.with_suffix(".tmp")
        provisoire.write_text(json.dumps(reglages, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(provisoire, self.fichier)
        return reglages

    # --- Annonces -----------------------------------------------------------

    def push_offers(self, entries: list[tuple[Listing, bool]]) -> int:
        lignes = [
            (
                l.uid, l.source, l.title, l.url, l.total_price, l.fees, l.reference_price,
                l.discount_pct, l.score, l.seller_name, l.seller_rating, l.seller_reviews,
                l.location, l.condition, l.photos[0] if l.photos else None,
                l.description[:1200], l.model_key,
                json.dumps(l.reasons, ensure_ascii=False), json.dumps(l.red_flags, ensure_ascii=False),
                int(local), l.posted_at.timestamp() if l.posted_at else None, time.time(),
            )
            for l, local in entries
        ]
        with self._base() as db:
            db.executemany(
                "INSERT OR IGNORE INTO offers (uid, source, title, url, total_price, fees, reference,"
                " discount, score, seller, rating, reviews, location, condition, photo, description,"
                " model_key, reasons, flags, is_local, posted_at, found_at)"
                f" VALUES ({','.join('?' * 22)})",
                lignes,
            )
        return len(lignes)

    def prune(self) -> int:
        """Oublie les annonces de plus de 72 heures, sauf celles gardées."""
        with self._base() as db:
            return db.execute(
                "DELETE FROM offers WHERE kept=0 AND found_at<?", (time.time() - GARDE_HEURES * 3600,)
            ).rowcount

    def offres(self, *, tri: str = "score", source: str = "", minimum: int = 0,
               texte: str = "", gardees: bool = False, limite: int = 60) -> dict:
        clauses, valeurs = ["hidden=0", "score>=?"], [minimum]
        if source:
            clauses.append("source=?")
            valeurs.append(source)
        if gardees:
            clauses.append("kept=1")
        for mot in texte.split()[:6]:
            clauses.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
            motif = "%" + mot.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            valeurs += [motif, motif]
        ou = " AND ".join(clauses)
        with self._base() as db:
            total = db.execute(f"SELECT COUNT(*) FROM offers WHERE {ou}", valeurs).fetchone()[0]
            lignes = db.execute(
                f"SELECT * FROM offers WHERE {ou} ORDER BY {TRIS.get(tri, TRIS['score'])} LIMIT ?",
                [*valeurs, limite],
            ).fetchall()
        offres = []
        for ligne in lignes:
            o = dict(ligne)
            o["reasons"], o["flags"] = json.loads(o["reasons"]), json.loads(o["flags"])
            o["description"] = (o["description"] or "")[:420]
            offres.append(o)
        return {"total": total, "offres": offres}

    def marquer(self, uid: str, champ: str, valeur: bool) -> bool:
        if champ not in ("kept", "hidden"):
            raise ValueError("Action inconnue.")
        with self._base() as db:
            return db.execute(f"UPDATE offers SET {champ}=? WHERE uid=?", (int(valeur), uid)).rowcount == 1

    def chiffres(self) -> dict:
        jour = time.time() - 86400
        with self._base() as db:
            vues, bonnes = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(score>=?), 0) FROM offers WHERE found_at>=? AND hidden=0",
                (self.fetch_filters()["min_score"], jour),
            ).fetchone()
            gardees = db.execute("SELECT COUNT(*) FROM offers WHERE kept=1").fetchone()[0]
        return {"vues_24h": vues, "bonnes_24h": bonnes, "gardees": gardees,
                "cotes": len(self.cotes(limite=10**6))}

    def cotes(self, *, limite: int = 12) -> list[dict]:
        """Prix médian par modèle, pour ceux qui ont assez d'annonces."""
        notation = self.cfg.get("scoring") or {}
        depuis = time.time() - int(notation.get("history_days", 60)) * 86400
        prix: dict[str, list[float]] = {}
        with self._base() as db:
            existe = db.execute("SELECT 1 FROM sqlite_master WHERE name='price_history'").fetchone()
            if not existe:
                return []
            for cle, valeur in db.execute(
                "SELECT model_key, price FROM price_history WHERE ts>=?", (depuis,)
            ):
                segments = cle.split("|")
                if len(segments) >= 3:
                    prix.setdefault("|".join(segments[:3]), []).append(valeur)
        cotes = [
            {"modele": cle, "mediane": round(statistics.median(p)), "mini": round(min(p)),
             "maxi": round(max(p)), "annonces": len(p)}
            for cle, p in prix.items() if len(p) >= int(notation.get("min_samples", 5))
        ]
        return sorted(cotes, key=lambda c: -c["annonces"])[:limite]


class _Connexion:
    """Connexion courte, refermée à la sortie : sous Windows, un fichier SQLite
    resté ouvert ne peut être ni déplacé ni supprimé."""

    def __init__(self, chemin: Path):
        self.db = sqlite3.connect(chemin, timeout=15)
        self.db.row_factory = sqlite3.Row

    def __enter__(self) -> sqlite3.Connection:
        return self.db

    def __exit__(self, genre, *_) -> None:
        try:
            self.db.commit() if genre is None else self.db.rollback()
        finally:
            self.db.close()


def _borne(valeur, mini: float, maxi: float, nom: str) -> float:
    try:
        v = float(str(valeur).replace(",", "."))
    except ValueError:
        raise ValueError(f"{nom} doit être un nombre.") from None
    if not mini <= v <= maxi:
        raise ValueError(f"{nom} doit être entre {mini:g} et {maxi:g}.")
    return v


def _mots_cles(brut) -> list[dict]:
    if not isinstance(brut, list) or len(brut) > 40:
        raise ValueError("40 recherches au maximum.")
    propres, vus = [], set()
    for k in brut:
        mot = " ".join(str(k.get("keyword", "")).split())[:80]
        if len(mot) < 2:
            raise ValueError("Une recherche doit contenir au moins deux caractères.")
        if mot.lower() in vus:
            raise ValueError(f"« {mot} » est déjà dans la liste.")
        vus.add(mot.lower())
        sources = [s for s in normalize_sources(k.get("sources")) if s in SOURCES]
        if not sources:
            raise ValueError(f"Choisissez au moins une source pour « {mot} ».")
        bornes = {}
        for cle, nom in (("min_price", "Le prix minimum"), ("budget_max", "Le prix maximum")):
            v = k.get(cle)
            bornes[cle] = None if v in (None, "") else _borne(v, 0, 10**6, nom)
        if None not in bornes.values() and bornes["min_price"] > bornes["budget_max"]:
            raise ValueError(f"« {mot} » : le prix minimum dépasse le maximum.")
        propres.append({"keyword": mot, "sources": sources, **bornes, "enabled": bool(k.get("enabled", True))})
    return propres
