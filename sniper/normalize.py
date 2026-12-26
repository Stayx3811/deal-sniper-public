"""Extrait une cle de modele depuis un titre d'annonce.

Comparer des prix n'a de sens qu'entre annonces du meme produit. Cette cle
regroupe "MacBook Pro 14 M1 Pro 512Go" et "macbook pro 14' m1pro 512 go"
sous le meme identifiant, pour calculer une mediane de reference credible.
"""
from __future__ import annotations

import re
import unicodedata

_BRANDS = {
    "apple": ["apple", "macbook", "imac", "ipad", "iphone", "airpods", "mac mini", "magic keyboard"],
    "dell": ["dell", "alienware", "xps", "latitude", "precision"],
    "lenovo": ["lenovo", "thinkpad", "ideapad", "legion"],
    "hp": ["hp ", "elitebook", "probook", "omen", "pavilion", "spectre"],
    "asus": ["asus", "zenbook", "vivobook", "rog ", "tuf "],
    "acer": ["acer", "predator", "nitro", "swift"],
    "msi": ["msi", "katana", "stealth"],
    "microsoft": ["surface", "xbox"],
    "nintendo": ["nintendo", "joy-con", "joycon", "switch oled", "switch lite", "switch 2"],
    "amazon": ["amazon", "fire tv", "fire stick", "firestick", "echo dot", "kindle"],
    "samsung": ["samsung", "galaxy book", "odyssey"],
    "nvidia": ["rtx", "gtx", "geforce", "quadro"],
    "amd": ["radeon", "ryzen", "threadripper", "rx 6", "rx 7"],
    "intel": ["intel", "core i3", "core i5", "core i7", "core i9"],
    "sony": ["sony", "playstation", "ps5", "ps4", "psvita", "ps vita", "wh-1000"],
    "logitech": ["logitech", "logitec", "mx master", "mx keys"],
    "corsair": ["corsair"],
    "razer": ["razer", "blackwidow", "deathadder"],
    "synology": ["synology", "diskstation"],
    "raspberry": ["raspberry", "rpi"],
    "steam": ["steam deck"],
    "flipper-devices": ["flipper zero", "flipperzero", "flipper-zero"],
}

# Un "switch" peut etre une console ou un commutateur reseau : sans ce garde-fou,
# un switch Cisco 24 ports a 40 EUR fausserait la cote de la Switch OLED.
_NETWORK = (
    r"\b(ports?|gigabit|ethernet|poe|cisco|tp-link|tplink|netgear|ubiquiti|unifi"
    r"|aruba|rj45|manageable|managed|kvm|d-link|zyxel|mikrotik)\b"
)

# "switch" designe aussi un commodo ou un interrupteur : un "Indicator Wiper
# Stalk Switch" de Nissan n'est pas une console. On ecarte ce vocabulaire
# automobile et electrique.
_AUTO = (
    r"\b(wiper|stalk|indicator|essuie-?glace|clignotant|commodo|comodo"
    r"|interrupteur|voiture|auto|car|window|leve-?vitre|phare|lumiere|mural)\b"
)

# Ni reseau ni auto : exclusion combinee appliquee aux familles "switch".
_SWITCH_EXCLUDE = rf"(?:{_NETWORK}|{_AUTO})"

# Pour accepter un "switch" comme console, on exige un contexte console
# (a defaut d'un titre qui commence par "switch", gere dans model_key).
_SWITCH_CONTEXT = r"\b(nintendo|console|joy-?con|oled|lite|portable|dock)\b"

