#!/usr/bin/env python3
"""
Décodeur des fichiers de tâche Outback STX / CLAAS S7 (.Log et .tem, format "AS4.01").

Usage :  python3 stx_decode.py FICHIER.Log [FICHIER.tem ...]
Produit, à côté de chaque fichier : .geojson, .kml (Google Earth) et _trace.csv

Structure (rétro-ingénierie, à partir de fichiers réels) :
  - en-tête ASCII "AS4.01\\0" (7 octets)
  - puis une suite d'enregistrements :  A5 | longueur | type | contrôle | données...
      longueur = taille totale de l'enregistrement (A5 compris)
      contrôle = XOR de tous les autres octets de l'enregistrement
  - entiers et flottants en little-endian
Types décodés :
   3  point GPS du tracteur : date, lat/lon (double), altitude, vitesse (m/s), cap (°), état
   2  point de couverture (outil) : date, lat/lon en entiers (deg*1e7 + 2,1e9)
  61  ligne A=B droite : point A ou B, lat/lon, altitude, nom
  62  ligne A=B contour : points, le premier porte le nom
  39  événement outil : octet 5 = masque des sections allumées (0 = tout coupé)
  38  sections de l'outil : nombre, largeur de chacune
 202  notes de la tâche : dates (9, 24), puis champs texte de 25 octets : parcelle (64),
      opération (139), culture (164) ; les champs 39, 89, 114, 189 sont vides dans nos fichiers
 201  réglages (non décodés en détail)
Horodatage (5 octets, little-endian) : mois(4 bits), année(7 bits, depuis 1993, en deux morceaux),
   jour(5) heure(5) minute(6) seconde(6) centièmes(7), heure GPS (UTC).
   Vérifié sur 2020, 2023, 2025, 2026.
Un fichier peut contenir un enregistrement coupé (écriture interrompue) : il est sauté.
"""
import struct, sys, math, json, csv, os
from datetime import datetime, timezone
try:
    from zoneinfo import ZoneInfo
    LOCAL = ZoneInfo("Europe/Paris")
except Exception:
    LOCAL = timezone.utc
from xml.sax.saxutils import escape

def _valid(data, i):
    if i + 3 >= len(data) or data[i] != 0xA5:
        return False
    n = data[i + 1]
    if n < 4 or i + n > len(data):
        return False
    x = 0
    for b in data[i:i + 3] + data[i + 4:i + n]:
        x ^= b
    return x == data[i + 3]

def records(data, skipped=None):
    """Lit les enregistrements. Un enregistrement abîmé (contrôle faux, écriture coupée)
    est sauté : on se recale sur le prochain enregistrement valide."""
    if data[:6] != b"AS4.01":
        raise ValueError("signature AS4.01 absente : ce n'est pas un fichier STX")
    i = 7
    while i < len(data):
        if _valid(data, i):
            n = data[i + 1]
            r = data[i:i + n]
            yield r[2], r, True
            i += n
            continue
        j = i + 1
        while j < len(data) and not _valid(data, j):
            j += 1
        if skipped is not None:
            skipped.append((i, j - i))
        i = j

def when(r, o=4):
    """Horodatage sur 5 octets : octet o = (année, 4 bits bas)<<4 | mois, puis un entier 32 bits
    année(3 bits hauts) jour(5) heure(5) minute(6) seconde(6) centièmes(7). Année = 1993 + 7 bits.
    Heure GPS = UTC."""
    b = r[o]
    v = struct.unpack_from("<I", r, o + 1)[0]
    year = 1993 + (((v >> 29) << 4) | (b >> 4))
    dt = datetime(year, b & 15, (v >> 24) & 31, (v >> 19) & 31, (v >> 13) & 63,
                  (v >> 7) & 63, (v & 127) * 10000, tzinfo=timezone.utc)
    return dt, dt.timestamp()

def cstr(b):
    return b.split(b"\0")[0].decode("latin-1")

