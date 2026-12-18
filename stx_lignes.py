#!/usr/bin/env python3
"""
Extrait uniquement les lignes de référence (lignes A=B droites et contours) des tâches
Outback STX / CLAAS S7 et les enregistre en KML.

Usage :
  python3 stx_lignes.py FICHIER.Log [FICHIER.tem ...]
      -> un fichier NOM_lignes.kml à côté de chaque tâche
  python3 stx_lignes.py -o lignes.kml S3jobs/*.Log S3jobs/*.tem
      -> un seul KML, avec un dossier par tâche

Si le .Log et le .tem d'une même tâche sont donnés, la tâche n'est prise qu'une fois.
"""
import argparse, os, sys
from xml.sax.saxutils import escape
from stx_decode import decode

STYLES = """<Style id="droite"><LineStyle><color>ffff0000</color><width>3</width></LineStyle></Style>
<Style id="contour"><LineStyle><color>ff00ffff</color><width>3</width></LineStyle></Style>"""

def coords(pts):
    return " ".join(f"{lon:.9f},{lat:.9f},0" for lon, lat in pts)

def task_folder(path, o):
    task = os.path.splitext(os.path.basename(path))[0]
    note = o["notes"].get("note") or ""
    date = o["notes"].get("creation") or ""
    title = " - ".join(x for x in (task, note, date) if x)
    k = [f"<Folder><name>{escape(title)}</name>"]
    n = 0
    for name, pts in o["lines"].items():
        if len(pts) >= 2:
            k.append(f'<Placemark><name>{escape(name)}</name><styleUrl>#droite</styleUrl>'
                     f'<LineString><tessellate>1</tessellate><coordinates>{coords(pts)}</coordinates></LineString></Placemark>')
            n += 1
    for name, pts in o["contours"].items():
        if len(pts) >= 2:
            k.append(f'<Placemark><name>{escape(name)}</name><styleUrl>#contour</styleUrl>'
                     f'<LineString><tessellate>1</tessellate><coordinates>{coords(pts)}</coordinates></LineString></Placemark>')
            n += 1
    k.append("</Folder>")
    return "\n".join(k), n

def kml(name, body):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            f"<name>{escape(name)}</name>\n{STYLES}\n{body}\n</Document></kml>\n")

def main():
    ap = argparse.ArgumentParser(description="Exporte les lignes A=B des tâches STX en KML.")
    ap.add_argument("fichiers", nargs="+", help="fichiers .Log ou .tem")
    ap.add_argument("-o", "--sortie", help="regrouper toutes les tâches dans ce seul fichier KML")
    a = ap.parse_args()

    seen, folders, total = set(), [], 0
    for path in a.fichiers:
        task = os.path.splitext(os.path.basename(path))[0]
        if task in seen:
            continue
        seen.add(task)
        try:
            o = decode(path)
        except (OSError, ValueError) as e:
            print(f"{path} : ignoré ({e})", file=sys.stderr)
            continue
        folder, n = task_folder(path, o)
        total += n
        print(f"{path} : {n} ligne(s)")
        if a.sortie:
            folders.append(folder)
        elif n:
            out = os.path.splitext(path)[0] + "_lignes.kml"
            open(out, "w", encoding="utf-8").write(kml(task, folder))
            print(f"  -> {out}")
    if a.sortie:
        open(a.sortie, "w", encoding="utf-8").write(kml("Lignes de référence STX", "\n".join(folders)))
        print(f"{total} ligne(s) -> {a.sortie}")

if __name__ == "__main__":
    main()
