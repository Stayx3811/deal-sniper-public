"""Canaux d'alerte : Discord, ntfy (telephone) et mail.

Trois canaux, trois usages :
  - Discord : le flux de travail, avec deux salons (local / France).
  - ntfy    : la notification sur telephone, pour ne rien rater.
  - mail    : reserve aux tres bonnes affaires, pour garder une trace.
"""
from __future__ import annotations

import logging
import smtplib
import time
import unicodedata
from datetime import datetime, timezone
from email.message import EmailMessage

import httpx

from ..models import Listing

log = logging.getLogger(__name__)


def _ascii_header(s: str) -> str:
    """Les en-tetes HTTP doivent etre ASCII ; on translittere les accents."""
    nfkd = unicodedata.normalize("NFKD", s)
    return nfkd.encode("ascii", "ignore").decode("ascii")


def _age(listing: Listing) -> str | None:
    """Age de l'annonce, ou None si la source ne le communique pas.

    Vinted ne donne pas de date de publication : mieux vaut masquer le
    champ que d'afficher "inconnu" dans chaque fiche.
    """
    if not listing.posted_at:
        return None
    minutes = (datetime.now(timezone.utc) - listing.posted_at).total_seconds() / 60
    if minutes < 1:
        return "à l'instant"
    if minutes < 60:
        return f"il y a {int(minutes)} min"
    if minutes < 1440:
        return f"il y a {int(minutes / 60)} h"
    return f"il y a {int(minutes / 1440)} j"


def _seller(listing: Listing) -> str:
    """Libellé du vendeur, sans jamais afficher une note trompeuse.

    Un vendeur sans évaluation a une réputation de 0 chez Vinted. Afficher
    « 0.0/5 » laisserait croire à un mauvais vendeur alors qu'il est
    seulement nouveau : les deux cas se disent différemment.
    """
    name = listing.seller_name or "vendeur"
    reviews = listing.seller_reviews or 0

    if listing.seller_rating is None:
        return f"{name}\nnote inconnue"
    if reviews == 0:
        return f"{name}\nnouveau, aucun avis"

    full = int(round(listing.seller_rating))
    stars = "★" * full + "☆" * (5 - full)
    return f"{name}\n{stars} {listing.seller_rating}/5 ({reviews} avis)"


def summary_line(listing: Listing) -> str:
    """Une ligne lisible, utilisée par ntfy et en objet de mail."""
    bits = [f"{listing.total_price:.0f} €"]
    if listing.discount_pct and listing.discount_pct > 0:
        bits.append(f"-{listing.discount_pct:.0f}% sous le marché")
    if listing.location:
        bits.append(listing.location)
    return " · ".join(bits)


