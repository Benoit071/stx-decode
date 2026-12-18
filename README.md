# stx-decode

Décodeur des fichiers de tâche des consoles de guidage **Outback STX** (Hemisphere / AgJunction),
vendues aussi sous le nom **CLAAS S7**.

La console exporte ses tâches sur clé USB, dans le dossier `S3jobs`, sous la forme de fichiers
`.Log` (tâche) et `.tem` (modèle de tâche). Le format n'est pas documenté par le fabricant :
il a été retrouvé par rétro-ingénierie, à partir de fichiers réels de 2020 à 2026.

Le script convertit ces fichiers en formats ouverts :

| Fichier produit | Contenu | S'ouvre avec |
|---|---|---|
| `*_log.kml` | trajet, surface travaillée, lignes A=B | Google Earth |
| `*_log.geojson` | idem | QGIS, logiciels de gestion parcellaire |
| `*_log_trace.csv` | trajet point par point (heure, position, vitesse, cap, sections) | tableur |

## Utilisation

Python 3.9 ou plus récent, sans dépendance externe.

```bash
python3 stx_decode.py S3jobs/*.Log S3jobs/*.tem
```

Les fichiers produits sont écrits à côté des fichiers d'origine. Le script affiche aussi un résumé
de chaque tâche : dates, note saisie, largeur d'outil, surface travaillée estimée, lignes A=B.

### Lignes de référence seules

`stx_lignes.py` n'exporte que les lignes A=B (droites en bleu, contours en jaune) dans un KML :

```bash
# un fichier NOM_lignes.kml par tâche
python3 stx_lignes.py S3jobs/*.Log

# toutes les tâches dans un seul KML, avec un dossier par tâche
python3 stx_lignes.py -o lignes.kml S3jobs/*.Log S3jobs/*.tem
```

Si le `.Log` et le `.tem` d'une même tâche sont donnés, la tâche n'est prise qu'une fois.
`stx_lignes.py` a besoin de `stx_decode.py` dans le même dossier.

## Le format AS4.01

### Structure générale

- En-tête : la chaîne ASCII `AS4.01` suivie d'un octet nul (7 octets).
- Puis une suite d'enregistrements, sans index ni pied de fichier :

| Octet | Contenu |
|---|---|
| 0 | `0xA5` (marqueur de début) |
| 1 | longueur totale de l'enregistrement, marqueur compris |
| 2 | type d'enregistrement |
| 3 | contrôle : XOR de tous les autres octets de l'enregistrement |
| 4… | données |

Les entiers et les flottants sont en little-endian.

### Types d'enregistrement

| Type | Taille | Contenu |
|---|---|---|
| 3 | 43 | Position du tracteur : horodatage (4), latitude et longitude en `double` (9, 17), altitude en m, vitesse en m/s et cap en degrés en `float` (25, 29, 33), état GPS (41), masque des sections allumées (42) |
| 2 | 22 | Position de l'outil, qui sert à tracer la surface travaillée : horodatage (4), latitude et longitude en `uint32` (9, 13) codées `degrés × 10⁷ + 2,1 × 10⁹` |
| 61 | 34 | Ligne A=B droite, un enregistrement par point A ou B : latitude et longitude en `double` (5, 13), altitude (21), longueur du nom (25), nom (26) |
| 62 | 28 / 250 | Ligne A=B de contour : n° de contour (4), latitude et longitude en `double` (6, 14), altitude (22). Le premier point (250 octets) porte la longueur du nom (26) et le nom (27) |
| 39 | 13 | Allumage ou coupure des sections : masque des sections allumées (5), 0 = tout coupé |
| 38 | 247 | Sections de l'outil : nombre de sections (6), largeur de chacune en `float` à partir de l'octet 7, tous les 12 octets |
| 202 | 218 | Notes de la tâche : date de création (9), date de modification (24), texte libre (64) |
| 201, 203–207, 34, 36, 120, 125, 140 | — | Réglages et état de la console, pas ou peu décodés |

Les positions entre parenthèses sont des décalages en octets depuis le début de l'enregistrement.

Le `.tem` contient les mêmes enregistrements que le `.Log`, sauf ceux de type 2 (surface travaillée).

### Horodatage

5 octets lus comme un entier little-endian de 40 bits :

| Bits | Champ |
|---|---|
| 0–3 | mois |
| 4–7 | année, 4 bits de poids faible |
| 8–14 | centièmes de seconde |
| 15–20 | seconde |
| 21–26 | minute |
| 27–31 | heure |
| 32–36 | jour |
| 37–39 | année, 3 bits de poids fort |

Année = 1993 + valeur sur 7 bits. L'heure est l'heure GPS (UTC) ; le script l'affiche en heure de
Paris. Ce codage a été vérifié sur des tâches de 2020, 2023, 2025 et 2026.

### Enregistrements abîmés

Si la console est éteinte pendant une écriture, un enregistrement peut être tronqué, souvent à la fin
du fichier ou à une limite de 4 Ko. Le script s'en aperçoit grâce à l'octet de contrôle, saute la zone
abîmée et reprend au prochain enregistrement valide.

## Limites

- La surface travaillée est une estimation : longueur parcourue par l'outil × largeur, sections
  allumées, recouvrements comptés deux fois.
- Plusieurs champs restent inconnus (une partie des réglages de l'en-tête, un angle dans les
  enregistrements de type 2). Ils n'ont pas d'effet sur les tracés.
- Testé uniquement sur des fichiers d'une seule console. Si une tâche ne se lit pas correctement,
  ouvrez une *issue* en joignant le fichier.
