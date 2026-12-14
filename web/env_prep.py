"""Moduł 9 (hałas, powietrze, atraktory): przygotowanie danych wejściowych. Deterministyczne (bez losowania).

Wynik w OUT_DIR (domyślnie web/parki/srodowisko/):
1. park_<p>.geojson: kopia sieci web/parki/park_<p>.geojson; linie "roads" dostają pola
   - noise_db: średni LDWN odcinka [dB] (suma energetyczna źródeł SMH 2022, próbki co 5 m; próbka poniżej
     progu mapy 55 dB liczona jako NOISE_FLOOR = 50 dB); pole tylko, gdy choć jedna próbka >= progu,
   - att_stop_n: liczba atraktorów (bez placów zabaw) w odległości <= 10 m od odcinka (R3, postój).
2. park_<p>_lawki_srodowisko.geojson: kopia ławek z termika/park_<p>_lawki_slonce.geojson (pola sun_* bez zmian)
   z polami noise_db (punkt; brak = poniżej progu mapy) i att_<typ> = Σ exp(−d/15 m) po atraktorach typu <typ>
   w promieniu 30 m i w polu widzenia 120° (ławka patrzy na najbliższy punkt ścieżki; R-b a).
3. air_hourly.csv: mnożnik wejść od jakości powietrza (P-a c, tylko analiza wrażliwości) wg miesiąca i godziny:
   rozkład klas PIJP stacji Wyb. Conrada-Korzeniowskiego (GIOŚ 2024–25) × mnożniki Mullana.

Użycie:
    python3 env_prep.py build ATRAKTORY.geojson PIJP.json WARSTWA=plik.geojson [...] [--out OUT_DIR]
    (WARSTWA kończy się na _LDWN; np. DROGI_LDWN="DROGOWY LDWN.geojson" TRAM_LDWN=... KOLEJ_LDWN=...
     LOTNICTWO_LDWN=... PRZEMYSL_LDWN=...; pliki w EPSG:2177 z pól DB_LO/DB_HI albo NAME "LDWN_3_55")

Typy atraktorów (wg tagów OSM, jak doktorat/profile_agentow/atraktory/lawki_a_atraktory.py):
water (natural=water, water=*, waterway=*), fountain, view (tourism=viewpoint), artwork (tourism=artwork,
historic=*, memorial=*), playground. Pozostałe (boiska, siłownie, toalety, ...) pomijane.
"""
import csv
import json
import math
import os
import sys

from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import nearest_points, transform, unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

PARKS = ["staszica", "poludniowy", "grabiszynski", "zachodni", "szczytnicki"]
HERE = os.path.dirname(os.path.abspath(__file__))
STEP = 5.0            # m, próbkowanie odcinków
NOISE_FLOOR = 50.0    # dB dla próbek poniżej progu mapy (55 dB LDWN); r(L) = 1 poniżej 50 dB, więc bez wpływu
R_ATT, FOV, D_ATT = 30.0, 120.0, 15.0
R_STOP = 10.0
TYPES = ["water", "fountain", "view", "artwork", "playground"]
TR = Transformer.from_crs(4326, 2177, always_xy=True).transform


def att_type(p):
    if p.get("tourism") == "viewpoint":
        return "view"
    if p.get("amenity") == "fountain":
        return "fountain"
    if p.get("tourism") == "artwork" or "historic" in p or "memorial" in p:
        return "artwork"
    if p.get("leisure") == "playground":
        return "playground"
    if p.get("natural") == "water" or "water" in p or "waterway" in p:
        return "water"
    return None


def band(pr):
    if "DB_LO" in pr:
        return float(pr["DB_LO"]), float(pr["DB_HI"]) - float(pr["DB_LO"])
    return float(pr["NAME"].split("_")[-1]), 5.0


def load_layer(path):
    d = json.load(open(path, encoding="utf-8"))
    crs = d.get("crs", {}).get("properties", {}).get("name", "")
    assert "2177" in crs, "%s: oczekiwano EPSG:2177, jest %r" % (path, crs)
    geoms = [shape(f["geometry"]).buffer(0) for f in d["features"]]
    bands = [band(f["properties"]) for f in d["features"]]
    tree, pg = STRtree(geoms), [prep(g) for g in geoms]

    def db(q):
        hit = [bands[i] for i in tree.query(q) if pg[i].contains(q)]
        if not hit:
            return None
        lo, sz = max(hit)          # izolinie zagnieżdżone: najwyższe pasmo
        return lo + sz / 2.0
    return db


def noise_at(q, layers):
    v = [f(q) for f in layers]
    v = [x for x in v if x is not None]
    return round(10 * math.log10(sum(10 ** (x / 10) for x in v)), 1) if v else None