class DiscordNotifier:
    """Envoie une fiche d'annonce dans un salon, via webhook."""

    def __init__(self, webhook_url: str, timeout: float = 15.0):
        self.webhook_url = webhook_url
        self.client = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self.client.close()

    @staticmethod
    def _entete(listing: Listing) -> str:
        """La ligne qui decide : prix paye, et ce qu il vaut face au marche.

        Elle passait avant en trois champs separes (prix, mediane, decote),
        que Discord disposait en colonnes : il fallait recomposer mentalement
        l information. Une phrase se lit d un coup d oeil sur telephone.
        """
        ligne = f"## {listing.total_price:.2f} EUR"
        if listing.fees:
            ligne += f"  *({listing.price:.2f} + {listing.fees:.2f} de frais)*"

        if listing.reference_price and listing.discount_pct is not None:
            pct = listing.discount_pct
            if pct > 0:
                ligne += (
                    f"\n**{pct:.0f} % sous la cote** du modele "
                    f"(~{listing.reference_price:.0f} EUR)"
                )
            else:
                ligne += (
                    f"\n{abs(pct):.0f} % au-dessus de la cote "
                    f"(~{listing.reference_price:.0f} EUR)"
                )
        else:
            ligne += "\n*pas encore de cote fiable pour ce modele*"

        if listing.original_price and listing.original_price > listing.total_price:
            ligne += f" · prix initial ~~{listing.original_price:.0f} EUR~~"
        return ligne

    @staticmethod
    def _nature(listing: Listing) -> str:
        """Ce que le bot pense vendre, lu dans la cle modele.

        La cle porte desormais la nature en 3e segment pour les consoles.
        L afficher evite d avoir a deviner pourquoi une annonce est la.
        """
        segments = (listing.model_key or "").split("|")
        if len(segments) > 2 and segments[2] in ("console", "game", "nc"):
            libelle = {
                "console": "console",
                "game": "jeu ou accessoire",
                "nc": "nature indeterminee",
            }[segments[2]]
            return f"{segments[1].replace('-', ' ')} · {libelle}"
        return segments[1].replace("-", " ") if len(segments) > 1 else ""

    def _embed(self, listing: Listing) -> dict:
        # Vert franc au-dessus de 75, orange au-dessus de 55, gris sinon.
        color = 0x2ECC71 if listing.score >= 75 else 0xE67E22 if listing.score >= 55 else 0x95A5A6
        if listing.red_flags:
            color = 0xE74C3C

        # Trois champs en colonnes, pas huit : au-dela, Discord empile des
        # cases minuscules que personne ne lit.
        fields = [{"name": "Vendeur", "value": _seller(listing)[:1024], "inline": True}]

        etat = []
        if listing.condition:
            etat.append(listing.condition)
        if listing.location:
            lieu = listing.location
            if listing.postal_code:
                lieu += f" ({listing.postal_code})"
            etat.append(lieu)
        fields.append({
            "name": "Etat et lieu",
            "value": ("\n".join(etat) or "non precises")[:1024],
            "inline": True,
        })

        repere = []
        if age := _age(listing):
            repere.append(f"publiee {age}")
        if nature := self._nature(listing):
            repere.append(nature)
        fields.append({
            "name": "Repere",
            "value": ("\n".join(repere) or "—")[:1024],
            "inline": True,
        })

        if listing.reasons:
            fields.append({
                "name": "Pourquoi cette annonce",
                "value": "\n".join(f"• {r}" for r in listing.reasons[:5])[:1024],
                "inline": False,
            })
        if listing.red_flags:
            fields.append({
                "name": "A verifier avant d acheter",
                "value": "\n".join(f"• {f}" for f in listing.red_flags[:5])[:1024],
                "inline": False,
            })

        # La prose du vendeur passe en dernier et raccourcie : elle est utile,
        # mais elle ne doit pas s interposer entre le titre et le prix.
        desc = self._entete(listing)
        if listing.description:
            texte = " ".join(listing.description.split())
            desc += "\n\n> " + ((texte[:240] + "…") if len(texte) > 240 else texte)

        embed = {
            "title": listing.title[:250] or "(sans titre)",
            "url": listing.url,
            "description": desc[:4096],
            "color": color,
            "fields": fields[:25],
            "author": {"name": listing.source},
            "footer": {"text": f"score {listing.score}/100"},
        }
        # "image" et non "thumbnail" : Discord affiche alors la photo en grand
        # sous la fiche, au lieu d'une vignette dans le coin.
        if listing.photos:
            embed["image"] = {"url": listing.photos[0]}
            if len(listing.photos) > 1:
                embed["thumbnail"] = {"url": listing.photos[1]}
        return embed

    def send(self, listing: Listing) -> bool:
        payload = {"embeds": [self._embed(listing)]}
        for _ in range(3):
            try:
                r = self.client.post(self.webhook_url, json=payload)
            except httpx.HTTPError as e:
                log.warning("Discord injoignable : %s", e)
                return False

            if r.status_code in (200, 204):
                return True
            if r.status_code == 429:
                # Discord indique lui-meme combien de temps patienter.
                try:
                    wait = float(r.json().get("retry_after", 2))
                except ValueError:
                    wait = 2.0
                log.info("Discord limite le debit, pause de %.1fs", wait)
                time.sleep(min(wait, 30) + 0.2)
                continue
            log.warning("Discord a repondu HTTP %s : %s", r.status_code, r.text[:200])
            return False
        return False


