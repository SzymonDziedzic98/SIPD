"""R4: wskaźnik prospect-refuge ławek (Chun 2019) z izowist depthmapX na masce przeszkód z LiDAR.

Dla każdej ławki z web/parki/srodowisko/park_<park>_lawki_srodowisko.geojson:
- kierunek patrzenia = najbliższy punkt ścieżki (próbki co 5 m, jak env_prep.py; R-b a),
- dwie izowisty częściowe w depthmapXcli: przód 120° i tył 240°,
- prospect = najdłuższa linia widoku w polu 120° przed ławką, refuge = najkrótsza w pozostałych 240°
  (promienie co 0,5° do brzegu poligonu izowisty, obcięte do R_MAX),
- PRv = prospect / max(refuge, REFUGE_MIN); pr = percentyl PRv w parku (0–1, rangi średnie).
Przeszkody widoku na wysokości oczu siedzącego: komórki 1 m z >= VEG_MIN odbiciami roślinności (klasy 3–5)
na 0,5–2,5 m nad gruntem albo z budynkiem (maski npz z laz_maska.py, nalot GUGiK 13.08.2025).
Kontrola: te same promienie liczone bezpośrednio na rastrze (prospect_r, refuge_r) – mają się zgadzać
z depthmapX z dokładnością do rozmiaru komórki.

Użycie: python pr_prep.py KATALOG_NPZ DEPTHMAPXCLI ISOVIST_DUMP KATALOG_WYJ [park ...]
Wynik: KATALOG_WYJ/park_<park>_lawki_pr.geojson (= plik Modułu 9 + pola pr, prv, prospect_m, refuge_m,
facing_deg), pr_lawki.csv, pr_podsumowanie.json, robocze pliki depthmapX w KATALOG_WYJ/_dmx/.
"""
import csv
import glob
import json
import math
import os
import subprocess
import sys

import numpy as np
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform
from shapely.strtree import STRtree

PARKS = ["staszica", "poludniowy", "grabiszynski", "zachodni", "szczytnicki"]
HERE = os.path.dirname(os.path.abspath(__file__))
STEP = 5.0           # m, próbkowanie ścieżek do kierunku ławki (jak env_prep.py)
FOV = 120.0          # pole prospect (Chun 2019); reszta 240° = refuge
R_MAX = 100.0        # m, obcięcie linii widoku [założenie]
VEG_MIN = 2          # odbić w komórce 1 m², żeby uznać ją za przeszkodę [założenie]
CLEAR_R = 0.75       # m, komórki wokół ławki zawsze wolne (sama ławka i siedzący)
REFUGE_MIN = 0.5     # m, dolna granica refuge w PRv
RAY_STEP = 0.5       # stopnie
CHUNK = 100          # izowist na jedno wywołanie depthmapXcli (parzyste: przód i tył ławki razem)
TR = Transformer.from_crs(4326, 2177, always_xy=True).transform


def load_masks(npz_dir, x0, y0, x1, y1):
    """Maska przeszkód (True = przeszkoda) w oknie [x0, x1) × [y0, y1) z komórek 1 m."""
    nx, ny = int(x1 - x0), int(y1 - y0)
    veg = np.zeros((ny, nx), np.int32)
    bud = np.zeros((ny, nx), bool)
    cov = np.zeros((ny, nx), bool)
    for f in sorted(glob.glob(os.path.join(npz_dir, "*.npz"))):
        d = np.load(f)
        tx0, ty0 = float(d["x0"]), float(d["y0"])
        v, b = d["veg"], d["bud"]
        h, w = v.shape
        ax0, ay0 = max(x0, tx0), max(y0, ty0)
        ax1, ay1 = min(x1, tx0 + w), min(y1, ty0 + h)
        if ax0 >= ax1 or ay0 >= ay1:
            continue
        sx, sy = slice(int(ax0 - x0), int(ax1 - x0)), slice(int(ay0 - y0), int(ay1 - y0))
        tx, ty = slice(int(ax0 - tx0), int(ax1 - tx0)), slice(int(ay0 - ty0), int(ay1 - ty0))
        veg[sy, sx] = np.maximum(veg[sy, sx], v[ty, tx])     # nakładki arkuszy: maksimum
        bud[sy, sx] |= b[ty, tx]
        cov[sy, sx] = True
    return (veg >= VEG_MIN) | bud, cov