def air_table(pijp, out):
    d = json.load(open(pijp, encoding="utf-8"))
    mul = d["mullan"]
    def m_of(sh):
        return sum(s * k for s, k in zip(sh, mul)) / sum(sh)
    by_month = {int(k): v for k, v in d["rozklad_godzin_6_22_wg_miesiaca"].items()}
    by_hour = {int(h): v for h, v in d["rozklad_wg_godziny"].items()}
    rows = []
    for m in range(1, 13):
        season = "IV-IX" if 4 <= m <= 9 else "X-III"
        hours = {h: m_of(by_hour[h][season]) for h in range(24)}
        s_mean = sum(hours[h] for h in range(6, 22)) / 16.0       # średnia sezonu 6–22
        target = m_of(by_month[m])                                 # miesiąc 6–22
        k = (1 - target) / (1 - s_mean) if s_mean < 1 else 1.0     # skalowanie spadku do miesiąca
        for h in range(24):
            rows.append([m, h, round(1 - (1 - hours[h]) * k, 4)])
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["month", "hour", "air_mult"])
        w.writerows(rows)


def build(att_path, pijp, layer_args, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    layers = []
    for a in layer_args:
        name, path = a.split("=", 1)
        assert name.endswith("_LDWN"), "warstwa %s: tylko LDWN (H-a a)" % name
        layers.append(load_layer(path))
        print("warstwa", name, flush=True)
    att_all = []
    for f in json.load(open(att_path, encoding="utf-8"))["features"]:
        t = att_type(f["properties"])
        if t is not None and f.get("geometry"):
            att_all.append((t, transform(TR, shape(f["geometry"]))))
    summary = {}
    for p in PARKS:
        net = json.load(open(os.path.join(HERE, "parki", "park_%s.geojson" % p), encoding="utf-8"))
        bnd = unary_union([transform(TR, shape(f["geometry"])).buffer(0) for f in net["features"]
                           if f["properties"].get("layer") == "boundary"])
        att = [(t, g) for t, g in att_all if bnd.buffer(5).contains(g.representative_point())]
        roads = [f for f in net["features"] if f["properties"].get("layer") == "roads"]
        lines = [transform(TR, shape(f["geometry"])) for f in roads]
        path_pts = []
        n_noise = n_stop = 0
        for f, ln in zip(roads, lines):
            n = max(1, int(ln.length // STEP))
            w = ln.length / n
            vals = []
            for i in range(n):
                q = ln.interpolate((i + 0.5) * w)
                vals.append(noise_at(q, layers))
            for i in range(n + 1):
                path_pts.append(ln.interpolate(i * w))
            if any(v is not None for v in vals):
                f["properties"]["noise_db"] = round(sum(NOISE_FLOOR if v is None else v for v in vals) / n, 1)
                n_noise += 1
            k = sum(1 for t, g in att if t != "playground" and ln.distance(g) <= R_STOP)
            if k:
                f["properties"]["att_stop_n"] = k
                n_stop += 1
        json.dump(net, open(os.path.join(out_dir, "park_%s.geojson" % p), "w", encoding="utf-8"), ensure_ascii=False)
        ptree = STRtree(path_pts)
        bfile = os.path.join(HERE, "parki", "termika", "park_%s_lawki_slonce.geojson" % p)
        benches = json.load(open(bfile, encoding="utf-8"))
        n_b = n_bn = n_ba = 0
        for f in benches["features"]:
            if f["geometry"]["type"] != "Point":
                continue
            n_b += 1
            b = transform(TR, shape(f["geometry"]))
            pr = f["properties"]
            L = noise_at(b, layers)
            if L is not None:
                pr["noise_db"] = L
                n_bn += 1
            near = path_pts[int(ptree.nearest(b))]
            fx, fy = near.x - b.x, near.y - b.y
            nf = math.hypot(fx, fy)
            acc = {t: 0.0 for t in TYPES}
            for t, g in att:
                q = nearest_points(b, g)[1]
                dx, dy = q.x - b.x, q.y - b.y
                dist = math.hypot(dx, dy)
                if dist > R_ATT:
                    continue
                if dist > 0.1 and nf > 0.1 and (dx * fx + dy * fy) / (dist * nf) < math.cos(math.radians(FOV / 2)):
                    continue
                acc[t] += math.exp(-dist / D_ATT)
            for t in TYPES:
                if acc[t] > 0:
                    pr["att_" + t] = round(acc[t], 4)
            n_ba += any(acc[t] > 0 for t in TYPES)
        json.dump(benches, open(os.path.join(out_dir, "park_%s_lawki_srodowisko.geojson" % p), "w",
                                encoding="utf-8"), ensure_ascii=False)
        summary[p] = {"odcinki": len(roads), "odcinki_z_noise_db": n_noise, "odcinki_z_postojem": n_stop,
                      "lawki": n_b, "lawki_z_noise_db": n_bn, "lawki_z_atraktorem": n_ba,
                      "atraktory_w_parku": len(att)}
        print(p, summary[p], flush=True)
    air_table(pijp, os.path.join(out_dir, "air_hourly.csv"))
    json.dump(summary, open(os.path.join(out_dir, "env_prep_summary.json"), "w"), indent=1)


if __name__ == "__main__":
    a = sys.argv[1:]
    out = os.path.join(HERE, "parki", "srodowisko")
    if "--out" in a:
        i = a.index("--out")
        out = a[i + 1]
        a = a[:i] + a[i + 2:]
    if a[:1] == ["build"] and len(a) >= 4:
        build(a[1], a[2], a[3:], out)
    else:
        print(__doc__)
        sys.exit(1)
