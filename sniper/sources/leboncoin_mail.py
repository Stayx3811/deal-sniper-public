"""Source Leboncoin, par les alertes mail officielles.

Pourquoi ce detour plutot qu'un scraping direct : Leboncoin est protege par
DataDome. Un simple GET sur l'API comme sur le site renvoie 403 avec un
captcha (verifie le 17/10/2026, des la premiere requete). Contourner cette
protection demanderait des proxys residentiels et un navigateur furtif,
c'est-a-dire payant, fragile, et contraire aux CGU du site.

Leboncoin propose pourtant exactement ce qu'on veut : les recherches
sauvegardees envoient un mail des qu'une annonce correspond. On branche donc
le bot sur cette boite mail. C'est gratuit, stable, et conforme.

Mise en place, cote Leboncoin :
  1. Faire la recherche voulue (ex. "macbook pro", Lyon, 50 km).
  2. Enregistrer la recherche, alerte "immediate" par mail.
  3. Faire pointer ces mails vers la boite configuree ici.
"""
from __future__ import annotations

import base64
import binascii
import email
import imaplib
import logging
import re
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from html import unescape

from ..models import Listing

log = logging.getLogger(__name__)

# Les alertes Leboncoin partent de plusieurs sous-domaines selon les campagnes.
SENDERS = ("leboncoin.fr", "leboncoin.com")

_RE_AD = re.compile(r"https?://(?:www\.)?leboncoin\.fr/(?:ad|vi)/[^\s\"'<>]*?(\d{8,})")

# Les mails Leboncoin ne contiennent pas toujours de lien direct : la plupart
# passent par un redirecteur Adobe Campaign. L'identifiant de l'annonce se
# retrouve alors dans le parametre e=, encode en base64 : il contient
# "p1=<identifiant>" quand le lien pointe vers une annonce, et un jeton
# chiffre quand il pointe vers autre chose (desabonnement, compte...).
_RE_TRACK = re.compile(r"https?://t\d+\.news\.leboncoin\.fr/r/\?[^\s\"'<>]+")
_RE_TRACK_E = re.compile(r"[?&]e=([A-Za-z0-9_-]+)")
_RE_P1_ID = re.compile(r"p1=(\d{8,})")
_RE_PRICE = re.compile(r"(\d[\d\s .]{1,9})\s*(?:EUR|eur|&euro;|€)")
_RE_LOCATION = re.compile(r"\b([A-Z][\w'à-ÿ-]{2,25})\s*\((\d{2}|\d{5})\)")
_RE_TAG = re.compile(r"<[^>]+>")


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (UnicodeDecodeError, LookupError, ValueError):
        return value


def _body(msg: email.message.Message) -> str:
    """Concatene les parties texte du mail, HTML compris."""
    chunks = []
    for part in msg.walk():
        if part.get_content_type() not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            chunks.append(payload.decode(charset, errors="replace"))
        except LookupError:
            chunks.append(payload.decode("utf-8", errors="replace"))
    return "\n".join(chunks)


def _to_float(raw: str) -> float | None:
    cleaned = re.sub(r"[\s .]", "", raw)
    try:
        return float(cleaned)
    except ValueError:
        return None


class _Match:
    """Position et URL d'un lien d'annonce, quelle que soit sa forme."""

    def __init__(self, position: int, url: str):
        self._position = position
        self._url = url

    def end(self) -> int:
        return self._position

    def group(self, _n: int = 0) -> str:
        return self._url


def _ad_links(raw: str) -> list[tuple[str, str, int]]:
    """Liens d'annonces du mail : (identifiant, url cliquable, position).

    Deux formes coexistent selon le gabarit : le lien direct vers l'annonce,
    et le redirecteur de campagne. Dans le second cas, l'identifiant vient du
    parametre e= decode, mais l'URL cliquable reste celle du redirecteur :
    elle fonctionne, alors qu'une URL reconstruite serait une supposition.
    """
    liens: list[tuple[str, str, int]] = []

    for m in _RE_AD.finditer(raw):
        liens.append((m.group(1), m.group(0), m.end()))

    for m in _RE_TRACK.finditer(raw):
        param = _RE_TRACK_E.search(m.group(0))
        if not param:
            continue
        jeton = param.group(1)
        try:
            decode = base64.urlsafe_b64decode(
                jeton + "=" * (-len(jeton) % 4)
            ).decode("utf-8", "replace")
        except (ValueError, binascii.Error):
            continue
        if ident := _RE_P1_ID.search(decode):
            liens.append((ident.group(1), m.group(0), m.end()))

    liens.sort(key=lambda t: t[2])
    return liens