def boundary_lines(obs, ox, oy):
    """Brzegi komórek przeszkód jako odcinki (sklejone w poziome i pionowe ciągi), współrzędne lokalne."""
    ny, nx = obs.shape
    pad = np.zeros((ny + 2, nx + 2), bool)
    pad[1:-1, 1:-1] = obs
    out = []
    hz = pad[1:, 1:-1] != pad[:-1, 1:-1]          # krawędź pozioma na y = j (j = 0..ny)
    for j in range(hz.shape[0]):
        row = hz[j]
        i = 0
        while i < nx:
            if row[i]:
                k = i
                while k < nx and row[k]:
                    k += 1
                out.append((ox + i, oy + j, ox + k, oy + j))
                i = k
            else:
                i += 1
    vt = pad[1:-1, 1:] != pad[1:-1, :-1]          # krawędź pionowa na x = i (i = 0..nx)
    for i in range(vt.shape[1]):
        col = vt[:, i]
        j = 0
        while j < ny:
            if col[j]:
                k = j
                while k < ny and col[k]:
                    k += 1
                out.append((ox + i, oy + j, ox + i, oy + k))
                j = k
            else:
                j += 1
    return out


def ray_dists(cx, cy, poly, a0, a1):
    """Odległości do brzegu poligonu izowisty wzdłuż promieni co RAY_STEP° w [a0, a1] (stopnie, CCW od osi x).
    Pomija krawędzie wychodzące ze środka (boki izowisty częściowej)."""
    P = np.asarray(poly, float)
    A, B = P, np.roll(P, -1, axis=0)
    keep = ~((np.hypot(A[:, 0] - cx, A[:, 1] - cy) < 1e-3) | (np.hypot(B[:, 0] - cx, B[:, 1] - cy) < 1e-3))
    A, B = A[keep], B[keep]
    angs = np.radians(np.clip(np.arange(a0, a1 + 1e-9, RAY_STEP), a0 + 0.01, a1 - 0.01))   # bez boków klina
    dx, dy = np.cos(angs)[:, None], np.sin(angs)[:, None]
    ex, ey = (B - A)[:, 0][None, :], (B - A)[:, 1][None, :]
    qx, qy = (A[:, 0] - cx)[None, :], (A[:, 1] - cy)[None, :]
    den = dx * ey - dy * ex
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (qx * ey - qy * ex) / den
        u = (qx * dy - qy * dx) / den
    ok = (np.abs(den) > 1e-12) & (t > 1e-6) & (u >= -1e-9) & (u <= 1 + 1e-9)
    t = np.where(ok, t, np.inf)
    return np.minimum(t.min(axis=1), R_MAX)


def raster_dists(obs, ox, oy, cx, cy, a0, a1):
    """Kontrola bez depthmapX: marsz promieni po rastrze co 0,1 m."""
    out = []
    ny, nx = obs.shape
    steps = np.arange(0.05, R_MAX + 1e-9, 0.1)
    for a in np.radians(np.arange(a0, a1 + 1e-9, RAY_STEP)):
        xs, ys = cx + steps * math.cos(a) - ox, cy + steps * math.sin(a) - oy
        ix, iy = np.floor(xs).astype(int), np.floor(ys).astype(int)
        inside = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        hit = np.zeros(len(steps), bool)
        hit[inside] = obs[iy[inside], ix[inside]]
        hit |= ~inside
        k = np.argmax(hit) if hit.any() else None
        out.append(R_MAX if k is None or not hit.any() else min(R_MAX, steps[k]))
    return np.asarray(out)


def pct_rank(v):
    """Percentyl 0–1 z rangami średnimi (remisy)."""
    v = np.asarray(v, float)
    n = len(v)
    if n == 1:
        return np.array([0.5])
    order = np.argsort(v, kind="mergesort")
    r = np.empty(n)
    i = 0
    while i < n:
        k = i
        while k + 1 < n and v[order[k + 1]] == v[order[i]]:
            k += 1
        r[order[i:k + 1]] = (i + k) / 2.0
        i = k + 1
    return r / (n - 1)