# Familles reconnues, du plus specifique au plus general.
# (motif, famille[, valeur par defaut du 3e segment[, motif qui exclut[, contexte exige]]])
# La valeur par defaut garantit trois segments : en dessous, store.py refuse
# de calculer une mediane (MIN_KEY_SEGMENTS), et la famille resterait sans cote.
# Le 5e element, s'il est present, impose un contexte : la famille n'est
# retenue que si ce motif apparait dans le texte (ou, pour "switch", si le
# titre commence par "switch" -- voir model_key).
_FAMILIES = [
    # Consoles et petits appareils (mots-cles du dashboard).
    # "switch"/"switch 2" exigent un contexte console et refusent le
    # vocabulaire reseau et auto (commodo, essuie-glace...).
    (r"switch\s*2\b(?!\s*(?:manettes?|jeux|joy))", "switch-2", "std", _SWITCH_EXCLUDE, _SWITCH_CONTEXT),
    (r"switch\s*(oled|lite)", "switch", "", _SWITCH_EXCLUDE),
    (r"\bswitch\b", "switch", "std", _SWITCH_EXCLUDE, _SWITCH_CONTEXT),
    (r"(?:\bps\s*vita|\bpsvita|playstation\s*vita)\s*(slim|oled|1000|2000)?", "ps-vita", "nc"),
    (r"\bflipper[\s-]*zero\b", "flipper-zero", "std"),
    (r"raspberry\s*pi\s*(zero|400|500|[2-5])?|\brpi\s*([2-5])\b", "raspberry-pi", "nc"),
    (r"fire\s*(?:tv\s*)?stick\s*(4k\s*max|4k|lite)?", "fire-tv-stick", "hd"),
    (r"xbox\s*(series\s*[xs]|one\s*[xs]?|360)?", "xbox", "nc"),
    # Le nombre colle a la famille est la taille d'ecran, avec ou sans unite.
    (r"macbook\s*pro\s*(1[1-7])?", "macbook-pro"),
    (r"macbook\s*air\s*(1[1-7])?", "macbook-air"),
    (r"\bmacbook\b\s*(1[1-7])?", "macbook"),
    (r"mac\s*mini", "mac-mini"),
    (r"\bimac\b", "imac"),
    (r"mac\s*studio", "mac-studio"),
    (r"ipad\s*pro", "ipad-pro"),
    (r"ipad\s*air", "ipad-air"),
    (r"ipad\s*mini", "ipad-mini"),
    (r"\bipad\b", "ipad"),
    (r"iphone\s*se", "iphone-se"),
    (r"iphone\s*(\d{1,2})\s*(pro\s*max|pro|plus|mini)?", "iphone"),
    (r"airpods\s*(pro|max)?", "airpods"),
    (r"thinkpad\s*([xtpl]\d*)", "thinkpad"),
    # Gammes PC portables : sans elles, un XPS ou un EliteBook n'est pas comparable.
    (r"\bxps\s*(1[3-7])?", "xps"),
    (r"\blatitude\s*(\d{4})?", "latitude"),
    (r"\bprecision\s*(\d{4})?", "precision"),
    (r"\balienware\b", "alienware"),
    (r"elitebook\s*(\d{3,4})?", "elitebook"),
    (r"probook\s*(\d{3,4})?", "probook"),
    (r"\bspectre\b", "spectre"),
    (r"\bomen\b", "omen"),
    (r"\bpavilion\b", "pavilion"),
    (r"zenbook\s*(\d{2})?", "zenbook"),
    (r"vivobook\s*(\d{2})?", "vivobook"),
    (r"\brog\s*(zephyrus|strix|flow)?", "rog"),
    (r"\btuf\b", "tuf"),
    (r"\blegion\s*(\d)?", "legion"),
    (r"ideapad\s*(\d)?", "ideapad"),
    (r"\bpredator\b", "predator"),
    (r"\bnitro\s*(\d)?", "nitro"),
    (r"galaxy\s*book\s*(\d)?", "galaxy-book"),
    (r"steam\s*deck", "steam-deck"),
    (r"\b(rtx|gtx)\s*(\d{3,4})\s*(ti|super)?", "gpu"),
    (r"\brx\s*(\d{3,4})\s*(xt)?", "gpu"),
    (r"\bryzen\s*([3579])\b", "cpu-ryzen"),
    (r"\bcore\s*i([3579])\b", "cpu-intel"),
    (r"\bps([45])\b|playstation\s*([45])", "playstation"),
    (r"surface\s*(pro|laptop|go)?", "surface"),
    (r"\bnas\b|diskstation", "nas"),
]

