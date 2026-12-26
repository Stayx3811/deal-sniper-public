"""Console ou jeu : le partage qui decide des alertes.

Les cas ci-dessous ne sont pas inventes. Ce sont les annonces reellement
alertees par le bot le 8 novembre 2026, plus les consoles que le meme defaut empechait
d'alerter. Toute regression se verra ici avant de repartir sur Discord.

    python tests/test_console_nature.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sniper.normalize import model_key  # noqa: E402

# (titre, prix total EUR, nature attendue)
# "" attendu = aucune cle, l'annonce ne sera comparee a aucune mediane.
CAS: list[tuple[str, float, str]] = [
    # --- Jeux reellement alertes a tort (scores 60 a 78) -----------------
    ("Star Wars Battlefront 2 PlayStation 4", 11.20, "game"),
    ("Call of Duty Black Ops III PS4 - Original - Castel", 11.20, "game"),
    ("GTA V - Grand Theft Auto 5 - PS4 - FR - Bon etat", 10.10, "game"),
    ("Batman The Telltale Series - PS4 - Edition allemande", 10.10, "game"),
    ("Star wars outlaws PS5", 16.45, "game"),
    ("Videogioco PS5", 12.22, "game"),
    ("Mafia old country ps5", 17.50, "game"),
    ("Les Sims 4 + Chiens et Chats PS4 - Complet boite", 11.20, "game"),
    ("Core keeper ps5", 21.70, "game"),
    ("PS5 - Astrobot", 21.70, "game"),
    ("FF Rebirth PS5", 21.69, "game"),
    ("Syberia 3 PlayStation 4", 11.20, "game"),
    ("GTA5 Playstation 4", 11.20, "game"),
    ("2 jeux de Playstation 4", 12.25, "game"),
    # Accessoires qui portaient aussi le nom de la console.
    ("Caricatori per ps5", 13.30, "game"),
    ("Cuffie gaming pc xbox ps5", 21.70, "game"),
    # Un lot de jeux reste un lot de jeux, meme au-dessus du plancher.
    ("Lot de 10 jeux PS4", 60.00, "game"),

    # --- Consoles : ce que le bot devait alerter et n'alertait pas -------
    ("Xbox Series S 512 Go blanche + manette + cable", 189.70, "console"),
    ("nintendo switch lite", 84.39, "console"),
    ("PS5 Digital Edition 825 Go", 380.00, "console"),
    ("PlayStation 5 Slim avec lecteur de disque", 420.00, "console"),
    ("PS4 Pro 1 To", 145.00, "console"),
    ("Console PS5 complete", 399.00, "console"),
    # Le mot "console" tranche meme quand le titre dit aussi "jeux".
    ("Console de jeux video PlayStation 5", 410.00, "console"),
    ("Nintendo Switch OLED", 195.00, "console"),
    ("Xbox Series X 1 To", 280.00, "console"),
    ("PS Vita slim", 95.00, "console"),

    # --- Jeux chers : la fuite restante apres le premier correctif -------
    # Relevees le 08/11/2026 a 15:53, apres la mise en place du prix
    # plancher. Elles passaient au-dessus du plancher et le prix seul ne
    # suffisait plus a trancher : d ou les signaux 4, 5 et 6.
    ("Distrust Ps4", 74.20, "game"),
    ("Valkyrie Drive Bhikkhuni Nyuu Nyu DX pack PS Vita", 73.15, "game"),
    ("Super Mario 3D All-Stars (Nintendo Switch) - Like New", 109.90, "game"),
    ("148x Legendaere und Shiny Pokemon (Nintendo Switch)", 105.70, "game"),
    ("Ghost 1.0+Unepic Nintendo Switch", 89.85, "game"),
    # Le journal tronquait ce titre a 50 caracteres ; la forme complete
    # porte bien "Nintendo Switch", et doit donc etre classee comme jeu.
    ("Nintendo Fire Emblem Warriors Three Hopes, Nintendo Switch", 104.65, "game"),
    # Sans famille reconnue, aucune cle n est produite : l annonce ne sera
    # comparee a aucune mediane, donc elle ne peut pas alerter non plus.
    ("Nintendo Fire Emblem Warriors: Three Hopes", 104.65, ""),
    ("Iron Harvest Complete Edition PS5 - Edicion japonesa", 23.80, "game"),

    # --- Consoles de la meme rafale : elles doivent rester des consoles ---
    ("Nintendo switch", 100.45, "console"),
    ("Nintendo switch", 126.70, "console"),
    ("Nintendo switch lite blue", 84.70, "console"),
    ("Nintendo switch lite turquoise", 79.45, "console"),
    ("Nintendo Switch Console Neon Blue and Red", 116.20, "console"),
    ("Nintendo Switch 2019 3 controllers", 110.95, "console"),
    ("Nintendo Switch Lite Azul", 74.20, "console"),
    ("PlayStation 4 PS4 de 500 GB + Project CARS", 58.45, "console"),

    # --- Accessoires : aucune cle, donc aucune comparaison de prix -------
    ("Manette DualSense PS5", 35.00, ""),
    ("Housse de protection Nintendo Switch", 9.00, ""),
    ("Carte memoire PS Vita 16 Go", 25.00, ""),
    # Pieces detachees : alertees a tort le 08/11 a 15:25 (80 EUR, score 66),
    # parce qu'une carte mere etait comparee a la cote d'un MacBook entier.
    ("Carte mere MacBook 12'' 2015 EMC2746 A1534 + Cache", 80.00, ""),
    ("MacBook Pro 13 trackpad d'origine", 40.00, ""),
    ("Dalle ecran MacBook Air 13", 55.00, ""),
]


def nature(key: str) -> str:
    """Segment de nature d'une cle, ou "" si la cle est absente."""
    if not key:
        return ""
    parts = key.split("|")
    return parts[2] if len(parts) > 2 else "(aucune)"


def main() -> int:
    echecs = []
    for titre, prix, attendu in CAS:
        cle = model_key(titre, "", prix)
        obtenu = nature(cle)
        if obtenu != attendu:
            echecs.append((titre, prix, attendu, obtenu, cle))

    print(f"{len(CAS) - len(echecs)}/{len(CAS)} cas conformes")
    for titre, prix, attendu, obtenu, cle in echecs:
        print(f"  ECHEC  {titre[:52]:52} {prix:8.2f} EUR")
        print(f"         attendu {attendu!r}, obtenu {obtenu!r} (cle : {cle or 'aucune'})")

    # La separation des cotes est le but : consoles et jeux ne doivent jamais
    # partager une cle, ni apres l'elargissement de store.reference_price.
    consoles = {model_key(t, "", p) for t, p, n in CAS if n == "console"}
    jeux = {model_key(t, "", p) for t, p, n in CAS if n == "game"}
    for c in consoles:
        for j in jeux:
            prefixe = "|".join(c.split("|")[:3])
            if j.startswith(prefixe):
                print(f"  ECHEC  cote partagee : {c} et {j}")
                echecs.append(("cote partagee", 0, c, j, ""))

    return 1 if echecs else 0


if __name__ == "__main__":
    sys.exit(main())
