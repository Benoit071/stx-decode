#!/usr/bin/env python3
"""
Crée un modèle de tâche Outback STX / CLAAS S7 (.tem) à partir des lignes d'un fichier KML ou KMZ.

Usage :
  python3 stx_tem.py lignes.kml --modele 25101702.tem [-o 26121890.tem] [--parcelle "st martin"]

  --modele  un .tem ou .Log exporté par VOTRE console : ses réglages (outil, sections, en-tête)
            sont recopiés tels quels. Seules les lignes A=B sont remplacées.
  -o        nom du fichier à créer. Par défaut AAMMJJ90.tem (date du jour, numéro 90).
  --parcelle, --operation, --culture : textes de la tâche (24 caractères au plus).
            Ceux du modèle ne sont pas recopiés.

Lignes du KML (seuls les LineString sont lus, les polygones et points sont ignorés) :
  - une ligne de 2 points devient une ligne A=B droite (premier point = A, second = B) ;
  - une ligne de 3 points ou plus, ou dont le nom contient "contour", devient un contour,
    redécoupé tous les 1 m comme ceux de la console ;
  - avec --droites, toute ligne devient une droite entre son premier et son dernier point.
Les lignes sont renommées comme le fait la console : "A=B 1", "A=B 2"..., "A=B Contour 1"...

ATTENTION : fichier créé par rétro-ingénierie. Sauvegardez vos tâches avant de l'importer.
"""
import argparse, io, math, os, struct, sys, zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from stx_decode import records, decode

HEADER_TYPES = {201, 202, 203, 204, 205, 206, 207, 120, 125, 38}
SETTINGS_TYPES = {34, 36}
CONTOUR_STEP = 1.0      # m, espacement des points de contour de la console
FIELD_LEN = 25          # champs texte du type 202 : 24 caractères + zéro final
NOTE_FIELDS = {"parcelle": 64, "operation": 139, "culture": 164}

# ---------- écriture des enregistrements ----------

def rec(rtype, payload):
    """Construit un enregistrement A5 | longueur | type | contrôle | données."""
    body = bytearray([0xA5, 4 + len(payload), rtype, 0]) + payload
    if body[1] != len(body) or len(body) > 255:
        raise ValueError("enregistrement trop long")
    x = 0
    for i, b in enumerate(body):
        if i != 3:
            x ^= b
    body[3] = x
    return bytes(body)

def with_checksum(r):
    r = bytearray(r)
    x = 0
    for i, b in enumerate(r):
        if i != 3:
            x ^= b
    r[3] = x
    return bytes(r)

