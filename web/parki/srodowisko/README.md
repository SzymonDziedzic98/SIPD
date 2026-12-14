# Moduł 9: dane hałasu, atraktorów i powietrza

Wygenerowane przez `web/env_prep.py build` (deterministycznie) 2026-12-04.

- `park_<park>.geojson`: sieć jak `web/parki/park_<park>.geojson`; linie `roads` z polami `noise_db` (średni LDWN odcinka, suma źródeł SMH 2022 Wrocław: drogi, tramwaje, kolej, lotnictwo, przemysł; próbki poniżej progu mapy 55 dB liczone jako 50 dB) i `att_stop_n` (atraktory bez placów zabaw w odległości ≤ 10 m).
- `park_<park>_lawki_srodowisko.geojson`: ławki z `termika/park_<park>_lawki_slonce.geojson` (pola `sun_*` bez zmian) z `noise_db` (brak = poniżej progu mapy) i `att_<typ>` = Σ exp(−d/15 m) po atraktorach w promieniu 30 m i w polu widzenia 120° (ławka patrzy na najbliższy punkt ścieżki).
- `air_hourly.csv`: mnożnik wejść wg miesiąca i godziny z klas PIJP stacji GIOŚ Wyb. Conrada-Korzeniowskiego (2024–25) i mnożników Mullana (tylko analiza wrażliwości).
- `env_prep_summary.json`: liczba odcinków i ławek z danymi.

Źródła: SMH 2022 (gis.um.wroc.pl, SMH_2022_Mapa_imisyjna, eksport S z QGIS), atraktory OSM (Overpass, 2026-12-03), GIOŚ (archiwum pomiarów).
Użycie w modelu: `network_file` = `park_<park>.geojson`, `rest_zone_file` = `park_<park>_lawki_srodowisko.geojson`, `noise_on` / `att_on` / `att_stop_on` / `air_on` (+ `air_file`).
