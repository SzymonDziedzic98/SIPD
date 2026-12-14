"""T5 (Moduł 4b): cień odcinków ścieżek z LiDAR 2025 (ten sam model promienia co cień ławek w audycie UFUG).

Wejście: chmury punktów przycięte do parku (npz z publikacje/UFUG_cien_lawek/audyt_2026-12/skrypty/pobierz.py,
kampania 84169 = lato z liśćmi, 84048 = wiosna bez liści) i sieć parku (GeoJSON).
Dla każdego odcinka: punkty co STEP m (środki równych części), głowa pieszego Z0 = 1,5 m nad terenem,
promień do słońca co 30 min (lato: 21.06, 21.07, 21.08, 9–18 CEST; wiosna: 21.03 i 15.04, 9–17), przepuszczalność
T = Π(1 − a) przez woksele roślinności 1 m, budynek = 0. shade = 1 − średnia T (lato), shade_leafless = 1 − średnia T
(wiosna). Pola dopisywane do obiektów linii; reszta pliku bez zmian. Deterministyczny (bez losowania).

Uruchomienie (z katalogu web/):
  python3 -I shade_prep.py NPZ_DIR PARK SIEC_WE.geojson SIEC_WY.geojson [--crs EPSG]
  NPZ_DIR: katalog z plikami PARK__<kampania>_*.npz; --crs: EPSG współrzędnych sieci (domyślnie 4326).
Wynik: SIEC_WY.geojson + podsumowanie na stdout (JSON)."""
import glob
import json
import math
import os
import sys
import datetime as dt

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString

STEP = 10.0          # m między punktami odcinka
Z0 = 1.5             # m: wysokość głowy pieszego (ławka w audycie: 1,0 m)
LAT, LON = 51.11, 17.03
CAMP = {"lato": "84169", "wiosna": "84048"}


def sun(lat, lon, t):
    """Wysokość i azymut słońca (przybliżenie NOAA, jak cien_lidar.py)."""
    d = (t - dt.datetime(2000, 1, 1, 12)).total_seconds() / 86400
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    L = math.radians(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    e = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(e) * math.sin(L), math.cos(L))
    dec = math.asin(math.sin(e) * math.sin(L))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    ha = math.radians(gmst * 15 + lon) - ra
    la = math.radians(lat)
    el = math.asin(math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha))
    az = math.atan2(-math.sin(ha), math.tan(dec) * math.cos(la) - math.sin(la) * math.cos(ha))
    return math.degrees(el), math.degrees(az) % 360


def times(days, utc_from, utc_to):
    out = []
    for (m, d) in days:
        t = dt.datetime(2025, m, d, utc_from, 0)
        while t <= dt.datetime(2025, m, d, utc_to, 0):
            out.append(t)
            t += dt.timedelta(minutes=30)
    return out


SEASONS = {"lato": times([(6, 21), (7, 21), (8, 21)], 7, 16),          # 9–18 CEST
           "wiosna": times([(3, 21)], 8, 16) + times([(4, 15)], 7, 15)}  # 9–17 czasu lokalnego


def grid(npz_dir, park, camp):
    """Woksele 1 m: tłumienie roślinności (zwroty w wokselu / zwroty, które do niego doszły), wysokość budynków, DTM."""
    files = sorted(glob.glob(os.path.join(npz_dir, "%s__%s_*.npz" % (park, camp))))
    if not files:
        raise SystemExit("brak plików %s__%s_*.npz w %s" % (park, camp, npz_dir))
    A = [np.load(f) for f in files]
    xyz = np.vstack([a["xyz"] for a in A])
    cls = np.concatenate([a["cls"] for a in A])
    x0, y0 = np.floor(xyz[:, 0].min()), np.floor(xyz[:, 1].min())
    ix = (xyz[:, 0] - x0).astype(np.int32)
    iy = (xyz[:, 1] - y0).astype(np.int32)
    nx, ny = ix.max() + 1, iy.max() + 1
    g = cls == 2
    s = np.zeros((ny, nx), np.float32)
    n = np.zeros((ny, nx), np.float32)
    np.add.at(s, (iy[g], ix[g]), xyz[g, 2])
    np.add.at(n, (iy[g], ix[g]), 1)
    dtm = np.where(n > 0, s / np.maximum(n, 1), np.nan)
    from scipy.ndimage import distance_transform_edt
    idx = distance_transform_edt(np.isnan(dtm), return_distances=False, return_indices=True)
    dtm = dtm[idx[0], idx[1]]
    h = xyz[:, 2] - dtm[iy, ix]
    ncol = np.zeros((ny, nx), np.float32)
    np.add.at(ncol, (iy, ix), 1)
    v = (cls >= 3) & (cls <= 5) & (h > 1.2) & (h < 45)
    NZ = 45
    cnt = np.zeros((ny, nx, NZ), np.uint16)
    np.add.at(cnt, (iy[v], ix[v], h[v].astype(np.int32)), 1)
    b = (cls == 6) & (h > 2)
    bh = np.zeros((ny, nx), np.float32)
    np.maximum.at(bh, (iy[b], ix[b]), h[b])
    c = cnt.astype(np.float32)
    above = np.cumsum(c[:, :, ::-1], axis=2)[:, :, ::-1] - c
    reach = np.maximum(ncol[:, :, None] - above, 1)
    att = np.minimum(c / reach, 1).astype(np.float32)
    return dict(x0=x0, y0=y0, att=att, bh=bh, n_files=len(files))


