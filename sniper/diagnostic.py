"""Vérifications à lancer à la main : canaux d'alerte, eBay, Leboncoin."""
from __future__ import annotations

import email
import imaplib
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .bot import Sniper, normalize_sources
from .models import Listing
from .sources.ebay import EbaySource
from .sources.leboncoin_mail import SENDERS, LeboncoinMailSource, _body



def annonce_test(cfg: dict) -> dict[str, bool]:
    """Envoie une annonce fictive sur chaque canal configuré.

    Renvoie {canal: envoyé}. Vide si rien n'est configuré dans .env.
    """
    demo = Listing(
        source="test",
        source_id="0",
        title="TEST : MacBook Pro 14 M1 Pro 512 Go",
        price=890.0,
        fees=46.55,
        original_price=1400.0,
        url="https://example.com/",
        description="Ceci est une annonce fictive, envoyée pour vérifier que le canal fonctionne.",
        seller_name="vendeur-test",
        seller_rating=4.9,
        seller_reviews=142,
        location="Paris",
        postal_code="75001",
        condition="Très bon état",
        posted_at=datetime.now(timezone.utc),
    )
    demo.model_key = "apple|macbook-pro|m1pro|14in|512go"
    demo.reference_price, demo.discount_pct, demo.score = 1250.0, 25.1, 88
    demo.reasons = ["25 % sous la référence", "vendeur 4.9/5 sur 142 avis"]

    dossier = Path(tempfile.mkdtemp())
    sniper = Sniper({**cfg, "db_path": str(dossier / "test.db")})
    try:
        canaux = {
            "Discord (salon local)": sniper.discord_local,
            "Discord (salon France)": sniper.discord_france,
            "Téléphone (ntfy)": sniper.ntfy,
            "Mail": sniper.mail,
        }
        return {nom: canal.send(demo) for nom, canal in canaux.items() if canal}
    finally:
        sniper.close()
        shutil.rmtree(dossier, ignore_errors=True)


def test_notify(cfg: dict) -> int:
    resultats = annonce_test(cfg)
    if not resultats:
        print("Aucun canal configuré : remplissez .env.")
        return 1
    for nom, ok in resultats.items():
        print(f"  {nom:24} {'envoyé' if ok else 'ÉCHEC'}")
    return 0 if all(resultats.values()) else 1


def test_ebay(cfg: dict) -> int:
    """Suit une recherche eBay étape par étape. Rien n'est envoyé ni conservé."""
    cid, secret = os.getenv("EBAY_CLIENT_ID"), os.getenv("EBAY_CLIENT_SECRET")
    print("1. Identifiants")
    if not (cid and secret):
        print("   ÉCHEC : EBAY_CLIENT_ID et EBAY_CLIENT_SECRET sont vides dans .env")
        return 1
    if "SBX" in cid.upper():
        print("   ATTENTION : clé Sandbox. Il faut le keyset Production.")

    source = EbaySource(cid, secret)
    print("2. Jeton OAuth")
    try:
        source._access_token()
        print("   OK")
    except Exception as e:  # noqa: BLE001
        print(f"   ÉCHEC : {e}")
        print("   Piste : le keyset Production reste désactivé tant que la notification")
        print("   « Marketplace Account Deletion » n'est pas réglée sur developer.ebay.com.")
        return 1

    dossier = Path(tempfile.mkdtemp())
    reelle = Path(cfg.get("db_path", "data/sniper.db"))
    if reelle.exists():
        # On reprend l'historique de prix, pour noter comme le vrai robot.
        shutil.copy(reelle, dossier / "test.db")
    sniper = Sniper({**cfg, "db_path": str(dossier / "test.db")}, dry_run=True)
    sniper.store.db.execute("DELETE FROM seen")
    recherches = [s for s in sniper._searches() if "ebay" in normalize_sources(s.get("sources"))]
    print(f"3. Recherches avec eBay : {len(recherches)}")
    total = 0
    for r in recherches[:3]:
        brutes = source.search(r["query"])
        notees = sniper.noter(Sniper._bound(brutes, r))
        total += len(brutes)
        meilleure = max((l.score for l in notees), default=0)
        print(f"   {r['query']!r:24} {source.last_status} ; {len(notees)} notées, meilleure {meilleure}/100")
    source.close()
    sniper.close()
    shutil.rmtree(dossier, ignore_errors=True)
    print("4. Verdict :", "OK" if total else "eBay ne renvoie rien, voir le statut ci-dessus")
    return 0 if total else 1


def dump_leboncoin(cfg: dict) -> int:
    """Montre ce que le programme tire des alertes Leboncoin, sans rien modifier.

    Le gabarit de ces mails change sans préavis : cet outil sert à ajuster
    l'extraction sur de vrais messages, autant de fois que nécessaire.
    """
    acces = [os.getenv(f"LBC_IMAP_{n}") for n in ("HOST", "USER", "PASS")]
    if not all(acces):
        print("Identifiants IMAP absents de .env (LBC_IMAP_HOST, USER et PASS).")
        return 1
    dossier = (cfg.get("leboncoin") or {}).get("folder", "INBOX")
    source = LeboncoinMailSource(*acces, dossier)
    try:
        conn = imaplib.IMAP4_SSL(acces[0])
        conn.login(acces[1], acces[2])
    except (imaplib.IMAP4.error, OSError) as e:
        print(f"Connexion IMAP impossible : {e}")
        return 1

    total = 0
    try:
        conn.select(dossier, readonly=True)
        uids: list[bytes] = []
        for expediteur in SENDERS:
            typ, data = conn.search(None, f'(FROM "{expediteur}")')
            if typ == "OK" and data and data[0]:
                uids += data[0].split()
        if not uids:
            # Une règle de transfert remplace l'expéditeur : on regarde alors
            # les derniers messages, et on n'affiche que ceux de Leboncoin.
            typ, data = conn.search(None, "ALL")
            uids = data[0].split()[-30:] if typ == "OK" and data and data[0] else []
        for uid in uids[-30:]:
            typ, data = conn.fetch(uid, "(BODY.PEEK[])")
            if typ != "OK" or not data or not isinstance(data[0], tuple):
                continue
            msg = email.message_from_bytes(data[0][1])
            corps = _body(msg)
            if "leboncoin" not in corps.lower():
                continue
            annonces = source.parse_email(msg)
            total += len(annonces)
            print(f"--- {str(msg.get('Subject', '(sans objet)'))[:70]} : {len(annonces)} annonce(s)")
            for l in annonces[:4]:
                print(f"      {l.price:8.2f} EUR | {l.title[:40]:40} | {l.location or 'lieu inconnu'}")
            if not annonces:
                brut = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", corps))
                print(f"      extrait : {brut[:300]}")
    finally:
        conn.logout()
    print(f"Total : {total} annonce(s). La boîte est inchangée.")
    return 0 if total else 1