# Ces familles n'ont qu'un fabricant : on le fixe, pour que "Console Switch"
# et "Nintendo Switch" tombent sous la meme cle.
_FAMILY_BRAND = {
    "switch": "nintendo", "switch-2": "nintendo", "ps-vita": "sony",
    "raspberry-pi": "raspberry", "fire-tv-stick": "amazon", "xbox": "microsoft",
    # Sans ces deux-la, un titre qui cite une autre marque en passant
    # ("PS5 + volant Logitech") produisait la cle logitech|playstation|5,
    # qui n'avait jamais assez d'echantillons pour une mediane.
    "playstation": "sony", "steam-deck": "steam",
}
# Numeros de modele qui designent une variante connue (et que la detection
# d'annee prendrait sinon pour 2000).
_VARIANTS = {"ps-vita": {"1000": "oled", "2000": "slim"}}

# Puces Apple : distinguent radicalement la valeur d'un meme chassis.
_CHIPS = r"\b(m[1-5])\s*(pro|max|ultra)?\b"
_STORAGE = r"\b(\d{2,4})\s*(go|gb|to|tb)\b"
# L'unite est obligatoire : sans elle, "16Go" ou "iPhone 13" passent pour des pouces.
_SCREEN = r"\b(11|12|13|13\.6|14|15|15\.3|16|17|24|27)\s*(?:pouces|pouce|\"|''|'|in)\b"
_GEN = r"\b(20\d{2})\b"


# Accessoires vendus sous le nom du produit : une coque "MacBook Pro" a 15 EUR
# ecraserait la mediane des vrais MacBook Pro. On refuse de leur donner une cle.
_ACCESSORIES = [
    "coque", "housse", "sacoche", "etui", "pochette", "sleeve", "protection",
    "boite vide", "boite seule", "empty box", "box only", "scatola", "emballage", "carton", "packaging",
    "chargeur seul", "cable", "adaptateur", "sticker", "autocollant",
    "clavier seul", "support", "stand", "dock", "film protecteur",
    "verre trempe", "pieces detachees", "nappe", "connecteur",
    # Pieces detachees nommees : une carte mere de MacBook a 80 EUR etait
    # comparee a la cote d'un MacBook entier et passait pour une aubaine.
    "carte mere", "carte-mere", "motherboard", "topcase", "top case",
    "trackpad", "charniere", "dissipateur", "ventilateur", "haut-parleur",
    "batterie seule", "ecran seul", "dalle", "vitre", "chassis seul",
    # Consoles : une manette ou une carte memoire seule n'est pas la console.
    "manette", "joy-con", "joycon", "telecommande", "amiibo", "cartouche",
    "carte memoire", "memory card", "carte sd",
]
# Un jeu seul ("Jeu Switch Mario Kart") porte le nom de la console : on
# l'ecarte quand le titre commence par lui.
_GAME_FIRST = re.compile(r"^(jeu|jeux|lot de jeux|game|games)\b")


# ---------------------------------------------------------------------------
# Nature de l'objet sur un ecosysteme de console
#
# Un jeu, une console et une manette portent le meme nom de plateforme :
# "PS5", "Switch", "Xbox Series X". Les ranger sous une seule cle rendait la
# mediane absurde, parce que les jeux sont l'immense majorite des annonces :
# la cote de sony|playstation|5 etait donc celle d'un jeu (~20 EUR). Un jeu a
# 11 EUR paraissait alors 45 % sous le marche et declenchait une alerte, et
# une vraie PS5 a 400 EUR paraissait chere et n'en declenchait aucune. Le meme
# defaut envoyait ce qu'on ne veut pas et cachait ce qu'on cherche.
#
# La nature est placee juste APRES la famille, jamais en fin de cle :
# store.reference_price elargit la comparaison en retirant les derniers
# segments, et une nature en queue se serait fait absorber au premier palier,
# remelangeant consoles et jeux.
_CONSOLE_FAMILIES = {"playstation", "xbox", "switch", "switch-2", "ps-vita"}

# Le materiel se nomme. Ce mot ne figure que sur une annonce de console, et
# il tranche meme quand le titre dit aussi "jeux" ("console de jeux video").
_CONSOLE_WORDS = re.compile(r"\b(console|consolle|consola|konsole)\b")

# Un jeu se declare lui aussi. Vinted est paneuropeen : le titre peut etre en
# francais, en anglais, en italien, en espagnol ou en allemand.
_GAME_WORDS = re.compile(
    r"\b(jeux?|gioco|giochi|videogioco|videogiochi|game|games|gaming"
    r"|spiel|spiele|juego|juegos|cartouche)\b"
)