def T_ray(G, x, y, el, az, z0=Z0, step=0.5, maxd=150):
    """Przepuszczalność promienia do słońca z punktu (x, y) na wysokości z0 nad terenem."""
    s = np.arange(step, maxd, step)
    se, ce = math.sin(math.radians(az)), math.cos(math.radians(az))
    px = x + s * se - G["x0"]
    py = y + s * ce - G["y0"]
    pz = z0 + s * math.tan(math.radians(el))
    ny, nx, NZ = G["att"].shape
    m = (pz < NZ) & (px >= 0) & (py >= 0) & (px < nx) & (py < ny)
    ix = px[m].astype(int)
    iy = py[m].astype(int)
    iz = pz[m].astype(int)
    if (G["bh"][iy, ix] > pz[m]).any():
        return 0.0
    key = iy * nx * NZ + ix * NZ + iz
    _, u = np.unique(key, return_index=True)
    a = G["att"][iy[u], ix[u], iz[u]]
    return float(np.prod(1 - a))


def sample_points(coords77):
    ls = LineString(coords77)
    n = max(1, int(ls.length // STEP))
    w = ls.length / n
    return [ls.interpolate((i + 0.5) * w) for i in range(n)]


def edge_shade(npz_dir, park, lines77):
    """lines77: listy współrzędnych EPSG:2177; zwraca [(shade, shade_leafless)] w tej kolejności."""
    out = [[None, None] for _ in lines77]
    pts = [sample_points(c) for c in lines77]
    for k, sez in enumerate(("lato", "wiosna")):
        G = grid(npz_dir, park, CAMP[sez])
        suns = [sun(LAT, LON, t) for t in SEASONS[sez]]
        suns = [s for s in suns if s[0] > 5]
        for i, P in enumerate(pts):
            T = [T_ray(G, p.x, p.y, el, az) for p in P for el, az in suns]
            out[i][k] = round(1.0 - float(np.mean(T)), 3)
        del G
    return out


def main(argv):
    if len(argv) < 5:
        raise SystemExit(__doc__)
    npz_dir, park, src, dst = argv[1:5]
    crs = int(argv[argv.index("--crs") + 1]) if "--crs" in argv else 4326
    tr = Transformer.from_crs(crs, 2177, always_xy=True).transform
    d = json.load(open(src, encoding="utf-8"))
    idx, lines = [], []
    for i, f in enumerate(d["features"]):
        g = f.get("geometry") or {}
        if g.get("type") == "LineString" and (f.get("properties") or {}).get("layer", "roads") == "roads":
            idx.append(i)
            lines.append([tr(*p[:2]) for p in g["coordinates"]])
    res = edge_shade(npz_dir, park, lines)
    for i, (sh, sl) in zip(idx, res):
        pr = d["features"][i].setdefault("properties", {})
        pr["shade"], pr["shade_leafless"] = sh, sl
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    L = [LineString(c).length for c in lines]
    tot = sum(L)
    summ = {"park": park, "edges": len(lines), "length_m": round(tot, 1),
            "shade_mean_len_weighted": round(sum(l * r[0] for l, r in zip(L, res)) / tot, 3),
            "shade_leafless_mean_len_weighted": round(sum(l * r[1] for l, r in zip(L, res)) / tot, 3),
            "share_len_shade_ge_0_5": round(sum(l for l, r in zip(L, res) if r[0] >= 0.5) / tot, 3),
            "step_m": STEP, "z0_m": Z0}
    print(json.dumps(summ, ensure_ascii=False))
    return summ


if __name__ == "__main__":
    main(sys.argv)