def decode(path):
    data = open(path, "rb").read()
    out = dict(track=[], cover=[], lines={}, contours={}, events=[], notes={}, width=None, bad=0, skipped=[])
    contour_id = None
    for t, r, ok in records(data, out["skipped"]):
        if not ok:
            out["bad"] += 1
        if t == 3:
            dt, ts = when(r)
            lat, lon = struct.unpack_from("<dd", r, 9)
            alt, spd, hdg, _ = struct.unpack_from("<ffff", r, 25)
            out["track"].append(dict(t=ts, heure=dt.astimezone(LOCAL).strftime("%d/%m/%Y %H:%M:%S"),
                                     lat=lat, lon=lon, alt=alt, vitesse_kmh=spd * 3.6, cap=hdg,
                                     sections=r[42], etat=r[41]))
        elif t == 2:
            _, ts = when(r)
            a, b = struct.unpack_from("<II", r, 9)
            out["cover"].append((ts, (a - 2.1e9) / 1e7, (b - 2.1e9) / 1e7))
        elif t == 61:
            lat, lon = struct.unpack_from("<dd", r, 5)
            name = cstr(r[26:26 + r[25]])
            key = name.rsplit(" ", 1)[0]
            out["lines"].setdefault(key, []).append((lon, lat))
        elif t == 62:
            lat, lon = struct.unpack_from("<dd", r, 6)
            if len(r) > 28:
                contour_id = cstr(r[27:27 + r[26]])
            out["contours"].setdefault(contour_id or f"Contour {r[4]}", []).append((lon, lat))
        elif t == 39:
            out["events"].append("ON" if r[5] else "OFF")
        elif t == 202:
            out["notes"] = dict(creation=cstr(r[9:24]), modification=cstr(r[24:39]),
                                note=cstr(r[64:89]), operation=cstr(r[139:164]), culture=cstr(r[164:189]))
        elif t == 38:   # sections : nombre à l'octet 6, largeurs (float) tous les 12 octets à partir de 7
            n = r[6]
            w = sum(struct.unpack_from("<f", r, 7 + 12 * k)[0] for k in range(n))
            if w > 0:
                out["width"] = round(w, 3)
        elif t == 120 and not out["width"]:
            w = struct.unpack_from("<f", r, 17)[0]
            if w > 0:
                out["width"] = round(w, 3)
    return out

def local_xy(lat0):
    k = 111320.0
    c = math.cos(math.radians(lat0))
    return (lambda lon, lat: ((lon) * k * c, lat * k)), (lambda x, y: (x / (k * c), y / k))

def swaths(cover, width, gap_s=5.0, gap_m=15.0):
    """Bandes travaillées : polygones de la largeur de l'outil autour des points de couverture."""
    if not cover or not width:
        return [], 0.0
    fwd, back = local_xy(cover[0][1])
    segs, cur = [], [cover[0]]
    for p in cover[1:]:
        q = cur[-1]
        x1, y1 = fwd(q[2], q[1]); x2, y2 = fwd(p[2], p[1])
        if p[0] - q[0] > gap_s or math.hypot(x2 - x1, y2 - y1) > gap_m:
            segs.append(cur); cur = []
        cur.append(p)
    segs.append(cur)
    polys, area = [], 0.0
    for s in segs:
        if len(s) < 2:
            continue
        pts = [fwd(lon, lat) for _, lat, lon in s]
        left, right = [], []
        for i, (x, y) in enumerate(pts):
            xa, ya = pts[max(i - 1, 0)]; xb, yb = pts[min(i + 1, len(pts) - 1)]
            dx, dy = xb - xa, yb - ya
            n = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / n * width / 2, dx / n * width / 2
            left.append(back(x + nx, y + ny)); right.append(back(x - nx, y - ny))
            if i:
                area += math.hypot(x - pts[i - 1][0], y - pts[i - 1][1]) * width
        ring = left + right[::-1] + [left[0]]
        polys.append(ring)
    return polys, area

def track_parts(track, gap_s=30.0, gap_m=50.0):
    """Coupe le trajet là où la console a été éteinte ou le GPS perdu (évite les grands traits droits)."""
    if not track:
        return []
    fwd, _ = local_xy(track[0]["lat"])
    parts, cur = [], [track[0]]
    for p in track[1:]:
        q = cur[-1]
        x1, y1 = fwd(q["lon"], q["lat"]); x2, y2 = fwd(p["lon"], p["lat"])
        if p["t"] - q["t"] > gap_s and math.hypot(x2 - x1, y2 - y1) > gap_m:
            parts.append(cur); cur = []
        cur.append(p)
    parts.append(cur)
    return [[(p["lon"], p["lat"]) for p in part] for part in parts if len(part) > 1]