# Prix plancher du materiel, frais compris. C'est le seul signal toujours
# disponible, et il ne se trompe jamais dans ce sens : une PS5 a 15 EUR
# n'existe pas. Sous le plancher, une annonce qui porte le nom d'une console
# vend forcement autre chose -- un jeu, un cable, une coque.
# Du plus precis au plus general : "playstation|5" avant "playstation".
_HARDWARE_FLOOR = {
    "playstation|5": 170.0,
    "playstation|4": 55.0,
    "playstation": 55.0,
    "switch-2": 220.0,
    "switch|oled": 110.0,
    "switch|lite": 55.0,
    "switch": 75.0,
    "xbox|seriesx": 170.0,
    "xbox|seriess": 95.0,
    "xbox|one": 40.0,
    "xbox": 40.0,
    "ps-vita": 40.0,
    # Hors console, le plancher ne separe pas un jeu d une machine : il
    # ecarte les accessoires et les pieces vendus sous le nom du produit.
    # Ces valeurs sont celles des min_price de config.yaml, pour que les
    # mots-cles du dashboard soient filtres comme les recherches locales.
    "macbook-pro": 150.0,
    "macbook-air": 150.0,
    "macbook": 120.0,
    "imac": 150.0,
    "mac-mini": 100.0,
    "ipad-pro": 100.0,
    "ipad-air": 80.0,
    "ipad": 60.0,
    "thinkpad": 80.0,
    "xps": 100.0,
    "elitebook": 80.0,
    "latitude": 80.0,
    "surface": 80.0,
    "steam-deck": 150.0,
    "gpu": 80.0,
    "raspberry-pi": 15.0,
    "fire-tv-stick": 10.0,
    "flipper-zero": 55.0,
}


def hardware_floor(family: str, extra: str = "") -> float:
    """Prix sous lequel l'annonce ne peut pas etre la console elle-meme."""
    for key in (f"{family}|{extra}" if extra else "", family):
        if key and (floor := _HARDWARE_FLOOR.get(key)) is not None:
            return floor
    return 0.0


# Marqueurs que seul le materiel porte : une capacite de stockage, ou le nom
# d une revision de chassis. "edition" et "pack" en sont volontairement
# absents : "Iron Harvest Complete Edition PS5" est un jeu.
_CONSOLE_MARQUEURS = re.compile(
    r"\b(slim|oled|lite|digital|chassis|fat|phat|pro)\b"
    r"|\b\d{3,4}\s*(?:go|gb)\b"
    r"|\b[1-2]\s*(?:to|tb)\b"
)

# Vocabulaire qui ne distingue rien : marques, familles, couleurs, etat,
# accessoires joints. Une annonce dont le titre ne contient QUE ces mots ne
# nomme que l appareil -- et une annonce qui ne nomme que l appareil vend
# l appareil. Un jeu, lui, porte toujours un titre propre ("Distrust",
# "Super Mario 3D All-Stars"), qui subsiste apres ce retrait.
_MOTS_NEUTRES = {
    # marques et familles
    "nintendo", "sony", "microsoft", "playstation", "vita", "psvita", "switch",
    "xbox", "series", "one", "steam", "deck", "portable",
    # revisions et etats de chassis
    "slim", "oled", "lite", "digital", "digitale", "standard", "edition",
    "pro", "fat", "phat", "chassis", "console", "consola", "consolle", "konsole",
    # couleurs
    "noir", "noire", "blanc", "blanche", "bleu", "bleue", "rouge", "gris",
    "grise", "turquoise", "neon", "corail", "jaune", "vert", "verte", "rose",
    "violet", "orange", "blue", "red", "white", "black", "grey", "gray",
    "azul", "negro", "blanco", "nero", "bianco", "weiss", "schwarz",
    # etat et commerce
    "etat", "bon", "bonne", "tres", "parfait", "parfaite", "impeccable",
    "comme", "neuf", "neuve", "occasion", "complet", "complete", "boite",
    "origine", "originale", "facture", "garantie", "testee", "teste", "servi",
    "peu", "jamais", "avec", "sans", "plus", "inclus", "incluse", "offert",
    "offerte", "fourni", "fournie", "lot", "pack", "ensemble",
    # accessoires joints, qui ne changent pas la nature de l objet vendu
    "manette", "manettes", "controller", "controllers", "dualsense",
    "dualshock", "joycon", "chargeur", "cable", "cables", "dock", "station",
    "housse", "sacoche", "carte", "memoire",
}