def run_park(p, npz_dir, dmx, dump, out_dir):
    net = json.load(open(os.path.join(HERE, "parki", "park_%s.geojson" % p), encoding="utf-8"))
    roads = [transform(TR, shape(f["geometry"])) for f in net["features"] if f["properties"].get("layer") == "roads"]
    path_pts = []
    for ln in roads:
        n = max(1, int(ln.length // STEP))
        w = ln.length / n
        path_pts += [ln.interpolate(i * w) for i in range(n + 1)]
    ptree = STRtree(path_pts)
    bfile = os.path.join(HERE, "parki", "srodowisko", "park_%s_lawki_srodowisko.geojson" % p)
    gj = json.load(open(bfile, encoding="utf-8"))
    feats = [f for f in gj["features"] if f["geometry"]["type"] == "Point"]
    pts = [transform(TR, shape(f["geometry"])) for f in feats]
    xs, ys = [q.x for q in pts], [q.y for q in pts]
    m = R_MAX + 5
    x0, y0 = math.floor(min(xs) - m), math.floor(min(ys) - m)
    x1, y1 = math.ceil(max(xs) + m), math.ceil(max(ys) + m)
    obs, cov = load_masks(npz_dir, x0, y0, x1, y1)
    for q in pts:                                      # ławka i siedzący nie zasłaniają widoku
        cx, cy = q.x - x0, q.y - y0
        r = int(math.ceil(CLEAR_R)) + 1
        for j in range(int(cy) - r, int(cy) + r + 1):
            for i in range(int(cx) - r, int(cx) + r + 1):
                if 0 <= j < obs.shape[0] and 0 <= i < obs.shape[1] and \
                        math.hypot(i + 0.5 - cx, j + 0.5 - cy) <= CLEAR_R + 0.71:
                    obs[j, i] = False
    lines = boundary_lines(obs, 0.0, 0.0)              # układ lokalny: (x0, y0) = (0, 0)
    W, H = x1 - x0, y1 - y0
    lines += [(0, 0, W, 0), (W, 0, W, H), (W, H, 0, H), (0, H, 0, 0)]   # granica okna
    wd = os.path.join(out_dir, "_dmx", p)
    os.makedirs(wd, exist_ok=True)
    with open(os.path.join(wd, "przeszkody.csv"), "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["x1", "y1", "x2", "y2"])
        w.writerows(lines)
    face = []
    with open(os.path.join(wd, "izowisty.csv"), "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["x", "y", "angle", "viewangle"])
        for q in pts:
            near = path_pts[int(ptree.nearest(q))]
            a = math.degrees(math.atan2(near.y - q.y, near.x - q.x)) % 360.0
            face.append((a, math.hypot(near.x - q.x, near.y - q.y)))
            w.writerow(["%.3f" % (q.x - x0), "%.3f" % (q.y - y0), "%.3f" % a, FOV])
            w.writerow(["%.3f" % (q.x - x0), "%.3f" % (q.y - y0), "%.3f" % ((a + 180.0) % 360.0), 360.0 - FOV])
    g1, g2 = os.path.join(wd, "przeszkody.graph"), os.path.join(wd, "izowisty.graph")
    log = open(os.path.join(wd, "depthmapx.log"), "w")
    subprocess.run([dmx, "-m", "IMPORT", "-f", os.path.join(wd, "przeszkody.csv"), "-o", g1, "-it", "drawing"],
                   check=True, stdout=log, stderr=subprocess.STDOUT)
    # izowisty porcjami po CHUNK (depthmapXcli przy ~600 izowistach w jednym grafie kończy się „row out of range”)
    defs = open(os.path.join(wd, "izowisty.csv")).read().splitlines()
    polys = {}
    for c0 in range(1, len(defs), CHUNK):
        part = os.path.join(wd, "izowisty_%04d.csv" % c0)
        open(part, "w").write("\n".join([defs[0]] + defs[c0:c0 + CHUNK]) + "\n")
        subprocess.run([dmx, "-m", "ISOVIST", "-f", g1, "-o", g2, "-if", part],
                       check=True, stdout=log, stderr=subprocess.STDOUT)
        dpath = os.path.join(wd, "izowisty_poligony_%04d.csv" % c0)
        subprocess.run([dump, g2, dpath], check=True, stdout=log, stderr=subprocess.STDOUT)
        for r in csv.DictReader(open(dpath)):
            i = c0 - 1 + int(r["iso"])
            polys.setdefault(i, {"c": None, "v": []})
            if r["kind"] == "c":
                polys[i]["c"] = (float(r["x"]), float(r["y"]))
            else:
                polys[i]["v"].append((float(r["x"]), float(r["y"])))
    assert len(polys) == 2 * len(pts), (len(polys), len(pts))
    rows = []
    for k, (f, q) in enumerate(zip(feats, pts)):
        a, dpath = face[k]
        pf, pb = polys[2 * k], polys[2 * k + 1]
        assert math.hypot(pf["c"][0] - q.x + x0, pf["c"][1] - q.y + y0) < 0.01 and pf["c"] == pb["c"], (p, k)
        cx, cy = pf["c"]                               # środek tak, jak zapisał go depthmapX
        pro = float(ray_dists(cx, cy, pf["v"], a - FOV / 2, a + FOV / 2).max())
        ref = float(ray_dists(cx, cy, pb["v"], a + FOV / 2, a + 360.0 - FOV / 2).min())
        pro_r = float(raster_dists(obs, 0, 0, cx, cy, a - FOV / 2, a + FOV / 2).max())
        ref_r = float(raster_dists(obs, 0, 0, cx, cy, a + FOV / 2, a + 360.0 - FOV / 2).min())
        ix, iy = int(cx), int(cy)
        rows.append(dict(park=p, osm_id=f["properties"].get("osm_id", ""), x2177=round(q.x, 2), y2177=round(q.y, 2),
                         facing_deg=round(a, 1), d_sciezka_m=round(dpath, 1), prospect_m=round(pro, 2),
                         refuge_m=round(ref, 2), prospect_r=round(pro_r, 2), refuge_r=round(ref_r, 2),
                         prv=round(pro / max(ref, REFUGE_MIN), 4), lidar=bool(cov[iy, ix])))
    prs = pct_rank([r["prv"] for r in rows])
    for r, f, v in zip(rows, feats, prs):
        r["pr"] = round(float(v), 4)
        pp = f["properties"]
        pp["pr"], pp["prv"] = r["pr"], r["prv"]
        pp["prospect_m"], pp["refuge_m"], pp["facing_deg"] = r["prospect_m"], r["refuge_m"], r["facing_deg"]
    json.dump(gj, open(os.path.join(out_dir, "park_%s_lawki_pr.geojson" % p), "w", encoding="utf-8"),
              ensure_ascii=False)
    return rows, len(lines), float(obs.mean()), float(cov.mean())


def main(a):
    npz_dir, dmx, dump, out_dir = a[:4]
    parks = a[4:] or PARKS
    os.makedirs(out_dir, exist_ok=True)
    allrows, summ = [], {}
    for p in parks:
        rows, nl, share, cov = run_park(p, npz_dir, dmx, dump, out_dir)
        allrows += rows
        pv = np.array([r["prv"] for r in rows])
        dp = np.array([r["prospect_m"] - r["prospect_r"] for r in rows])
        dr = np.array([r["refuge_m"] - r["refuge_r"] for r in rows])
        summ[p] = dict(lawki=len(rows), odcinki_przeszkod=nl, udzial_przeszkod=round(share, 4),
                       pokrycie_lidar=round(cov, 4), lawki_bez_lidar=sum(not r["lidar"] for r in rows),
                       prv_mediana=round(float(np.median(pv)), 3), prv_min=round(float(pv.min()), 3),
                       prv_max=round(float(pv.max()), 3),
                       kontrola_prospect_max_abs_m=round(float(np.abs(dp).max()), 2),
                       kontrola_refuge_max_abs_m=round(float(np.abs(dr).max()), 2))
        print(p, summ[p], flush=True)
    with open(os.path.join(out_dir, "pr_lawki.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(allrows[0]))
        w.writeheader()
        w.writerows(allrows)
    summ["parametry"] = dict(FOV=FOV, R_MAX=R_MAX, VEG_MIN=VEG_MIN, CLEAR_R=CLEAR_R, REFUGE_MIN=REFUGE_MIN,
                             RAY_STEP=RAY_STEP, STEP=STEP)
    json.dump(summ, open(os.path.join(out_dir, "pr_podsumowanie.json"), "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) < 5:
        print(__doc__)
        sys.exit(2)
    main(sys.argv[1:])
