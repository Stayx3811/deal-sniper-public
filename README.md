# deal-sniper

[![Tests](https://github.com/Stayx3811/deal-sniper-public/actions/workflows/tests.yml/badge.svg)](https://github.com/Stayx3811/deal-sniper-public/actions/workflows/tests.yml)

Surveille les annonces de matériel informatique sur Vinted, eBay et Leboncoin, compare chaque prix à celui du même modèle, et donne une note sur 100. Les meilleures annonces arrivent sur Discord, sur le téléphone ou par mail.

Fonctionne sous Linux, macOS et Windows.

![Tableau de bord avec une annonce notée 83 sur 100](docs/tableau.webp)

## Essayer en deux minutes

Il faut [Python 3.11](https://www.python.org/downloads/) ou plus récent. La démonstration n'a besoin d'aucun compte et ne lit rien sur Internet : ses annonces sont inventées, mais notées par le vrai programme.

```sh
git clone https://github.com/Stayx3811/deal-sniper-public.git
cd deal-sniper-public
```

| Système | Démonstration | Usage réel |
|---|---|---|
| Linux | `./lancer.sh --demo` | `./lancer.sh` |
| macOS | `./lancer.sh --demo` | `./lancer.sh`, ou double-clic sur `lancer.command` |
| Windows | `lancer.bat --demo` | `lancer.bat`, ou double-clic dessus |

La page s'ouvre sur `http://127.0.0.1:8765/`. Ctrl+C dans le terminal arrête tout.

Au premier lancement, le script crée un dossier `.venv`, y installe trois paquets Python (`httpx`, `PyYAML`, `python-dotenv`) et prépare `config.yaml` et `.env`. Rien n'est installé ailleurs : supprimer le dossier suffit à tout désinstaller.

## Utiliser le tableau de bord

- « Un passage » lit les annonces une fois, « Surveiller » recommence toutes les 90 secondes
- chaque annonce affiche sa note, son prix frais compris, l'écart avec le prix habituel et le détail du calcul
- l'étoile garde une annonce, l'œil barré la masque ; les autres sont oubliées après 72 heures
- la colonne de droite sert à ajouter ou couper une recherche et à régler les seuils d'alerte ; un changement compte dès le passage suivant
- « Tester » envoie une fausse annonce sur chaque canal d'alerte configuré

Le premier passage n'envoie aucune alerte : tout y est nouveau, y compris des annonces en ligne depuis des semaines.

## Ce qui marche sans compte, et le reste

| Site | Ce qu'il faut | Comment |
|---|---|---|
| Vinted | rien | recherche publique du site, avec un jeton anonyme |
| eBay | une clé gratuite sur [developer.ebay.com](https://developer.ebay.com) | API officielle, 5 000 appels par jour |
| Leboncoin | une boîte mail qui reçoit les alertes de vos recherches | lecture des mails en IMAP, car le site refuse les programmes |

Les accès se rangent dans `.env`, à partir de `.env.example`. Ce fichier est ignoré par Git et le tableau de bord n'affiche jamais son contenu.

| Alerte | Seuil de départ | À remplir dans `.env` |
|---|---|---|
| Discord | 55 | `DISCORD_WEBHOOK_LOCAL`, `DISCORD_WEBHOOK_FRANCE`, ou un seul des deux |
| Téléphone | 70 | `NTFY_TOPIC`, avec l'application gratuite [ntfy](https://ntfy.sh) |
| Mail | 85 | `SMTP_HOST`, `SMTP_USER`, `SMTP_PASS`, `MAIL_TO` |

Le salon « local » reçoit les annonces proches de chez vous, selon la zone écrite dans `config.yaml` (`geo`). Vinted ne donne pas la ville du vendeur : ses annonces vont toutes dans le salon France.

### Leboncoin

1. Sur Leboncoin, enregistrez une recherche et activez l'alerte par mail.
2. Remplissez les trois lignes `LBC_IMAP_*` de `.env`. Avec Gmail, il faut un mot de passe d'application.
3. Passez `leboncoin.enabled` à `true` dans `config.yaml`.
4. Vérifiez ce qui est lu avec `run.py --dump-lbc`. La boîte mail n'est pas modifiée.

## Calcul de la note

Une annonce très en dessous du prix habituel est aussi souvent une arnaque qu'une affaire. La note additionne donc plusieurs éléments :

| Élément | Points | Détail |
|---|---|---|
| Écart avec le prix habituel | 55 | au-delà de 60 % d'écart, la note baisse |
| Vendeur | 15 | note et nombre d'avis |
| Description | 12 | longueur et mentions utiles : facture, garantie, état de la batterie |
| Fraîcheur | 10 | maximum pour une annonce de moins de 5 minutes |
| Photos | 8 | aucune photo déclenche un avertissement |

Chaque avertissement retire 12 points. Un appareil verrouillé (iCloud, mot de passe oublié) ne dépasse jamais 15.

Le prix habituel est la médiane des annonces du même modèle vues pendant 60 jours, dès qu'il y en a cinq. Avant cela, le programme prend les prix de départ écrits dans `config.yaml`. Une annonce n'entre pas dans la médiane qui sert à la juger.

Pour comparer ce qui est comparable, chaque titre est ramené à un modèle précis :

```console
$ python run.py --key "MacBook Pro 14 M1 Pro 512 Go"
apple|macbook-pro|m1pro|14in|512go
```

## Sans tableau de bord

`run.py` fait le même travail dans un terminal, par exemple sur un serveur. Lancez `lancer` une première fois pour créer `.venv`, puis :

```sh
.venv/bin/python run.py                    # surveillance continue
.venv/bin/python run.py --once --dry-run   # un passage, sans rien envoyer
.venv/bin/python run.py --test-notify      # teste les canaux d'alerte
.venv/bin/python run.py --test-ebay        # teste la clé eBay, étape par étape
```

Sous Windows, remplacez `.venv/bin/python` par `.venv\Scripts\python`.

Pour un démarrage automatique : `services/deal-sniper.service` sous Linux, `services/deal-sniper.plist` sous macOS, avec le mode d'emploi en tête de fichier. Sous Windows, dans le dossier du projet :

```bat
schtasks /Create /TN deal-sniper /SC ONLOGON /TR "\"%CD%\lancer.bat\" --auto --sans-navigateur"
```

## Limites

- la recherche de Vinted n'est pas une API officielle : elle peut changer sans prévenir. Le programme s'arrête dès que le site répond « trop de requêtes » et reprend au passage suivant. Gardez un usage personnel et modéré, dans le respect des conditions de chaque site
- pour ne pas surcharger Vinted, seules les 12 annonces les plus intéressantes de chaque passage sont ouvertes en détail (`enrich_max`)
- les modèles reconnus sont surtout du matériel informatique et des consoles ; un titre trop vague n'a pas de prix habituel
- la note aide à trier, elle ne remplace pas la lecture de l'annonce

## Sécurité

La page n'est ouverte qu'à votre ordinateur. Le serveur refuse les requêtes qui viennent d'un autre site, et chaque action demande un jeton tiré au sort au démarrage. L'option `--hote` permet de l'ouvrir au réseau local, sans mot de passe : ne le faites que sur un réseau de confiance.

## Télécharger sans Git

Le `.zip` de la [dernière version](https://github.com/Stayx3811/deal-sniper-public/releases/latest) contient tout le projet. Il a été analysé par VirusTotal, sans aucune détection : [voir le rapport](https://www.virustotal.com/gui/file/f065e33d659eec9900ea71fddad4b75559a65a5a253098aaddcda6452ab2f373).

Le système peut quand même demander une confirmation, car les lanceurs ne sont pas signés :

- Windows : « Informations complémentaires », puis « Exécuter quand même »
- macOS : ouvrir le Terminal dans le dossier et taper `./lancer.sh`

## Développement

```sh
.venv/bin/python -m unittest discover -s tests
```

Les tests couvrent la reconnaissance des modèles sur 84 titres d'annonces, la note, les réglages et le serveur. GitHub les rejoue sous Linux, macOS et Windows avec Python 3.11 et 3.13, puis démarre le vrai lanceur de chaque système.

```text
sniper/bot.py         un passage : lire, noter, alerter
sniper/normalize.py   du titre au modèle précis
sniper/scoring.py     la note
sniper/sources/       Vinted, eBay, Leboncoin
sniper/tableau.py     le tableau de bord
web/                  la page
```

## Licence

Code sous licence [MIT](LICENSE). Polices sous licence OFL et icônes Lucide sous licence ISC, voir `web/licences/`.
