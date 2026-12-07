# R4: prospect-refuge ławek

Wygenerowane przez `web/pr_prep.py` (deterministycznie) 2026-12-07.

- `park_<park>_lawki_pr.geojson`: ławki z `srodowisko/park_<park>_lawki_srodowisko.geojson` (wszystkie pola Modułów 4b i 9 bez zmian) z polami:
  - `pr`: percentyl PRv w parku (0–1, rangi średnie) – używany przez model (`pr_on`),
  - `prv`: prospect / max(refuge, 0,5 m),
  - `prospect_m`: najdłuższa linia widoku w polu 120° przed ławką (obcięta do 100 m),
  - `refuge_m`: najkrótsza linia widoku w pozostałych 240°,
  - `facing_deg`: kierunek patrzenia (do najbliższego punktu ścieżki, próbki co 5 m; jak `env_prep.py`), stopnie CCW od wschodu w EPSG:2177.
- `pr_lawki.csv`: wszystkie ławki z kontrolą rastrową (`prospect_r`, `refuge_r`: te same promienie liczone marszem po rastrze bez depthmapX).
- `pr_podsumowanie.json`: liczby na park i stałe metody.

Metoda (Chun i in. 2019, 12th Space Syntax Symposium): izowisty częściowe depthmapXcli (przód 120°, tył 240°) na odcinkach brzegu maski przeszkód. Maska: komórki 1 m z ≥ 2 odbiciami roślinności (klasy 3–5) na wysokości 0,5–2,5 m nad gruntem albo z budynkiem (klasa 6), LiDAR GUGiK, nalot 13.08.2025 (kampania 84169, 40 arkuszy z `lista_arkuszy_LAZ.csv` z SHA-256). Komórki w promieniu 0,75 m od ławki są wolne.

Narzędzia: `web/narzedzia_pr/laz_maska.py` (LAZ → maska npz), `web/narzedzia_pr/isovist_dump.cpp` (zrzut poligonów izowist z pliku .graph; kompilacja z salalib depthmapX, commit 6824882).

Użycie w modelu: `rest_zone_file` = `park_<park>_lawki_pr.geojson`, `pr_on = true` (można łączyć z Modułem 9, bo plik ma też jego pola).

Założenia do sprawdzenia: próg 2 odbić, pas 0,5–2,5 m, obcięcie 100 m, kierunek ławki do najbliższej ścieżki.