def stamp(dt):
    """Horodatage STX sur 5 octets (inverse de stx_decode.when)."""
    dt = dt.astimezone(timezone.utc)
    y = dt.year - 1993
    b = ((y & 15) << 4) | dt.month
    v = ((y >> 4) << 29) | (dt.day << 24) | (dt.hour << 19) | (dt.minute << 13) | (dt.second << 7) \
        | (dt.microsecond // 10000)
    return bytes([b]) + struct.pack("<I", v)

def straight_record(point_id, lat, lon, alt, name):
    n = name.encode("latin-1") + b"\0"
    return rec(61, bytes([point_id]) + struct.pack("<ddf", lat, lon, alt) + bytes([len(n)]) + n)

def contour_records(cid, pts, alt, name):
    out = []
    for i, (lon, lat) in enumerate(pts):
        if i == 0:
            n = name.encode("latin-1") + b"\0"
            payload = bytes([cid, 150]) + struct.pack("<ddf", lat, lon, alt) + bytes([len(n)]) + n
            payload += bytes(246 - len(payload))          # premier point : 250 octets comme la console
        else:
            flag = 152 if i == len(pts) - 1 else 151
            payload = bytes([cid, flag]) + struct.pack("<ddf", lat, lon, alt) + b"\x01\x00"
        out.append(rec(62, payload))
    return out

# ---------- lecture du KML ----------

def read_kml(path):
    data = open(path, "rb").read()
    if path.lower().endswith(".kmz") or data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
            data = z.read(name)
    root = ET.fromstring(data)
    lines = []
    for pm in root.iter():
        if not pm.tag.endswith("Placemark"):
            continue
        title = next((e.text for e in pm if e.tag.endswith("name")), None) or "sans nom"
        for ls in pm.iter():
            if not ls.tag.endswith("LineString"):
                continue
            ce = next((e for e in ls.iter() if e.tag.endswith("coordinates")), None)
            if ce is None or not ce.text:
                continue
            pts = []
            for tok in ce.text.split():
                v = [float(x) for x in tok.split(",")]
                pts.append((v[0], v[1], v[2] if len(v) > 2 else 0.0))
            if len(pts) >= 2:
                lines.append((title.strip(), pts))
    return lines

# ---------- géométrie ----------

def projector(lat0):
    k, c = 111320.0, math.cos(math.radians(lat0))
    return (lambda lon, lat: (lon * k * c, lat * k)), (lambda x, y: (x / (k * c), y / k))

def densify(pts, fwd, back, step=CONTOUR_STEP):
    xy = [fwd(lon, lat) for lon, lat, _ in pts]
    out = [xy[0]]
    for (x1, y1), (x2, y2) in zip(xy, xy[1:]):
        L = math.hypot(x2 - x1, y2 - y1)
        n = max(1, int(round(L / step)))
        for i in range(1, n + 1):
            out.append((x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n))
    return [back(x, y) for x, y in out]

# ---------- assemblage ----------

def build(kml_path, model_path, texts=None, now=None, all_straight=False):
    now = now or datetime.now(timezone.utc)
    model = open(model_path, "rb").read()
    header, settings, alts = [], [], []
    started = False
    for t, r, ok in records(model):
        if t == 3:
            alts.append(struct.unpack_from("<f", r, 25)[0])
        if t not in HEADER_TYPES:
            started = True
        if not started and t in HEADER_TYPES:
            header.append(bytearray(r))
        elif t in SETTINGS_TYPES and not any(s[2] == t for s in settings):
            settings.append(bytes(r))
    types = [r[2] for r in header]
    if 201 not in types or 202 not in types:
        raise ValueError("le modèle ne ressemble pas à une tâche STX complète (en-tête introuvable)")
    model_alt = sorted(alts)[len(alts) // 2] if alts else 0.0

    # dates et note de la tâche
    today = now.strftime("%d-%b-%Y").encode()
    for r in header:
        if r[2] == 201:
            r[4:9] = stamp(now)
            r[9:14] = stamp(now)
        if r[2] == 202:
            r[9:24] = today.ljust(15, b"\0")
            r[24:39] = today.ljust(15, b"\0")
            r[39:214] = bytes(175)          # efface les textes du modèle (parcelle, culture...)
            for key, off in NOTE_FIELDS.items():
                val = (texts or {}).get(key)
                if val:
                    v = val.encode("latin-1", "replace")[:FIELD_LEN - 1]
                    r[off:off + FIELD_LEN] = v.ljust(FIELD_LEN, b"\0")
    header = [with_checksum(r) for r in header]

    lines = read_kml(kml_path)
    if not lines:
        raise ValueError("aucune ligne (LineString) trouvée dans le KML")
    fwd, back = projector(lines[0][1][0][1])
    body, report = [], []
    n_straight = n_contour = 0
    for title, pts in lines:
        kml_alts = [a for _, _, a in pts if a]
        alt = sum(kml_alts) / len(kml_alts) if kml_alts else model_alt
        straight = all_straight or (len(pts) == 2 and "contour" not in title.lower())
        if straight:
            n_straight += 1
            name = f"A=B {n_straight}"
            (lonA, latA, _), (lonB, latB, _) = pts[0], pts[-1]
            body.append(straight_record(5, latA, lonA, alt, name + " A"))
            body.append(straight_record(6, latB, lonB, alt, name + " B"))
            ax, ay = fwd(lonA, latA); bx, by = fwd(lonB, latB)
            report.append(f"{title} -> {name} (droite, {math.hypot(bx - ax, by - ay):.0f} m)")
        else:
            n_contour += 1
            if n_contour > 255:
                raise ValueError("trop de contours")
            name = f"A=B Contour {n_contour}"
            dense = densify(pts, fwd, back)
            body.extend(contour_records(n_contour, dense, alt, name))
            report.append(f"{title} -> {name} (contour, {len(dense)} points)")
    if n_straight > 9:
        report.append("ATTENTION : plus de 9 lignes droites ; la console n'a jamais été vue en créer autant, "
                      "les noms à 2 chiffres n'ont pas été testés.")
    return b"AS4.01\0" + b"".join(header) + b"".join(settings) + b"".join(body), report

def main():
    ap = argparse.ArgumentParser(description="Crée un modèle de tâche STX (.tem) à partir des lignes d'un KML.")
    ap.add_argument("kml", help="fichier .kml ou .kmz contenant les lignes")
    ap.add_argument("--modele", required=True, help=".tem ou .Log exporté par votre console")
    ap.add_argument("-o", "--sortie", help="fichier .tem à créer (par défaut AAMMJJ90.tem)")
    ap.add_argument("--droites", action="store_true",
                    help="traiter toutes les lignes comme des droites A=B (premier et dernier point)")
    ap.add_argument("--parcelle", help="nom de la parcelle (24 caractères au plus)")
    ap.add_argument("--operation", help="opération, ex. semis (24 caractères au plus)")
    ap.add_argument("--culture", help="culture, ex. luzerne (24 caractères au plus)")
    a = ap.parse_args()

    texts = dict(parcelle=a.parcelle, operation=a.operation, culture=a.culture)
    data, report = build(a.kml, a.modele, texts, all_straight=a.droites)
    out = a.sortie or datetime.now().strftime("%y%m%d") + "90.tem"
    if os.path.exists(out):
        sys.exit(f"{out} existe déjà : choisissez un autre nom avec -o")
    open(out, "wb").write(data)

    check = decode(out)          # relecture de contrôle
    print("\n".join(report))
    print(f"-> {out} : {len(check['lines'])} droite(s), {len(check['contours'])} contour(s), "
          f"{len(data)} octets, contrôle {'OK' if not check['skipped'] else 'ERREUR'}")
    print("Copiez-le dans le dossier S3jobs de la clé, puis Job > Setup > Import sur la console.")

if __name__ == "__main__":
    main()