def _nomme_seulement_l_appareil(titre: str) -> bool:
    """Vrai si le titre ne contient aucun mot distinctif hors de l appareil."""
    return not [
        m for m in re.findall(r"[a-z]{3,}", titre) if m not in _MOTS_NEUTRES
    ]


def console_nature(titre: str, family: str, extra: str, price: float | None) -> str:
    """"console", "game" ou "nc", pour une famille de console.

    Le test porte sur le TITRE seul. La description dirait "vendue avec trois
    jeux" sur une vraie console, et le mot suffirait a la declasser.

    L ordre compte, du signal le plus sur au moins sur :
      1. le mot "console" est explicite et l emporte sur tout ;
      2. un mot de jeu, a defaut, suffit a conclure ;
      3. sous le prix plancher, l annonce ne peut pas etre la console ;
      4. une capacite ou une revision de chassis ne figure que sur du materiel ;
      5. un titre qui ne nomme que l appareil vend l appareil ;
      6. sinon c est un titre propre dans la bande de prix des jeux chers --
         "Distrust Ps4" a 74 EUR, "Super Mario 3D All-Stars" a 110 EUR, qui
         passaient tous deux pour des consoles quand seul le prix tranchait.

    Sans prix connu on ne devine pas : "nc" isole l annonce dans sa propre
    cote plutot que de la comparer a tort.
    """
    if _GAME_FIRST.match(titre) or re.search(r"\b(?:compatible avec|pour|for) (?:la |the )?console\b", titre):
        return "game"
    if _CONSOLE_WORDS.search(titre):
        return "console"
    if _GAME_WORDS.search(titre):
        return "game"
    if price is None:
        return "nc"
    if price < hardware_floor(family, extra):
        return "game"
    if _CONSOLE_MARQUEURS.search(titre):
        return "console"
    return "console" if _nomme_seulement_l_appareil(titre) else "game"


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def clean(text: str) -> str:
    text = _strip_accents(text.lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.'\"\s-]", " ", text)).strip()


# Un accessoire annonce comme cadeau ("avec housse offerte") ne change pas
# la nature de l'objet vendu ; seul l'accessoire en tant que sujet compte.
_GIFT_BEFORE = re.compile(
    r"\b(avec|inclus|inclue|offert[e]?|fourni[e]?|et|plus)\s*(\d+\s*)?$"
)
_GIFT_AFTER = re.compile(r"^\s*(inclus[e]?|offert[e]?|fourni[e]?|en cadeau|gratuit)")


# La recherche se fait sur des mots entiers, jamais sur des sous-chaines.
# Sans les limites de mot, "etat impeccable" contenait "cable" et "format
# standard" contenait "stand" : l'annonce etait prise pour un accessoire,
# perdait sa cle modele, donc tout score de prix -- et ne pouvait plus
# declencher d'alerte. Sur Vinted, "impeccable" figure dans un titre sur dix.
_ACCESSORY_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in _ACCESSORIES) + r")\b"
)


def _is_accessory(title: str) -> bool:
    """Vrai si un accessoire est le sujet de l'annonce, pas un cadeau joint."""
    if _GAME_FIRST.match(title):
        return True
    for m in _ACCESSORY_RE.finditer(title):
        offered = _GIFT_BEFORE.search(title[: m.start()]) or _GIFT_AFTER.match(
            title[m.end() :]
        )
        if not offered:
            return True
    return False


# Les mots isolés sont déterminants dans les titres et les tags. Dans une
# description, « voir photo » peut simplement renvoyer aux images du vendeur.
_PHOTO_TERMS = r"photos?|impressions?|posters?|images?|pictures?|fond[s]? d[ '\-]?ecrans?"
_PHOTO_TITLE = re.compile(rf"\b(?:{_PHOTO_TERMS})\b")
_PHOTO_SALE = re.compile(
    rf"\b(?:(?:vend|vends|vente de|uniquement|seulement|juste|livre avec) "
    rf"(?:un |une |des |la |le |les )?(?:{_PHOTO_TERMS})|"
    rf"(?:{_PHOTO_TERMS}) (?:seul(?:e|es|s)?|uniquement|imprim(?:e|ee|ees|es)|sur papier|a vendre))\b"
)