class LeboncoinMailSource:
    name = "leboncoin"

    def __init__(self, host: str, user: str, password: str, folder: str = "INBOX"):
        self.host, self.user, self.password, self.folder = host, user, password, folder

    def fetch(self, *, limit: int = 50, mark_seen: bool = True) -> list[Listing]:
        """Lit les alertes non lues et en extrait les annonces."""
        try:
            conn = imaplib.IMAP4_SSL(self.host)
            conn.login(self.user, self.password)
        except (imaplib.IMAP4.error, OSError) as e:
            log.error("connexion IMAP impossible (%s) : %s", self.host, e)
            return []

        listings: list[Listing] = []
        try:
            conn.select(self.folder)
            uids: list[bytes] = []
            for sender in SENDERS:
                typ, data = conn.search(None, f'(UNSEEN FROM "{sender}")')
                if typ == "OK" and data and data[0]:
                    uids += data[0].split()

            # Repli : une regle de messagerie qui "transfere" (au lieu de
            # "rediriger") remplace l'expediteur par celui de la boite. La
            # recherche par expediteur ne trouve alors rien. On examine donc
            # les autres messages non lus et on garde ceux qui portent un
            # lien d'annonce : c'est le seul critere qui survit au transfert.
            if not uids:
                typ, data = conn.search(None, "(UNSEEN)")
                if typ == "OK" and data and data[0]:
                    uids = data[0].split()
                    if uids:
                        log.debug(
                            "aucun message non lu venant de Leboncoin : examen "
                            "de %s message(s) non lu(s) a la recherche de liens",
                            len(uids),
                        )

            for uid in uids[-limit:]:
                # BODY.PEEK[] et non RFC822 : un FETCH RFC822 sur une boite
                # ouverte en ecriture pose le drapeau \Seen tout seul, y
                # compris sur les messages qu'on decide d'ignorer ensuite.
                typ, data = conn.fetch(uid, "(BODY.PEEK[])")
                if typ != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                msg = email.message_from_bytes(data[0][1])
                extraites = self.parse_email(msg)
                if not extraites:
                    # Message sans annonce : on le laisse non lu, il ne nous
                    # concerne pas (courrier personnel transfere par erreur).
                    continue
                listings += extraites
                if mark_seen:
                    conn.store(uid, "+FLAGS", "\\Seen")
        except imaplib.IMAP4.error as e:
            log.error("erreur IMAP : %s", e)
        finally:
            try:
                conn.close()
                conn.logout()
            except imaplib.IMAP4.error:
                pass

        log.info("%s annonce(s) extraite(s) des alertes Leboncoin", len(listings))
        return listings

    def parse_email(self, msg: email.message.Message) -> list[Listing]:
        """Extrait les annonces d'un mail d'alerte.

        Le gabarit des mails Leboncoin change regulierement. L'extraction
        reste volontairement tolerante : on part des liens d'annonce, seul
        element reellement stable, puis on cherche prix et lieu autour.
        """
        raw = _body(msg)
        if not raw:
            return []

        posted = None
        if date_hdr := msg.get("Date"):
            try:
                posted = parsedate_to_datetime(date_hdr)
            except (TypeError, ValueError):
                posted = None

        subject = _decode(msg.get("Subject"))
        out: list[Listing] = []
        seen_ids: set[str] = set()

        for ad_id, url, position in _ad_links(raw):
            if ad_id in seen_ids:
                continue
            seen_ids.add(ad_id)
            m = _Match(position, url)

            # Fenetre de texte apres le lien : titre, prix et lieu y figurent.
            # On demarre apres l'URL pour qu'elle ne se retrouve pas dans le titre.
            window = unescape(_RE_TAG.sub(" ", raw[m.end(): m.end() + 1500]))
            window = re.sub(r"\s+", " ", window).lstrip("\"'> ")

            price = None
            if pm := _RE_PRICE.search(window):
                price = _to_float(pm.group(1))
            if price is None:
                log.debug("annonce LBC %s ignoree : prix introuvable", ad_id)
                continue

            location = ""
            postal = ""
            if lm := _RE_LOCATION.search(window):
                location, postal = lm.group(1), lm.group(2)

            # Le titre precede le prix : on coupe la pour un libelle propre.
            title = window[: pm.start()].strip(" -|·") if pm else window[:90]
            title = title[:90].strip() or subject

            out.append(
                Listing(
                    source=self.name,
                    source_id=ad_id,
                    title=title,
                    price=price,
                    url=m.group(0),
                    location=location,
                    postal_code=postal,
                    posted_at=posted,
                )
            )
        # On n'alerte que si le message venait bien de Leboncoin : depuis le
        # repli sur tous les messages non lus, cette methode voit aussi du
        # courrier ordinaire, dont l'absence d'annonce est normale.
        if not out and "leboncoin" in raw.lower():
            log.warning(
                "aucune annonce extraite d'un mail Leboncoin : le gabarit a "
                "peut-etre change (sujet : %s)", subject[:60]
            )
        return out
