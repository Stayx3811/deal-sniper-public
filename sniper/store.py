"""Persistance SQLite : deduplication des annonces et historique de prix.

L'historique sert de reference : la mediane des prix deja observes pour un
meme modele est ce qui permet de dire qu'une annonce est "sous la moyenne".
"""
from __future__ import annotations

import sqlite3
import statistics
import time
from pathlib import Path
from typing import NamedTuple

from .models import Listing

# En dessous de trois segments (marque|famille|qualificatif), le regroupement
# melange un MacBook Pro 2015 et un M5 Pro : la mediane ne veut plus rien dire.
MIN_KEY_SEGMENTS = 3


class Reference(NamedTuple):
    price: float | None
    samples: int
    key: str  # cle reellement utilisee, qui peut etre moins precise que demandee

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    uid        TEXT PRIMARY KEY,
    source     TEXT NOT NULL,
    first_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS price_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    model_key  TEXT NOT NULL,
    price      REAL NOT NULL,
    source     TEXT NOT NULL,
    ts         REAL NOT NULL,
    uid        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_hist_key_ts ON price_history(model_key, ts);
CREATE TABLE IF NOT EXISTS alerts (
    uid    TEXT PRIMARY KEY,
    score  INTEGER NOT NULL,
    ts     REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=15)
        # WAL : le tableau de bord lit pendant que le robot écrit.
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        colonnes = {r[1] for r in self.db.execute("PRAGMA table_info(price_history)")}
        if "uid" not in colonnes:
            self.db.execute("ALTER TABLE price_history ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def is_empty(self) -> bool:
        """Vrai tant qu'aucune annonce n'a été vue : c'est le premier passage."""
        return self.db.execute("SELECT 1 FROM seen LIMIT 1").fetchone() is None

    def is_new(self, listing: Listing) -> bool:
        """Vrai une seule fois par annonce. Marque l'annonce au passage."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO seen(uid, source, first_seen) VALUES (?,?,?)",
            (listing.uid, listing.source, time.time()),
        )
        self.db.commit()
        return cur.rowcount == 1

    def record_price(self, listing: Listing) -> None:
        if not listing.model_key:
            return
        self.db.execute(
            "INSERT INTO price_history(model_key, price, source, ts, uid) VALUES (?,?,?,?,?)",
            (listing.model_key, listing.total_price, listing.source, time.time(), listing.uid),
        )
        self.db.commit()

    def rename_price(self, listing: Listing) -> None:
        """Reclasse un prix quand la description a précisé le modèle."""
        self.db.execute(
            "UPDATE price_history SET model_key=? WHERE uid=?",
            (listing.model_key, listing.uid),
        )
        self.db.commit()

    def _median_for(self, key: str, since: float, exclude: str = "") -> tuple[float | None, int]:
        """Mediane, et non moyenne : une annonce aberrante a 3000 EUR ne doit
        pas relever la reference et fabriquer de fausses bonnes affaires."""
        rows = self.db.execute(
            "SELECT price FROM price_history WHERE model_key=? AND ts>=? "
            "AND (uid='' OR uid<>?)",
            (key, since, exclude),
        ).fetchall()
        prices = [r[0] for r in rows]
        if not prices:
            return None, 0
        return round(statistics.median(prices), 2), len(prices)

    def reference_price(
        self, model_key: str, *, days: int = 60, min_samples: int = 5, exclude: str = ""
    ) -> Reference:
        """Mediane des prix observes, avec repli vers une cle moins precise.

        Une cle complete comme apple|macbook-pro|m1pro|14in|512go est si
        specifique qu'elle n'a presque jamais assez d'echantillons. On elargit
        donc par paliers (on retire le dernier segment) jusqu'a disposer d'un
        vrai echantillon, sans jamais descendre sous MIN_KEY_SEGMENTS.

        exclude retire une annonce du calcul : une annonce ne doit pas peser
        dans la mediane qui sert a la juger.

        La cle retenue est renvoyee pour que l'alerte dise honnetement a quel
        niveau de precision la comparaison a ete faite.
        """
        if not model_key:
            return Reference(None, 0, "")

        since = time.time() - days * 86400
        segments = model_key.split("|")
        best_samples = 0

        for depth in range(len(segments), MIN_KEY_SEGMENTS - 1, -1):
            key = "|".join(segments[:depth])
            price, n = self._median_for(key, since, exclude)
            best_samples = max(best_samples, n)
            if price is not None and n >= min_samples:
                return Reference(price, n, key)

        # Rien d'assez fourni : on le dit, plutot que d'inventer une reference.
        return Reference(None, best_samples, model_key)

    def mark_alerted(self, listing: Listing) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO alerts(uid, score, ts) VALUES (?,?,?)",
            (listing.uid, listing.score, time.time()),
        )
        self.db.commit()

    def purge(self, *, days: int = 120) -> int:
        """Evite que la base grossisse sans fin."""
        cutoff = time.time() - days * 86400
        n = self.db.execute("DELETE FROM price_history WHERE ts<?", (cutoff,)).rowcount
        n += self.db.execute("DELETE FROM seen WHERE first_seen<?", (cutoff,)).rowcount
        self.db.commit()
        self.db.execute("VACUUM")
        return n