def sale_is_print(title: str, description: str = "", tags: str = "") -> bool:
    subject = clean(title)
    # Les références aux photos d'une annonce ou à un appareil photo ne
    # constituent pas une vente d'impression.
    subject = re.sub(r"\b(?:voir|cf|selon|en|sur|plus de|autres|details en) (?:les? )?photos?\b", "", subject)
    subject = re.sub(r"\bappareils? photos?\b", "appareil", subject)
    subject = re.sub(r"\bd[ '-]+(?:images?|photos?)\b", "", subject).strip()
    title_is_print = bool(
        _PHOTO_TITLE.match(subject)
        or _PHOTO_SALE.search(subject)
        or re.search(rf"\b(?:{_PHOTO_TERMS})$", subject.rstrip(" -.'\""))
    )
    return title_is_print or bool(_PHOTO_TITLE.search(clean(tags)) or _PHOTO_SALE.search(clean(description)))


def search_category(query: str, configured: str = "auto") -> str:
    if configured in {"console", "all"}:
        return configured
    title = clean(query)
    family, _, _ = detect_family(title, title.startswith("switch"))
    if not _is_accessory(title) and (_CONSOLE_WORDS.search(title) or family in _CONSOLE_FAMILIES):
        return "console"
    return "all"


def is_console_listing(title: str, price: float, query: str = "") -> bool:
    text = clean(title.replace("+", " avec "))
    if _is_accessory(text) or re.search(
        r"\b(?:sans console|console non incluse|box without console|boite pour|"
        r"controller only|boitier seul|boite d origine seule)\b", text
    ) or re.match(r"^(?:boitier|boite|controller|faceplate|case|shell)\b", text):
        return False
    family, extra, default = detect_family(text, text.startswith("switch"))
    wanted, wanted_extra, _ = detect_family(clean(query), clean(query).startswith("switch"))
    if family not in _CONSOLE_FAMILIES or (wanted and family != wanted):
        return False
    extra = extra.replace(" ", "") or default
    variant = wanted_extra.replace(" ", "")
    if wanted == "xbox" and (variant == "one" or re.search(r"\bseries$", clean(query))):
        prefix = "one" if variant == "one" else "series"
        if not extra.startswith(prefix):
            return False
    elif variant and extra != variant:
        return False
    return console_nature(text, family, extra, price) == "console"


def is_flipper_query(query: str) -> bool:
    return bool(re.fullmatch(r"flipper[\s-]*zero", clean(query)))


def is_flipper_listing(title: str) -> bool:
    text = clean(title.replace("+", " avec "))
    if not re.search(r"\bflipper[\s-]*zero\b", text) or _is_accessory(text):
        return False
    if re.search(r"\b(?:boite|carton) (?:vide|seul[e]?)\b", text):
        return False
    accessory = re.compile(r"\b(?:antenne|module|wifi board|dev board|carte sd|case|shell|etiquette|patch)\b")
    return not any(
        not (_GIFT_BEFORE.search(text[:hit.start()]) or _GIFT_AFTER.match(text[hit.end():]))
        for hit in accessory.finditer(text)
    )


def detect_brand(text: str) -> str:
    for brand, needles in _BRANDS.items():
        if any(n in text for n in needles):
            return brand
    return ""


def detect_family(text: str, switch_lead: bool = False) -> tuple[str, str, str]:
    """Famille reconnue dans un texte : (famille, qualificatif, defaut).

    Extraite de model_key pour que le plancher materiel d'un mot-cle puisse
    etre deduit du mot-cle lui-meme, sans dupliquer la table _FAMILIES.
    """
    for entry in _FAMILIES:
        pattern, name = entry[0], entry[1]
        m = re.search(pattern, text)
        if not m:
            continue
        if len(entry) > 3 and entry[3] and re.search(entry[3], text):
            continue
        if len(entry) > 4 and entry[4]:
            has_ctx = re.search(entry[4], text) or (
                name.startswith("switch") and switch_lead
            )
            if not has_ctx:
                continue
        return (
            name,
            "-".join(g.strip() for g in m.groups() if g),
            entry[2] if len(entry) > 2 else "",
        )
    return "", "", ""