class NtfyNotifier:
    """Notification sur telephone via ntfy.sh. Le topic fait office de secret."""

    def __init__(self, topic: str, server: str = "https://ntfy.sh", timeout: float = 15.0):
        self.url = f"{server.rstrip('/')}/{topic}"
        self.client = httpx.Client(timeout=timeout)
        # ntfy.sh limite le debit des comptes gratuits. Sans pause apres un
        # 429, le bot le heurtait a chaque alerte et saturait le journal ;
        # on se tait alors un moment plutot que d insister pour rien.
        self._muet_jusqu_a = 0.0

    def close(self) -> None:
        self.client.close()

    def send(self, listing: Listing, *, priority: str = "high") -> bool:
        headers = {
            "Title": _ascii_header(f"{listing.score}/100 - {listing.title[:80]}"),
            "Priority": priority,
            "Click": listing.url,
            "Tags": "moneybag" if listing.score >= 75 else "mag",
        }
        if listing.photos:
            headers["Attach"] = listing.photos[0]

        body = summary_line(listing)
        if listing.reasons:
            body += "\n" + "\n".join(f"- {r}" for r in listing.reasons[:3])
        if listing.red_flags:
            body += "\nA verifier : " + "; ".join(listing.red_flags[:2])

        if time.time() < self._muet_jusqu_a:
            return False

        try:
            r = self.client.post(self.url, content=body.encode("utf-8"), headers=headers)
        except httpx.HTTPError as e:
            log.warning("ntfy injoignable : %s", e)
            return False
        if r.status_code == 429:
            attente = 300.0
            self._muet_jusqu_a = time.time() + attente
            log.warning(
                "ntfy limite le debit : plus de push pendant %.0f min "
                "(quota du compte gratuit)",
                attente / 60,
            )
            return False
        if r.status_code != 200:
            log.warning("ntfy a repondu HTTP %s", r.status_code)
            return False
        self._muet_jusqu_a = 0.0
        return True


class MailNotifier:
    """Mail SMTP, reserve aux meilleures affaires."""

    def __init__(self, host: str, port: int, user: str, password: str, to: str):
        self.host, self.port = host, port
        self.user, self.password, self.to = user, password, to

    def send(self, listing: Listing) -> bool:
        msg = EmailMessage()
        msg["Subject"] = f"[{listing.score}/100] {listing.title[:80]} - {summary_line(listing)}"
        msg["From"] = self.user
        msg["To"] = self.to

        lines = [listing.title, "", f"Prix total      : {listing.total_price:.2f} EUR"]
        if listing.fees:
            lines.append(f"  dont frais    : {listing.fees:.2f} EUR")
        if listing.original_price:
            lines.append(f"Prix initial    : {listing.original_price:.2f} EUR")
        if listing.reference_price:
            lines.append(f"Prix median     : {listing.reference_price:.2f} EUR")
        if listing.discount_pct is not None:
            lines.append(f"Decote          : {listing.discount_pct:+.1f} %")
        lines += [
            f"Vendeur         : {_seller(listing)}",
            f"Localisation    : {listing.location or 'non precisee'}",
            f"Etat            : {listing.condition or 'non precise'}",
            f"Publiee         : {_age(listing)}",
            f"Source          : {listing.source}",
            "",
            listing.url,
        ]
        if listing.reasons:
            lines += ["", "Pourquoi :"] + [f"  - {r}" for r in listing.reasons]
        if listing.red_flags:
            lines += ["", "A verifier :"] + [f"  - {f}" for f in listing.red_flags]
        if listing.description:
            lines += ["", "Description :", listing.description[:1500]]

        msg.set_content("\n".join(lines))

        try:
            with smtplib.SMTP(self.host, self.port, timeout=20) as s:
                s.starttls()
                s.login(self.user, self.password)
                s.send_message(msg)
        except (smtplib.SMTPException, OSError) as e:
            log.warning("envoi du mail impossible : %s", e)
            return False
        return True
