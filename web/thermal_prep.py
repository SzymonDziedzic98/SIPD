"""Moduł 4b (temperatura): przygotowanie danych wejściowych, bez zależności spoza biblioteki standardowej.

1. thermal_hourly.csv: godzinowa temperatura powietrza i przybliżony UTCI w słońcu i w cieniu
   dla Wrocławia, dla każdego miesiąca i scenariusza pogody (wiersz = scenariusz × miesiąc × godzina).
2. <park>_lawki_slonce.geojson: ławki z OSM z polami sun_summer i sun_spring (udział godzin
   z bezpośrednim słońcem przy głowie siedzącego) z audytu LiDAR UFUG (lawki_korona_5_parkow.csv).

Użycie:
    python thermal_prep.py hourly OUT.csv
    python thermal_prep.py benches LAWKI_DIR AUDYT.csv OUT_DIR

ZAŁOŻENIA (do zastąpienia danymi IMGW i pełnym UTCI, np. pythermalcomfort, gdy będą dostępne):
- Klimat: normy 1991–2020 ze źródła wtórnego (tabela CLIMATE poniżej, profile_agentow 8.1).
- Przebieg dobowy: Tmin o wschodzie słońca, Tmax o 15:00 czasu lokalnego, połówki cosinusa (założenie).
- UTCI w cieniu ≈ temperatura powietrza (warunki odniesienia UTCI: Tmrt = Ta, słaby wiatr).
- UTCI w słońcu = Ta + SUN_GAIN_MAX × pogodność × sin(wysokość słońca) / sin(62°) (założenie;
  SUN_GAIN_MAX = 8 °C, rząd wielkości z różnic PET słońce–cień, Égerházi i in. 2012).
- Pogodność „typowy” = usłonecznienie / długość dnia; „pogodny” i „upal” = 1.
"""
import csv
import datetime as dt
import json
import math
import pathlib
import sys

LAT, LON = 51.11, 17.03
SUN_GAIN_MAX = 8.0
# miesiąc: (śr. min °C, śr. maks °C, słońce h/dzień); źródło wtórne, zob. docstring
CLIMATE = {1: (-3.3, 3.0, 2.0), 2: (-2.5, 4.7, 3.0), 3: (0.0, 9.0, 4.0), 4: (3.8, 15.4, 7.0),
           5: (8.3, 20.0, 8.0), 6: (12.0, 23.4, 8.5), 7: (13.9, 25.6, 8.5), 8: (13.4, 25.4, 8.0),
           9: (9.4, 20.1, 5.5), 10: (5.2, 14.3, 4.0), 11: (1.3, 8.3, 2.0), 12: (-2.1, 4.1, 1.5)}
HOT = (18.0, 32.0)            # dzień upalny: Tmin, Tmax (Tmax ≥ 30 °C = dzień upalny wg IMGW)
HOT_MONTHS = (5, 6, 7, 8, 9)
LEAF_ON = (5, 6, 7, 8, 9, 10)  # liście na drzewach (założenie, profile_agentow 8.1)
DAY = 15                       # dzień miesiąca dla położenia słońca


def sun_elev(t_utc):
    """Wysokość słońca (°), przybliżenie NOAA (jak w cien_lawki.py)."""
    d = (t_utc - dt.datetime(2000, 1, 1, 12)).total_seconds() / 86400
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    lam = math.radians(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    e = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(e) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(e) * math.sin(lam))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    ha = math.radians(gmst * 15 + LON) - ra
    la = math.radians(LAT)
    return math.degrees(math.asin(math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)))


def utc_offset(month):
    return 2 if 4 <= month <= 10 else 1     # CEST IV–X (uproszczenie: cały miesiąc)


def elev_local(month, hour_local):
    return sun_elev(dt.datetime(2025, month, DAY) + dt.timedelta(hours=hour_local - utc_offset(month)))


def sunrise_local(month):
    h = 0.0
    while h < 12 and elev_local(month, h) < -0.833:
        h += 1 / 60
    return h


def t_air(month, h, tmin, tmax):
    sr, tp = sunrise_local(month), 15.0
    if sr <= h <= tp:
        return tmin + (tmax - tmin) * (1 - math.cos(math.pi * (h - sr) / (tp - sr))) / 2
    span = 24 - tp + sr                      # od 15:00 do wschodu następnego dnia
    x = (h - tp) % 24
    return tmax - (tmax - tmin) * (1 - math.cos(math.pi * x / span)) / 2


def hourly(out):
    rows = []
    for month in range(1, 13):
        tmin, tmax, sun_h = CLIMATE[month]
        sr = sunrise_local(month)
        mins = sum(1 for k in range(24 * 60) if elev_local(month, k / 60) > -0.833)
        clear_typ = min(1.0, sun_h / (mins / 60))
        scen = [("typowy", tmin, tmax, clear_typ), ("pogodny", tmin, tmax, 1.0)]
        if month in HOT_MONTHS:
            scen.append(("upal",) + HOT + (1.0,))
        for name, lo, hi, clear in scen:
            for hour in range(24):
                h = hour + 0.5                      # środek godziny
                ta = t_air(month, h, lo, hi)
                el = elev_local(month, h)
                gain = SUN_GAIN_MAX * clear * max(0.0, math.sin(math.radians(el))) / math.sin(math.radians(62))
                rows.append([name, month, hour, round(ta, 2), round(ta, 2), round(ta + gain, 2),
                             round(el, 1), int(month in LEAF_ON)])
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "month", "hour", "t_air", "utci_shade", "utci_sun", "sun_elev", "leaf_on"])
        w.writerows(rows)
    print(out, len(rows), "wierszy")


def benches(lawki_dir, audyt_csv, out_dir):
    aud = {}
    with open(audyt_csv) as f:
        for r in csv.DictReader(f):
            aud[r["osm_id"]] = r
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in sorted(pathlib.Path(lawki_dir).glob("park_*_lawki.geojson")):
        d = json.load(open(p))
        hit = 0
        for ft in d["features"]:
            r = aud.get(ft["properties"].get("osm_id"))
            if r is None:
                continue
            hit += 1
            ft["properties"]["sun_summer"] = round(1 - float(r["cien_lato_godz"]), 3)
            ft["properties"]["sun_spring"] = round(float(r["slonce_wiosna_godz"]), 3)
        dst = out_dir / p.name.replace("_lawki.geojson", "_lawki_slonce.geojson")
        json.dump(d, open(dst, "w"), ensure_ascii=False)
        print(dst, "%d/%d ławek z audytu" % (hit, len(d["features"])))


if __name__ == "__main__":
    if sys.argv[1:2] == ["hourly"]:
        hourly(sys.argv[2])
    elif sys.argv[1:2] == ["benches"]:
        benches(*sys.argv[2:5])
    else:
        print(__doc__)