def search_floor(query: str) -> float:
    """Plancher materiel deduit d'un mot-cle, 0 si la famille est inconnue.

    Chercher "PS5" veut dire chercher la console, pas les quatre cents jeux
    qui portent son nom. Plutot que d'exiger un mot-cle magique
    ("console_ps5") ou une liste noire de titres de jeux, on deduit du
    mot-cle lui-meme le prix sous lequel l'annonce ne peut pas etre la
    console. L'utilisateur peut toujours imposer son propre plancher depuis
    le dashboard, 0 compris pour tout voir.
    """
    text = clean(query)
    family, extra, default = detect_family(text, text.startswith("switch"))
    if not family:
        return 0.0
    return hardware_floor(family, re.sub(r"\s+", "", extra) or default)


def model_key(
    title: str, description: str = "", total_price: float | None = None
) -> str:
    """Cle stable identifiant le produit, ou "" si non reconnaissable.

    On refuse de deviner : sans famille identifiee, l'annonce ne sera pas
    comparee a une mediane (et donc pas scoree sur le prix).

    total_price sert uniquement a trancher console / jeu quand le titre ne le
    dit pas. Il est facultatif pour que --key reste utilisable sur un titre
    seul, mais le bot le fournit toujours.
    """
    text = clean(f"{title} {description[:200]}")

    # "Switch OLED + 2 manettes" : le "+" disparait au nettoyage, on le
    # traduit d'abord pour que la manette reste un cadeau et non le sujet.
    if _is_accessory(clean(title.replace("+", " avec "))):
        return ""

    brand = detect_brand(text)

    # "Switch Lite", "Switch + jeux" : un titre qui commence par "switch"
    # suffit a confirmer la console, meme sans autre mot de contexte.
    switch_lead = clean(title).startswith("switch")

    family, extra, default = detect_family(text, switch_lead)
    if not family:
        return ""

    extra = re.sub(r"\s+", "", extra) or default
    extra = _VARIANTS.get(family, {}).get(extra, extra)
    brand = _FAMILY_BRAND.get(family, brand)

    # Une famille qui ne capture qu'un nombre a deux chiffres capture un ecran :
    # on le reverse dans le meme jeton que _SCREEN pour ne pas scinder la cle.
    screen_size = ""
    if re.fullmatch(r"\d{2}", extra):
        screen_size, extra = extra, ""

    parts = [brand or "generic", family]
    # La nature vient avant le qualificatif : voir le commentaire de
    # _CONSOLE_FAMILIES sur le repli de store.reference_price.
    if family in _CONSOLE_FAMILIES:
        parts.append(console_nature(clean(title), family, extra, total_price))
    if extra:
        parts.append(extra)

    if chip := re.search(_CHIPS, text):
        parts.append(chip.group(1) + (chip.group(2) or ""))

    if not screen_size and (screen := re.search(_SCREEN, text)):
        screen_size = screen.group(1)
    if screen_size:
        parts.append(f"{screen_size}in")

    # Sur un Raspberry Pi, la RAM fait le prix (Pi 4 2 Go ~35 EUR, 8 Go ~65 EUR).
    if family == "raspberry-pi" and (ram := re.search(r"\b(1|2|4|8|16)\s*(?:go|gb)\b", text)):
        parts.append(f"{ram.group(1)}go")

    if st := re.search(_STORAGE, text):
        size, unit = int(st.group(1)), st.group(2)
        go = size * 1024 if unit in ("to", "tb") else size
        # Sous 64 Go c'est de la RAM, pas du stockage : on ignore.
        if go >= 64:
            parts.append(f"{go}go")

    # L'annee n'est retenue que si aucune puce n'a ete trouvee.
    if (
        family not in _FAMILY_BRAND
        and "m" not in "".join(parts[2:])
        and (gen := re.search(_GEN, text))
    ):
        parts.append(gen.group(1))

    return "|".join(parts)
