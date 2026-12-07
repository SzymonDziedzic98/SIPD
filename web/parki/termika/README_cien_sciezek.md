# Cień ścieżek (T5)

`park_<park>_sciezki_cien.geojson` = sieć z `../srodowisko/park_<park>.geojson` (pola Modułu 9 bez zmian) z dopisanymi
polami linii `shade` (lato, liście) i `shade_leafless` (wiosna, bez liści): 1 − średnia przepuszczalność promienia
do słońca z głowy pieszego (1,5 m) w punktach co 10 m odcinka, LiDAR 2025 (kampanie 84169 i 84048), godziny 9–18.
Skrypt: `web/shade_prep.py` (deterministyczny). Chmury punktów: `publikacje/UFUG_cien_lawek/audyt_2026-12/skrypty/pobierz.py`.

| Park | Odcinki | Długość (m) | Średni cień lato | Bez liści | Udział długości z cieniem ≥ 0,5 |
|---|---|---|---|---|---|
| Staszica | 70 | 2212 | 0,536 | 0,468 | 0,613 |
| Południowy | 241 | 8448 | 0,695 | 0,643 | 0,836 |
| Grabiszyński | 330 | 18124 | 0,732 | 0,669 | 0,878 |
| Zachodni | 710 | 29454 | 0,802 | 0,714 | 0,922 |
| Szczytnicki | 719 | 32309 | 0,701 | 0,672 | 0,846 |