def write_outputs(path, o):
    root, ext = os.path.splitext(path)
    base = root + "_" + ext.lstrip(".").lower()
    polys, area = swaths(o["cover"], o["width"])
    feats = []
    if o["track"]:
        feats.append(dict(type="Feature", properties=dict(nom="Trajet du tracteur", debut=o["track"][0]["heure"],
                     fin=o["track"][-1]["heure"]),
                     geometry=dict(type="MultiLineString", coordinates=[[list(c) for c in part] for part in track_parts(o["track"])])))
    for ring in polys:
        feats.append(dict(type="Feature", properties=dict(nom="Surface travaillée", largeur_m=o["width"]),
                          geometry=dict(type="Polygon", coordinates=[[list(c) for c in ring]])))
    for name, pts in {**o["lines"], **o["contours"]}.items():
        feats.append(dict(type="Feature", properties=dict(nom=name),
                          geometry=dict(type="LineString", coordinates=[list(c) for c in pts])))
    json.dump(dict(type="FeatureCollection", features=feats), open(base + ".geojson", "w"), ensure_ascii=False)

    def coords(pts):
        return " ".join(f"{x:.9f},{y:.9f},0" for x, y in pts)
    k = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
         f"<name>{escape(os.path.basename(path))}</name>",
         '<Style id="trk"><LineStyle><color>ff00a5ff</color><width>2</width></LineStyle></Style>',
         '<Style id="cov"><LineStyle><color>00000000</color></LineStyle><PolyStyle><color>7f00b400</color></PolyStyle></Style>',
         '<Style id="ab"><LineStyle><color>ffff0000</color><width>3</width></LineStyle></Style>']
    if polys:
        k.append("<Folder><name>Surface travaillée</name>")
        for ring in polys:
            k.append(f'<Placemark><styleUrl>#cov</styleUrl><Polygon><outerBoundaryIs><LinearRing><coordinates>{coords(ring)}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>')
        k.append("</Folder>")
    if o["track"]:
        lines = "".join(f"<LineString><coordinates>{coords(part)}</coordinates></LineString>" for part in track_parts(o["track"]))
        k.append(f'<Placemark><name>Trajet du tracteur</name><styleUrl>#trk</styleUrl><MultiGeometry>{lines}</MultiGeometry></Placemark>')
    k.append("<Folder><name>Lignes A=B</name>")
    for name, pts in {**o["lines"], **o["contours"]}.items():
        k.append(f'<Placemark><name>{escape(name)}</name><styleUrl>#ab</styleUrl><LineString><coordinates>{coords(pts)}</coordinates></LineString></Placemark>')
    k.append("</Folder></Document></kml>")
    open(base + ".kml", "w", encoding="utf-8").write("\n".join(k))

    with open(base + "_trace.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["heure_locale", "latitude", "longitude", "altitude_m", "vitesse_kmh", "cap_deg", "sections"])
        for p in o["track"]:
            w.writerow([p["heure"], f'{p["lat"]:.9f}', f'{p["lon"]:.9f}', f'{p["alt"]:.2f}',
                        f'{p["vitesse_kmh"]:.1f}', f'{p["cap"]:.1f}', p["sections"]])
    return area

if __name__ == "__main__":
    for path in sys.argv[1:]:
        o = decode(path)
        area = write_outputs(path, o)
        tr = o["track"]
        print(f"{path}")
        print(f"  notes : {o['notes']}  | largeur d'outil : {o['width']} m ")
        if o["skipped"]:
            print(f"  zones abîmées sautées : {len(o['skipped'])} ({sum(n for _, n in o['skipped'])} octets)")
        if tr:
            dur = tr[-1]["t"] - tr[0]["t"]
            print(f"  trajet : {len(tr)} points, {tr[0]['heure']} -> {tr[-1]['heure']} ({dur/3600:.2f} h)")
        print(f"  couverture : {len(o['cover'])} points, ~{area/10000:.2f} ha (recouvrements inclus)")
        print(f"  lignes A=B : {list(o['lines'])}  contours : {list(o['contours'])}")
        print(f"  sections ON/OFF : {o['events'].count('ON')}/{o['events'].count('OFF')}")
