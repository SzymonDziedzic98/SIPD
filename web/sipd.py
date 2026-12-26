"""
SIPD – przestrzenny iterowany dylemat więźnia.

Port modelu models/PD.gaml (GAMA) do czystego Pythona (tylko biblioteka standardowa),
uruchamialny lokalnie (CPython) i w przeglądarce (Pyodide, zob. web/index.html).

Odwzorowane: sieć ścieżek z GeoJSON (lub syntetyczna, gdy brak pliku), siatka komórek
z disorder, 9 charakterów, Q-learning per przeciwnik (stany RISKY/SAFE), pamięć społeczna
i środowiskowa, efekt rozbitej szyby, kotwica charakteru, limit gier (height), moduł 1
(limit Dunbara), typ gry, klasyczny start od C, metryki i eksporty CSV, eksperymenty
batch (A–F, E1–E3, R0) oraz testy z PD.gaml.

Kolejność kroku jak w GAMA: świat (reflexy globalne) -> environment_cell -> game -> player
(agenci w kolejności tworzenia, reflexy w kolejności deklaracji).

Różnice względem GAMA (nie da się ich usunąć):
- inny generator liczb losowych, więc wyniki zgadzają się statystycznie, a nie bit w bit;
- projekcja GeoJSON (lon/lat) to lokalne odwzorowanie równoodległościowe, nie UTM z GAMA;
- goto po sieci idzie krawędzią do sąsiedniego wierzchołka (w GAMA najkrótszą ścieżką -
  dla sąsiada to ta sama krawędź, chyba że istnieje krótsza objazdowa);
- wander w sztucznym świecie: przy wyjściu poza kwadrat losowany jest nowy kierunek.

Uruchomienie:
    python sipd.py --test                       # testy
    python sipd.py --gui-demo --cycles 500      # przebieg z parametrami podanymi w --set
    python sipd.py --experiment A_baseline --repeat 2 --end-cycle 2000 --geojson drogi.geojson
"""

import csv
import io
import itertools
import json
import math
import os
import random
import sys
import time
import zlib

CHARACTERS = ["TFT", "QLEARN", "AQLEARN", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"]
CLASSIC = ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"]
LEARNERS = ("QLEARN", "AQLEARN")
# kolejność tworzenia agentów w global.init (mapa counts w PD.gaml)
CREATION_ORDER = ["QLEARN", "AQLEARN", "TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"]

# zmienne globalne z PD.gaml (wartości domyślne = eksperyment GUI "PD")
DEFAULTS = {
    "real_env": True,
    "unlimited_games": False,
    "show_social_links": True,
    "social_link_threshold": 0.3,
    "nb_QLEARN": 0, "nb_AQLEARN": 0, "nb_TFT": 0, "nb_ALLC": 0, "nb_ALLD": 0,
    "nb_FTFT": 0, "nb_TF2T": 0, "nb_GRIM": 0, "nb_WSLS": 0,
    "env_influence_qlearn": 0.0,
    "social_sensitivity_aqlearn": 0.0,
    "social_learning_boost_aqlearn": 0.0,
    "movement_sensitivity": 2.0,
    "broken_windows_sensitivity": 0.0,
    "disorder_bump_dd": 0.15,
    "disorder_bump_d": 0.08,
    "disorder_decay": 0.98,
    "disorder_clamp": False,
    "generalization_threshold": 3,
    "base_character_qlearn": "TFT",
    "character_strength_qlearn": 0.0,
    "anchor_decay_rate": 0.15,
    "end_cycle": 50000,
    "variant_name": "unset",
    "log_games": True,
    "regression_export": False,
    "regression_cycle": 2000,
    "perf_log": False,
    "perf_interval": 100,
    "dunbar_limit": 0,
    "partner_window": 500,
    "evolution_on": False,
    "evolution_interval": 100,
    "fermi_k": 0.5,
    "mutation_rate": 0.0,
    # G1 (lektura 12.12): reguła i tryb aktualizacji strategii; domyślne = dotychczasowy model
    "update_rule": "fermi",            # "fermi" (losowy sąsiad, P Fermiego) | "imitate_best" (najlepszy sąsiad, deterministycznie)
    "update_timing": "sync",           # "sync" (decyzje na starych charakterach) | "async" (losowa kolejność, zmiana od razu)
    "evolvable_characters": ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"],
    "well_mixed": False,
    "timeseries_export": False,
    "sample_interval": 100,
    "compat_core": False,
    "compat_N": 200,
    "compat_mix": "equal",
    "payoff_preset": "custom",
    "prediction": "",
    "compat_export": False,
    "warmup": 5000,
    "stab_window": 1000,
    "stab_eps": 0.02,
    "player_speed": 2.0,
    "stab_k": 5,
    "stab_trend_eps": 0.02,
    "movement_mode": "default",
    # warstwa projektowa
    "network_file": "",
    # U8: układ współrzędnych GeoJSON: "auto" (heurystyka zakresu), "geographic" (lon/lat), "projected" (metry)
    "geojson_crs": "auto",
    # U2: True = pomija zamknięte pętle i osadza agentów tylko na największej składowej
    # (domyślnie False = jak w PD.gaml: closest_to po wszystkich wierzchołkach)
    "network_cleanup": False,
    "network_variant": "baseline",
    "edge_removal_fraction": 0.2,
    "shortcut_count": 20,
    "shortcut_max_length": 100.0,
    "net_path_sources": 100,
    # stabilność spotkań
    "encounter_window": 1000,
    "encounter_export": False,
    # licznik osób w komórkach (tylko odczyt stanu): po warmup co person_every cykli -> person_cells.csv
    "person_export": False,
    "person_every": 20,
    # --- Moduł 3: pokrewieństwo (Hamilton); wymaga evolution_on ---
    "payoff_mode": "classic",          # "classic" | "donation" (R=b-c, S=-c, T=b, P=0)
    "b": 1.0,
    "c": 0.3,
    "kin_on": False,
    "family_size": 10,
    "family_r": 0.5,                   # nominalne r w rodzinie (do fitness_mode "inclusive")
    "kin_spatial_clustering": 0.0,     # 0 = losowe położenia, 1 = rodzina startuje w jednym węźle
    "kin_strategy_correlation": 0.0,   # P(członek dostaje strategię rodziny przy starcie)
    "kin_imitation_bias": 0.0,         # P(model do imitacji wybierany spośród krewnych)
    "kin_matching_prob": 0.0,          # α: P(partner spośród krewnych), tylko well_mixed
    "kin_matching_mode": "family",     # "family" = krewni; "strategy" = agenci z tą samą strategią (kontrola P4, r̂ = α)
    "fitness_mode": "own",             # "own" | "inclusive"
    "inclusive_variant": "strip",      # decyzja 19: "strip" (π + r·(dane - otrzymane)); "add" tylko do porównań
    "kin_reward_learners": False,      # QLEARN/AQLEARN: nagroda + r·wypłata krewnego (nie włączać bez zgody)
    "kin_window": 1000,                # okno r̂ (cykle)
    # --- Moduł 4: strefy odpoczynku i zmęczenie (domyślnie wyłączony) ---
    "rest_on": False,
    "rest_zone_count": 10,             # liczba stref (węzły sieci z ławkami, placem zabaw itp.)
    "rest_zone_placement": "dispersed",  # "dispersed" | "central" | "peripheral" | "random"
    # plik GeoJSON z punktami stref (np. ławki i stoły piknikowe z OSM, ten sam układ co sieć);
    # niepusty = strefy w najbliższych węzłach sieci, rest_zone_count i rest_zone_placement pomijane
    "rest_zone_file": "",
    "frail_share": 0.2,                # udział osób starszych / schorowanych
    "fatigue_regular_mean": 0.07,      # utrata energii na 100 m (rozkład normalny) - zwykli
    "fatigue_regular_sd": 0.015,
    "fatigue_frail_mean": 0.2,         # starsi / schorowani męczą się szybciej
    "fatigue_frail_sd": 0.05,
    "rest_threshold": 0.3,             # poniżej tej energii agent idzie do najbliższej strefy
    "rest_recovery": 0.005,            # odzysk energii na cykl; przy prędkości 2 daje ok. 25% czasu w strefach
    "rest_target": 1.0,                # energia, przy której agent wstaje
    # --- Moduł 4d: skutki wyczerpania (S, 20.12.2026: kryterium = ruch; bez tego brak ławki nie ma skutków) ---
    # Poniżej rest_threshold agent zwalnia liniowo do exhaust_speed_min × prędkość przy energii 0 [założenie];
    # przy energii ≤ exhaust_leave_energy kończy wizytę i tego dnia nie wraca (tylko 5c) albo, przy
    # exhaust_stand_on, staje poza ławką i odpoczywa na stojąco do rest_threshold (wtedy bez końca wizyty).
    "exhaust_on": False,
    "exhaust_speed_min": 0.6,
    "exhaust_leave_on": True,
    "exhaust_leave_energy": 0.0,
    "exhaust_stand_on": False,         # 4d: odpoczynek na stojąco zamiast końca wizyty [założenie]
    "exhaust_stand_recovery": 0.5,     # 4d: odzysk na stojąco × odzysk na ławce [założenie]
    # --- Profile wieku (Z1, Z2, Z13; działają tylko przy rest_on; wartości domyślne = model bez zmian) ---
    # frail = starsi bez pomocy (ok. 350 m do odpoczynku), aided = z laską lub kulą (ok. 75 m)
    "speed_factor_frail": 1.0,         # mnożnik prędkości frail (literatura: 0,75–0,9)
    "aided_share": 0.0,                # udział aided (z tego samego losowania co frail; 0 = brak profilu)
    "fatigue_aided_mean": 0.93,        # utrata energii na 100 m – aided
    "fatigue_aided_sd": 0.2,
    "speed_factor_aided": 1.0,         # mnożnik prędkości aided (literatura: ok. 0,7)
    "dest_dwell_factor_frail": 1.0,    # Z2: mnożnik średniego pobytu w celu
    "dest_dwell_factor_aided": 1.0,
    "rest_recovery_frail": -1.0,       # Z2: odzysk energii na cykl; < 0 = rest_recovery
    "rest_recovery_aided": -1.0,
    "arrival_energy": "uniform",       # Z13: "uniform" = U(rest_threshold, 1) jak dotąd; "distance" = 1 - zmęczenie × droga
    "arrival_dist_mean": 500.0,        # średnia droga z domu do parku (m, rozkład wykładniczy)
    "arrival_dist_mean_frail": -1.0,   # < 0 = arrival_dist_mean
    "arrival_dist_mean_aided": -1.0,
    "arrival_transit_share": 0.0,      # udział przyjazdów komunikacją lub autem (droga arrival_transit_dist)
    "arrival_transit_dist": 50.0,
    "profile_export": False,           # profiles_results.csv (wiersz = profil lub tryb × przebieg)
    # --- Moduł 4c: wybór ławki (L1–L3; działa tylko przy rest_on; domyślnie wyłączony) ---
    # zmęczony agent wybiera ławkę z wolnym miejscem: woli pustą, unika siadania tuż obok obcego;
    # literatura i założenia: doktorat/profile_agentow/wybor_miejsca_na_lawce_2026-12-01.md
    "bench_choice_on": False,
    "bench_seats": 3,                  # L1: miejsca na ławce (strefa z pliku: × liczba ławek przy węźle)
    "bench_empty_detour_m": 30.0,      # L2: ile metrów dłuższej drogi agent nadłoży do pustej ławki [założenie]
    "bench_empty_detour_aided_m": 10.0,  # L2: to samo dla aided (z laską) [założenie]
    "bench_adjacent_penalty_m": 200.0,   # L3: kara (m) za ławkę, na której trzeba siąść tuż obok obcego
    "bench_export": False,             # bench_results.csv (wiersz = profil × przebieg)
    # --- Moduł 7: grupy (pary, większe grupy) i dzieci (domyślnie wyłączony) ---
    # odwiedzający (bez przechodzących) dzieleni na jednostki 1–5 osób; lider decyduje o ruchu,
    # reszta idzie z nim; dzieci dodawane ponad compat_N, nie grają; członkowie nie grają ze sobą;
    # źródła i założenia: doktorat/profile_agentow/grupy_i_dzieci_propozycja_2026-12-02.md
    "group_on": False,
    # Sekcja C3 (źródła 12.12): udział jednostek o wielkości 1..5 osób: ok. 24% osób samych (Pérez-Tejera i in. 2018,
    # Barcelona: 21%), dwójki dominują wśród grup (Whyte 1980: 60–71%), jednostki jak Moussaïd i in. 2010 (46/37/10/4/3%);
    # poprzedni wektor "0.34,0.30,0.18,0.12,0.06" zostaje jako wariant wrażliwości (moduł 7 domyślnie wyłączony)
    "group_size_shares": "0.45,0.35,0.10,0.06,0.04",
    "group_speed_penalty": 0.03,       # prędkość grupy × (1 - kara × (n - 1)) (Moussaïd 2010: -0,04 m/s na osobę)
    "child_share": 0.4,                # udział grup 2+ z dzieckiem (1 dziecko w parze, 1–2 w grupie 3+) [założenie]
    "speed_factor_child": 0.8,         # mnożnik prędkości dziecka (6 lat 1,13 m/s, Rygelová 2023)
    "fatigue_factor_child": 1.0,       # zmęczenie dziecka × zmęczenie zwykłego dorosłego [założenie]
    "group_export": False,             # groups_results.csv (wiersz = typ jednostki × przebieg)
    # Moduł 8 – płeć (domyślnie wyłączony; propozycja 2.12.2026, decyzje P-a..P-g = a)
    "sex_on": False,
    "female_share": 0.5,               # udział kobiet wśród dorosłych [założenie; obserwacje 35–53%]
    "female_share_older": 0.5,         # udział kobiet wśród starszych (frail, aided) [założenie; czułość 0,4]
    "speed_factor_female": 0.95,       # prędkość kobiet × (Bohannon, Andrews 2011: K/M 0,94–0,99 do 59 lat)
    "speed_factor_female_older": 0.90,  # starsze kobiety × (K/M 0,925 w wieku 60–69, 0,90 w 70–79)
    "fatigue_factor_female": 1.0,      # zmęczenie na metr × [brak danych]
    "arrival_dist_factor_female": 1.0,  # droga do parku × (czułość 0,8: Zielona Góra 2,18 / 2,72 km)
    "female_share_alone": 0.34,        # Moduł 7: udział kobiet wśród osób samych (Barcelona 66/34)
    "female_share_with_child": 0.6,    # Moduł 7: udział kobiet wśród dorosłych w grupach z dzieckiem [założenie]
    "sex_export": False,               # sex_results.csv (wiersz = płeć × profil × przebieg)
    # --- Moduł 5: bank odwiedzających (rotacja; domyślnie wyłączony) ---
    # compat_N = cała pula odwiedzających; w parku średnio bank_present_share z nich, reszta czeka w banku.
    # Wyjście z parku nie kasuje agenta: zachowuje strategię i całą pamięć partnerów.
    "bank_on": False,
    "bank_present_share": 0.25,        # oczekiwany udział puli obecny w parku (stan ustalony)
    "bank_mean_stay": 1000,            # średnia długość wizyty w cyklach (rozkład geometryczny)
    # Moduł 5b: udział w parku zmienny w ciągu dnia i roku (wymaga bank_on; zegar jak w Module 4b)
    # s(t) = min(1, bank_present_share × visit_month_factors[thermal_month − 1] × visit_hour_factors[godzina])
    "visit_profile_on": False,
    # sezon: lato = 1, zima ok. 0,4 (Roemmich i Johnson 2014: zima 0,25 wiosny w Grand Forks;
    # Sumukadas i in. 2009: luty 0,47 czerwca u 65+); Wrocław łagodniejszy -> założenie
    "visit_month_factors": [0.4, 0.45, 0.7, 0.95, 1.05, 1.0, 1.0, 1.0, 0.9, 0.75, 0.5, 0.4],
    # godziny 0–23: szczyt przed południem i późnym popołudniem, spadek w południe (kształt jak Liang 2025,
    # Mediolan, Strava; wartości to założenie do kalibracji liczeniami w terenie)
    "visit_hour_factors": [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0, 0.9,
                           0.7, 0.7, 0.8, 0.9, 1.0, 1.0, 0.9, 0.7, 0.5, 0.3, 0.1, 0.0],
    # starsi (frail, aided): szczyt rano i przed południem, mniej wieczorem (wzorzec opisowy, wartości założone)
    "visit_hour_factors_older": [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.3, 0.6, 0.9, 1.0, 1.0, 0.9,
                                 0.6, 0.5, 0.6, 0.7, 0.7, 0.6, 0.5, 0.3, 0.15, 0.05, 0.0, 0.0],
    # pogoda (tylko przy thermal_on z plikiem): mnożnik = f(Ta scenariusza) / f(Ta dnia typowego), więc dzień
    # typowy = 1 (sezon jest już w tabeli miesięcy). f = (1 − cold·max(0, 20 − Ta)) × (1 − heat·max(0, Ta − 25)).
    # cold 0,016/°C: Klimek i in. 2022 (Ulm, 65+): czas poza domem 166 min przy Tmax ≤ 4,5 °C vs 230 min > 20,5 °C;
    # próg 25 °C: tamże szczyt czasu chodu ok. 25 °C; heat 0,03/°C (starsi 0,06) to założenie (kierunek: McKenna 2023)
    "visit_weather_on": True,
    "visit_cold_slope": 0.016,
    "visit_heat_t": 25.0,
    "visit_heat_slope": 0.03,
    "visit_heat_slope_older": 0.06,
    # G3 TG2 (Togo i in. 2005: optimum aktywności starszych ok. 17 °C średniej dobowej): progi krzywej f osobno
    # dla starszych (frail, aided); −1 = jak dla wszystkich. Wariant TG2: cold_t_older 17, heat_t_older 20.
    "visit_cold_t": 20.0,              # próg zimna f (dotąd stałe 20 °C w kodzie)
    "visit_cold_t_older": -1.0,
    "visit_heat_t_older": -1.0,
    # G3 NK2 (Nikolopoulou i in. 2001: temperatura neutralna zależy od ostatnich ok. 6 dni): przy scenariuszach
    # całorocznych progi f dla Ta scenariusza przesunięte o visit_adapt_slope · (T6 − T6 dnia typowego);
    # −999 = wyłączone (domyślnie). Nachylenie 0,33 jak w modelu adaptacyjnym EN 16798-1 [założenie dla zewnątrz].
    "visit_t_ref6": -999.0,            # średnia Ta z 6 poprzednich dni scenariusza (°C)
    "visit_t_ref6_typ": -999.0,        # ta sama średnia dla dnia typowego miesiąca (°C)
    "visit_adapt_slope": 0.33,
    # --- Moduł 5c: każdy agent sam decyduje o wejściu (visit_mode = "agent"; wymaga bank_on i visit_profile_on) ---
    # wejście z domu: p = 1 − exp(−λ_i(t)), λ_i(t) = λ₀_g · a_i · H_g(h) · S(m) · W_g(Ta) · G_g(dzień, h) · D_g(t) · X_płeć
    # (tabele H, S i funkcja W jak w 5b); wyjście: p = 1 − exp(−μ_i(t)), μ = 1 / pobyt_g, przy upale × 1 / W_stay
    "visit_mode": "pool",               # "pool" = Moduł 5b (pula, dotąd) | "agent" = Moduł 5c (decyzja agenta)
    "visit_calib": "share",             # "share": λ₀ dobrane tak, by średni udział w parku = bank_present_share;
                                        # "rate": λ₀ z liczby wyjść na dzień (liczba w parku jest wynikiem)
    "visit_rate_per_day": 0.135,        # rate: wejścia na jednostkę na dzień, dorośli (GUS BCL 2023: spaceruje ok. 13,5% osób 20–59)
    "visit_rate_per_day_older": 0.254,  # rate: starsi (frail, aided) (GUS BCL 2023: 25,4% osób 65+)
    "visit_older_share": -1.0,          # share: docelowy udział starszych wśród obecnych; −1 = jak w puli (W-r b/c:
                                        # Staszica 0,29, Południowy 0,36, Grabiszyński 0,37, Szczytnicki 0,38, Zachodni 0,41)
    "visit_park": "",                   # W-r c: park -> domyślny udział starszych wśród obecnych (gdy visit_older_share = −1);
                                        # "" = bez; wartości z tabele_wejsciowe_5c.py (spis 2021 × GUS BCL 2023)
    "visit_share_ref": "5b",            # cel share: "5b" = średnia s(t) z 5b w oknie dnia (ta sama średnia liczba osób
                                        # co w 5b, osobno zwykli i starsi); "share" = bank_present_share wprost
    "visit_stay_factor_older": 1.0,     # średni pobyt starszych × średni pobyt [założenie]
    # Sekcja C2 (źródła 12.12): średni pobyt w 5c w minutach; 60 min (Ma, Brindley i Lange 2024; wrażliwość 30–90);
    # −1 = bank_mean_stay w cyklach (jak przed 12.12). Bank bez 5c (TGIS, Cities) dalej używa bank_mean_stay = 1000.
    "visit_stay_min": 60.0,
    "visit_propensity_sigma": 0.5,      # a_i ~ lognormalny, średnia 1 (W-d) [założenie; wrażliwość 0–1]
    "visit_day_type": "workday",        # "workday" | "free": dostępność czasowa G (W-f); w wolny G = 1
    # G w dzień roboczy (godziny 0–23) [założenie: ok. 60% dorosłych 20–64 pracuje 8–16, GUS BCL 2023 do sprawdzenia]
    "visit_avail_workday": [1.0] * 8 + [0.4] * 8 + [1.0] * 8,
    "visit_avail_workday_older": [1.0] * 24,
    "visit_avail_workday_child": [1.0] * 8 + [0.05] * 6 + [1.0] * 10,   # szkoła 8–14 (dzieci w grupie i samodzielne)
    "visit_child_alone_share": 0.0,     # W-g: udział samotnych dorosłych (sam, nie starszy) zamienionych na dzieci
                                        # przychodzące same (ok. 10+ lat) [założenie; źródło do znalezienia]
    "visit_hour_factors_youth": [0.0] * 7 + [0.2, 0.3, 0.3, 0.4, 0.4, 0.5, 0.7, 1.0, 1.0, 1.0, 1.0, 0.8, 0.5, 0.2, 0.0,
                                         0.0, 0.0],   # dzieci samodzielne: po szkole [założenie]
    "visit_heat_stay_on": True,         # W-i (S): upał skraca cały pobyt: W_stay = max(0,3; 1 − k·max(0, Ta − visit_heat_t)),
                                        # względem dnia typowego; k = visit_heat_slope(_older) [założenie, kierunek Klimek 2022]
    "visit_sex_factor_female": 1.0,     # W-h: mnożnik λ kobiet (tylko sex_on), domyślnie 1, tylko wrażliwość
    # W-m..W-p: ciemność; D = 1 w dzień, liniowo do dark_d między zachodem a końcem zmierzchu cywilnego (i rano od świtu
    # cywilnego do wschodu); d = 0,62 (Uttley i Fotios 2017); tabele: środek miesiąca, Wrocław 2026, czas lokalny (NOAA)
    "dark_visit_on": False,
    "dark_d": 0.62,
    "dark_d_female": -1.0,              # W-o (wrażliwość): ONS, wersja A 0,54; −1 = dark_d
    "dark_d_male": -1.0,                # ONS, wersja A 0,70; −1 = dark_d
    "sun_dawn_by_month": [7.188, 6.54, 5.589, 5.397, 4.366, 3.823, 4.148, 4.999, 5.865, 6.666, 6.517, 7.151],
    "sun_rise_by_month": [7.825, 7.112, 6.138, 5.98, 5.044, 4.6, 4.884, 5.621, 6.421, 7.222, 7.125, 7.812],
    "sun_set_by_month": [16.192, 17.092, 17.912, 19.757, 20.554, 21.13, 21.038, 20.271, 19.153, 18.028, 16.1, 15.753],
    "sun_dusk_by_month": [16.829, 17.665, 18.461, 20.34, 21.232, 21.907, 21.774, 20.892, 19.71, 18.583, 16.707,
                          16.414],
    # W-s: dzienne limity; po przekroczeniu jednostka kończy wizytę i tego dnia nie wraca
    "visit_cap_on": True,
    "visit_cap_walk_min": [145.0, 120.0, 100.0],   # marsz (w parku, bez odpoczynku): zwykli, frail, aided (P99 NHANES)
    "visit_cap_stay_min": 180.0,        # pobyt w parku na dzień (GUS BCL 2023: średnio 1:23 h u 65+, P96 przy σ 0,5)
    "visit_export": False,              # visit_results.csv (wiersz = profil × przebieg)
    # W-t a (S, 4.12.2026): pula dzienna z izochron 15 min. Liczba agentów = Σ_g mieszkańcy_g × udział parku_g (Huff)
    # × p_dnia,g (GUS BCL 2023: visit_rate_per_day(_older)) × S(m) / średnia S × visit_pool_headroom; 1 agent = 1 osoba.
    # Każda jednostka idzie dziś z p = M_w,g / headroom (M_w = pogoda: ∫f scenariusza / ∫f bez pogody) i wchodzi raz,
    # o porze losowanej z f_g(t) = H·G·D (·W); wychodzi jak w 5c (μ, limity W-s) i tego dnia nie wraca.
    # Nadpisuje compat_N (albo skaluje nb_*) i frail_share + aided_share (udział starszych w puli).
    "visit_pool": "",                   # "" = pula z compat_N / nb_* (dotąd) | "isochrone" = W-t a (wymaga visit_park)
    "visit_catchment_share": -1.0,      # udział mieszkańców izochrony chodzących do TEGO parku; −1 = Huff wg parku
    "visit_pool_population": 0,         # mieszkańcy < 65 lat w izochronie 1200 m; 0 = wg visit_park
    "visit_pool_population_older": 0,   # mieszkańcy 65+ w izochronie 900 m (spis 2021); 0 = wg visit_park
    "visit_pool_headroom": 1.25,        # zapas puli na dni cieplejsze od typowego (M_w > 1); koszt: osoby, które dziś nie idą
    # R5 (S 7.12.2026, przegląd ABM, Picascia & Mitchell 2022 Health & Place 73:102729): tolerancja składu odwiedzających.
    # Jednostka z grupy wrażliwej (visit_social_groups) ma tolerancję t_i ~ N(mu, sd): największy udział „innych” (inna
    # wartość visit_social_attr) wśród obecnych w parku, jaki akceptuje. Przy wyjściu porównuje średni udział innych w czasie
    # wizyty z t_i: powyżej → mnożnik skłonności m_i × (1 − a_down), inaczej m_i × (1 + a_up), m_i w [m_min, 1]
    # (powrót do skalibrowanej skłonności, nie ponad nią; u Picascii bez górnej granicy). λ_i i p puli × m_i.
    # Działa w następnych wejściach tego dnia i w kolejnych dniach (przebiegi wielodniowe, W-e). Wymaga visit_mode = agent.
    "visit_social_on": False,
    "visit_social_attr": "age",         # "age" = profil wizyty (regular / older / youth) | "sex" = F / M (wymaga sex_on)
    "visit_social_groups": ["older"],   # wartości atrybutu jednostek wrażliwych (age: regular/older/youth; sex: F/M)
    "visit_social_tol_mu": 0.5,         # Picascia: średnia t 0,3–0,7 (wrażliwość), sd 0,05
    "visit_social_tol_sd": 0.05,
    "visit_social_a_down": 0.25,        # Picascia a = 0,25
    "visit_social_a_up": 0.25,
    "visit_social_m_min": 0.05,
    # Moduł 5d (scenariusz wielodniowy, S 21.12.2026; domyślnie wyłączony): wizyta, w której energia (najniższa w grupie)
    # spadła do exhaust_leave_energy, obniża mnożnik skłonności m5d_i × (1 − beta); m5d_i wraca do 1 z czasem
    # połowicznego zaniku halflife dni (na początku każdego dnia). λ_i i p puli × m5d_i. Siła i czas trwania BEZ źródła
    # (literatura: metodyka/MOD-NOT_2026-12-21_r01_mechanizmy-wielodniowe-literatura.md) – tylko przegląd wartości.
    # Wymaga visit_mode = agent i rest_on.
    "visit_memory_on": False,
    "visit_memory_beta": 0.3,
    "visit_memory_halflife": 7.0,
    # --- Moduł 6: ruch z wejściami i celami (movement_mode = "destinations"; domyślnie wyłączony) ---
    # agent wchodzi wejściem, idzie najkrótszą drogą do kolejnych celów, zostaje w każdym na chwilę,
    # potem idzie do najbliższego wejścia i wychodzi (z bankiem: do banku; bez banku: wraca innym wejściem)
    "dest_file": "",                   # GeoJSON z punktami celów (ławki, place zabaw); pusty = dest_count węzłów
    "dest_count": 10,
    "dest_placement": "random",        # "random" | "dispersed" | "central" | "peripheral" (gdy brak pliku)
    "dest_dwell": 200,                 # średni pobyt w celu (cykle, rozkład wykładniczy)
    "dest_per_visit": 2.0,
    "dest_share": 1.0,                 # udział odwiedzających z celami; reszta błądzi losowo (spacer bez celu)             # średnia liczba celów na wizytę (rozkład geometryczny, min. 1)
    # wejścia: plik GeoJSON z punktami albo obrysem parku (wielokąt / warstwa boundary);
    # przy obrysie wejściem jest węzeł wewnątrz, z którego ścieżka wychodzi poza obrys,
    # albo ślepy koniec najwyżej entrance_dist m od obrysu
    "entrance_file": "",
    "entrance_dist": 20.0,
    # odległość przy szukaniu partnera: "euclid" (linia prosta, jak dotąd) albo "network" (po ścieżkach)
    "partner_distance": "euclid",
    # obejście wokół parku (warstwa "bypass" w entrance_file): korzystają z niego tylko przechodzący
    "bypass_on": False,
    # udział przechodzących: wchodzą jednym wejściem i idą najkrótszą drogą do przeciwległego (0 = brak)
    "through_share": 0.0,
    # Z11: tryb przechodzących (biegacze, rowerzyści); 0 = wszyscy idą pieszo jak dotąd
    "through_run_share": 0.0,          # udział biegaczy wśród przechodzących
    "through_bike_share": 0.0,         # udział rowerzystów wśród przechodzących
    "speed_factor_run": 1.0,           # mnożnik prędkości biegacza (ok. 2,3 ≈ 11 km/h; Smyth i Lawlor 2021, Strava:
                                       # 9,8–10,9 km/h w treningu maratończyków, więc górna granica)
    "speed_factor_bike": 1.0,          # mnożnik prędkości rowerzysty (ok. 4 ≈ 19 km/h; Pazdan i Kieć 2023, Kraków:
                                       # 18,6 km/h na ciągach pieszo-rowerowych)
    "fatigue_factor_run": 1.0,         # mnożnik zmęczenia na metr – biegacze (1 = jak pieszy)
    "fatigue_factor_bike": 1.0,        # mnożnik zmęczenia na metr – rowerzyści (1 = jak pieszy)
    "fast_regular_only": False,        # True = biegacze/rowerzyści tylko wśród profilu regular (frail/aided idą)
    "fast_play": "play",               # "play" = grają jak wszyscy; "skip" = nie grają, pieszy, który ich wylosuje,
                                       # w tym cyklu nie gra; "exclude" = niewidoczni dla gry
    "run_loop": False,                 # biegacz: pętla przez 2–4 cele bez postoju zamiast przejścia na wprost
    # ruch: True = reszta dystansu cyklu przechodzi przez węzeł na następną krawędź
    # (False = jak dotąd: agent zatrzymuje się w węźle do końca cyklu)
    "move_carry_over": False,
    # --- Moduł 4b: temperatura, słońce i cień (działa tylko przy rest_on; domyślnie wyłączony) ---
    # zegar doby: cykl -> godzina w oknie [clock_start_hour, clock_end_hour), po końcu okna od początku
    "thermal_on": False,
    "thermal_file": "",                # CSV z thermal_prep.py (scenario, month, hour, t_air, utci_shade, utci_sun, ...)
    "thermal_scenario": "typowy",      # typowy | pogodny | upal
    "thermal_month": 7,
    "clock_start_hour": 6.0,           # okno dnia w parku 6–22 (decyzja S 2.12: przebieg = cały dzień)
    "clock_end_hour": 22.0,
    "thermal_full_day": True,          # przy thermal_on: end_cycle = jedno okno dnia (bez zawijania zegara)
    "cycle_seconds": 1.5,              # czas cyklu (2 m na cykl = ok. 1,33 m/s; jak suplement CEUS)
    "thermal_t_air": 20.0,             # bez pliku: stała temperatura powietrza
    "thermal_sun_gain": 8.0,           # bez pliku: UTCI w słońcu = t_air + sun_gain (założenie)
    "thermal_leaf_on": True,           # bez pliku: liście na drzewach
    # T1: udział chcących cienia p = 1 / (1 + exp(-(t_air - shade_t50) / shade_slope)) (Xue i in. 2021)
    "shade_t50": 27.0,
    "shade_slope": 4.5,
    "shade_t50_shift_frail": 0.0,      # przesunięcie T50 dla starszych (analiza wrażliwości)
    "shade_t50_shift_aided": 0.0,
    "bench_thermal_w": 1.0,            # waga dopasowania cieplnego ławki (0 = bez T1)
    "bench_detour_m": 50.0,            # ile metrów dłuższej drogi wart jest w pełni dopasowany cieplnie odpoczynek
    "bench_detour_m_aided": 20.0,
    "bench_sun_default": 0.5,          # udział słońca strefy bez pól sun_summer / sun_spring
    # T2: odpoczynek w strefie niedopasowanej (dopasowanie < 0,5) kończy się wcześniej
    "dwell_mismatch_factor": 0.5,      # udział odzysku od rest_threshold do rest_target (1 = bez T2)
    # T3: zmęczenie × (1 + k × max(0, UTCI - utci_heat_threshold)); UTCI na odcinku wg cienia (pole shade)
    "utci_heat_threshold": 26.0,           # dolna granica „moderate heat stress” UTCI 26–32 °C (Bröde i in. 2012)
    "k_heat_regular": 0.004,
    "k_heat_frail": 0.008,
    "k_heat_aided": 0.015,
    "path_shade_default": 0.0,         # udział cienia odcinka bez pola shade (latem) / shade_leafless (bez liści)
    "thermal_export": False,           # thermal_results.csv
    # T5 (R1 przeglądu ABM 7.12): koszt trasy w słońcu (Melnikov i in. 2022, Sci Rep 12:2441); wymaga thermal_on
    # długość postrzegana = L · (1 + (β − 1) · s), s = 1 − ρ · cień odcinka (Melnikov 2022); β = 1 -> bez zmian
    "route_sun_on": False,
    "route_sun_beta": 1.0,             # β słońca (Singapur 1,16); PR-b a: do kalibracji z Z8, domyślnie 1
    "route_sun_beta_older": -1.0,      # β starszych (frail, aided); < 0 = jak route_sun_beta (wiosną hipoteza < 1)
    "route_sun_tree_rho": 0.5,         # ρ: ulga cienia drzewa względem cienia budynku; odcinek w cieniu drzewa liczy się
                                       # jak (1 − ρ) słońca (Melnikov i in. 2022, ryc. 3f: E[ρ] = 0,50)
    "route_sun_walk_w": 1.0,           # spacer bez celu: logit −(β − 1) · s · walk_w (0 = tylko drogi do ławek i celów)
    "route_sun_min_dutci": 0.5,        # słońce „jest”, gdy UTCI słońce − cień > tyle °C (noc i zmierzch: bez T5)
    # T6 (R3 przeglądu): cień wydłuża pobyt na ławce (Nguyen i in. 2026: ×1–3,5; Li 2024: starsi optimum 60%)
    "dwell_shade_on": False,
    "dwell_shade_max": 2.0,            # mnożnik pobytu przy pełnym komforcie (wrażliwość 1–3,5)
    "dwell_shade_opt_older": 0.6,
    # G3 NS4 (Nikolopoulou i Steemers 2003: dłuższy pobyt, gdy jest wybór słońce/cień): komfort T6 = najlepsza
    # strefa w promieniu (m, w linii prostej od węzła ławki); 0 = tylko ta ławka (dotąd)
    "dwell_reach_m": 0.0,      # starsi: komfort max przy tym udziale cienia ławki
    "shade_export": False,             # shade_results.csv (T5, T6)
    # --- Moduł 9: hałas, powietrze, atraktory (decyzje H, P, R; domyślnie wyłączony) ---
    # dane: web/parki/srodowisko/ z env_prep.py (sieć z polami noise_db, att_stop_n; ławki z noise_db, att_<typ>)
    "noise_on": False,                 # hałas (SMH 2022, suma LDWN; H-a a, H-g a: stała mapa)
    "noise_default_db": 50.0,          # odcinek / ławka bez wartości (poniżej progu mapy 55 dB)
    "noise_l0": 55.0,                  # N1: próg „cichego obszaru” (dB)
    "noise_beta_bench": 0.05,          # N1: waga ławki × exp(−β·max(0, L − L0)); wrażliwość 0–0,1 (H-b a)
    "noise_beta_path": 0.05,           # N1: logit wyboru odcinka −β·max(0, L − L0)
    "noise_recovery_on": True,         # N2: odzysk energii × r(L) (Alvarsson 2010; H-c a)
    "noise_r_lo": 50.0,                # N2: r = 1 do noise_r_lo dB,
    "noise_r_hi": 80.0,                #     liniowo do noise_r_min przy noise_r_hi dB, dalej stałe
    "noise_r_min": 0.63,
    "noise_l0_shift_older": 0.0,       # H-f a: jedna krzywa; wrażliwość: starsi L0 − 3 dB
    "noise_r_older_female_mult": 1.0,  # H-f a: wrażliwość: starsze kobiety (1 − r) × 1,3
    "noise_visit_beta": 0.0,           # N4 (H-e b): tylko wrażliwość; λ × exp(−β·max(0, L_parku − L0))
    "env_bench_m": 30.0,               # N1/R1: metry drogi za jednostkę log-wagi ławki [założenie]
    "air_on": False,                   # A1 (P-a c): tylko analiza wrażliwości; mnożnik λ w Module 5c
    "air_file": "",                    # air_hourly.csv (month, hour, air_mult) z env_prep.py (P-b a)
    "air_mode": "table",               # "table" = typowy dzień miesiąca z GIOŚ; "class" = cały dzień w klasie air_class
    "air_class": 4,                    # 0 bardzo dobry … 5 bardzo zły (dzień smogowy: 4–5)
    "air_mullan": [1.0, 1.0, 0.94, 0.90, 0.78, 0.62],   # mnożnik wejść wg klasy PIJP (Mullan; przypisanie S)
    "att_on": False,                   # R1/R2: atraktory w wyborze ławki (R-c a)
    "att_w": 0.5,                      # R1: waga ławki × (1 + att_w · Σ a_typ · s_typ); wrażliwość 0–1
    "att_a_water": 1.0, "att_a_fountain": 1.0, "att_a_view": 1.0, "att_a_artwork": 0.6,
    "att_a_playground": 0.2,           # plac zabaw: reszta
    "att_a_playground_carer": 0.6,     # plac zabaw: opiekun z dzieckiem (Moduł 7)
    "att_older_mult": 1.2,             # R2: starsi (frail, aided) – woda i widok × 1,2
    "att_stop_on": False,              # R3 (R-d a): krótki postój przy atraktorze, analiza wrażliwości
    "att_stop_p": 0.1,                 # p postoju na atraktor w odległości <= 10 m od odcinka
    "att_stop_min_s": 30.0, "att_stop_max_s": 60.0,
    "env_export": False,               # env_results.csv
    # --- R4: prospect-refuge w wyborze ławki (Chun 2019; przegląd ABM 2026-12-07; domyślnie wyłączony) ---
    # dane: pole pr (0–1, percentyl PRv w parku) ławek w rest_zone_file; PRv = najdłuższa linia widoku w polu
    # 120° przed ławką / najkrótsza w pozostałych 240° (depthmapX, maska przeszkód z LiDAR GUGiK 2025)
    "pr_on": False,
    "pr_w": 0.5,                       # waga ławki × (1 + pr_w · pr) [założenie, jak att_w]; wrażliwość 0–1
    "pr_default": 0.5,                 # ławka bez pola pr (mediana parku)
    "pr_bench_m": 30.0,                # metry drogi za jednostkę log-wagi (jak env_bench_m) [założenie]
    "pr_export": False,                # pr_results.csv
    # ile cykli para nie może zagrać ponownie (życie agenta game w PD.gaml = 10); 0 = bez blokady
    "pair_cooldown": 10,
    "kin_export": False,               # family_timeseries.csv
    "vision_radius": 10,               # rdzeń zgodności 30 m: rozpoznanie osoby za dnia do ok. 22 m, twarz bezkształtna
                                       # od ok. 35 m (Fotios, Yang i Uttley 2015, s. 558–560)
    "world_size": 10,
    "payoff_R": 5.0, "payoff_P": 1.0, "payoff_T": 9.0, "payoff_S": 0.0,
    "game_type": "PD",
    "classic_start_cooperate": False,
    # tylko port Pythona: rozmiar syntetycznej sieci (gdy brak GeoJSON) - n x n węzłów co spacing m
    "synthetic_grid": 10,
    "synthetic_spacing": 60.0,
    "grid_cols": 50,
    "grid_rows": 50,
    "cell_learning_rate": 0.1,
    "selected_index": 0,
}

# parametry GUI w podziale na kategorie jak w experiment PD (etykiety z PD.gaml)
GUI_PARAMETERS = [
    ("Podgląd pamięci", [
        ("selected_index", "Wybrany agent (indeks)"),
        ("show_social_links", "Pokaż linie relacji społecznych"),
        ("social_link_threshold", "Próg rysowania linii"),
    ]),
    ("Ilości agentów", [
        ("nb_QLEARN", "Ilość agentów QLEARN"), ("nb_AQLEARN", "Ilość agentów AQLEARN"),
        ("nb_TFT", "Ilość agentów TFT"), ("nb_FTFT", "Ilość agentów FTFT"),
        ("nb_TF2T", "Ilość agentów TF2T"), ("nb_GRIM", "Ilość agentów GRIM"),
        ("nb_ALLC", "Ilość agentów ALLC"), ("nb_ALLD", "Ilość agentów ALLD"),
        ("nb_WSLS", "Ilość agentów WSLS"),
    ]),
    ("Środowisko", [
        ("real_env", "Prawdziwe środowisko"),
        ("unlimited_games", "Gry bez ograniczeń (bez blokady height)"),
        ("world_size", "Rozmiar świata (działa przy sztucznym środowisku)"),
        ("grid_cols", "Kolumny siatki"), ("grid_rows", "Wiersze siatki"),
        ("vision_radius", "Zasięg widzenia"),
        ("movement_sensitivity", "Czułość ruchu (środowisko)"),
        ("env_influence_qlearn", "Wpływ środowiska na decyzję QLEARN"),
        ("social_sensitivity_aqlearn", "Czułość społeczna AQLEARN"),
        ("social_learning_boost_aqlearn", "Wzmocnienie uczenia społecznego AQLEARN"),
        ("broken_windows_sensitivity", "Czułość na rozbitą szybę"),
        ("disorder_clamp", "Disorder ograniczony do [0, 1]"),
    ]),
    ("Gra", [
        ("game_type", "Typ gry"),
        ("payoff_T", "T (pokusa)"), ("payoff_R", "R (nagroda)"),
        ("payoff_P", "P (kara)"), ("payoff_S", "S (frajer)"),
        ("classic_start_cooperate", "TFT/TF2T/WSLS zaczynają od C"),
    ]),
    ("Moduł 1 – Dunbar", [
        ("dunbar_limit", "Limit Dunbara (0 = brak)"),
        ("partner_window", "Okno metryki partnerów (cykle)"),
    ]),
    ("Moduł 2 – ewolucja", [
        ("evolution_on", "Ewolucja strategii"),
        ("evolution_interval", "Co ile cykli"),
        ("fermi_k", "Szum selekcji K (Fermi)"),
        ("mutation_rate", "Prawdopodobieństwo mutacji"),
        ("update_rule", "Reguła aktualizacji (fermi / imitate_best)"),
        ("update_timing", "Tryb aktualizacji (sync / async)"),
        ("evolvable_characters", "Charaktery podlegające ewolucji"),
        ("well_mixed", "Populacja dobrze wymieszana (bez przestrzeni)"),
    ]),
    ("Etap 1 – zgodność", [
        ("compat_core", "Rdzeń zgodności (compat_core)"),
        ("compat_N", "Liczebność rdzenia N"),
        ("compat_mix", "Skład rdzenia"),
        ("payoff_preset", "Macierz wypłat"),
        ("compat_export", "Eksport compat_results.csv"),
        ("player_speed", "Prędkość graczy (m/cykl)"),
    ]),
    ("Warstwa projektowa", [
        ("network_variant", "Wariant sieci"),
        ("edge_removal_fraction", "Udział usuwanych krawędzi (fragmented)"),
        ("shortcut_count", "Liczba skrótów (connected)"),
        ("shortcut_max_length", "Maks. długość skrótu (m)"),
    ]),
    ("Stabilność spotkań", [
        ("encounter_window", "Okno metryki spotkań (cykle)"),
    ]),
    ("Moduł 3 – pokrewieństwo", [
        ("kin_on", "Rodziny (wymaga ewolucji)"),
        ("payoff_mode", "Tryb wypłat"),
        ("b", "b (korzyść)"), ("c", "c (koszt)"),
        ("family_size", "Wielkość rodziny"), ("family_r", "r w rodzinie"),
        ("kin_spatial_clustering", "Skupienie przestrzenne rodzin"),
        ("kin_strategy_correlation", "Korelacja strategii w rodzinie"),
        ("kin_imitation_bias", "Imitacja krewnych"),
        ("kin_matching_prob", "α: dobór krewnych (well_mixed)"),
        ("kin_matching_mode", "Dobór α: rodzina / strategia"),
        ("fitness_mode", "Dopasowanie"), ("inclusive_variant", "Wariant inclusive"),
    ]),
    ("Moduł 4 – strefy odpoczynku", [
        ("rest_on", "Strefy odpoczynku i zmęczenie"),
        ("rest_zone_count", "Liczba stref"),
        ("rest_zone_placement", "Rozmieszczenie stref"),
        ("rest_zone_file", "Plik stref (GeoJSON, np. ławki z OSM)"),
        ("frail_share", "Udział osób starszych / schorowanych"),
        ("fatigue_regular_mean", "Zmęczenie na 100 m – zwykli (średnia)"),
        ("fatigue_regular_sd", "Zmęczenie – zwykli (odch. std.)"),
        ("fatigue_frail_mean", "Zmęczenie na 100 m – starsi (średnia)"),
        ("fatigue_frail_sd", "Zmęczenie – starsi (odch. std.)"),
        ("rest_threshold", "Próg energii: szukaj strefy"),
        ("rest_recovery", "Odzysk energii na cykl"),
        ("rest_target", "Energia: koniec odpoczynku"),
        ("exhaust_on", "4d: skutki wyczerpania"),
        ("exhaust_speed_min", "4d: prędkość przy energii 0 (×)"),
        ("exhaust_leave_on", "4d: wyczerpany kończy wizytę (5c)"),
        ("exhaust_leave_energy", "4d: próg energii końca wizyty"),
        ("exhaust_stand_on", "4d: odpoczynek na stojąco zamiast końca wizyty"),
        ("exhaust_stand_recovery", "4d: odzysk na stojąco (× odzysk na ławce)"),
    ]),
    ("Profile wieku (Moduł 4)", [
        ("speed_factor_frail", "Mnożnik prędkości – starsi"),
        ("aided_share", "Udział starszych z laską"),
        ("fatigue_aided_mean", "Zmęczenie na 100 m – z laską (średnia)"),
        ("fatigue_aided_sd", "Zmęczenie – z laską (odch. std.)"),
        ("speed_factor_aided", "Mnożnik prędkości – z laską"),
        ("dest_dwell_factor_frail", "Mnożnik pobytu w celu – starsi"),
        ("dest_dwell_factor_aided", "Mnożnik pobytu w celu – z laską"),
        ("rest_recovery_frail", "Odzysk energii – starsi (< 0 = jak wszyscy)"),
        ("rest_recovery_aided", "Odzysk energii – z laską (< 0 = jak wszyscy)"),
        ("arrival_energy", "Energia na wejściu (uniform / distance)"),
        ("arrival_dist_mean", "Średnia droga do parku (m)"),
        ("arrival_dist_mean_frail", "Droga do parku – starsi (m, < 0 = jak wszyscy)"),
        ("arrival_dist_mean_aided", "Droga do parku – z laską (m, < 0 = jak wszyscy)"),
        ("arrival_transit_share", "Udział przyjazdów komunikacją"),
        ("arrival_transit_dist", "Droga od przystanku (m)"),
        ("profile_export", "Eksport profiles_results.csv"),
    ]),
    ("Moduł 4c – wybór ławki", [
        ("bench_choice_on", "Wybór ławki (pusta najpierw, odstęp od obcych)"),
        ("bench_seats", "Miejsca na ławce"),
        ("bench_empty_detour_m", "Nadłożenie drogi do pustej ławki (m)"),
        ("bench_empty_detour_aided_m", "Nadłożenie do pustej ławki – z laską (m)"),
        ("bench_adjacent_penalty_m", "Kara za miejsce tuż obok obcego (m)"),
        ("bench_export", "Eksport bench_results.csv"),
    ]),
    ("Moduł 7 – grupy i dzieci", [
        ("group_on", "Grupy i dzieci"),
        ("group_size_shares", "Udział jednostek 1–5 osób"),
        ("group_speed_penalty", "Spadek prędkości na osobę w grupie"),
        ("child_share", "Udział grup z dzieckiem (wśród 2+)"),
        ("speed_factor_child", "Mnożnik prędkości – dziecko"),
        ("fatigue_factor_child", "Mnożnik zmęczenia – dziecko"),
        ("group_export", "Eksport groups_results.csv"),
    ]),
    ("Moduł 8 – płeć", [
        ("sex_on", "Płeć agentów"),
        ("female_share", "Udział kobiet"),
        ("female_share_older", "Udział kobiet – starsi"),
        ("speed_factor_female", "Mnożnik prędkości – kobiety"),
        ("speed_factor_female_older", "Mnożnik prędkości – starsze kobiety"),
        ("fatigue_factor_female", "Mnożnik zmęczenia – kobiety"),
        ("arrival_dist_factor_female", "Mnożnik drogi do parku – kobiety"),
        ("female_share_alone", "Udział kobiet wśród osób samych (grupy)"),
        ("female_share_with_child", "Udział kobiet w grupach z dzieckiem"),
        ("sex_export", "Eksport sex_results.csv"),
    ]),
    ("Moduł 5 – bank odwiedzających", [
        ("bank_on", "Rotacja odwiedzających (bank)"),
        ("bank_present_share", "Udział puli obecny w parku"),
        ("bank_mean_stay", "Średnia długość wizyty (cykle)"),
        ("visit_profile_on", "Liczba odwiedzających zależna od godziny i miesiąca"),
    ]),
    ("Moduł 5c – decyzja o wyjściu do parku", [
        ("visit_mode", "Tryb odwiedzin (pool / agent)"),
        ("visit_calib", "Kalibracja λ₀ (share / rate)"),
        ("visit_rate_per_day", "Wejścia na dzień – dorośli (rate)"),
        ("visit_rate_per_day_older", "Wejścia na dzień – starsi (rate)"),
        ("visit_older_share", "Udział starszych wśród obecnych (−1 = wg parku albo jak w puli)"),
        ("visit_park", "Park (udział starszych, W-r)"),
        ("visit_share_ref", "Cel udziału (5b / share)"),
        ("visit_propensity_sigma", "Rozrzut skłonności a_i (σ)"),
        ("visit_day_type", "Typ dnia (workday / free)"),
        ("visit_child_alone_share", "Udział dzieci przychodzących same"),
        ("visit_heat_stay_on", "Upał skraca pobyt"),
        ("dark_visit_on", "Ciemność zmniejsza wejścia"),
        ("dark_d", "Mnożnik wejść po zmroku"),
        ("visit_cap_on", "Dzienne limity marszu i pobytu"),
        ("visit_cap_stay_min", "Limit pobytu (min/dzień)"),
        ("visit_export", "Eksport visit_results.csv"),
        ("visit_pool", "Pula (\"\" / isochrone, W-t)"),
        ("visit_catchment_share", "Udział mieszkańców chodzących do parku (−1 = Huff)"),
        ("visit_pool_population", "Mieszkańcy < 65 w 1200 m (0 = wg parku)"),
        ("visit_pool_population_older", "Mieszkańcy 65+ w 900 m (0 = wg parku)"),
        ("visit_pool_headroom", "Zapas puli (pogoda)"),
        ("visit_social_on", "R5: tolerancja składu odwiedzających"),
        ("visit_social_attr", "R5: atrybut (age / sex)"),
        ("visit_social_tol_mu", "R5: średnia tolerancja t"),
        ("visit_social_a_down", "R5: spadek skłonności po przekroczeniu"),
        ("visit_memory_on", "5d: zniechęcenie po wyczerpaniu (wielodniowe)"),
        ("visit_memory_beta", "5d: spadek skłonności po wyczerpaniu (β)"),
        ("visit_memory_halflife", "5d: czas połowicznego powrotu (dni)"),
    ]),
    ("Moduł 6 – wejścia i cele ruchu", [
        ("movement_mode", "Tryb ruchu (default / destinations)"),
        ("dest_file", "Plik celów (GeoJSON z punktami)"),
        ("dest_count", "Liczba celów (bez pliku)"),
        ("dest_placement", "Rozmieszczenie celów (bez pliku)"),
        ("dest_dwell", "Średni pobyt w celu (cykle)"),
        ("dest_per_visit", "Średnia liczba celów na wizytę"),
        ("dest_share", "Udział odwiedzających z celami"),
        ("entrance_file", "Plik wejść lub obrysu parku (GeoJSON)"),
        ("entrance_dist", "Wejście: odległość od obrysu (m)"),
        ("partner_distance", "Odległość do partnera (euclid / network)"),
        ("bypass_on", "Obejście wokół parku (warstwa bypass)"),
        ("through_share", "Udział przechodzących przez park"),
        ("through_run_share", "Biegacze wśród przechodzących"),
        ("through_bike_share", "Rowerzyści wśród przechodzących"),
        ("speed_factor_run", "Mnożnik prędkości – biegacze"),
        ("speed_factor_bike", "Mnożnik prędkości – rowerzyści"),
        ("fatigue_factor_run", "Mnożnik zmęczenia – biegacze"),
        ("fatigue_factor_bike", "Mnożnik zmęczenia – rowerzyści"),
        ("fast_regular_only", "Szybcy tylko wśród profilu regular"),
        ("fast_play", "Szybcy a gra (play / skip / exclude)"),
        ("run_loop", "Biegacze: pętla przez cele"),
        ("move_carry_over", "Ruch: reszta dystansu przez węzeł"),
    ]),
    ("Moduł 4b – temperatura i ławki", [
        ("thermal_on", "Temperatura, słońce i cień"),
        ("thermal_file", "Plik godzinowy (CSV z thermal_prep.py)"),
        ("thermal_scenario", "Scenariusz pogody"), ("thermal_month", "Miesiąc"),
        ("clock_start_hour", "Zegar: początek okna (h)"), ("clock_end_hour", "Zegar: koniec okna (h)"),
        ("thermal_full_day", "Przebieg = cały dzień (end_cycle z okna)"),
        ("cycle_seconds", "Długość cyklu (s)"),
        ("thermal_t_air", "Temperatura bez pliku (°C)"), ("thermal_sun_gain", "UTCI słońce - cień bez pliku"),
        ("thermal_leaf_on", "Liście bez pliku"),
        ("shade_t50", "T50: połowa chce cienia (°C)"), ("shade_slope", "Nachylenie krzywej cienia (°C)"),
        ("shade_t50_shift_frail", "Przesunięcie T50 – starsi"), ("shade_t50_shift_aided", "Przesunięcie T50 – z laską"),
        ("bench_thermal_w", "Waga dopasowania cieplnego ławki"),
        ("bench_detour_m", "Nadłożenie drogi do dopasowanej ławki (m)"),
        ("bench_detour_m_aided", "Nadłożenie drogi – z laską (m)"),
        ("bench_sun_default", "Słońce strefy bez danych"),
        ("dwell_mismatch_factor", "Odpoczynek przy niedopasowanej ławce"),
        ("utci_heat_threshold", "Próg UTCI zmęczenia (°C)"),
        ("k_heat_regular", "k upału – zwykli"), ("k_heat_frail", "k upału – starsi"), ("k_heat_aided", "k upału – z laską"),
        ("path_shade_default", "Cień odcinka bez danych"),
        ("thermal_export", "Eksport thermal_results.csv"),
        ("route_sun_on", "T5: koszt trasy w słońcu"), ("route_sun_beta", "T5: β słońca"),
        ("route_sun_beta_older", "T5: β starszych (< 0 = jak wszyscy)"),
        ("route_sun_tree_rho", "T5: ρ cienia drzewa"), ("route_sun_walk_w", "T5: waga słońca w spacerze"),
        ("route_sun_min_dutci", "T5: próg słońca (UTCI, °C)"),
        ("dwell_shade_on", "T6: cień wydłuża pobyt"), ("dwell_shade_max", "T6: mnożnik pobytu max"),
        ("dwell_shade_opt_older", "T6: optimum cienia – starsi"),
        ("dwell_reach_m", "NS4: zasięg wyboru cienia przy ławce (m, 0 = wył.)"),
        ("shade_export", "Eksport shade_results.csv"),
    ]),
    ("Moduł 9 – hałas, powietrze, atraktory", [
        ("noise_on", "Hałas (mapa akustyczna 2022)"),
        ("noise_l0", "Próg hałasu L0 (dB)"),
        ("noise_beta_bench", "β hałasu – ławka"), ("noise_beta_path", "β hałasu – ścieżka"),
        ("noise_recovery_on", "Hałas spowalnia odpoczynek r(L)"),
        ("noise_r_min", "r przy 80 dB"),
        ("noise_l0_shift_older", "Przesunięcie L0 – starsi (dB)"),
        ("noise_r_older_female_mult", "Mnożnik (1 − r) – starsze kobiety"),
        ("noise_visit_beta", "β hałasu parku w wejściach (wrażliwość)"),
        ("env_bench_m", "Metry drogi za log-wagę ławki"),
        ("air_on", "Powietrze w wejściach (wrażliwość)"),
        ("air_file", "Plik powietrza (air_hourly.csv)"),
        ("air_mode", "Powietrze: table / class"), ("air_class", "Klasa PIJP dnia (class)"),
        ("att_on", "Atraktory w wyborze ławki"), ("att_w", "Waga atraktorów"),
        ("att_older_mult", "Starsi: woda i widok ×"),
        ("att_stop_on", "Krótki postój przy atraktorze"), ("att_stop_p", "p postoju"),
        ("env_export", "Eksport env_results.csv"),
    ]),
    ("R4 – prospect-refuge ławki", [
        ("pr_on", "Prospect-refuge w wyborze ławki"), ("pr_w", "Waga PR"),
        ("pr_default", "PR ławki bez danych"), ("pr_bench_m", "Metry drogi za log-wagę PR"),
        ("pr_export", "Eksport pr_results.csv"),
    ]),
    ("Diagnostyka", [
        ("timeseries_export", "Eksport szeregów czasowych"),
        ("sample_interval", "Co ile cykli próbka"),
        ("perf_log", "Pomiar czasu cyklu"),
        ("perf_interval", "Okno pomiaru (cykle)"),
        ("regression_export", "Eksport odcisku regresyjnego"),
        ("regression_cycle", "Cykl odcisku"),
    ]),
]
GAME_TYPES = ["PD", "weak_PD", "snowdrift"]
PAYOFF_PRESETS = {
    "PD_classic": ("PD", dict(payoff_T=9.0, payoff_R=5.0, payoff_P=1.0, payoff_S=0.0)),
    "weak_PD": ("weak_PD", dict(payoff_T=1.6, payoff_R=1.0, payoff_P=0.0, payoff_S=0.0)),
    "snowdrift": ("snowdrift", dict(payoff_T=4.0, payoff_R=3.0, payoff_S=2.0, payoff_P=0.0)),
}


class ModelError(Exception):
    """Odpowiednik `error` w GAML."""


# Moduł 5c, W-r: udział starszych wśród spacerowiczów wg parku (65+ w 900 m × skłonność do spaceru, GUS BCL 2023)
VISIT_PARK_OLDER_SHARE = {"staszica": 0.290, "poludniowy": 0.362, "grabiszynski": 0.365, "szczytnicki": 0.378,
                          "zachodni": 0.413}

# W-t a: mieszkańcy izochron sieciowych (< 65 w 1200 m, 65+ w 900 m; spis 2021) i udział Huffa (< 65, 65+)
# (doktorat/profile_agentow/wejscia_5c_wdrozenie/tabele_wejsciowe_5c.py, pula_odwiedzajacych/huff_udzialy.py)
VISIT_POOL_POP = {"staszica": (27415, 3716), "poludniowy": (23056, 4483), "grabiszynski": (14836, 2899),
                  "szczytnicki": (22063, 4827), "zachodni": (24459, 6813)}
VISIT_CATCHMENT_PARK = {"staszica": (0.326, 0.507), "poludniowy": (0.488, 0.706), "grabiszynski": (0.660, 0.740),
                        "szczytnicki": (0.730, 0.801), "zachodni": (0.657, 0.705)}

# Moduł 5c: węzły i wagi kwadratury Gaussa–Hermite'a (9 punktów)
_GH9 = [(-3.1909932017815276, 3.960697726326438e-05), (-2.266580584531843, 0.004943624275536947),
        (-1.468553289216668, 0.08847452739437657), (-0.7235510187528376, 0.4326515590025558),
        (0.0, 0.7202352156060509), (0.7235510187528376, 0.4326515590025558),
        (1.468553289216668, 0.08847452739437657), (2.266580584531843, 0.004943624275536947),
        (3.1909932017815276, 3.960697726326438e-05)]


class Params:
    def __init__(self, **overrides):
        self.__dict__.update({k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()})
        for k, v in overrides.items():
            if k not in DEFAULTS:
                raise KeyError("Nieznany parametr: " + k)
            setattr(self, k, v)

    def as_dict(self):
        return dict(self.__dict__)


# ---------------------------------------------------------------------------
# sieć ścieżek (path_network = as_edge_graph(path_segment))
# ---------------------------------------------------------------------------

def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _polyline_length(pts):
    return sum(_dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _point_in_ring(q, ring):
    """Test parzystości przecięć (ring zamknięty lub nie)."""
    x, y = q
    inside = False
    n = len(ring)
    for k in range(n):
        (x1, y1), (x2, y2) = ring[k], ring[(k + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _dist_to_ring(q, ring):
    best = math.inf
    for k in range(len(ring) - 1):
        (x1, y1), (x2, y2) = ring[k], ring[k + 1]
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((q[0] - x1) * dx + (q[1] - y1) * dy) / L2))
        best = min(best, math.hypot(q[0] - x1 - t * dx, q[1] - y1 - t * dy))
    return best


class PathNetwork:
    """Graf nieskierowany: wierzchołki = końce odcinków, krawędzie = polilinie.

    drop_loops=False (jak as_edge_graph w GAMA): zamknięta polilinia (pierścień Polygon, zamknięty
    LineString) zostawia wierzchołek bez krawędzi (w GAMA: pętla na jednym wierzchołku). Agent osadzony
    tam stoi cały przebieg - w obu implementacjach. drop_loops=True pomija takie polilinie."""

    def __init__(self, polylines, width, height, source, drop_loops=False):
        self.width = width
        self.height = height
        self.source = source
        self.polylines = polylines            # do rysowania (path_segment / park_boundary)
        self.drop_loops = drop_loops
        self.edges_removed = 0                # U5: faktycznie usunięte krawędzie (wariant fragmented)
        self.geo = None                       # przekształcenie GeoJSON -> układ modelu (from_geojson)
        self.vertices = []
        self.adj = {}                         # v -> {u: polilinia v..u (najkrótsza)}
        index = {}

        def vid(pt):
            key = (round(pt[0], 6), round(pt[1], 6))
            if key not in index:
                index[key] = len(self.vertices)
                self.vertices.append((pt[0], pt[1]))
                self.adj[index[key]] = {}
            return index[key]

        for pl in polylines:
            if len(pl) < 2:
                continue
            if drop_loops and (round(pl[0][0], 6), round(pl[0][1], 6)) == (round(pl[-1][0], 6), round(pl[-1][1], 6)):
                continue
            a, b = vid(pl[0]), vid(pl[-1])
            if a == b:
                continue
            length = _polyline_length(pl)
            old = self.adj[a].get(b)
            if old is None or _polyline_length(old) > length:
                self.adj[a][b] = list(pl)
                self.adj[b][a] = list(reversed(pl))

    # --- warstwa projektowa ---------------------------------------------
    @staticmethod
    def _edges(adj):
        return sorted((a, b) for a in adj for b in adj[a] if a < b)

    @staticmethod
    def _components(adj):
        seen, comps = set(), 0
        for v in adj:
            if v in seen or not adj[v]:
                continue
            comps += 1
            stack = [v]
            seen.add(v)
            while stack:
                x = stack.pop()
                for y in adj[x]:
                    if y not in seen:
                        seen.add(y)
                        stack.append(y)
        return comps

    def components(self):
        return self._components(self.adj)

    def variant(self, kind, rng, fraction=0.2, count=20, max_length=100.0):
        """Nowa sieć: "fragmented" albo "connected" (skróty).

        U5: "fragmented" usuwa tylko krawędzie leżące w cyklach (usunięcie nie zwiększa liczby składowych
        ani nie odcina węzła), zgodnie z CLAUDE.md - redukuje redundancję (mniej obejść, dłuższe ścieżki),
        a nie rozcina sieci. W sieci bliskiej drzewu docelowe edge_removal_fraction może nie zostać
        osiągnięte; faktyczna liczba usuniętych krawędzi to atrybut edges_removed (kolumna
        net_edges_removed)."""
        if kind == "baseline":
            return self
        adj = {v: dict(nb) for v, nb in self.adj.items()}
        comps0 = self._components(adj)
        removed = 0
        if kind == "fragmented":
            edges = self._edges(adj)
            rng.shuffle(edges)
            target, removed = int(len(edges) * fraction + 0.5), 0
            for a, b in edges:
                if removed >= target:
                    break
                if len(adj[a]) <= 1 or len(adj[b]) <= 1:      # usunięcie odcięłoby węzeł
                    continue
                pa, pb = adj[a].pop(b), adj[b].pop(a)
                if self._components(adj) > comps0:
                    adj[a][b], adj[b][a] = pa, pb
                    continue
                removed += 1
        elif kind == "connected":
            vs = self.vertices
            cand = [(i, j) for i in range(len(vs)) for j in range(i + 1, len(vs))
                    if j not in adj[i] and _dist(vs[i], vs[j]) < max_length]
            rng.shuffle(cand)
            for i, j in cand[:count]:
                adj[i][j] = [vs[i], vs[j]]
                adj[j][i] = [vs[j], vs[i]]
        else:
            raise ModelError("Nieznany network_variant: %s" % kind)
        polylines = [adj[a][b] for a, b in self._edges(adj)]
        net = PathNetwork(polylines, self.width, self.height, self.source + "/" + kind,
                          drop_loops=getattr(self, "drop_loops", False))
        net.edges_removed = removed if kind == "fragmented" else 0
        net.geo = self.geo
        return net

    def stats(self, path_sources=100):
        """Węzły, krawędzie, średni stopień, średnia najkrótsza ścieżka (kroki, z pierwszych węzłów),
        gęstość, betweenness (Brandes, znormalizowana przez (n-1)(n-2)/2) - max i średnia."""
        if getattr(self, "_stats", None) is not None and self._stats[0] == path_sources:
            return self._stats[1]
        adj = self.adj
        vs = [v for v in adj if adj[v]]
        n = len(vs)
        e = len(self._edges(adj))
        total = pairs = 0
        for src in vs[:path_sources]:
            dist = {src: 0}
            frontier = [src]
            while frontier:
                nxt = []
                for x in frontier:
                    for y in adj[x]:
                        if y not in dist:
                            dist[y] = dist[x] + 1
                            nxt.append(y)
                frontier = nxt
            total += sum(dist.values())
            pairs += len(dist) - 1
        bc = dict.fromkeys(vs, 0.0)
        for s0 in vs:
            stack, pred, sigma, dist = [], {v: [] for v in vs}, dict.fromkeys(vs, 0), {s0: 0}
            sigma[s0] = 1
            queue = [s0]
            qi = 0
            while qi < len(queue):
                v = queue[qi]
                qi += 1
                stack.append(v)
                for w in adj[v]:
                    if w not in dist:
                        dist[w] = dist[v] + 1
                        queue.append(w)
                    if dist[w] == dist[v] + 1:
                        sigma[w] += sigma[v]
                        pred[w].append(v)
            delta = dict.fromkeys(vs, 0.0)
            while stack:
                w = stack.pop()
                for v in pred[w]:
                    delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
                if w != s0:
                    bc[w] += delta[w]
        norm = (n - 1) * (n - 2) / 2.0 if n > 2 else 1.0
        vals = [x / 2.0 / norm for x in bc.values()]            # nieskierowany: każda para liczona 2x
        st = dict(net_nodes=n, net_edges=e, net_mean_degree=2 * e / n if n else 0.0,
                  net_avg_path=total / pairs if pairs else 0.0,
                  net_density=2 * e / (n * (n - 1)) if n > 1 else 0.0,
                  net_betw_max=max(vals) if vals else 0.0,
                  net_betw_mean=sum(vals) / len(vals) if vals else 0.0)
        self._stats = (path_sources, st)
        return st

    def largest_component(self):
        """Wierzchołki największej składowej (bez wierzchołków bez krawędzi), w kolejności indeksów."""
        if getattr(self, "_largest", None) is None:
            seen, best = set(), []
            for v in sorted(self.adj):
                if v in seen or not self.adj[v]:
                    continue
                comp, stack = [v], [v]
                seen.add(v)
                while stack:
                    x = stack.pop()
                    for y in self.adj[x]:
                        if y not in seen:
                            seen.add(y)
                            comp.append(y)
                            stack.append(y)
                if len(comp) > len(best):
                    best = comp
            self._largest = sorted(best)
        return self._largest

    def closest_vertex(self, pt, largest_only=False):
        cand = self.largest_component() if largest_only else range(len(self.vertices))
        if not self.vertices or not cand:
            return None
        return min(cand, key=lambda i: _dist(self.vertices[i], pt))

    def neighbors(self, v):
        return list(self.adj.get(v, {}).keys())

    @classmethod
    def from_geojson(cls, data, drop_loops=False, crs="auto"):
        if isinstance(data, str):
            data = json.loads(data)
        lines = []
        line_props = []                    # Moduł 4b: właściwości obiektu dla każdej linii (pole shade)

        def add_geom(g):
            if not g:
                return
            t = g.get("type")
            c = g.get("coordinates")
            if t == "LineString":
                lines.append(c)
            elif t == "MultiLineString":
                lines.extend(c)
            elif t == "Polygon":
                lines.extend(c)
            elif t == "MultiPolygon":
                for poly in c:
                    lines.extend(poly)
            elif t == "GeometryCollection":
                for sub in g.get("geometries", []):
                    add_geom(sub)

        if data.get("type") == "FeatureCollection":
            feats = data.get("features", [])
            # plik z warstwami (np. z PD: roads/obstacles/boundary) - ścieżkami są tylko roads
            if any((f.get("properties") or {}).get("layer") for f in feats):
                feats = [f for f in feats if (f.get("properties") or {}).get("layer") in (None, "roads")]
            for f in feats:
                n0 = len(lines)
                add_geom(f.get("geometry"))
                line_props += [f.get("properties") or {}] * (len(lines) - n0)
        elif data.get("type") == "Feature":
            add_geom(data.get("geometry"))
        else:
            add_geom(data)
        line_props += [{}] * (len(lines) - len(line_props))
        line_props = [pr for ln, pr in zip(lines, line_props) if len(ln) >= 2]
        lines = [[(float(p[0]), float(p[1])) for p in ln] for ln in lines if len(ln) >= 2]
        if not lines:
            raise ModelError("GeoJSON nie zawiera linii.")

        xs = [p[0] for ln in lines for p in ln]
        ys = [p[1] for ln in lines for p in ln]
        if crs not in ("auto", "geographic", "projected"):
            raise ModelError("geojson_crs musi być auto, geographic albo projected: %s" % crs)
        # "auto" myli lokalne układy metryczne o małych wartościach z lon/lat - wtedy podaj "projected"
        geographic = crs == "geographic" or (crs == "auto" and all(-180 <= x <= 180 for x in xs)
                                             and all(-90 <= y <= 90 for y in ys))
        if geographic:
            # lokalne odwzorowanie równoodległościowe -> metry (GAMA: automatycznie UTM)
            lat0 = math.radians((min(ys) + max(ys)) / 2)
            r = 6371008.8
            lines = [[(math.radians(x) * r * math.cos(lat0), math.radians(y) * r) for x, y in ln]
                     for ln in lines]
            xs = [p[0] for ln in lines for p in ln]
            ys = [p[1] for ln in lines for p in ln]
        minx, maxy = min(xs), max(ys)
        # jak w GAMA: początek układu w rogu obwiedni, oś y w dół (północ u góry)
        lines = [[(x - minx, maxy - y) for x, y in ln] for ln in lines]
        net = cls(lines, max(xs) - minx, maxy - min(ys), "geojson", drop_loops=drop_loops)
        net.geo = (geographic, lat0 if geographic else 0.0, minx, maxy)
        net.line_props = line_props
        return net

    def to_local(self, x, y):
        """Punkt z tego samego układu co GeoJSON sieci -> współrzędne modelu (jak w from_geojson)."""
        if self.geo is None:
            raise ModelError("Sieć nie pochodzi z GeoJSON - brak przekształcenia współrzędnych.")
        geographic, lat0, minx, maxy = self.geo
        if geographic:
            r = 6371008.8
            x, y = math.radians(x) * r * math.cos(lat0), math.radians(y) * r
        return (x - minx, maxy - y)

    def to_geo(self, x, y):
        """Odwrotność to_local: współrzędne modelu -> układ pliku GeoJSON sieci."""
        if self.geo is None:
            raise ModelError("Sieć nie pochodzi z GeoJSON - brak przekształcenia współrzędnych.")
        geographic, lat0, minx, maxy = self.geo
        x, y = x + minx, maxy - y
        if geographic:
            r = 6371008.8
            x, y = math.degrees(x / (r * math.cos(lat0))), math.degrees(y / r)
        return (x, y)

    @classmethod
    def synthetic(cls, seed=12345, n=10, spacing=60.0):
        """Zastępcza 'parkowa' sieć (zaszumiona siatka + kilka przekątnych), gdy brak drogi.geojson."""
        rng = random.Random(seed)
        pts = {}
        for i in range(n):
            for j in range(n):
                pts[(i, j)] = (spacing * (i + 0.5) + rng.uniform(-15, 15),
                               spacing * (j + 0.5) + rng.uniform(-15, 15))
        lines = []
        for i in range(n):
            for j in range(n):
                if i + 1 < n and rng.random() > 0.12:
                    lines.append([pts[(i, j)], pts[(i + 1, j)]])
                if j + 1 < n and rng.random() > 0.12:
                    lines.append([pts[(i, j)], pts[(i, j + 1)]])
                if i + 1 < n and j + 1 < n and rng.random() < 0.15:
                    lines.append([pts[(i, j)], pts[(i + 1, j + 1)]])
        size = spacing * n
        return cls(lines, size, size, "synthetic")


# ---------------------------------------------------------------------------
# agenci
# ---------------------------------------------------------------------------

class KinStats:
    """Sumy do r̂ (regresja ruchu partnera na własny ruch, C=1, D=0) i udziałów interakcji z krewnymi.
    Każda gra daje dwie pary uporządkowane (x=mój ruch, y=ruch partnera)."""

    def __init__(self):
        self.all = [0, 0.0, 0.0, 0.0, 0.0]      # n, Σx, Σy, Σxy, Σx² (całe okno, bez podziału)
        self.kin = [0, 0.0, 0.0, 0.0, 0.0]
        # r̂ w obrębie bloków o stałym składzie (blok = interwał ewolucji): sumy bieżącego bloku
        # i skumulowane Sxy, Sxx zamkniętych bloków; usuwa pozorną korelację ze zmian składu w czasie
        self.blk_all = [0, 0.0, 0.0, 0.0, 0.0]
        self.blk_kin = [0, 0.0, 0.0, 0.0, 0.0]
        self.fe_all = [0.0, 0.0]
        self.fe_kin = [0.0, 0.0]
        self.games = self.kin_games = 0
        self.coop_kin = self.moves_kin = self.coop_str = self.moves_str = 0

    @staticmethod
    def _add(s, x, y):
        s[0] += 1
        s[1] += x
        s[2] += y
        s[3] += x * y
        s[4] += x * x

    def record(self, m1, m2, kin):
        x1, x2 = (m1 == "C") * 1.0, (m2 == "C") * 1.0
        self.games += 1
        for x, y in ((x1, x2), (x2, x1)):
            self._add(self.all, x, y)
            self._add(self.blk_all, x, y)
            if kin:
                self._add(self.kin, x, y)
                self._add(self.blk_kin, x, y)
        if kin:
            self.kin_games += 1
            self.coop_kin += int(x1 + x2)
            self.moves_kin += 2
        else:
            self.coop_str += int(x1 + x2)
            self.moves_str += 2

    @staticmethod
    def r_hat(s):
        """Nachylenie regresji y na x; None, gdy x nie ma zmienności."""
        n, sx, sy, sxy, sxx = s
        den = n * sxx - sx * sx
        return None if n < 2 or den == 0 else (n * sxy - sx * sy) / den

    @staticmethod
    def _within(b):
        """(Sxy, Sxx) bloku: odchylenia od średnich bloku."""
        n, sx, sy, sxy, sxx = b
        return (0.0, 0.0) if n == 0 else (sxy - sx * sy / n, sxx - sx * sx / n)

    def close_block(self):
        """Zamyka blok (przed zmianą składu populacji, np. przed krokiem ewolucji)."""
        for b, fe in ((self.blk_all, self.fe_all), (self.blk_kin, self.fe_kin)):
            sxy, sxx = self._within(b)
            fe[0] += sxy
            fe[1] += sxx
            b[:] = [0, 0.0, 0.0, 0.0, 0.0]

    @classmethod
    def r_hat_within(cls, b, fe):
        """r̂ = Σ Sxy / Σ Sxx po blokach (z otwartym blokiem); None, gdy brak zmienności x."""
        sxy, sxx = cls._within(b)
        sxy, sxx = fe[0] + sxy, fe[1] + sxx
        return None if sxx <= 1e-12 else sxy / sxx

    def summary(self):
        return dict(r_hat_all=self.r_hat_within(self.blk_all, self.fe_all),
                    r_hat_kin=self.r_hat_within(self.blk_kin, self.fe_kin),
                    r_hat_all_pooled=self.r_hat(self.all),
                    kin_share=self.kin_games / self.games if self.games else None,
                    coop_kin=self.coop_kin / self.moves_kin if self.moves_kin else None,
                    coop_str=self.coop_str / self.moves_str if self.moves_str else None)


class Cell:
    __slots__ = ("index", "col", "row", "disorder", "x0", "y0", "w", "h", "enc_games", "enc_rep_rem",
                 "enc_rep_ever", "last_share_rem", "last_share_ever", "total_games", "total_rep_rem",
                 "total_rep_ever")

    def __init__(self, index, col, row, x0, y0, w, h):
        self.index, self.col, self.row = index, col, row
        self.x0, self.y0, self.w, self.h = x0, y0, w, h
        self.disorder = 0.0
        self.enc_games = self.enc_rep_rem = self.enc_rep_ever = 0
        self.total_games = self.total_rep_rem = self.total_rep_ever = 0
        self.last_share_rem = self.last_share_ever = -1.0

    def record_encounter(self, rem, ever):
        self.enc_games += 1
        self.total_games += 1
        if rem:
            self.enc_rep_rem += 1
            self.total_rep_rem += 1
        if ever:
            self.enc_rep_ever += 1
            self.total_rep_ever += 1

    def close_window(self):
        self.last_share_rem = -1.0 if self.enc_games == 0 else self.enc_rep_rem / self.enc_games
        self.last_share_ever = -1.0 if self.enc_games == 0 else self.enc_rep_ever / self.enc_games
        self.enc_games = self.enc_rep_rem = self.enc_rep_ever = 0

    def apply_decay(self, model):
        self.disorder = self.disorder * model.p.disorder_decay

    def __repr__(self):
        return "environment_cell(%d)" % self.index


class Game:
    """species game – cała rozgrywka dzieje się w init (konstruktorze)."""

    def __init__(self, model, p1, p2, pair_key, location=None):
        self.model = model
        self.pair_key = pair_key
        self.p1, self.p2 = p1, p2
        self.lifespan = model.p.pair_cooldown
        self.location = location
        m, P = model, model.p

        m.nb_game += 1
        # stan wiedzy PRZED grą (metryka stabilności spotkań)
        self.knew1_rem, self.knew1_ever = p2 in p1.known_others, p2 in p1.met_count
        self.knew2_rem, self.knew2_ever = p1 in p2.known_others, p1 in p2.met_count
        p1.ensure_partner(p2)
        p2.ensure_partner(p1)
        self.p1_move = p1.strategy(p2)
        self.p2_move = p2.strategy(p1)
        p1_move, p2_move = self.p1_move, self.p2_move

        fb_p1 = m.feedback_value(p1_move, p2_move)
        fb_p2 = m.feedback_value(p2_move, p1_move)
        cell_p1 = m.cell_at(p1.location)
        cell_p2 = m.cell_at(p2.location)
        self.cell1, self.cell2 = cell_p1, cell_p2

        p1.update_personal_feedback(cell_p1, fb_p1)
        p1.update_social_feedback(p2, fb_p1)
        if p2_move == "D":
            p1.register_betrayal(cell_p1)
        p2.update_personal_feedback(cell_p2, fb_p2)
        p2.update_social_feedback(p1, fb_p2)
        if p1_move == "D":
            p2.register_betrayal(cell_p2)

        p1_payoff = p2_payoff = 0.0
        if p1_move == "D" and p2_move == "D":
            p1_payoff = p2_payoff = P.payoff_P
        elif p1_move == "C" and p2_move == "C":
            p1_payoff = p2_payoff = P.payoff_R
        elif p1_move == "D" and p2_move == "C":
            p2_payoff, p1_payoff = P.payoff_S, P.payoff_T
        elif p1_move == "C" and p2_move == "D":
            p2_payoff, p1_payoff = P.payoff_T, P.payoff_S

        m.nb_moves_D += (p1_move == "D") + (p2_move == "D")
        m.nb_moves_C += (p1_move == "C") + (p2_move == "C")
        if {p1_move, p2_move} == {"C", "D"}:
            m.nb_exploitations += 1

        bump = m.disorder_bump_for(p1_move, p2_move)
        if bump > 0:
            for cell in ([cell_p1] + ([cell_p2] if cell_p2 is not cell_p1 else [])):
                if cell is not None:
                    cell.disorder = min(1.0, cell.disorder + bump) if P.disorder_clamp else cell.disorder + bump

        if P.unlimited_games:
            p2.score += p2_payoff
            p1.score += p1_payoff
        else:
            p2.height += int(p2_payoff)
            p1.height += int(p1_payoff)

        p2.lists_per_other[p1].append(p1_move)
        p2.my_moves_per_other[p1].append(p2_move)
        p1.lists_per_other[p2].append(p2_move)
        p1.my_moves_per_other[p2].append(p1_move)

        p1.nb_games += 1
        p2.nb_games += 1

        # Moduł 2: π = średnia wypłata na grę w bieżącym oknie ewolucji
        p1.window_payoff += p1_payoff
        p1.window_games += 1
        p2.window_payoff += p2_payoff
        p2.window_games += 1

        # Moduł 3: skutek mojego ruchu dla krewnego = jego wypłata minus jego wypłata, gdybym zagrał D
        kin = P.kin_on and p1.family_id >= 0 and p1.family_id == p2.family_id
        if P.kin_on and p1_move in ("C", "D") and p2_move in ("C", "D"):
            m.kin_stats.record(p1_move, p2_move, kin)
            m.kin_window_stats.record(p1_move, p2_move, kin)
            if kin:
                d12 = m.payoff_of(p2_move, p1_move) - m.payoff_of(p2_move, "D")
                d21 = m.payoff_of(p1_move, p2_move) - m.payoff_of(p1_move, "D")
                p1.window_kin_given += d12
                p2.window_kin_received += d12
                p2.window_kin_given += d21
                p1.window_kin_received += d21

        if m.sex_rng is not None and p1_move in ("C", "D") and p2_move in ("C", "D"):
            m.sex_coop_record(p1, p2, p1_move, p2_move)            # Moduł 8: tylko pomiar
        r1, r2 = p1_payoff, p2_payoff
        if kin and P.kin_reward_learners:        # preferencja, nie selekcja - nie w teście Hamiltona
            r1, r2 = p1_payoff + P.family_r * p2_payoff, p2_payoff + P.family_r * p1_payoff
        if p1.character in LEARNERS:
            p1.update_q(p2, r1)
        if p2.character in LEARNERS:
            p2.update_q(p1, r2)

        p1.touch_partner(p2)
        p2.touch_partner(p1)
        m.on_game_played(self)

        if P.log_games:
            row = [m.nb_game, m.cycle, p1.name, p2.name, p1_move, p2_move, p1.score, p2.score]
            m.game_log.append(row)
            if m.echo_games:
                print(",".join(str(x) for x in row))

    def step(self):
        self.lifespan -= 1
        if self.lifespan <= 0:               # <= : przy pair_cooldown = 0 gra znika w następnym kroku
            self.model.active_pairs.pop(self.pair_key, None)
            return False
        return True


class Player:
    def __init__(self, model, name, character, **attrs):
        self.model = model
        self.name = name
        rng = model.rng
        # atrybuty jak w species player (inicjalizatory przed facetami create)
        self.height = 0
        self.score = 0.0
        self.known_others = []
        self.last_met_cycle = {}
        self.nb_forgotten = 0
        self.window_payoff = 0.0
        self.window_games = 0
        self.family_id = -1                # Moduł 3: stały przez cały przebieg
        self.window_kin_given = 0.0        # Σ skutków moich ruchów dla krewnych w oknie
        self.window_kin_received = 0.0     # Σ skutków ruchów krewnych dla mnie w oknie
        self.history_offset = {}
        self.met_count = {}           # metryka: gry z partnerem od początku (zapominanie jej nie rusza)
        self.enc_games = self.enc_rep_rem = self.enc_rep_ever = 0
        self.enc_partners = set()
        # Moduł 4: energia i zmęczenie (bez wpływu na nic przy rest_on = false)
        self.energy = 1.0
        self.fatigue = 0.0            # utrata energii na metr
        self.frail = False
        self.resting = False
        self.rest_cycles = 0
        # profile wieku i tryb ruchu (bez wpływu na nic przy wartościach domyślnych)
        self.aided = False            # starszy z laską lub kulą
        self.speed_factor = 1.0       # mnożnik prędkości profilu i trybu
        self.mode = "walk"            # przechodzący: "walk" | "run" | "bike"
        self.rest_bouts_n = 0         # liczba odpoczynków agenta
        self.rest_end = None          # Moduł 4b (T2): energia końca bieżącego odpoczynku (None = rest_target)
        self.th_rest_n = 0            # Moduł 4b: odpoczynki, suma dopasowania, odpoczynki niedopasowane
        self.th_rest_match_sum = 0.0
        self.th_rest_mismatch_n = 0
        self.th_walk_cycles = 0       # Moduł 4b (T3): cykle marszu i suma mnożnika upału
        self.th_heat_sum = 0.0
        self.th_t50 = 0.0             # Moduł 4b (T1): własny próg „chcę cienia” (°C)
        self.th_seeking = False       # Moduł 4b (T1): agent już wybrał ławkę w tym epizodzie szukania
        self.th_detour_sum = 0.0      # Moduł 4b (T1): nadłożona droga do wybranej strefy (m) i liczba wyborów
        self.th_detour_n = 0
        self.sh_len = 0.0             # T5: przebyte metry i metry „w słońcu” (s · L, tylko gdy słońce jest)
        self.sh_sun = 0.0
        self.sh_mult = 1.0            # T6: mnożnik pobytu bieżącego odpoczynku, cykle odpoczynku, dodatek
        self.sh_bout = 0
        self.sh_extra = -1            # -1 = dodatek jeszcze nie policzony
        self.sh_mult_sum = 0.0        # T6: suma mnożników, liczba odpoczynków, suma cykli dodanych
        self.sh_rest_n = 0
        self.sh_extra_sum = 0
        self.low_energy_cycles = 0    # cykle marszu z energią < rest_threshold (szuka strefy)
        self.zero_energy_cycles = 0   # cykle marszu z energią 0
        self.exh_mult = 1.0           # Moduł 4d: mnożnik prędkości z wyczerpania (1 = bez zmian)
        self.exh_out = False          # Moduł 4d: wyczerpany, 5c kończy wizytę w następnym kroku
        self.exh_leaves = 0           # Moduł 4d: wizyty zakończone wyczerpaniem
        self.standing = False         # Moduł 4d: odpoczynek na stojąco (poza ławką)
        self.stand_cycles = 0         # Moduł 4d: cykle na stojąco
        self.stand_bouts = 0          # Moduł 4d: liczba postojów
        self.park_cycles = 0          # cykle w parku
        self.arrival_energy_sum = 0.0 # suma energii przy wejściach
        self.bench_n = [0, 0, 0, 0]   # Moduł 4c: odpoczynki na ławce pustej / z odstępem / tuż obok obcego / pełnej
        # Moduł 9: liczniki (bez wpływu na nic przy wyłączonym module)
        self.env_stop_left = 0        # R3: cykle postoju przy atraktorze
        self.env_stops = 0
        self.env_rest_n = 0           # odpoczynki: liczba, suma L, ≥55, ≥65, suma r, suma A, z atraktorem
        self.pr_rest_n = self.pr_rest_hi = 0   # R4: odpoczynki, suma pr, z pr >= 0,75
        self.pr_rest_sum = 0.0
        self.env_rest_L = 0.0
        self.env_rest_55 = self.env_rest_65 = 0
        self.env_rest_r = 0.0
        self.env_rest_A = 0.0
        self.env_rest_att = 0
        self.env_edge_n = 0           # wybrane odcinki i suma ich L
        self.env_edge_L = 0.0
        # Moduł 7: grupy i dzieci (bez wpływu na nic przy group_on = false)
        self.group_id = -1            # numer jednostki (grupy); -1 = sam
        self.group_lead = None        # członek: lider, z którym idzie
        self.grp_adults = []          # lider: dorośli członkowie (bez lidera)
        self.grp_children = []        # lider: dzieci grupy
        self.group_factor = 1.0       # lider: mnożnik prędkości grupy względem własnej
        self.rest_who = None          # lider: członek, którego zmęczenie zatrzymało grupę
        self.unit_type = None         # "single" | "pair" | "group3" | "with_child" (tylko odwiedzający)
        self.sex = None               # Moduł 8: "F" | "M" (None = moduł wyłączony)
        self.arrivals = 0
        self.trip_start = 0           # przechodzący: cykl początku przejścia
        self.trip_cycles = 0          # suma cykli zakończonych przejść
        self.trips = 0
        self.lost_games = 0           # pieszy wylosował szybkiego (fast_play = skip)
        # Moduł 5: obecność w parku (bez wpływu na nic przy bank_on = false)
        self.in_park = True
        self.visit_no = 0
        # Moduł 5c (bez wpływu na nic przy visit_mode = pool)
        self.visit_a = 1.0            # skłonność a_i
        self.visit_m = 1.0            # R5: mnożnik skłonności z oceny składu odwiedzających
        self.mem_m = 1.0              # Moduł 5d: mnożnik skłonności po wizytach z wyczerpaniem
        self.mem_exh = False          # Moduł 5d: w tej wizycie energia spadła do progu wyczerpania
        self.mem_hits = 0             # Moduł 5d: liczba wizyt z wyczerpaniem
        self.visit_tol = -1.0         # R5: tolerancja t_i (−1 = jednostka niewrażliwa)
        self.soc_sum = 0.0            # R5: suma udziału „innych” w cyklach bieżącej wizyty
        self.soc_n = 0
        self.youth = False            # dziecko przychodzące samo
        self.day_park = 0             # cykle w parku dziś (jednostka: lider albo sam)
        self.day_walk = 0             # cykle marszu w parku dziś
        self.done_today = False       # trafił w limit, dziś nie wraca
        self.visit_entry = -1         # W-t a: cykl wejścia w bieżącym dniu (−1 = dziś nie idzie)
        self.first_met_visit = {}     # partner -> numer mojej wizyty, w której go poznałem
        # Moduł 6: cel ruchu (bez wpływu na nic przy movement_mode = default)
        self.prev_node = None         # węzeł, z którego agent wyszedł na bieżącą krawędź
        self.goal = None              # węzeł celu albo wejścia, do którego idzie
        self.goal_kind = None         # "dest" | "exit"
        self.dwell_left = 0           # cykle pobytu w celu
        self.dests_left = 0           # ile celów zostało w tej wizycie
        self.wants_exit = False       # bank: wizyta się kończy, idzie do wyjścia
        self.purposeful = True        # ma cele (False = spacer bez celu, tylko wejście i wyjście)
        self.through = False          # przechodzący: wejście -> przeciwległe wejście
        self.used_bypass = False      # przechodzący szedł w tej wędrówce obejściem
        self.exit_start = 0
        self.dwell_cycles = 0
        self.character = character
        self.enemy = None
        self.forgiveness = 0.05
        self.nb_games = 0
        self.current_node = None
        self.target_node = None
        self.path = None           # polilinia bieżącego ruchu po krawędzi
        self.path_pos = 0.0
        self.move_speed = 2.0
        self.sensitivity = 2.0
        self.social_feedback = {}
        self.social_learning_rate = 0.1
        self.social_sensitivity = 0.0
        self.social_learning_boost = 0.0
        self.env_influence = 0.0
        self.initial_cooperation_bias = min(1.0, max(0.0, rng.gauss(0.5, 0.15)))
        self.base_character = "TFT"
        self.character_strength = 0.0
        self.betrayal_count_at_location = {}
        self.personal_feedback = {}
        self.lists_per_other = {}
        self.my_moves_per_other = {}
        self.q_d_per_other = {}
        self.q_c_per_other = {}
        self.pending_state = {}
        self.pending_action = {}
        self.learning_rate = 0.1
        self.discount = 0.9
        self.epsilon = 0.15
        self.heading = rng.uniform(0, 360)
        self.speed = 1.0           # domyślna prędkość skill moving (wander)
        self.idx = None            # kolejność utworzenia (ustawia Model.create_player)
        self._loc = (rng.uniform(0, model.width), rng.uniform(0, model.height))
        for k, v in attrs.items():
            if not hasattr(self, k):
                raise KeyError("Nieznany atrybut gracza: " + k)
            setattr(self, k, v)

    def __repr__(self):
        return self.name

    @property
    def location(self):
        return self._loc

    @location.setter
    def location(self, value):
        old = self._loc
        self._loc = value
        self.model._moved(self, old)

    # --- parametry i pamięć partnerów -----------------------------------
    def apply_character_params(self):
        P = self.model.p
        self.sensitivity = P.movement_sensitivity
        self.move_speed = P.player_speed * self.speed_factor * self.group_factor   # profil i grupa przeżywają zmianę charakteru
        if self.character == "AQLEARN":
            self.social_sensitivity = P.social_sensitivity_aqlearn
            self.social_learning_boost = P.social_learning_boost_aqlearn
        if self.character in LEARNERS:
            self.env_influence = P.env_influence_qlearn
            self.base_character = P.base_character_qlearn
            self.character_strength = P.character_strength_qlearn

    def ensure_partner(self, other):
        if other not in self.lists_per_other:
            self.init_beliefs_for(other)

    def init_beliefs_for(self, other):
        """Przekonania o nowym/zapomnianym partnerze - jedno miejsce (Faza 6: stereotyp miejsca)."""
        self.lists_per_other[other] = []
        self.my_moves_per_other[other] = []
        self.q_d_per_other[other] = {}
        self.q_c_per_other[other] = {}

    def record_encounter(self, other, rem, ever, cell):
        self.enc_games += 1
        self.enc_rep_rem += rem
        self.enc_rep_ever += ever
        self.enc_partners.add(other)
        self.met_count[other] = self.met_count.get(other, 0) + 1
        if cell is not None:
            cell.record_encounter(rem, ever)

    def setup_lists(self):
        for other in self.model.players:
            if other is not self:
                self.ensure_partner(other)
                other.ensure_partner(self)

    def touch_partner(self, other):
        if other in self.known_others:
            self.known_others.remove(other)
        self.known_others.append(other)
        self.last_met_cycle[other] = self.model.cycle
        limit = self.model.p.dunbar_limit
        if limit > 0:
            while len(self.known_others) > limit:
                self.forget_partner(self.known_others[0])

    def forget_partner(self, other):
        if other in self.known_others:
            self.known_others.remove(other)
        for mp in (self.lists_per_other, self.my_moves_per_other, self.q_c_per_other,
                   self.q_d_per_other, self.pending_state, self.pending_action,
                   self.social_feedback, self.history_offset):
            mp.pop(other, None)
        self.nb_forgotten += 1
        self.model.nb_forgets_total += 1

    def distinct_partners_in_window(self):
        since = self.model.cycle - self.model.p.partner_window
        for k in [k for k, c in self.last_met_cycle.items() if c < since]:
            del self.last_met_cycle[k]
        return len(self.last_met_cycle)

    # --- Moduł 2: ewolucja -----------------------------------------------
    def relatives(self):
        if self.family_id < 0:
            return []
        return [q for q in self.model.families[self.family_id] if q is not self]

    def pick_model(self):
        m = self.model
        if m.p.kin_on and m.p.kin_imitation_bias > 0 and self.flip(m.p.kin_imitation_bias):
            rel = self.relatives()                 # krewni niezależnie od odległości
            if rel:
                return m.rng.choice(rel)
        if m.p.well_mixed:
            pool = [q for q in m.players if q is not self and q.in_park]
        else:
            pool = m.players_within(self, m.p.vision_radius)
        return m.rng.choice(pool) if pool else None

    def best_model_choice(self):
        """G1 "imitate_best": najlepszy (max π) sąsiad w zasięgu widzenia (well_mixed: cała populacja;
        przy kin_imitation_bias - krewni); przejęcie tylko, gdy π_best > π_self; remisy losowo."""
        m = self.model
        P = m.p
        if self.flip(P.mutation_rate):
            return m.rng.choice(P.evolvable_characters)
        pool = None
        if P.kin_on and P.kin_imitation_bias > 0 and self.flip(P.kin_imitation_bias):
            pool = self.relatives() or None
        if pool is None:
            pool = ([q for q in m.players if q is not self and q.in_park] if P.well_mixed
                    else m.players_within(self, P.vision_radius))
        if self.window_games == 0:
            return self.character
        cand = [(q.compute_pi(), q) for q in pool
                if q.character in P.evolvable_characters and q.window_games > 0]
        if not cand:
            return self.character
        best = max(v for v, _ in cand)
        if best <= self.compute_pi():
            return self.character
        tops = [q for v, q in cand if v == best]
        return (tops[0] if len(tops) == 1 else m.rng.choice(tops)).character

    def update_choice(self):
        """G1: jedna decyzja ewolucyjna wg update_rule (domyślnie dotychczasowy Fermi)."""
        if self.model.p.update_rule == "imitate_best":
            return self.best_model_choice()
        return self.evolution_choice(self.pick_model())

    def evolution_choice(self, model):
        P = self.model.p
        if self.flip(P.mutation_rate):
            return self.model.rng.choice(P.evolvable_characters)
        if model is None or model is self or model.character not in P.evolvable_characters:
            return self.character
        if self.window_games == 0 or model.window_games == 0:
            return self.character
        pi_self = self.compute_pi()
        pi_model = model.compute_pi()
        return model.character if self.flip(self.model.fermi_probability(pi_model, pi_self)) else self.character

    def compute_pi(self):
        """π do ewolucji - jedno miejsce.
        "own": średnia własna wypłata na grę.
        "inclusive" (Moduł 3, DO DECYZJI):
          "add":   π_own + r · Σ(skutek moich ruchów dla krewnych) / gry
          "strip": π_own + r · (Σ skutek moich ruchów dla krewnych - Σ skutek ruchów krewnych dla mnie) / gry
        skutek = wypłata partnera przy moim ruchu minus jego wypłata, gdybym zagrał D (gra dawcy: C -> b)."""
        if not self.window_games:
            return 0.0
        own = self.window_payoff / self.window_games
        P = self.model.p
        if P.kin_on and P.fitness_mode == "inclusive":
            kin_term = self.window_kin_given
            if P.inclusive_variant == "strip":
                kin_term -= self.window_kin_received
            return own + P.family_r * kin_term / self.window_games
        return own

    def change_character(self, new_char):
        if new_char == self.character:
            return
        self.character = new_char
        self.apply_character_params()
        for o, h in self.lists_per_other.items():
            self.history_offset[o] = len(h)
        self.model.nb_character_changes += 1

    # --- pamięć miejsc i relacji ----------------------------------------
    def register_betrayal(self, cell):
        if cell is None:
            return
        self.betrayal_count_at_location[cell] = self.betrayal_count_at_location.get(cell, 0) + 1

    def update_personal_feedback(self, cell, value):
        if cell is None:
            return
        old = self.personal_feedback.get(cell, 0.0)
        self.personal_feedback[cell] = old + self.model.p.cell_learning_rate * (value - old)

    def update_social_feedback(self, opponent, value):
        old = self.social_feedback.get(opponent, 0.0)
        self.social_feedback[opponent] = old + self.social_learning_rate * (value - old)

    @property
    def for_chart(self):
        return (self.score / self.nb_games * 1000) if self.nb_games > 0 else 0.0

    # --- stan Q i kotwica -----------------------------------------------
    def get_state(self, p):
        if self.lists_per_other[p] == []:
            base = "START"
        else:
            base = self.my_moves_per_other[p][-1] + "|" + self.lists_per_other[p][-1]
        here = self.model.cell_at(self.location)
        risky = (here is not None and
                 self.betrayal_count_at_location.get(here, 0) >= self.model.p.generalization_threshold
                 and here in self.betrayal_count_at_location)
        return base + "|" + ("RISKY" if risky else "SAFE")

    def character_suggested_move(self, p):
        fn = {"TFT": self.TFT, "ALLC": self.ALLC, "ALLD": self.ALLD, "FTFT": self.FTFT,
              "TF2T": self.TF2T, "GRIM": self.GRIM, "WSLS": self.WSLS}.get(self.base_character)
        return fn(p) if fn else "C"

    def effective_anchor_strength(self, p):
        P = self.model.p
        n = len(self.lists_per_other[p])
        base = self.character_strength * math.exp(-P.anchor_decay_rate * n)
        here = self.model.cell_at(self.location)
        erosion = (1 - P.broken_windows_sensitivity * here.disorder) if here is not None else 1.0
        erosion = max(0.0, erosion)
        return max(0.0, min(1.0, base * erosion))

    def ensure_q_state(self, opponent, s):
        if s not in self.q_d_per_other[opponent]:
            self.q_d_per_other[opponent][s] = 1 - self.initial_cooperation_bias
            self.q_c_per_other[opponent][s] = self.initial_cooperation_bias

    def update_q(self, opponent, reward):
        s = self.pending_state[opponent]
        a = self.pending_action[opponent]
        old_q = self.q_d_per_other[opponent][s] if a == "D" else self.q_c_per_other[opponent][s]
        next_s = self.get_state(opponent)
        self.ensure_q_state(opponent, next_s)
        max_next_q = max(self.q_d_per_other[opponent][next_s], self.q_c_per_other[opponent][next_s])
        social_pref = self.social_feedback.get(opponent, 0.0)
        effective_lr = self.learning_rate * (1 + self.social_learning_boost * social_pref)
        effective_lr = max(0.01, min(0.99, effective_lr))
        new_q = old_q + effective_lr * (reward + self.discount * max_next_q - old_q)
        if a == "D":
            self.q_d_per_other[opponent][s] = new_q
        else:
            self.q_c_per_other[opponent][s] = new_q

    # --- strategie -----------------------------------------------------
    def flip(self, prob):
        return self.model.rng.random() < prob

    def strategy(self, p):
        P = self.model.p
        if not P.unlimited_games and self.height != 0:
            return None
        ch = self.character
        if ch in LEARNERS:
            base_move = self.QLEARN(p)
        else:
            fn = {"TFT": self.TFT, "ALLC": self.ALLC, "ALLD": self.ALLD, "FTFT": self.FTFT,
                  "TF2T": self.TF2T, "GRIM": self.GRIM, "WSLS": self.WSLS}.get(ch)
            if fn is None:
                raise ModelError("Nieznany charakter: %s" % ch)
            base_move = fn(p)
        if base_move == "C" and P.broken_windows_sensitivity > 0:
            here = self.model.cell_at(self.location)
            local_disorder = here.disorder if here is not None else 0.0
            if self.flip(min(0.9, P.broken_windows_sensitivity * local_disorder)):
                base_move = "D"
        if ch in LEARNERS and p in self.pending_action:
            self.pending_action[p] = base_move   # domknięcie: pending_action = to, co naprawdę zagrano
        return base_move

    def _random_start(self):
        if self.model.p.classic_start_cooperate:
            return "C"
        return "C" if self.flip(0.5) else "D"

    def TFT(self, p):
        h = self.lists_per_other[p]
        if h == []:
            return self._random_start()
        return "C" if h[-1] == "C" else "D"

    def ALLD(self, p):
        return "D"

    def ALLC(self, p):
        return "C"

    def FTFT(self, p):
        h = self.lists_per_other[p]
        if h == []:
            return "C"
        if h[-1] == "C":
            return "C"
        if h[-1] == "D" and self.flip(self.forgiveness):
            return "C"
        return "D"

    def TF2T(self, p):
        h = self.lists_per_other[p]
        if h == []:
            return self._random_start()
        return "C" if h[-2:] != ["D", "D"] else "D"

    def GRIM(self, p):
        since = self.history_offset.get(p, 0)
        h = self.lists_per_other[p]
        return "D" if "D" in (h if since == 0 else h[since:]) else "C"

    def WSLS(self, p):
        h = self.lists_per_other[p]
        if h == []:
            return self._random_start()
        my_last = self.my_moves_per_other[p][-1]
        if h[-1] == "C":
            return my_last
        return "D" if my_last == "C" else "C"

    def QLEARN(self, p):
        s = self.get_state(p)
        self.ensure_q_state(p, s)
        here = self.model.cell_at(self.location)
        env_fb = self.personal_feedback.get(here, 0.0) if here is not None else 0.0
        adjusted_q_d = self.q_d_per_other[p][s] - self.env_influence * env_fb
        adjusted_q_c = self.q_c_per_other[p][s] + self.env_influence * env_fb
        if self.flip(self.epsilon):
            action = "D" if self.flip(0.5) else "C"
        elif adjusted_q_d == adjusted_q_c:
            action = "D" if self.flip(0.5) else "C"   # remis rozstrzygany losowo
        else:
            action = "D" if adjusted_q_d > adjusted_q_c else "C"
        if self.character_strength > 0:
            if self.flip(self.effective_anchor_strength(p)):
                action = self.character_suggested_move(p)
        self.pending_state[p] = s
        self.pending_action[p] = action
        return action

    # --- ruch ------------------------------------------------------------
    def init_on_network(self):
        net = self.model.network
        self.current_node = net.closest_vertex(self.location, largest_only=self.model.p.network_cleanup)
        self.location = net.vertices[self.current_node]

    def social_score(self, candidate):
        s_s = 0.0
        cur = self.model.network.vertices[self.current_node]
        for p, pref in self.social_feedback.items():
            dist_now = _dist(cur, p.location)
            dist_candidate = _dist(candidate, p.location)
            s_s += pref * (dist_now - dist_candidate) / max(1.0, self.move_speed)
        return s_s / max(1, len(self.social_feedback))

    def choose_direction(self, candidates):
        """Wybór następnego węzła - jedno miejsce na tryby ruchu (Faza 5: "schelling")."""
        if self.model.p.movement_mode == "schelling":
            raise ModelError("movement_mode = schelling: do implementacji w Fazie 5.")
        if self.model.dest_hops is not None and self.goal is not None:
            hop = self.model.dest_next_hop(self.goal_kind, self.goal, self.current_node)
            if hop is not None and hop in candidates:
                return hop                 # Moduł 6: najkrótsza droga do celu albo wyjścia
        if self.model.rest_next_hop is not None and self.need_energy() < self.model.p.rest_threshold:
            rnh, bhs, bd = self.model.route_tables(self.decider())   # T5: drogi starszych osobno
            if bhs is not None:     # Moduł 4c: droga do wybranej ławki
                z = self.model.bench_target(self)
                if z is not None and self.model.thermal is not None and not self.th_seeking:
                    self.th_seeking = True        # Moduł 4b: nadłożona droga przy pierwszym wyborze
                    v = self.current_node
                    self.th_detour_sum += bd[z][v] - min(bd[q][v] for q in bd if v in bd[q])
                    self.th_detour_n += 1
                if z is not None:
                    hop = bhs[z].get(self.current_node)
                    if hop is not None and hop in candidates:
                        return hop
            hop = rnh.get(self.current_node)
            if hop is not None and hop in candidates:
                return hop                 # najkrótsza droga do najbliższej strefy
        return self.weighted_next_node(candidates)

    def weighted_next_node(self, candidates):
        net = self.model.network
        logits = []
        for c in candidates:
            pt = net.vertices[c]
            cell = self.model.cell_at(pt)
            fb = self.personal_feedback.get(cell, 0.0) if cell is not None else 0.0
            social = self.social_score(pt) if self.social_sensitivity > 0 else 0.0
            lg = self.sensitivity * fb + self.social_sensitivity * social
            if self.model.env is not None:     # Moduł 9 (N1): hałas odcinka
                lg += self.model.env.path_logit(self, self.current_node, c)
            if self.model.thermal is not None and self.model.p.route_sun_on:   # T5: słońce odcinka
                lg += self.model.thermal.walk_logit(self, self.current_node, c)
            logits.append(lg)
        mx = max(logits)
        weights = [math.exp(l - mx) for l in logits]   # rnd_choice normalizuje wagi
        return self.model.rng.choices(candidates, weights=weights)[0]

    def _at_target(self):
        return (self.target_node is not None and
                self.location == self.model.network.vertices[self.target_node])

    def reflex_choose_target(self):
        net = self.model.network
        neighbors = net.neighbors(self.current_node)
        out = self.model.outside
        if out and not self.through:
            neighbors = [u for u in neighbors if (self.current_node, u) not in out] or neighbors
        if not neighbors:
            self.target_node = self.current_node
            self.path = None
        else:
            new_target = self.choose_direction(neighbors)
            if out and (self.current_node, new_target) in out:
                self.used_bypass = True
            if self.model.env is not None:     # Moduł 9: hałas odcinka (licznik), R3 postój przy atraktorze
                self.model.env.on_edge(self, self.current_node, new_target)
            if self.model.shade_track:         # T5: metry w słońcu (licznik)
                self.model.thermal.on_edge(self, self.current_node, new_target)
            self.path = net.adj[self.current_node][new_target]
            self.path_pos = 0.0
            self.prev_node = self.current_node
            self.target_node = new_target
            self.current_node = new_target

    def reflex_move_on_network(self):
        # goto(target, on: path_network, speed: move_speed) - wzdłuż polilinii krawędzi
        left = self._advance(self.move_speed * self.exh_mult)    # Moduł 4d: zwolnienie (1 = bez zmian)
        if not self.model.p.move_carry_over:
            return
        # reszta dystansu przez węzeł na następną krawędź; stop w celu, wyjściu i strefie odpoczynku
        hops = 0
        while left > 1e-9 and self._at_target() and not self._stop_at_node() and hops < 1000:
            hops += 1
            self.reflex_choose_target()
            if not self.path or self._at_target() or self.env_stop_left > 0:
                break
            left = self._advance(left)

    def _advance(self, d):
        """Przesuwa o d metrów wzdłuż bieżącej krawędzi; zwraca dystans, który został po dojściu do węzła."""
        if not self.path:
            self.location = self.model.network.vertices[self.target_node]
            return 0.0
        pts = self.path
        pos = self.path_pos + d
        acc = 0.0
        for i in range(len(pts) - 1):
            seg = _dist(pts[i], pts[i + 1])
            if acc + seg >= pos:
                t = (pos - acc) / seg if seg > 0 else 1.0
                self.location = (pts[i][0] + t * (pts[i + 1][0] - pts[i][0]),
                                 pts[i][1] + t * (pts[i + 1][1] - pts[i][1]))
                self.path_pos = pos
                if i == len(pts) - 2 and t >= 1.0:
                    self.location = self.model.network.vertices[self.target_node]
                return 0.0
            acc += seg
        self.location = self.model.network.vertices[self.target_node]
        self.path_pos = acc
        return pos - acc

    def _stop_at_node(self):
        """move_carry_over: węzeł, w którym agent kończy cykl (cel, wyjście, strefa przy niskiej energii)."""
        m = self.model
        if m.dest_hops is not None and self.goal is not None and m.dest_at_goal(self):
            return True
        return (m.rest_next_hop is not None and self.need_energy() < m.p.rest_threshold
                and self.current_node in m.rest_zone_set and m.bench_can_sit(self))

    def need_energy(self):
        """Moduł 7: energia decydująca o odpoczynku – własna albo najniższa w grupie (lider)."""
        if not (self.grp_adults or self.grp_children):
            return self.energy
        return min([self.energy] + [q.energy for q in self.grp_adults] + [c.energy for c in self.grp_children])

    def decider(self):
        """Moduł 7: kto wybiera ławkę i ocenia ją cieplnie – najbardziej zmęczony dorosły (w odpoczynku: ten,
        kto zatrzymał grupę), przy dziecku lider."""
        if not (self.grp_adults or self.grp_children):
            return self
        w = self.rest_who if self.resting else min([self] + self.grp_adults + self.grp_children,
                                                   key=lambda q: q.energy)
        return w if isinstance(w, Player) else self

    def group_need(self):
        return 1 + len(self.grp_adults) + len(self.grp_children)

    def reflex_wander(self):
        rng = self.model.rng
        self.heading += rng.uniform(-45.0, 45.0)
        x = self.location[0] + self.speed * math.cos(math.radians(self.heading))
        y = self.location[1] + self.speed * math.sin(math.radians(self.heading))
        if not (0 <= x <= self.model.width and 0 <= y <= self.model.height):
            self.heading = rng.uniform(0, 360)
            x = min(max(x, 0.0), self.model.width)
            y = min(max(y, 0.0), self.model.height)
        self.location = (x, y)

    def reflex_height_decay(self):
        """Tryb z limitem gier: wypłata trafia do height (blokada) i przechodzi do score po 1 na cykl.
        U7: to, co zostało w height w ostatnim cyklu, nie trafia do score (tak samo w PD.gaml), więc
        mean_for/for_chart lekko zaniżają wynik świeżo grających agentów. Eksperymenty zgodności używają
        unlimited_games=True, gdzie tego efektu nie ma."""
        if self.height > 0:
            self.height -= 1
            self.score += 1

    def reflex_do_you_wanna_play(self):
        m, P = self.model, self.model.p
        if P.well_mixed and P.kin_on and P.kin_matching_prob > 0 and self.flip(P.kin_matching_prob):
            if P.kin_matching_mode == "strategy":  # kontrola P4: partner z tą samą strategią
                nearby = [q for q in m.players if q is not self and q.character == self.character]
            else:
                nearby = self.relatives()          # α: partner spośród krewnych
            if not nearby:
                nearby = [q for q in m.players if q is not self]
        elif P.well_mixed:
            nearby = [q for q in m.players if q is not self and q.in_park]
        else:
            if P.fast_play != "play" and self.mode != "walk":
                return                      # Z11: szybcy (bieg, rower) nie zaczynają gry
            nearby = m.players_within(self, P.vision_radius)
            if P.fast_play == "exclude":
                nearby = [q for q in nearby if q.mode == "walk"]
            if self.group_id >= 0:          # Moduł 7: towarzysze z grupy to nie spotkanie
                nearby = [q for q in nearby if q.group_id != self.group_id]
        if not nearby:
            return
        self.enemy = m.rng.choice(nearby)
        enemy = self.enemy
        if P.fast_play == "skip" and enemy.mode != "walk":
            self.lost_games += 1            # wylosował przejeżdżającego: w tym cyklu bez gry
            return
        if enemy is not None and (P.unlimited_games or enemy.height == 0):
            key = m.pair_key(self, enemy)
            if key not in m.active_pairs:
                loc = ((self.location[0] + enemy.location[0]) / 2,
                       (self.location[1] + enemy.location[1]) / 2)
                g = m.create_game(self, enemy, key, loc)
                if m.rest_next_hop is not None and (self.resting or enemy.resting):
                    m.rest_games += 1
                if P.pair_cooldown > 0:
                    m.active_pairs[key] = g

    def reflex_rest(self):
        """Moduł 4: True = agent odpoczywa w tym cyklu (stoi i odzyskuje energię, ale gra z sąsiadami)."""
        P, m = self.model.p, self.model
        grp = self.grp_adults or self.grp_children
        if self.resting:
            end = P.rest_target if self.rest_end is None else self.rest_end
            env = m.env if m.env is not None and P.noise_on and P.noise_recovery_on else None
            rr = self.rest_recovery_rate()
            if env is not None:            # Moduł 9 (N2): hałas spowalnia odzysk
                rr *= env.recovery(self, self.current_node)
            self.energy = min(P.rest_target, self.energy + rr)
            self.rest_cycles += 1
            self.sh_bout += 1
            if grp:                        # Moduł 7: grupa rusza, gdy odpocznie ten, kto ją zatrzymał
                for q in self.grp_adults + self.grp_children:
                    rq = q.rest_recovery_rate()
                    if env is not None:
                        rq *= env.recovery(q, self.current_node)
                    q.energy = min(P.rest_target, q.energy + rq)
                    q.rest_cycles += 1
                if self.rest_who.energy >= end and not self._shade_hold():
                    self.resting = False
                    for q in self.grp_adults + self.grp_children:
                        q.resting = False
            elif self.energy >= end and not self._shade_hold():
                self.resting = False
            return self.resting
        if (self.need_energy() < P.rest_threshold and self.current_node in m.rest_zone_set
                and (self.target_node is None or self._at_target()) and m.bench_can_sit(self)):
            if grp:
                self.rest_who = min([self] + self.grp_adults + self.grp_children, key=lambda q: q.energy)
            if m.bench_hops is not None and m.p.bench_choice_on:
                k = m.bench_seat_kind(self)
                self.bench_n[k] += 1
                for q in self.grp_adults:
                    q.bench_n[k] += 1
            if m.thermal is not None:
                self.rest_end = m.thermal.rest_end(self.decider(), self.current_node)
                self.th_seeking = False
                if P.dwell_shade_on:       # T6: cień wydłuża pobyt
                    self.sh_mult = m.thermal.dwell_mult(self.decider(), self.current_node)
                    self.sh_mult_sum += self.sh_mult
                    self.sh_rest_n += 1
            self.sh_bout, self.sh_extra = 1, -1
            if m.env is not None:
                m.env.on_rest(self, self, self.current_node)
            if m.pr_zone is not None:         # R4: licznik pr ławki odpoczynku
                x = m.pr_zone.get(self.current_node, P.pr_default)
                self.pr_rest_n += 1
                self.pr_rest_sum += x
                self.pr_rest_hi += x >= 0.75
            self.resting = True
            self.rest_cycles += 1
            self.rest_bouts_n += 1
            m.rest_bouts += 1
            for q in self.grp_adults:
                q.resting = True
                q.rest_cycles += 1
                q.rest_bouts_n += 1
                m.rest_bouts += 1
            for c in self.grp_children:
                c.resting = True
                c.rest_cycles += 1
                c.rest_bouts_n += 1
            return True
        return False

    def _shade_hold(self):
        """T6: True = agent zostaje na ławce po odzysku energii: dodatek = round((m − 1) × cykle odpoczynku)."""
        if not self.model.p.dwell_shade_on:
            return False
        if self.sh_extra < 0:
            self.sh_extra = int(math.floor((self.sh_mult - 1.0) * self.sh_bout + 0.5))   # jak round w GAML
            self.sh_extra_sum += self.sh_extra
        if self.sh_extra > 0:
            self.sh_extra -= 1
            return True
        return False

    def rest_recovery_rate(self):
        """Z2: odzysk energii na cykl wg profilu (< 0 w parametrze profilu = rest_recovery)."""
        P = self.model.p
        r = P.rest_recovery_aided if self.aided else (P.rest_recovery_frail if self.frail else -1.0)
        return r if r >= 0 else P.rest_recovery

    def profile(self):
        return "aided" if self.aided else ("frail" if self.frail else "regular")

    def reflex_stand(self):
        """Moduł 4d: odpoczynek na stojąco (bez ławki): odzysk × exhaust_stand_recovery do rest_threshold;
        w grupie odzyskują wszyscy, rusza, gdy najsłabszy dojdzie do progu. True = stoi w tym cyklu."""
        P = self.model.p
        if self.need_energy() >= P.rest_threshold:   # odpoczął wcześniej (np. na ławce): idzie dalej
            self.standing = False
            return False
        k = P.exhaust_stand_recovery
        for q in [self] + self.grp_adults + self.grp_children:
            q.energy = min(P.rest_target, q.energy + k * q.rest_recovery_rate())
            q.stand_cycles += 1
        if self.need_energy() >= P.rest_threshold:
            self.standing = False
        return True

    def reflex_destination(self):
        """Moduł 6: True = agent stoi w celu w tym cyklu (gra z sąsiadami, nie idzie dalej)."""
        m = self.model
        if self.dwell_left > 0:
            self.dwell_left -= 1
            self.dwell_cycles += 1
            if self.dwell_left == 0:
                m.dest_next_goal(self)
            return True
        if self.goal is not None and m.dest_at_goal(self) and (self.target_node is None or self._at_target()):
            m.dest_arrived(self)
            return self.dwell_left > 0
        return False

    def step(self):
        P = self.model.p
        if self.group_lead is not None:   # Moduł 7: członek grupy idzie z liderem, gra z obcymi
            self.model._group_sync(self.group_lead)
            if not self.in_park:           # lider wyszedł w tym cyklu
                return
            if not P.unlimited_games:
                self.reflex_height_decay()
            if P.unlimited_games or self.height == 0:
                self.reflex_do_you_wanna_play()
            return
        if self.model.dest_hops is not None and self.reflex_destination():
            if P.unlimited_games or self.height == 0:
                self.reflex_do_you_wanna_play()
            return
        if not self.in_park:               # Moduł 6: wyszedł wyjściem w tym cyklu
            return
        if self.model.rest_next_hop is not None and self.reflex_rest():
            if P.unlimited_games or self.height == 0:
                self.reflex_do_you_wanna_play()
            return
        if self.standing and self.reflex_stand():  # Moduł 4d: stoi i odpoczywa poza ławką
            if P.unlimited_games or self.height == 0:
                self.reflex_do_you_wanna_play()
            return
        if P.exhaust_on and self.model.rest_next_hop is not None:   # Moduł 4d: tempo wg najsłabszego w grupie
            ne = self.need_energy()
            self.exh_mult = 1.0 if ne >= P.rest_threshold else \
                P.exhaust_speed_min + (1.0 - P.exhaust_speed_min) * ne / P.rest_threshold
        if (self.model.rest_next_hop is not None and self.target_node is not None and not self._at_target()
                and self.env_stop_left == 0):        # Moduł 9 (R3): w postoju bez zmęczenia
            ms = self.move_speed * self.exh_mult     # Moduł 4d: zmęczenie na metr, więc wg przebytego dystansu
            if self.model.thermal is not None:       # Moduł 4b (T3): upał i cień odcinka
                hf = self.model.thermal.heat_factor(self)
                self.th_walk_cycles += 1
                self.th_heat_sum += hf
                self.energy = max(0.0, self.energy - self.fatigue * ms * hf)
            else:
                self.energy = max(0.0, self.energy - self.fatigue * ms)
            if self.energy < P.rest_threshold:     # niezaspokojona potrzeba odpoczynku
                self.low_energy_cycles += 1
                if self.energy == 0.0:
                    self.zero_energy_cycles += 1
            if self.grp_adults or self.grp_children:   # Moduł 7: każdy członek męczy się wg siebie
                self.model._group_walk_energy(self)
            if P.visit_memory_on and self.need_energy() <= P.exhaust_leave_energy:
                self.mem_exh = True                   # Moduł 5d: wizyta z wyczerpaniem (liczy się przy wyjściu)
            if P.exhaust_on and P.exhaust_stand_on:
                if self.need_energy() <= P.exhaust_leave_energy:   # Moduł 4d: staje od następnego cyklu
                    self.standing = True
                    self.stand_bouts += 1
            elif (P.exhaust_on and P.exhaust_leave_on and self.model.visit_rng is not None and not self.wants_exit
                    and not self.through and self.need_energy() <= P.exhaust_leave_energy):
                self.exh_out = True                   # Moduł 4d: koniec wizyty w kroku 5c
        if P.real_env and not P.well_mixed and (self.target_node is None or self._at_target()):
            self.reflex_choose_target()
        if P.real_env and not P.well_mixed and self.target_node is not None and not self._at_target():
            if self.env_stop_left > 0:         # Moduł 9 (R3): stoi przy atraktorze (gra dalej)
                self.env_stop_left -= 1
            else:
                self.reflex_move_on_network()
        if not P.real_env and not P.well_mixed:
            self.reflex_wander()
        if not P.unlimited_games:
            self.reflex_height_decay()
        if P.unlimited_games or self.height == 0:
            self.reflex_do_you_wanna_play()


# ---------------------------------------------------------------------------
# model (global)
# ---------------------------------------------------------------------------

class Child:
    """Moduł 7: dziecko w grupie – idzie z liderem, męczy się i odpoczywa, zajmuje miejsce na ławce, nie gra.
    Nie należy do model.players (nie zmienia puli strategii ani metryk gier)."""
    frail = False
    aided = False
    through = False
    mode = "walk"

    def __init__(self, model, name):
        self.model = model
        self.name = name
        self.energy = 1.0
        self.fatigue = 0.0
        self.speed_factor = 1.0
        self.resting = False
        self.in_park = True
        self.location = (0.0, 0.0)
        self.current_node = self.target_node = self.prev_node = None
        self.path = None
        self.path_pos = 0.0
        self.group_lead = None
        self.sex = None               # Moduł 8 (tylko do raportu)
        self.rest_cycles = self.rest_bouts_n = 0
        self.low_energy_cycles = self.zero_energy_cycles = self.park_cycles = 0
        self.arrival_energy_sum = 0.0
        self.arrivals = 0
        self.standing = False         # Moduł 4d (stoi z liderem)
        self.stand_cycles = 0

    def rest_recovery_rate(self):
        return self.model.p.rest_recovery

    def profile(self):
        return "child"


class EnvMod:
    """Moduł 9: hałas (N1 wybór ławki i odcinka, N2 odzysk na ławce, N4 wejścia – wrażliwość), powietrze (A1,
    tylko wrażliwość) i atraktory (R1/R2 waga ławki, R3 krótki postój). Dane: pola noise_db, att_<typ> ławek
    w rest_zone_file (średnia z ławek przy węźle) i pola noise_db, att_stop_n linii sieci (env_prep.py)."""
    ATT_TYPES = ("water", "fountain", "view", "artwork", "playground")

    def __init__(self, model):
        self.model = m = model
        P = m.p
        if not P.real_env or P.well_mixed:
            raise ModelError("Moduł 9 (noise_on / att_on) wymaga sieci ścieżek (real_env, bez well_mixed).")
        if (P.air_on or P.noise_visit_beta > 0) and not (P.bank_on and P.visit_mode == "agent"):
            raise ModelError("Moduł 9: air_on i noise_visit_beta działają w Module 5c (bank_on, visit_mode = agent).")
        if P.noise_r_hi <= P.noise_r_lo or not (0.0 <= P.noise_r_min <= 1.0):
            raise ModelError("Moduł 9: noise_r_hi > noise_r_lo i 0 <= noise_r_min <= 1.")
        if P.att_stop_max_s < P.att_stop_min_s or P.att_stop_min_s < 0:
            raise ModelError("Moduł 9: 0 <= att_stop_min_s <= att_stop_max_s.")
        if (P.noise_on or P.att_on) and not P.rest_on:
            m.warnings.append("OSTRZEŻENIE: Moduł 9 bez rest_on – działa tylko ruch (N1 odcinki, R3 postój).")
        self.zone_L, self.zone_att = self._zones()
        self.edge_L, self.edge_stop = self._edges()
        Ls = sorted(self.edge_L.get(e, P.noise_default_db) for e in self._all_edges())
        self.park_L = Ls[len(Ls) // 2] if Ls else P.noise_default_db     # N4: mediana L odcinków
        self.air = {}
        if P.air_on and P.air_mode == "table":
            if not P.air_file:
                raise ModelError("Moduł 9: air_mode = table wymaga air_file (air_hourly.csv).")
            with open(P.air_file, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if int(r["month"]) == int(P.thermal_month):
                        self.air[int(r["hour"])] = float(r["air_mult"])
            if len(self.air) != 24:
                raise ModelError("Moduł 9: %s nie ma 24 godzin miesiąca %s." % (P.air_file, P.thermal_month))
        elif P.air_on and P.air_mode != "class":
            raise ModelError("air_mode: table / class, nie %s" % P.air_mode)
        # R3: osobny generator – włączenie modułu nie zmienia losowań reszty modelu
        self.rng = random.Random(model.seed * 7919 + 9)

    def _all_edges(self):
        net = self.model.network
        return {(min(a, b), max(a, b)) for a in net.adj for b in net.adj[a]}

    def _zones(self):
        m, P = self.model, self.model.p
        accL, accA = {}, {}
        if P.rest_on and P.rest_zone_file:
            with open(P.rest_zone_file, encoding="utf-8") as f:
                data = json.load(f)
            feats = data.get("features", []) if data.get("type") == "FeatureCollection" else [data]
            for ft in feats:
                g = ft.get("geometry") if ft.get("type") == "Feature" else ft
                pr = ft.get("properties") or {}
                if not g or pr.get("layer") in ("roads", "obstacles", "boundary") or g.get("type") != "Point":
                    continue
                v = m.network.closest_vertex(m.network.to_local(g["coordinates"][0], g["coordinates"][1]),
                                             largest_only=P.network_cleanup)
                if v is None:
                    continue
                a = accL.setdefault(v, [0.0, 0])         # ławka bez noise_db = poniżej progu mapy
                a[0] += float(pr["noise_db"]) if pr.get("noise_db") is not None else P.noise_default_db
                a[1] += 1
                b = accA.setdefault(v, [[0.0] * len(self.ATT_TYPES), 0])
                for i, t in enumerate(self.ATT_TYPES):
                    b[0][i] += float(pr.get("att_" + t) or 0.0)
                b[1] += 1
        return ({v: a[0] / a[1] for v, a in accL.items()},
                {v: [x / b[1] for x in b[0]] for v, b in accA.items()})

    def _edges(self):
        net = self.model.network
        props = getattr(net, "line_props", None)
        L, S = {}, {}
        if not props:
            return L, S
        index = {(round(x, 6), round(y, 6)): i for i, (x, y) in enumerate(net.vertices)}
        for pl, pr in zip(net.polylines, props):
            a = index.get((round(pl[0][0], 6), round(pl[0][1], 6)))
            b = index.get((round(pl[-1][0], 6), round(pl[-1][1], 6)))
            if a is None or b is None or a == b:
                continue
            k = (min(a, b), max(a, b))
            if pr.get("noise_db") is not None:
                L[k] = float(pr["noise_db"])
            if pr.get("att_stop_n"):
                S[k] = int(pr["att_stop_n"])
        return L, S

    @staticmethod
    def older(p):
        return bool(p.frail or p.aided)

    def l0(self, p):
        P = self.model.p
        return P.noise_l0 + (P.noise_l0_shift_older if self.older(p) else 0.0)

    def zone_noise(self, z):
        return self.zone_L.get(z, self.model.p.noise_default_db)

    def edge_noise(self, a, b):
        return self.edge_L.get((min(a, b), max(a, b)), self.model.p.noise_default_db)

    def att_score(self, p, unit, z):
        """R1/R2: Σ a_typ · s_typ ławek strefy z (p decyduje, unit = lider jednostki)."""
        P = self.model.p
        s = self.zone_att.get(z)
        if s is None:
            return 0.0
        om = P.att_older_mult if self.older(p) else 1.0
        a_pg = P.att_a_playground_carer if unit.grp_children else P.att_a_playground
        a = (P.att_a_water * om, P.att_a_fountain, P.att_a_view * om, P.att_a_artwork, a_pg)
        return sum(x * y for x, y in zip(a, s))

    def bench_cost(self, p, unit, z):
        """N1 + R1 jako metry drogi: env_bench_m × (−ln waga); waga = exp(−β·max(0, L − L0)) × (1 + w·A)."""
        P = self.model.p
        c = 0.0
        if P.noise_on and P.noise_beta_bench > 0:
            c += P.noise_beta_bench * max(0.0, self.zone_noise(z) - self.l0(p))
        if P.att_on and P.att_w > 0:
            c -= math.log(1.0 + P.att_w * self.att_score(p, unit, z))
        return P.env_bench_m * c

    def path_logit(self, p, a, b):
        P = self.model.p
        if not P.noise_on or P.noise_beta_path <= 0:
            return 0.0
        return -P.noise_beta_path * max(0.0, self.edge_noise(a, b) - self.l0(p))

    def recovery(self, p, z):
        """N2: mnożnik odzysku energii na ławce w strefie z."""
        P = self.model.p
        if not (P.noise_on and P.noise_recovery_on):
            return 1.0
        L = self.zone_noise(z)
        t = min(1.0, max(0.0, (L - P.noise_r_lo) / (P.noise_r_hi - P.noise_r_lo)))
        drop = t * (1.0 - P.noise_r_min)
        if self.older(p) and getattr(p, "sex", None) == "F":
            drop *= P.noise_r_older_female_mult
        return max(0.0, 1.0 - drop)

    def visit_mult(self, hour):
        """A1 i N4: mnożnik λ wejść (poza kalibracją λ₀)."""
        P = self.model.p
        f = 1.0
        if P.air_on:
            if P.air_mode == "table":
                f *= self.air[hour]
            else:
                f *= P.air_mullan[int(P.air_class)]
        if P.noise_on and P.noise_visit_beta > 0:
            f *= math.exp(-P.noise_visit_beta * max(0.0, self.park_L - P.noise_l0))
        return f

    def on_edge(self, p, a, b):
        """Wybrany odcinek a -> b: licznik hałasu odcinków i R3 (postój z p = 1 − (1 − p_stop)^n)."""
        P = self.model.p
        p.env_edge_n += 1
        p.env_edge_L += self.edge_noise(a, b)
        if P.att_stop_on and P.att_stop_p > 0:
            n = self.edge_stop.get((min(a, b), max(a, b)), 0)
            if n and self.rng.random() < 1.0 - (1.0 - P.att_stop_p) ** n:
                sec = self.rng.uniform(P.att_stop_min_s, P.att_stop_max_s)
                p.env_stop_left = max(1, int(round(sec / P.cycle_seconds)))
                p.env_stops += 1

    def on_rest(self, p, unit, z):
        P = self.model.p
        L = self.zone_noise(z)
        p.env_rest_n += 1
        p.env_rest_L += L
        p.env_rest_55 += L >= 55.0
        p.env_rest_65 += L >= 65.0
        p.env_rest_r += self.recovery(p, z)
        A = self.att_score(p, unit, z)
        p.env_rest_A += A
        p.env_rest_att += A > 0


class ThermalEnv:
    """Moduł 4b: zegar doby, temperatura i UTCI z pliku godzinowego, słońce przy strefach, cień odcinków.

    Godzina = clock_start_hour + (cykl × cycle_seconds / 3600) mod (clock_end_hour - clock_start_hour);
    wiersz pliku dla pełnej godziny (bez interpolacji). Strefa: udział słońca sun_summer (liście)
    albo sun_spring (bez liści), średnia z ławek przypisanych do węzła. Odcinek: pole shade (liście)
    albo shade_leafless (bez liści) obiektu linii w GeoJSON sieci."""

    def __init__(self, model):
        P = model.p
        self.model = model
        if P.clock_end_hour <= P.clock_start_hour or P.cycle_seconds <= 0 or P.shade_slope <= 0:
            raise ModelError("Moduł 4b: clock_end_hour > clock_start_hour, cycle_seconds > 0, shade_slope > 0.")
        self.rows = None
        self.t_typ = {}                           # Moduł 5b: Ta dnia typowego (godzina -> °C), punkt odniesienia
        if P.thermal_file:
            self.rows = {}
            with open(P.thermal_file, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if int(r["month"]) != int(P.thermal_month):
                        continue
                    if r["scenario"] == "typowy":
                        self.t_typ[int(r["hour"])] = float(r["t_air"])
                    if r["scenario"] == P.thermal_scenario:
                        self.rows[int(r["hour"])] = (float(r["t_air"]), float(r["utci_shade"]),
                                                     float(r["utci_sun"]), int(r["leaf_on"]) == 1)
            if not self.rows:
                raise ModelError("Brak wierszy scenariusza %s, miesiąc %s w %s."
                                 % (P.thermal_scenario, P.thermal_month, P.thermal_file))
        self._sun = self._zone_sun()              # węzeł -> (sun_summer, sun_spring)
        self.edge_shade = self._edge_shade()      # (a, b), a < b -> (shade, shade_leafless)
        # T1: każdy agent ma własny próg T50_i z rozkładu logistycznego (średnia shade_t50 + przesunięcie
        # profilu, skala shade_slope), więc udział chcących cienia przy t_air = krzywa logistyczna.
        # Osobny generator: włączenie modułu nie zmienia losowań reszty modelu.
        rng = random.Random(model.seed * 7919 + 4)
        for p in model.players:
            u = min(max(rng.random(), 1e-9), 1 - 1e-9)
            p.th_t50 = P.shade_t50 + P.shade_slope * math.log(u / (1 - u))
            p.th_t50 += P.shade_t50_shift_aided if p.aided else (P.shade_t50_shift_frail if p.frail else 0.0)
        self.hour = None
        self.update(0)

    def _zone_sun(self):
        m, P = self.model, self.model.p
        acc = {}
        if P.rest_zone_file:
            with open(P.rest_zone_file, encoding="utf-8") as f:
                data = json.load(f)
            feats = data.get("features", []) if data.get("type") == "FeatureCollection" else [data]
            for ft in feats:
                g = ft.get("geometry") if ft.get("type") == "Feature" else ft
                pr = ft.get("properties") or {}
                if not g or pr.get("layer") in ("roads", "obstacles", "boundary") or g.get("type") != "Point":
                    continue
                x, y = g["coordinates"][0], g["coordinates"][1]
                v = m.network.closest_vertex(m.network.to_local(x, y), largest_only=P.network_cleanup)
                if v is None or "sun_summer" not in pr:
                    continue
                a = acc.setdefault(v, [0.0, 0.0, 0])
                a[0] += float(pr["sun_summer"])
                a[1] += float(pr.get("sun_spring", pr["sun_summer"]))
                a[2] += 1
        return {v: (a[0] / a[2], a[1] / a[2]) for v, a in acc.items()}

    def _edge_shade(self):
        net = self.model.network
        props = getattr(net, "line_props", None)
        out = {}
        if not props:
            return out
        index = {(round(x, 6), round(y, 6)): i for i, (x, y) in enumerate(net.vertices)}
        for pl, pr in zip(net.polylines, props):
            if "shade" not in pr:
                continue
            a = index.get((round(pl[0][0], 6), round(pl[0][1], 6)))
            b = index.get((round(pl[-1][0], 6), round(pl[-1][1], 6)))
            if a is None or b is None or a == b:
                continue
            sh = float(pr["shade"])
            out[(min(a, b), max(a, b))] = (sh, float(pr.get("shade_leafless", sh)))
        return out

    def update(self, cycle):
        P = self.model.p
        span = P.clock_end_hour - P.clock_start_hour
        h = P.clock_start_hour + (cycle * P.cycle_seconds / 3600.0) % span
        hour = int(math.floor(h)) % 24
        if hour == self.hour:
            return
        self.hour = hour
        if self.rows is not None:
            row = self.rows.get(hour)
            if row is None:
                raise ModelError("Plik godzinowy nie ma godziny %d." % hour)
            self.t_air, self.utci_shade, self.utci_sun, self.leaf_on = row
        else:
            self.t_air, self.utci_shade = P.thermal_t_air, P.thermal_t_air
            self.utci_sun, self.leaf_on = P.thermal_t_air + P.thermal_sun_gain, bool(P.thermal_leaf_on)
        if self.model.route_ready:         # T5: drogi na nowo, gdy zmienia się słońce albo liście
            self.model._route_rebuild()

    def zone_sun(self, v):
        s = self._sun.get(v)
        if s is None:
            return self.model.p.bench_sun_default
        return s[0] if self.leaf_on else s[1]

    def match(self, p, v):
        """T1: dopasowanie cieplne strefy v dla agenta p, w [0, 1]: udział słońca, gdy agent chce słońca
        (t_air <= jego T50), udział cienia, gdy chce cienia."""
        sun = self.zone_sun(v)
        return 1.0 - sun if self.t_air > p.th_t50 else sun

    def detour_m(self, p):
        P = self.model.p
        return P.bench_detour_m_aided if p.aided else P.bench_detour_m

    def heat_factor(self, p):
        """T3: mnożnik zmęczenia na bieżącym odcinku (current_node -> target_node)."""
        P = self.model.p
        k = P.k_heat_aided if p.aided else (P.k_heat_frail if p.frail else P.k_heat_regular)
        if k == 0:
            return 1.0
        a, b = p.current_node, p.target_node
        sh = self.edge_shade.get((min(a, b), max(a, b))) if a is not None and b is not None else None
        shade = P.path_shade_default if sh is None else (sh[0] if self.leaf_on else sh[1])
        utci = self.utci_sun - (self.utci_sun - self.utci_shade) * shade
        return 1.0 + k * max(0.0, utci - P.utci_heat_threshold)

    # --- T5 (R1 przeglądu): koszt trasy w słońcu -----------------------
    def edge_sun(self, a, b):
        """T5: nasłonecznienie odcinka s = 1 − ρ · cień (cień drzewa liczy się jak (1 − ρ) słońca, Melnikov 2022)."""
        P = self.model.p
        sh = self.edge_shade.get((min(a, b), max(a, b)))
        shade = P.path_shade_default if sh is None else (sh[0] if self.leaf_on else sh[1])
        return 1.0 - P.route_sun_tree_rho * shade

    def sun_up(self):
        return self.utci_sun - self.utci_shade > self.model.p.route_sun_min_dutci

    def route_beta(self, p):
        P = self.model.p
        bo = P.route_sun_beta_older
        return bo if bo >= 0 and EnvMod.older(p) else P.route_sun_beta

    def route_cost(self, beta):
        """T5: koszt krawędzi dla Dijkstry = L · (1 + (β − 1) · s)."""
        k = beta - 1.0

        def cost(a, b, pl):
            return _polyline_length(pl) * (1.0 + k * self.edge_sun(a, b))
        return cost

    def walk_logit(self, p, a, b):
        """T5: spacer bez celu: logit −(β − 1) · s · route_sun_walk_w (0 bez słońca albo przy β = 1). Bez długości
        odcinka: w spacerze bez celu kara za metry faworyzowałaby krótkie odcinki, nie cień."""
        P = self.model.p
        k = self.route_beta(p) - 1.0
        if k == 0.0 or P.route_sun_walk_w <= 0 or not self.sun_up():
            return 0.0
        return -k * self.edge_sun(a, b) * P.route_sun_walk_w

    def on_edge(self, p, a, b):
        L = _polyline_length(self.model.network.adj[a][b])
        p.sh_len += L
        if self.sun_up():
            p.sh_sun += L * self.edge_sun(a, b)

    # --- T6 (R3 przeglądu): cień wydłuża pobyt --------------------------
    def dwell_mult(self, p, v):
        """T6: mnożnik pobytu 1 + (max − 1) · h; h = komfort strefy: chcący cienia – udział cienia
        (starsi: max przy dwell_shade_opt_older, Li 2024), chcący słońca – udział słońca.
        G3 NS4 (dwell_reach_m > 0): h = najlepszy komfort wśród stref w zasięgu (wybór słońce/cień obok ławki)."""
        P = self.model.p
        if P.dwell_reach_m > 0:
            h = max(self.dwell_comfort(p, u) for u in self.reach_zones(v))
        else:
            h = self.dwell_comfort(p, v)
        return 1.0 + (P.dwell_shade_max - 1.0) * h

    def reach_zones(self, v):
        """NS4: strefy (węzły ławek) w promieniu dwell_reach_m od węzła v, łącznie z v; pamięć podręczna."""
        cache = self.__dict__.setdefault("_reach", {})
        if v not in cache:
            m = self.model
            R = m.p.dwell_reach_m
            if v is None or not (0 <= v < len(m.network.vertices)):
                cache[v] = [v]
            else:
                xv, yv = m.network.vertices[v]
                cache[v] = [v] + [u for u in m.rest_zones if u != v and
                                  (m.network.vertices[u][0] - xv) ** 2 + (m.network.vertices[u][1] - yv) ** 2 <= R * R]
        return cache[v]

    def dwell_comfort(self, p, v):
        P = self.model.p
        sun = self.zone_sun(v)
        if self.t_air > p.th_t50:
            sh = 1.0 - sun
            if EnvMod.older(p):
                opt = P.dwell_shade_opt_older
                h = max(0.0, 1.0 - abs(sh - opt) / max(opt, 1.0 - opt))
            else:
                h = sh
        else:
            h = sun
        return h

    def rest_end(self, p, v):
        """T2: energia końca odpoczynku w strefie v (niedopasowana: wcześniej)."""
        P = self.model.p
        m = self.match(p, v)
        p.th_rest_n += 1
        p.th_rest_match_sum += m
        if m < 0.5:
            p.th_rest_mismatch_n += 1
            return P.rest_threshold + (P.rest_target - P.rest_threshold) * P.dwell_mismatch_factor
        return P.rest_target


class Model:
    def __init__(self, params=None, seed=None, geojson=None, network=None, echo_games=False, **overrides):
        self.p = params if isinstance(params, Params) else Params(**(params or {}), **overrides)
        self.seed = seed if seed is not None else random.randrange(2 ** 31)
        self.rng = random.Random(self.seed)
        self.echo_games = echo_games
        self.cycle = 0
        self.nb_game = 0
        self.nb_moves_C = 0
        self.nb_moves_D = 0
        self.nb_exploitations = 0
        self.nb_forgets_total = 0
        self.nb_forgets_prev = 0
        self.forgets_last_cycle = 0
        self.nb_character_changes = 0
        self.ts_prev_C = 0
        self.ts_prev_D = 0
        # etap 1: stabilizacja
        self.stab_sum = []
        self.stab_samples = 0
        self.stab_prev = []
        self.stab_last = []
        self.stab_count = 0
        self.stabilized_at = -1
        self.stab_prev_C = 0
        self.stab_prev_D = 0
        self.win_games0 = 0
        self.win_expl0 = 0
        self.exploit_last_window = 0.0
        self.tr = [0, 0.0, 0.0, 0.0, 0.0]   # n, Σt, Σy, Σt², Σty (udział ALLD, 2. połowa przebiegu)
        self.perf_last_time = 0.0
        self.active_pairs = {}
        self.games = []
        self.players = []
        self.character_pool = []
        self._bucket = None        # indeks przestrzenny dla players_within (kubełki o boku = promień)
        self._grid = {}
        # wyjścia (odpowiedniki plików w ../results/)
        self.game_log = []            # PD.csv
        self.ablation_rows = []       # ablation_results.csv
        self.fingerprint_rows = []    # regression_fingerprint.csv
        self.perf_rows = []           # perf.csv
        self.family_rows = []         # family_timeseries.csv
        self.families = []            # Moduł 3: listy graczy wg family_id
        self.kin_stats = KinStats()   # cały przebieg
        self.kin_window_stats = KinStats()
        self.p4_intervals = self.p4_agree = 0   # interwały ewolucji z testem znaku (P4)
        self.kin_first_window = None
        self.kin_last_window = None
        self.timeseries_rows = []     # character_timeseries.csv
        self.compat_rows = []         # compat_results.csv
        self.profile_rows = []        # profiles_results.csv
        self.rest_next_hop = None     # Moduł 4: węzeł -> następny węzeł w stronę najbliższej strefy
        self.rest_zones = []
        self.rest_zone_set = frozenset()
        self.thermal = None           # Moduł 4b (ThermalEnv), tylko przy thermal_on i rest_on
        self.route_ready = False      # T5: tablice dróg z kosztem słońca gotowe (po ustawieniu celów)
        self.route_key = None         # T5: (liście, słońce) bieżących tablic
        self.route_cache = {}         # T5: (liście, słońce) -> tablice
        self.route_cost = None        # T5: koszt krawędzi dla wszystkich (None = długość)
        self.route_older = None       # T5: (rest_next_hop, bench_hops, bench_dist) starszych przy innym β
        self.shade_track = False      # T5/T6: liczniki shade_results.csv
        self.shade_rows = []          # shade_results.csv
        self.thermal_rows = []        # thermal_results.csv
        self.env = None               # Moduł 9 (EnvMod), przy noise_on / att_on / air_on
        self.pr_zone = None           # R4: węzeł strefy -> średnie pr ławek (przy pr_on)
        self.env_rows = []            # env_results.csv
        self.pr_rows = []             # pr_results.csv
        self.rest_games = self.rest_bouts = 0
        self.bench_hops = None        # Moduł 4c: strefa -> {węzeł: następny węzeł w stronę tej strefy}
        self.bench_dist = None        # strefa -> {węzeł: odległość po sieci}
        self.bench_cap = {}           # strefa -> liczba miejsc
        self.zone_mult = {}           # strefa z pliku -> liczba ławek przy węźle
        self.bench_rows = []          # bench_results.csv
        self.bank_rng = None          # Moduł 5: osobny generator rotacji
        self.bank_nodes = []
        self.dest_hops = None         # Moduł 6: cel -> {węzeł: następny węzeł}; "exit" -> do najbliższego wejścia
        self.dest_rng = None
        self.dests = []
        self.entrances = []
        self.entrance_set = frozenset()
        self.exit_walk_sum = 0         # bank + cele: suma i liczba marszów do wyjścia (cykle)
        self.exit_walk_n = 0
        self.dest_arrivals = 0
        self.outside = None           # krawędzie obejścia (a, b) w obu kierunkach; None = brak obejścia
        self.through_hops = None      # wejście -> {węzeł: następny węzeł} po całej sieci z obejściem
        self.through_trips = 0
        self.through_bypass_trips = 0
        self.dest_exits = 0
        self._edge_len = {}           # id(polilinii krawędzi) -> długość
        self._net_dist = {}           # partner_distance = network: węzeł -> {węzeł: odległość <= promień}
        self.bank_present_sum = 0
        self.bank_samples = 0
        self.bank_entries = 0
        self.bank_games = self.bank_cross_visit = 0
        self.group_leads = []         # Moduł 7: liderzy grup (2+ osób)
        self.children = []            # Moduł 7: dzieci (poza players)
        self.group_rows = []          # groups_results.csv
        self.sex_rng = None           # Moduł 8
        self.sex_coop = {}            # (moja płeć, płeć partnera) -> [liczba C, liczba ruchów]
        self.sex_rows = []            # sex_results.csv
        self.group_rng = None
        self.visit_rng = None         # Moduł 5c
        self.visit_units = []         # jednostki decydujące (sami i liderzy, bez przechodzących)
        self.visit_lam0 = {}          # profil -> λ₀ (na cykl)
        self.visit_target = {}        # profil -> cel kalibracji
        self.visit_day = 0
        self.visit_stat = {}          # profil -> liczniki
        self.visit_pool_n = None      # W-t a: (zwykli, starsi) w puli
        self.visit_pool_q = {}        # W-t a: (profil, z dzieckiem) -> p pójścia dziś
        self.visit_pool_cdf = {}      # W-t a: (profil, z dzieckiem) -> dystrybuanta pory wejścia (koszyki 40 cykli)
        self.visit_rows = []          # visit_results.csv
        self.visit_social_rows = []   # visit_social_results.csv (R5)
        self.visit_social = None      # R5: statystyki (None = wyłączony)

        P = self.p
        if geojson is None and P.network_file:
            with open(P.network_file, encoding="utf-8") as f:
                geojson = f.read()
        if P.real_env:
            if network is not None:
                self.network = network
            elif geojson is not None:
                self.network = PathNetwork.from_geojson(geojson, drop_loops=P.network_cleanup, crs=P.geojson_crs)
            else:
                self.network = PathNetwork.synthetic(n=P.synthetic_grid, spacing=P.synthetic_spacing)
            self.width, self.height = self.network.width, self.network.height
        else:
            self.network = network or PathNetwork.synthetic(n=P.synthetic_grid, spacing=P.synthetic_spacing)
            self.width = self.height = float(P.world_size)

        if P.real_env and P.network_variant != "baseline":
            # ten sam seed -> ta sama modyfikacja (rng przebiegu, przed tworzeniem agentów - jak w GAML)
            self.network = self.network.variant(P.network_variant, self.rng, P.edge_removal_fraction,
                                                P.shortcut_count, P.shortcut_max_length)
        self.net_stats = self.network.stats(P.net_path_sources) if (P.compat_export and P.real_env) else None
        self.enc_share_remembered = self.enc_share_ever = self.enc_distinct = 0.0
        self.encounter_rows = []      # encounter_cells.csv
        self.person_rows = []         # person_cells.csv
        self.person_samples = 0       # liczba obejść
        self.person_acc = {}          # komórka -> [osoby, bez odpoczywających, w ruchu, członkowie stojący z liderem w celu]
        cw, ch = self.width / P.grid_cols, self.height / P.grid_rows
        self.cells = [Cell(r * P.grid_cols + c, c, r, c * cw, r * ch, cw, ch)
                      for r in range(P.grid_rows) for c in range(P.grid_cols)]
        self._init_global()

    # --- global.init ------------------------------------------------------
    def _init_global(self):
        P = self.p
        self.apply_payoff_preset()
        if P.visit_pool:
            self.apply_visit_pool()
        if P.compat_core:
            self.apply_compat_core()
        self.warnings = []
        if P.kin_matching_mode not in ("family", "strategy"):
            raise ModelError("kin_matching_mode musi być family albo strategy: %s" % P.kin_matching_mode)
        if P.payoff_mode not in ("classic", "donation"):
            raise ModelError("payoff_mode musi być classic albo donation: %s" % P.payoff_mode)
        if P.payoff_mode == "donation":
            if not (P.b > P.c > 0):
                raise ModelError("Gra dawcy wymaga b > c > 0 (b=%s, c=%s)." % (P.b, P.c))
            if not P.unlimited_games:
                raise ModelError("Gra dawcy wymaga unlimited_games = true (wypłaty ujemne i ułamkowe).")
            P.game_type = "PD"
            P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S = P.b, P.b - P.c, 0.0, -P.c
            self.warnings.append("Gra dawcy: T=%s R=%s P=0 S=%s (T, R, P, S z GUI zignorowane)."
                                 % (P.payoff_T, P.payoff_R, P.payoff_S))
        if P.update_rule not in ("fermi", "imitate_best"):
            raise ModelError("update_rule musi być fermi albo imitate_best: %s" % P.update_rule)
        if P.update_timing not in ("sync", "async"):
            raise ModelError("update_timing musi być sync albo async: %s" % P.update_timing)
        if P.kin_on and not P.evolution_on:
            raise ModelError("Moduł 3 (kin_on) wymaga evolution_on = true - bez ewolucji pokrewieństwo "
                             "nie wpływa na nic.")
        if not self.payoffs_valid():
            raise ModelError("Macierz wypłat niezgodna z game_type=%s (PD: T>R>P>S, weak_PD: T>R>P=S, "
                             "snowdrift: T>R>S>P). Aktualnie : T=%s R=%s P=%s S=%s"
                             % (P.game_type, P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S))
        if not P.unlimited_games and not self.payoffs_integer():
            raise ModelError("Tryb z ograniczeniem gier (unlimited_games=false) wymaga całkowitych wypłat.")
        if P.game_type == "PD" and not (2 * P.payoff_R > P.payoff_T + P.payoff_S):
            self.warnings.append("OSTRZEŻENIE: 2R <= T+S (%s <= %s) - naprzemienna eksploatacja nie jest "
                                 "gorsza niż stała kooperacja." % (2 * P.payoff_R, P.payoff_T + P.payoff_S))
        if P.game_type == "snowdrift" and (P.movement_sensitivity > 0 or P.env_influence_qlearn > 0):
            self.warnings.append("OSTRZEŻENIE: feedback miejsc (feedback_value) nie zależy od macierzy - w snowdrift "
                                 "ocenia C-D gorzej niż D-D, a ruch/uczenie środowiskowe z niego korzysta.")
        self._check_profile_params()
        for k in CREATION_ORDER:
            self.character_pool += [k] * int(getattr(P, "nb_" + k))
        for ch in self.character_pool:
            pl = self.create_player(ch)
            pl.apply_character_params()
            if P.real_env:
                pl.init_on_network()
        if P.kin_on:
            self._setup_families()
        if P.rest_on:
            self._setup_rest_zones()
        if P.thermal_on:
            if not P.rest_on:
                raise ModelError("Moduł 4b (thermal_on) wymaga rest_on = true (energia i strefy odpoczynku).")
            self.thermal = ThermalEnv(self)
        self._check_shade_params()
        if P.noise_on or P.att_on or P.att_stop_on or P.air_on:
            self.env = EnvMod(self)
        if P.pr_on:
            self.pr_zone = self._pr_zones()
        if P.bank_on:
            self._setup_bank()
        if (P.thermal_on or (P.bank_on and P.visit_profile_on)) and P.thermal_full_day:
            # jeden przebieg = jedno okno dnia (Moduły 4b i 5b)
            P.end_cycle = int(math.ceil((P.clock_end_hour - P.clock_start_hour) * 3600.0 / P.cycle_seconds))
        if P.movement_mode == "destinations":
            self._setup_destinations()
        elif P.movement_mode not in ("default", "schelling"):
            raise ModelError("movement_mode: default / destinations / schelling, nie %s" % P.movement_mode)
        if P.route_sun_on:                 # T5: po celach (Moduł 6), żeby drogi do celów też liczyły słońce
            self.route_ready = True
            self._route_rebuild()
        if P.partner_distance not in ("euclid", "network"):
            raise ModelError("partner_distance: euclid / network, nie %s" % P.partner_distance)
        if P.group_on:
            self._setup_groups()
        if P.sex_on and self.sex_rng is None:
            self._setup_sex()
        if P.bank_on and P.visit_mode == "agent":
            self._setup_visit_agents()

    def _check_profile_params(self):
        """Profile wieku (Z1, Z2, Z13) i tryby przechodzących (Z11): walidacja parametrów."""
        P = self.p
        if not (0.0 <= P.aided_share <= 1.0 and P.frail_share + P.aided_share <= 1.0):
            raise ModelError("frail_share + aided_share musi być w [0, 1]: %s + %s" % (P.frail_share, P.aided_share))
        if not (0.0 <= P.through_run_share <= 1.0 and 0.0 <= P.through_bike_share <= 1.0
                and P.through_run_share + P.through_bike_share <= 1.0):
            raise ModelError("through_run_share + through_bike_share musi być w [0, 1]: %s + %s"
                             % (P.through_run_share, P.through_bike_share))
        for k in ("speed_factor_frail", "speed_factor_aided", "speed_factor_run", "speed_factor_bike",
                  "dest_dwell_factor_frail", "dest_dwell_factor_aided"):
            if not getattr(P, k) > 0:
                raise ModelError("%s musi być > 0: %s" % (k, getattr(P, k)))
        for k in ("fatigue_factor_run", "fatigue_factor_bike"):
            if not getattr(P, k) >= 0:
                raise ModelError("%s musi być >= 0: %s" % (k, getattr(P, k)))
        if P.fast_play not in ("play", "skip", "exclude"):
            raise ModelError("fast_play: play / skip / exclude, nie %s" % P.fast_play)
        if P.arrival_energy not in ("uniform", "distance"):
            raise ModelError("arrival_energy: uniform / distance, nie %s" % P.arrival_energy)
        if not (0.0 <= P.arrival_transit_share <= 1.0) or P.arrival_dist_mean < 0 or P.arrival_transit_dist < 0:
            raise ModelError("arrival_transit_share w [0, 1], arrival_dist_mean i arrival_transit_dist >= 0")
        if P.exhaust_on and not (0.0 < P.exhaust_speed_min <= 1.0 and 0.0 <= P.exhaust_leave_energy < P.rest_threshold):
            raise ModelError("Moduł 4d: exhaust_speed_min w (0, 1], exhaust_leave_energy w [0, rest_threshold)")
        if P.exhaust_on and P.exhaust_stand_on and not (0.0 < P.exhaust_stand_recovery <= 1.0):
            raise ModelError("Moduł 4d: exhaust_stand_recovery w (0, 1]")
        if P.exhaust_on and not P.rest_on:
            self.warnings.append("Moduł 4d (exhaust_on) działa tylko przy rest_on = true - pominięty.")
        if (P.aided_share > 0 or P.speed_factor_frail != 1.0 or P.arrival_energy != "uniform") and not P.rest_on:
            self.warnings.append("Profile wieku działają tylko przy rest_on = true - pominięte.")
        if P.bench_choice_on and not P.rest_on:
            self.warnings.append("Moduł 4c (wybór ławki) działa tylko przy rest_on = true - pominięty.")
        if (P.through_run_share + P.through_bike_share > 0) and not (P.movement_mode == "destinations"
                                                                       and P.through_share > 0):
            self.warnings.append("Biegacze i rowerzyści wymagają movement_mode = destinations i through_share > 0.")

    def _setup_rest_zones(self):
        """Moduł 4: strefy odpoczynku w węzłach sieci + zmęczenie z dwóch rozkładów normalnych.
        Osobny generator (seed przebiegu), więc strategie i położenia startowe są takie same jak bez modułu."""
        P = self.p
        if P.rest_zone_placement not in ("dispersed", "central", "peripheral", "random"):
            raise ModelError("rest_zone_placement: dispersed / central / peripheral / random, nie %s"
                             % P.rest_zone_placement)
        if not P.real_env or P.well_mixed:
            self.warnings.append("Moduł 4 (strefy odpoczynku) działa tylko na sieci - pominięty.")
            return
        rng = random.Random(zlib.crc32(("rest-%d" % self.seed).encode()))
        net = self.network
        if P.rest_zone_file:
            zones = self._rest_zones_from_file(P.rest_zone_file)
            self._finish_rest_setup(zones, rng)
            return
        self._finish_rest_setup(self._place_nodes(P.rest_zone_count, P.rest_zone_placement, rng), rng)

    def _place_nodes(self, count, placement, rng):
        """count węzłów sieci: random, dispersed (najdalszy punkt), central, peripheral."""
        P, net = self.p, self.network
        comp = net.largest_component() if P.network_cleanup else [v for v in net.adj if net.adj[v]]
        nodes = sorted(comp)
        cx = sum(net.vertices[v][0] for v in nodes) / len(nodes)
        cy = sum(net.vertices[v][1] for v in nodes) / len(nodes)
        r = {v: _dist(net.vertices[v], (cx, cy)) for v in nodes}
        rmax = max(r.values()) or 1.0
        pool = {"central": [v for v in nodes if r[v] <= 0.35 * rmax],
                "peripheral": [v for v in nodes if r[v] >= 0.75 * rmax]}.get(placement, nodes)
        k = max(1, min(int(count), len(pool)))
        if placement == "random":
            zones = rng.sample(pool, k)
        else:                          # najdalszy punkt: strefy równomiernie w obrębie puli
            zones = [rng.choice(pool)]
            d = {v: _dist(net.vertices[v], net.vertices[zones[0]]) for v in pool}
            while len(zones) < k:
                nxt = max(pool, key=lambda v: (d[v], -v))
                zones.append(nxt)
                for v in pool:
                    d[v] = min(d[v], _dist(net.vertices[v], net.vertices[nxt]))
        return zones

    def rest_zones_geojson(self):
        """Bieżące strefy odpoczynku (węzły sieci) jako GeoJSON w układzie pliku sieci (albo modelu, gdy sieć syntetyczna)."""
        net = self.network
        feats = []
        for z in self.rest_zones:
            x, y = net.vertices[z]
            if net.geo is not None:
                x, y = net.to_geo(x, y)
            feats.append({"type": "Feature", "properties": {"layer": "rest_zones", "kind": "model_node", "node": z},
                          "geometry": {"type": "Point", "coordinates": [x, y]}})
        return json.dumps({"type": "FeatureCollection", "features": feats})

    def _rest_zones_from_file(self, path, what="stref"):
        """Punkty (lub środki innych geometrii) z GeoJSON -> najbliższe węzły sieci, bez powtórzeń."""
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        feats = data.get("features", []) if data.get("type") == "FeatureCollection" else [data]
        zones = []
        for ft in feats:
            g = ft.get("geometry") if ft.get("type") == "Feature" else ft
            if not g or (ft.get("properties") or {}).get("layer") in ("roads", "obstacles", "boundary"):
                continue
            pts = []

            def walk(c):
                if isinstance(c[0], (int, float)):
                    pts.append(c)
                else:
                    for q in c:
                        walk(q)
            walk(g["coordinates"])
            x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            v = self.network.closest_vertex(self.network.to_local(x, y), largest_only=self.p.network_cleanup)
            if v is not None:
                self.zone_mult[v] = self.zone_mult.get(v, 0) + 1
            if v is not None and v not in zones:
                zones.append(v)
        if not zones:
            raise ModelError("Plik %s %s nie zawiera żadnego punktu." % (what, path))
        return zones

    def _finish_rest_setup(self, zones, rng):
        P = self.p
        self.rest_zones = zones
        self.rest_zone_set = frozenset(zones)
        self.rest_next_hop = self._next_hop_to(zones)
        if (P.bench_choice_on or (P.thermal_on and P.bench_thermal_w > 0)   # 4c albo 4b (T1)
                or (P.noise_on and P.noise_beta_bench > 0) or (P.att_on and P.att_w > 0)    # albo 9 (N1, R1)
                or (P.pr_on and P.pr_w > 0)):                                              # albo R4
            self._setup_benches(zones)
        for p in self.players:
            u = rng.random()                                      # jedno losowanie profilu (jak dotąd)
            p.frail = u < P.frail_share
            p.aided = (not p.frail) and u < P.frail_share + P.aided_share
            if p.aided:
                mu, sd = P.fatigue_aided_mean, P.fatigue_aided_sd
            elif p.frail:
                mu, sd = P.fatigue_frail_mean, P.fatigue_frail_sd
            else:
                mu, sd = P.fatigue_regular_mean, P.fatigue_regular_sd
            p.fatigue = max(0.005, rng.gauss(mu, sd)) / 100.0     # na metr
            p.energy = self.arrival_energy(p, rng)                # różny stan na starcie
            p.speed_factor = (P.speed_factor_aided if p.aided else
                              (P.speed_factor_frail if p.frail else 1.0))
            p.move_speed = P.player_speed * p.speed_factor

    def arrival_energy(self, p, rng):
        """Z13: energia przy wejściu. "uniform" = U(rest_threshold, 1) jak dotąd (te same losowania);
        "distance" = 1 - zmęczenie na metr × droga z domu (wykładnicza, średnia wg profilu)
        albo krótka droga od przystanku z p = arrival_transit_share."""
        P = self.p
        if P.arrival_energy == "uniform":
            e = rng.uniform(P.rest_threshold, 1.0)
        else:
            mean = P.arrival_dist_mean
            if p.aided and P.arrival_dist_mean_aided >= 0:
                mean = P.arrival_dist_mean_aided
            elif p.frail and P.arrival_dist_mean_frail >= 0:
                mean = P.arrival_dist_mean_frail
            if p.sex == "F":                                          # Moduł 8
                mean *= P.arrival_dist_factor_female
            if rng.random() < P.arrival_transit_share:
                d = P.arrival_transit_dist
            else:
                d = rng.expovariate(1.0 / mean) if mean > 0 else 0.0
            e = max(0.0, 1.0 - p.fatigue * d)
        p.arrival_energy_sum += e
        p.arrivals += 1
        return e

    def _setup_destinations(self):
        """Moduł 6: cele (plik albo dest_count węzłów) i wejścia (plik punktów/obrysu albo liście sieci na obrzeżu).
        Osobny generator (seed przebiegu), więc strategie i położenia startowe są te same co w trybie default."""
        P = self.p
        if not P.real_env or P.well_mixed:
            self.warnings.append("Moduł 6 (wejścia i cele) działa tylko na sieci - pominięty.")
            return
        if P.dest_dwell < 1 or P.dest_per_visit < 1:
            raise ModelError("dest_dwell i dest_per_visit muszą być >= 1: %s, %s" % (P.dest_dwell, P.dest_per_visit))
        if P.dest_placement not in ("dispersed", "central", "peripheral", "random"):
            raise ModelError("dest_placement: dispersed / central / peripheral / random, nie %s" % P.dest_placement)
        if not (0.0 <= P.dest_share <= 1.0):
            raise ModelError("dest_share musi być w [0, 1]: %s" % P.dest_share)
        self.dest_rng = random.Random(zlib.crc32(("dest-%d" % self.seed).encode()))
        if P.dest_file:
            self.dests = self._rest_zones_from_file(P.dest_file, "celów")
        else:
            self.dests = self._place_nodes(P.dest_count, P.dest_placement, self.dest_rng)
        self.entrances = self._entrances()
        self.entrance_set = frozenset(self.entrances)
        if not (0.0 <= P.through_share <= 1.0):
            raise ModelError("through_share musi być w [0, 1]: %s" % P.through_share)
        if P.bypass_on:
            self._add_bypass()
        self.dest_hops = {d: self._next_hop_to([d], skip=self.outside) for d in self.dests}
        self.dest_hops["exit"] = self._next_hop_to(self.entrances, skip=self.outside)
        if P.through_share > 0:                  # osobny generator: reszta przebiegu bez zmian przy 0
            if len(self.entrances) < 2:
                raise ModelError("Przechodzący wymagają co najmniej dwóch wejść.")
            t_rng = random.Random(zlib.crc32(("through-%d" % self.seed).encode()))
            for p in self.players:
                p.through = t_rng.random() < P.through_share
            if P.through_run_share + P.through_bike_share > 0:   # Z11: osobny generator trybu
                m_rng = random.Random(zlib.crc32(("through-mode-%d" % self.seed).encode()))
                for p in self.players:
                    if p.through:
                        u = m_rng.random()
                        p.mode = ("run" if u < P.through_run_share else
                                  "bike" if u < P.through_run_share + P.through_bike_share else "walk")
                        if P.fast_regular_only and (p.frail or p.aided):   # starsi nie biegają ani nie jeżdżą
                            p.mode = "walk"
                        p.speed_factor *= {"run": P.speed_factor_run, "bike": P.speed_factor_bike}.get(p.mode, 1.0)
                        p.move_speed = P.player_speed * p.speed_factor
                        k = {"run": P.fatigue_factor_run, "bike": P.fatigue_factor_bike}.get(p.mode, 1.0)
                        if k != 1.0:                      # zmęczenie na metr dla szybkiego trybu
                            p.fatigue *= k
                            if P.arrival_energy == "distance" and p.energy > 0.0:   # energia startowa z tej samej drogi
                                p.energy = max(0.0, min(1.0, 1.0 - k * (1.0 - p.energy)))
            self.opposite = self._opposite_entrances()
            self.through_hops = {e: self._next_hop_to([e]) for e in self.entrances}
        if P.dest_share < 1.0:                   # osobny generator: te same cele przy każdym udziale
            share_rng = random.Random(zlib.crc32(("dest-share-%d" % self.seed).encode()))
            for p in self.players:
                p.purposeful = share_rng.random() < P.dest_share
        for p in self.players:
            if p.in_park:
                self.dest_start_trip(p)

    def _entrances(self):
        """Wejścia: punkty z entrance_file -> najbliższe węzły; obrys (layer boundary / Polygon) -> węzły wewnątrz,
        z których krawędź wychodzi poza obrys, i ślepe końce najwyżej entrance_dist m od obrysu;
        bez pliku - liście sieci w zewnętrznym pasie (r >= 0,75 r_max)."""
        P, net = self.p, self.network
        comp = sorted(net.largest_component() if P.network_cleanup else [v for v in net.adj if net.adj[v]])
        if not P.entrance_file:
            cx = sum(net.vertices[v][0] for v in comp) / len(comp)
            cy = sum(net.vertices[v][1] for v in comp) / len(comp)
            r = {v: _dist(net.vertices[v], (cx, cy)) for v in comp}
            rmax = max(r.values()) or 1.0
            ent = [v for v in comp if len(net.adj[v]) == 1 and r[v] >= 0.75 * rmax]
            return ent or self._place_nodes(8, "peripheral", self.dest_rng)
        with open(P.entrance_file, encoding="utf-8") as fh:
            data = json.load(fh)
        feats = data.get("features", []) if data.get("type") == "FeatureCollection" else [data]
        pts, rings = [], []
        for ft in feats:
            g = ft.get("geometry") if ft.get("type") == "Feature" else ft
            layer = (ft.get("properties") or {}).get("layer")
            if not g or layer in ("roads", "obstacles"):
                continue
            if g["type"] == "Point" and layer != "boundary":
                pts.append(net.to_local(*g["coordinates"][:2]))
            elif g["type"] in ("Polygon", "MultiPolygon") and layer in ("boundary", None):
                polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
                for poly in polys:
                    rings.append([net.to_local(*c[:2]) for c in poly[0]])
        ent = []
        if pts:
            for pt in pts:
                v = net.closest_vertex(pt, largest_only=P.network_cleanup)
                if v is not None and v not in ent:
                    ent.append(v)
        elif rings:
            inside = {v: any(_point_in_ring(net.vertices[v], rg) for rg in rings) for v in comp}
            near = {v: min(_dist_to_ring(net.vertices[v], rg) for rg in rings) <= P.entrance_dist for v in comp}
            for v in comp:
                if not inside[v]:
                    continue
                crossing = any(u in inside and not inside[u] for u in net.adj[v])    # ścieżka przecina obrys
                dead_end = len(net.adj[v]) == 1 and near[v]                         # ślepy koniec przy obrysie
                if crossing or dead_end:
                    ent.append(v)
            if not ent:                           # sieć w całości wewnątrz: węzły przy obrysie
                ent = [v for v in comp if near[v]]
        if not ent:
            raise ModelError("Plik wejść %s nie daje żadnego wejścia." % P.entrance_file)
        return ent

    def dest_start_trip(self, p):
        """Nowa wizyta: liczba celów z rozkładu geometrycznego (średnia dest_per_visit, min. 1)."""
        rng = self.dest_rng
        p.dwell_left = 0
        p.wants_exit = False
        if p.through:
            p.trip_start = self.cycle
        if p.through and p.mode == "run" and self.p.run_loop and len(self.dests) >= 2:
            p.used_bypass = False                # Z11: biegacz – pętla przez 2–4 cele bez postoju, potem wyjście
            p.dests_left = rng.randint(2, 4)
            self.dest_next_goal(p)
            return
        if p.through:                            # przechodzący: do przeciwległego wejścia
            p.dests_left = 0
            p.used_bypass = False
            p.goal_kind = "through"
            p.goal = self.opposite.get(p.current_node)
            if p.goal is None:                   # start poza wejściem (pierwsza wizyta): losowe wejście
                p.goal = rng.choice([e for e in self.entrances if e != p.current_node])
            return
        if not p.purposeful:                     # spacer bez celu: ruch losowy do końca wizyty
            p.goal = p.goal_kind = None
            p.dests_left = 0
            return
        k = 1
        while rng.random() > 1.0 / self.p.dest_per_visit:
            k += 1
        p.dests_left = k
        p.dwell_left = 0
        p.wants_exit = False
        self.dest_next_goal(p)

    def dest_next_goal(self, p):
        """Kolejny cel (losowy, osiągalny, inny niż bieżący węzeł) albo wyjście."""
        cands = [d for d in self.dests if d != p.current_node and p.current_node in self.dest_hops[d]]
        if p.wants_exit or p.dests_left <= 0 or not cands:
            p.goal, p.goal_kind = "exit", "exit"
        else:
            p.goal, p.goal_kind = self.dest_rng.choice(cands), "dest"

    def dest_next_hop(self, kind, goal, node):
        if kind == "through":
            return self.through_hops[goal].get(node)
        return self.dest_hops["exit" if kind == "exit" else goal].get(node)

    def dest_at_goal(self, p):
        if p.goal_kind == "through":
            return p.current_node == p.goal
        if p.goal_kind == "exit":
            return p.current_node in self.entrance_set
        return p.current_node == p.goal

    def dest_arrived(self, p):
        """W celu: pobyt z rozkładu wykładniczego. W wyjściu: z bankiem - wyjście z parku,
        bez banku - powrót losowym wejściem z nową wizytą. Przechodzący po dojściu wychodzi
        (z bankiem do banku, bez banku wraca losowym wejściem)."""
        loop = p.through and p.goal_kind != "through"   # biegacz w pętli (run_loop)
        if p.goal_kind == "through" or (loop and p.goal_kind == "exit"):
            self.through_trips += 1
            self.through_bypass_trips += p.used_bypass
            p.trips += 1
            p.trip_cycles += self.cycle - p.trip_start
            if self.bank_rng is not None:
                self._bank_leave(p)
            else:
                self._dest_enter(p)
            return
        if loop:                                 # punkt pętli: bez postoju, od razu dalej
            p.dests_left -= 1
            self.dest_next_goal(p)
            return
        if p.goal_kind == "dest":
            self.dest_arrivals += 1
            p.dests_left -= 1
            P = self.p
            f = P.dest_dwell_factor_aided if p.aided else (P.dest_dwell_factor_frail if p.frail else 1.0)
            p.dwell_left = max(1, int(round(self.dest_rng.expovariate(1.0 / (P.dest_dwell * f)))))
            return
        self.dest_exits += 1
        if self.bank_rng is not None and p.wants_exit:
            self.exit_walk_sum += self.cycle - p.exit_start
            self.exit_walk_n += 1
            self._bank_leave(p)
            return
        self._dest_enter(p)

    def _dest_enter(self, p):
        v = self.dest_rng.choice(self.entrances)
        p.current_node = v
        p.prev_node = None
        p.location = self.network.vertices[v]
        p.target_node = None
        p.path = None
        p.path_pos = 0.0
        self.dest_start_trip(p)

    def _add_bypass(self):
        """Obejście: linie warstwy "bypass" z entrance_file dołączone jako krawędzie między wejściami.
        Kopia sieci (sieć wejściowa bywa współdzielona między przebiegami); bez nowych węzłów."""
        import copy
        P, net = self.p, self.network
        if not P.entrance_file:
            raise ModelError("bypass_on wymaga entrance_file z warstwą bypass.")
        with open(P.entrance_file, encoding="utf-8") as fh:
            data = json.load(fh)
        lines = [ft["geometry"]["coordinates"] for ft in data.get("features", [])
                 if (ft.get("properties") or {}).get("layer") == "bypass"
                 and (ft.get("geometry") or {}).get("type") == "LineString"]
        if not lines:
            raise ModelError("bypass_on: brak warstwy bypass w %s" % P.entrance_file)
        new = copy.copy(net)
        new.adj = {v: dict(nb) for v, nb in net.adj.items()}
        new._largest = None
        new._stats = None
        out = set()
        for ln in lines:
            pl = [net.to_local(*c[:2]) for c in ln]
            a = net.closest_vertex(pl[0], largest_only=P.network_cleanup)
            b = net.closest_vertex(pl[-1], largest_only=P.network_cleanup)
            if _dist(net.vertices[a], pl[0]) > 0.5 or _dist(net.vertices[b], pl[-1]) > 0.5:
                raise ModelError("bypass_on: koniec obejścia nie trafia w węzeł sieci (wejście).")
            if a == b or b in new.adj[a]:
                continue
            pl = [net.vertices[a]] + pl[1:-1] + [net.vertices[b]]
            new.adj[a][b] = pl
            new.adj[b][a] = list(reversed(pl))
            out.add((a, b)); out.add((b, a))
        self.network = new
        self.outside = frozenset(out)

    def _opposite_entrances(self):
        """Wejście -> przeciwległe: kierunek od środka parku najbliższy odwrotnemu (remis: dalsze)."""
        net = self.network
        comp = net.largest_component()
        cx = sum(net.vertices[v][0] for v in comp) / len(comp)
        cy = sum(net.vertices[v][1] for v in comp) / len(comp)
        ang = {e: math.atan2(net.vertices[e][1] - cy, net.vertices[e][0] - cx) for e in self.entrances}
        res = {}
        for e in self.entrances:
            def score(f):
                d = abs((ang[f] - ang[e]) % (2 * math.pi) - math.pi)
                return (round(d, 6), -_dist(net.vertices[e], net.vertices[f]))
            res[e] = min((f for f in self.entrances if f != e), key=score)
        return res

    def through_metrics(self):
        """Wędrówki przechodzących na agenta i udział wędrówek z odcinkiem obejścia."""
        if self.through_hops is None:
            return ["n/a"] * 2
        return [self.through_trips / max(1, len(self.players)),
                self.through_bypass_trips / self.through_trips if self.through_trips else "n/a"]

    def dest_metrics(self):
        """Udział agento-cykli w celach, dotarcia do celów i wyjścia na agenta."""
        if self.dest_hops is None:
            return ["n/a"] * 3
        n = max(1, len(self.players))
        return [sum(p.dwell_cycles for p in self.players) / max(1, n * self.cycle),
                self.dest_arrivals / n, self.dest_exits / n]

    def _net_pos(self, p):
        """Położenie na sieci: (węzeł a, odl. od a, węzeł b, odl. od b)."""
        net = self.network
        if p.path and p.prev_node is not None and p.target_node is not None and p.prev_node != p.target_node:
            L = self._edge_len.get(id(p.path))
            if L is None:
                L = self._edge_len[id(p.path)] = _polyline_length(p.path)
            d = min(p.path_pos, L)
            return p.prev_node, d, p.target_node, L - d
        return p.current_node, 0.0, p.current_node, 0.0

    def _dist_from(self, v, radius):
        """Odległości sieciowe z v do węzłów najwyżej radius (Dijkstra z odcięciem, zapamiętane)."""
        d = self._net_dist.get(v)
        if d is None:
            import heapq
            net = self.network
            d = {v: 0.0}
            heap = [(0.0, v)]
            while heap:
                dv, u = heapq.heappop(heap)
                if dv > d.get(u, math.inf):
                    continue
                for w, pl in net.adj[u].items():
                    dw = dv + _polyline_length(pl)
                    if dw <= radius and dw < d.get(w, math.inf):
                        d[w] = dw
                        heapq.heappush(heap, (dw, w))
            self._net_dist[v] = d
        return d

    def network_distance(self, a, b, radius, pos_a=None):
        """Odległość po sieci między graczami (math.inf, gdy większa niż radius)."""
        a1, da1, a2, da2 = pos_a or self._net_pos(a)
        b1, db1, b2, db2 = self._net_pos(b)
        best = math.inf
        if {a1, a2} == {b1, b2} and a1 != a2:          # ta sama krawędź
            pa = da1 if a1 == b1 else da2
            best = abs(pa - db1)
        for u, du in ((a1, da1), (a2, da2)):
            if du > radius:
                continue
            dist_u = self._dist_from(u, radius)
            for w, dw in ((b1, db1), (b2, db2)):
                x = dist_u.get(w)
                if x is not None:
                    best = min(best, du + x + dw)
        return best if best <= radius + 1e-9 else math.inf

    def _setup_bank(self):
        """Moduł 5: pula compat_N odwiedzających; na starcie w parku losowy udział bank_present_share.
        Osobny generator (seed przebiegu), więc strategie i węzły startowe są te same z modułem i bez niego."""
        P = self.p
        if not (0.0 < P.bank_present_share <= 1.0):
            raise ModelError("bank_present_share musi być w (0, 1]: %s" % P.bank_present_share)
        if P.bank_mean_stay < 1:
            raise ModelError("bank_mean_stay musi być >= 1: %s" % P.bank_mean_stay)
        if P.kin_on:
            raise ModelError("Moduł 5 (bank) nie jest jeszcze łączony z Modułem 3 (kin_on).")
        if P.visit_mode not in ("pool", "agent"):
            raise ModelError("visit_mode: pool / agent, nie %s" % P.visit_mode)
        if P.visit_mode == "agent" and not P.visit_profile_on:
            raise ModelError("Moduł 5c (visit_mode = agent) wymaga visit_profile_on = true (tabele godzin i miesięcy).")
        if P.visit_social_on and P.visit_mode != "agent":
            raise ModelError("R5 (visit_social_on) wymaga visit_mode = agent (Moduł 5c).")
        if P.visit_memory_on and (P.visit_mode != "agent" or not P.rest_on):
            raise ModelError("Moduł 5d (visit_memory_on) wymaga visit_mode = agent (5c) i rest_on = true.")
        if P.visit_memory_on and not (0.0 <= P.visit_memory_beta <= 1.0 and P.visit_memory_halflife > 0):
            raise ModelError("Moduł 5d: visit_memory_beta w [0, 1], visit_memory_halflife > 0")
        self.bank_rng = random.Random(zlib.crc32(("bank-%d" % self.seed).encode()))
        if P.real_env and not P.well_mixed:
            comp = self.network.largest_component() if P.network_cleanup else [v for v in self.network.adj
                                                                               if self.network.adj[v]]
            self.bank_nodes = sorted(comp)
        if P.visit_profile_on:
            if len(P.visit_month_factors) != 12 or len(P.visit_hour_factors) != 24:
                raise ModelError("Moduł 5b: visit_month_factors ma 12 wartości, visit_hour_factors 24.")
            if P.clock_end_hour <= P.clock_start_hour or P.cycle_seconds <= 0:
                raise ModelError("Moduł 5b: clock_end_hour > clock_start_hour, cycle_seconds > 0.")
            if len(P.visit_hour_factors_older) != 24:
                raise ModelError("Moduł 5b: visit_hour_factors_older ma 24 wartości.")
            present = {p.idx for p in self.players if self.bank_rng.random() < self.bank_share(0, p.frail or p.aided)}
        else:
            k = int(round(P.bank_present_share * len(self.players)))
            present = set(self.bank_rng.sample(range(len(self.players)), k))
        for p in self.players:
            if p.idx in present:
                p.visit_no = 1
            else:
                self._bank_leave(p)

    def bank_share(self, cycle, older=False):
        """Docelowy udział puli w parku; przy visit_profile_on zależny od miesiąca, godziny (osobny profil
        starszych: frail, aided) i pogody (Ta scenariusza względem dnia typowego, przy thermal_on z plikiem)."""
        P = self.p
        if not P.visit_profile_on:
            return P.bank_present_share
        span = P.clock_end_hour - P.clock_start_hour
        h = int(P.clock_start_hour + (cycle * P.cycle_seconds / 3600.0) % span) % 24
        hours = P.visit_hour_factors_older if older else P.visit_hour_factors
        f = P.visit_month_factors[(P.thermal_month - 1) % 12] * hours[h]
        th = self.thermal
        if P.visit_weather_on and th is not None and th.rows is not None and h in th.rows and h in th.t_typ:
            f *= self.visit_weather(th.rows[h][0], older, True) / self.visit_weather(th.t_typ[h], older)
        return min(1.0, P.bank_present_share * f)

    def visit_thresholds(self, older, scen=False):
        """G3: (próg zimna, próg upału) krzywej f; TG2 osobne progi starszych; NK2 przesunięcie adaptacyjne
        (tylko dla Ta scenariusza, gdy podano średnie 6-dniowe)."""
        P = self.p
        tc = P.visit_cold_t_older if older and P.visit_cold_t_older >= 0 else P.visit_cold_t
        th = P.visit_heat_t_older if older and P.visit_heat_t_older >= 0 else P.visit_heat_t
        if scen and P.visit_t_ref6 > -999.0:
            d = P.visit_adapt_slope * (P.visit_t_ref6 - P.visit_t_ref6_typ)
            tc, th = tc + d, th + d
        return tc, th

    def visit_weather(self, ta, older, scen=False):
        P = self.p
        heat = P.visit_heat_slope_older if older else P.visit_heat_slope
        tc, th = self.visit_thresholds(older, scen)
        return (max(0.05, 1.0 - P.visit_cold_slope * max(0.0, tc - ta))
                * max(0.05, 1.0 - heat * max(0.0, ta - th)))

    # --- Moduł 5c: decyzja o wyjściu do parku podejmowana przez agenta ---------------------------
    VISIT_PROFILES = ("regular", "older", "youth")

    def visit_profile(self, p):
        return "youth" if p.youth else ("older" if (p.frail or p.aided) else "regular")

    def visit_clock(self, cycle):
        """(dzień przebiegu, godzina lokalna jako liczba rzeczywista); okno clock_start_hour..clock_end_hour."""
        P = self.p
        span = P.clock_end_hour - P.clock_start_hour
        t = cycle * P.cycle_seconds / 3600.0
        return int(t // span), P.clock_start_hour + t % span

    def visit_dark(self, t, d):
        """W-m: D(t) = 1 między wschodem a zachodem, liniowo do d w zmierzchu i świcie cywilnym, d w nocy."""
        P = self.p
        m = (P.thermal_month - 1) % 12
        dw, sr, ss, dk = P.sun_dawn_by_month[m], P.sun_rise_by_month[m], P.sun_set_by_month[m], P.sun_dusk_by_month[m]
        if sr <= t <= ss:
            return 1.0
        if ss < t < dk:
            return 1.0 - (1.0 - d) * (t - ss) / (dk - ss)
        if dw < t < sr:
            return d + (1.0 - d) * (t - dw) / (sr - dw)
        return d

    def visit_ta(self, h):
        """(Ta scenariusza, Ta dnia typowego) dla godziny h albo None (bez pliku termicznego)."""
        th = self.thermal
        if self.p.visit_weather_on and th is not None and th.rows is not None and h in th.rows and h in th.t_typ:
            return th.rows[h][0], th.t_typ[h]
        return None

    def visit_factor(self, prof, t, avail_child=False, d=None):
        """Część λ wspólna dla profilu (bez λ₀, a_i, płci): H·S·W·G·D w chwili t (godzina lokalna)."""
        P = self.p
        h = int(t) % 24
        hours = {"regular": P.visit_hour_factors, "older": P.visit_hour_factors_older,
                 "youth": P.visit_hour_factors_youth}[prof]
        f = P.visit_month_factors[(P.thermal_month - 1) % 12] * hours[h]
        ta = self.visit_ta(h)
        if ta is not None:
            older = prof == "older"
            f *= self.visit_weather(ta[0], older, True) / self.visit_weather(ta[1], older)
        if P.visit_day_type == "workday":
            g = {"regular": P.visit_avail_workday, "older": P.visit_avail_workday_older,
                 "youth": P.visit_avail_workday_child}[prof][h]
            if avail_child:                         # W-g: grupa z dzieckiem: wspólna dostępność (najmniejsza)
                g = min(g, P.visit_avail_workday_child[h])
            f *= g
        if P.dark_visit_on:
            f *= self.visit_dark(t, P.dark_d if d is None else d)
        return f

    def visit_mu(self, prof, t):
        """Intensywność wyjścia na cykl; W-i (S): upał skraca cały pobyt (względem dnia typowego)."""
        P = self.p
        stay = P.bank_mean_stay if P.visit_stay_min < 0 else P.visit_stay_min * 60.0 / P.cycle_seconds
        mu = 1.0 / (stay * (P.visit_stay_factor_older if prof == "older" else 1.0))
        if P.visit_heat_stay_on:
            ta = self.visit_ta(int(t) % 24)
            if ta is not None:
                k = P.visit_heat_slope_older if prof == "older" else P.visit_heat_slope
                ht = (self.visit_thresholds(prof == "older", True)[1], self.visit_thresholds(prof == "older")[1])
                ws = [max(0.3, 1.0 - k * max(0.0, x - t)) for x, t in zip(ta, ht)]
                mu *= ws[1] / ws[0]
        return mu

    def _visit_expect(self, prof, lam0, step=40):
        """Oczekiwany średni udział w parku i liczba wejść na jednostkę w oknie dnia dla λ₀
        (dP/dt = λ(1 − P) − μP, rozwiązanie dokładne na krokach po step cykli; a_i: kwadratura Gaussa–Hermite'a)."""
        P = self.p
        sig = P.visit_propensity_sigma
        nodes = [(1.0, 1.0)] if sig <= 0 else [
            (math.exp(sig * math.sqrt(2.0) * x - sig * sig / 2.0), w / math.sqrt(math.pi)) for x, w in _GH9]
        n = int(math.ceil((P.clock_end_hour - P.clock_start_hour) * 3600.0 / P.cycle_seconds / step))
        pres = ent = 0.0
        for a, w in nodes:
            pr = None
            sp = se = 0.0
            for k in range(n):
                lam = lam0 * a * self._visit_fcache(prof, k * step)
                mu = self._visit_mucache(prof, k * step)
                pinf = lam / (lam + mu)
                if pr is None:
                    pr = pinf
                p1 = pinf + (pr - pinf) * math.exp(-(lam + mu) * step)
                se += lam * step * (1.0 - (pr + p1) / 2.0)
                sp += (pr + p1) / 2.0
                pr = p1
            pres += w * sp / n
            ent += w * se
        return pres, ent

    def _visit_fcache(self, prof, cycle):
        key = (prof, cycle)
        v = self._vf.get(key)
        if v is None:
            v = self._vf[key] = self.visit_factor(prof, self.visit_clock(cycle)[1])
        return v

    def _visit_mucache(self, prof, cycle):
        key = (prof, cycle)
        v = self._vm.get(key)
        if v is None:
            v = self._vm[key] = self.visit_mu(prof, self.visit_clock(cycle)[1])
        return v

    def _setup_visit_agents(self):
        """W-a..W-s: a_i, dzieci samodzielne, kalibracja λ₀ (bisekcja), obecność na starcie. Osobny generator."""
        P = self.p
        if P.visit_calib not in ("share", "rate"):
            raise ModelError("visit_calib: share / rate, nie %s" % P.visit_calib)
        if P.visit_day_type not in ("workday", "free"):
            raise ModelError("visit_day_type: workday / free, nie %s" % P.visit_day_type)
        for k in ("visit_avail_workday", "visit_avail_workday_older", "visit_avail_workday_child",
                  "visit_hour_factors_youth"):
            if len(getattr(P, k)) != 24:
                raise ModelError("Moduł 5c: %s ma 24 wartości." % k)
        for k in ("sun_dawn_by_month", "sun_rise_by_month", "sun_set_by_month", "sun_dusk_by_month"):
            if len(getattr(P, k)) != 12:
                raise ModelError("Moduł 5c: %s ma 12 wartości." % k)
        if len(P.visit_cap_walk_min) != 3:
            raise ModelError("Moduł 5c: visit_cap_walk_min ma 3 wartości (zwykli, frail, aided).")
        if not (P.visit_propensity_sigma >= 0 and 0.0 <= P.visit_child_alone_share <= 1.0
                and P.visit_stay_factor_older > 0 and 0.0 <= P.dark_d <= 1.0 and P.visit_sex_factor_female > 0):
            raise ModelError("Moduł 5c: σ >= 0, visit_child_alone_share i dark_d w [0, 1], "
                             "visit_stay_factor_older > 0, visit_sex_factor_female > 0.")
        if not (P.visit_older_share < 0 or 0.0 <= P.visit_older_share < 1.0):
            raise ModelError("visit_older_share: −1 albo [0, 1): %s" % P.visit_older_share)
        if P.visit_rate_per_day <= 0 or P.visit_rate_per_day_older <= 0:
            raise ModelError("visit_rate_per_day(_older) > 0")
        if P.visit_park and P.visit_park not in VISIT_PARK_OLDER_SHARE:
            raise ModelError("visit_park: %s albo pusty, nie %s" % (" / ".join(VISIT_PARK_OLDER_SHARE), P.visit_park))
        if P.visit_share_ref not in ("5b", "share"):
            raise ModelError("visit_share_ref: 5b / share, nie %s" % P.visit_share_ref)
        rng = self.visit_rng = random.Random(zlib.crc32(("visit-%d" % self.seed).encode()))
        units = [p for p in self.players if p.group_lead is None and not p.through]
        if P.visit_child_alone_share > 0:          # W-g (S): dzieci mogą przychodzić same
            for p in units:
                if not (p.frail or p.aided) and not p.grp_adults and not p.grp_children \
                        and rng.random() < P.visit_child_alone_share:
                    p.youth = True
        sig = P.visit_propensity_sigma
        for p in units:                            # W-d: a_i lognormalny, średnia 1
            p.visit_a = math.exp(sig * rng.gauss(0.0, 1.0) - sig * sig / 2.0) if sig > 0 else 1.0
        self.visit_units = units
        self.visit_social = None
        if P.visit_social_on:
            self._setup_visit_social(units)
        self._vf, self._vm = {}, {}
        size = {g: 0 for g in self.VISIT_PROFILES}
        for p in units:
            size[self.visit_profile(p)] += 1 + len(p.grp_adults)
        total = sum(size.values())
        if P.visit_share_ref == "5b":               # średnia s(t) z 5b w oknie dnia (zwykli i dzieci: tabela zwykłych)
            n = int(math.ceil((P.clock_end_hour - P.clock_start_hour) * 3600.0 / P.cycle_seconds / 40))
            sg = {g: sum(self.bank_share(k * 40, g == "older") for k in range(n)) / n for g in self.VISIT_PROFILES}
        else:
            sg = dict.fromkeys(self.VISIT_PROFILES, P.bank_present_share)
        s = sum(size[g] * sg[g] for g in self.VISIT_PROFILES) / max(1, total)
        r = P.visit_older_share if P.visit_older_share >= 0 else VISIT_PARK_OLDER_SHARE.get(P.visit_park, -1.0)
        for g in self.VISIT_PROFILES:
            if size[g] == 0:
                continue
            if P.visit_pool:                       # W-t a: bez λ₀; cel = p pójścia dziś (zapis w eksporcie)
                self.visit_lam0[g] = 0.0
                self.visit_stat[g] = {"persons": size[g], "units": 0, "present": 0, "samples": 0, "entries": 0,
                                      "cap_walk": 0, "cap_stay": 0, "capped": set(), "visit_cycles": 0, "visits0": 0,
                                      "hour_present": [0] * 24, "hour_samples": [0] * 24}
                fs, f_now = self._visit_day_factors(g)[:2]
                self.visit_target[g] = min(1.0, sum(fs) / sum(f_now) / P.visit_pool_headroom) if sum(f_now) > 0 else 0.0
                continue
            if P.visit_calib == "rate":            # GUS = średnia roku: cel × ∫f scenariusza / ∫f dnia typowego roku
                fs, _f, f_typ = self._visit_day_factors(g)
                tgt = (P.visit_rate_per_day_older if g == "older" else P.visit_rate_per_day) \
                    * (sum(fs) / sum(f_typ) if sum(f_typ) > 0 else 1.0)
            elif r < 0 or size["older"] == 0 or size["older"] == total:
                tgt = sg[g]
            elif g == "older":
                tgt = r * s * total / size["older"]
            else:
                tgt = (1.0 - r) * s * total / (total - size["older"])
            self.visit_target[g] = tgt
            idx = 1 if P.visit_calib == "rate" else 0
            lo, hi = 1e-12, 1.0
            if self._visit_expect(g, hi)[idx] < tgt:
                raise ModelError("Moduł 5c: cel %s = %.3f dla profilu %s nieosiągalny (za mało godzin z wejściami)."
                                 % (("udział", "wejścia")[idx], tgt, g))
            for _ in range(60):                    # bisekcja w skali log
                mid = math.sqrt(lo * hi)
                if self._visit_expect(g, mid)[idx] < tgt:
                    lo = mid
                else:
                    hi = mid
            self.visit_lam0[g] = math.sqrt(lo * hi)
            self.visit_stat[g] = {"persons": size[g], "units": 0, "present": 0, "samples": 0, "entries": 0,
                                  "cap_walk": 0, "cap_stay": 0, "capped": set(), "visit_cycles": 0, "visits0": 0,
                                  "hour_present": [0] * 24, "hour_samples": [0] * 24}
        for p in units:                            # obecność na starcie: P_i(0) = λ_i/(λ_i + μ)
            g = self.visit_profile(p)
            self.visit_stat[g]["units"] += 1
            if P.visit_pool:                       # W-t a: wszyscy w domu, pora wejścia losowana na dziś
                self._visit_pool_draw(p, g)
                if p.in_park:
                    self._bank_leave(p)
                continue
            lam = self._visit_lambda(p, g, 0)
            mu = self._visit_mucache(g, 0)
            if rng.random() < lam / (lam + mu):
                if not p.in_park:
                    p.in_park = True
                    for q in p.grp_adults:
                        q.in_park = True
                    for c in p.grp_children:
                        c.in_park = True
                p.visit_no = max(1, p.visit_no)
                self.visit_stat[g]["visits0"] += 1
                for q in p.grp_adults:
                    q.visit_no = p.visit_no
            elif p.in_park:
                self._bank_leave(p)

    def _visit_lambda(self, p, g, cycle):
        P = self.p
        if p.grp_children or (P.sex_on and P.dark_visit_on and (P.dark_d_female >= 0 or P.dark_d_male >= 0)):
            d = None
            if P.sex_on and p.sex is not None:
                dd = P.dark_d_female if p.sex == "F" else P.dark_d_male
                d = dd if dd >= 0 else None
            f = self.visit_factor(g, self.visit_clock(cycle)[1], avail_child=bool(p.grp_children), d=d)
        else:
            f = self._visit_fcache(g, cycle)
        lam = self.visit_lam0[g] * p.visit_a * f
        if p.visit_m != 1.0:                       # R5: mnożnik po ocenie składu (1 przy wyłączonym)
            lam *= p.visit_m
        if p.mem_m != 1.0:                         # Moduł 5d: zniechęcenie po wyczerpaniu (1 przy wyłączonym)
            lam *= p.mem_m
        if P.sex_on and p.sex == "F":
            lam *= P.visit_sex_factor_female
        if self.env is not None and (P.air_on or P.noise_visit_beta > 0):   # Moduł 9: A1, N4 (wrażliwość)
            lam *= self.env.visit_mult(int(self.visit_clock(cycle)[1]) % 24)
        return lam

    def _reflex_visit_agents(self):
        """Moduł 5c: w domu wejście z p = 1 − exp(−λ_i(t)); w parku wyjście z p = 1 − exp(−μ(t)) albo po limicie
        dnia (W-s); z Modułem 6 koniec wizyty = marsz do wyjścia."""
        P, rng = self.p, self.visit_rng
        day, t = self.visit_clock(self.cycle)
        if day != self.visit_day:                  # nowy dzień (przebiegi wielodniowe, W-e): limity od zera
            self.visit_day = day
            if P.visit_memory_on:                  # Moduł 5d: m5d_i wraca do 1 (połowiczny zanik ubytku)
                k = 0.5 ** (1.0 / P.visit_memory_halflife)
                for p in self.visit_units:
                    if p.mem_m != 1.0:
                        p.mem_m = 1.0 - (1.0 - p.mem_m) * k
            for p in self.visit_units:
                p.day_park = p.day_walk = 0
                p.done_today = False
                if P.visit_pool:
                    self._visit_pool_draw(p, self.visit_profile(p))
        h = int(t) % 24
        cs = P.cycle_seconds / 60.0
        cap_stay = P.visit_cap_stay_min / cs
        soc = self.visit_social
        if soc is not None:                        # R5: skład obecnych (osoby) wg atrybutu, stan sprzed ruchu
            comp = {}
            for p in self.visit_units:
                if p.in_park:
                    v = self._visit_social_value(p)
                    comp[v] = comp.get(v, 0) + 1 + len(p.grp_adults)
            tot = sum(comp.values())
        for p in self.visit_units:
            g = self.visit_profile(p)
            st = self.visit_stat[g]
            if p.in_park:
                if self.dest_hops is not None and p.wants_exit:
                    continue
                p.day_park += 1
                if not p.resting and not p.standing:
                    p.day_walk += 1
                if soc is not None and p.visit_tol >= 0:   # R5: udział innych wśród pozostałych obecnych
                    own = 1 + len(p.grp_adults)
                    rest = tot - own
                    if rest > 0:
                        p.soc_sum += (tot - comp.get(self._visit_social_value(p), 0)) / rest
                        p.soc_n += 1
                st["visit_cycles"] += 1
                leave = False
                if P.visit_cap_on:
                    cw = P.visit_cap_walk_min[2 if p.aided else (1 if p.frail else 0)] / cs
                    if p.day_walk > cw:
                        st["cap_walk"] += 1
                        leave = True
                    elif p.day_park > cap_stay:
                        st["cap_stay"] += 1
                        leave = True
                    if leave:
                        p.done_today = True
                        st["capped"].add(p.idx)
                if not leave and p.exh_out:        # Moduł 4d: wyczerpany kończy wizytę i dziś nie wraca
                    p.exh_out = False
                    p.exh_leaves += 1
                    st["exhaust"] = st.get("exhaust", 0) + 1
                    p.done_today = True
                    leave = True
                if not leave:
                    leave = rng.random() < 1.0 - math.exp(-self._visit_mucache(g, self.cycle))
                if leave and P.visit_pool:         # W-t a: jedna wizyta na dzień
                    p.done_today = True
                if leave and soc is not None and p.visit_tol >= 0:
                    self._visit_social_judge(p, g)
                if leave:
                    if self.dest_hops is not None:
                        p.wants_exit, p.dwell_left, p.exit_start = True, 0, self.cycle
                        p.goal, p.goal_kind = "exit", "exit"
                    else:
                        self._bank_leave(p)
            elif not p.done_today and P.visit_pool:
                if (t - P.clock_start_hour) * 3600.0 / P.cycle_seconds >= p.visit_entry:
                    self._bank_enter(p)
                    st["entries"] += 1
            elif not p.done_today:
                if rng.random() < 1.0 - math.exp(-self._visit_lambda(p, g, self.cycle)):
                    self._bank_enter(p)
                    st["entries"] += 1
        cnt = dict.fromkeys(self.visit_stat, 0)
        for p in self.visit_units:
            if p.in_park:
                cnt[self.visit_profile(p)] += 1 + len(p.grp_adults)
        for g, st in self.visit_stat.items():
            st["present"] += cnt[g]
            st["samples"] += 1
            st["hour_present"][h] += cnt[g]
            st["hour_samples"][h] += 1

    def _visit_social_value(self, p):
        """R5: wartość atrybutu jednostki (profil wizyty albo płeć lidera)."""
        return self.visit_profile(p) if self.p.visit_social_attr == "age" else p.sex

    def _setup_visit_social(self, units):
        """R5: walidacja i tolerancje t_i jednostek wrażliwych (osobny generator: reszta przebiegu bez zmian)."""
        P = self.p
        if P.visit_mode != "agent":
            raise ModelError("R5 (visit_social_on) wymaga visit_mode = agent (Moduł 5c).")
        if P.visit_social_attr not in ("age", "sex"):
            raise ModelError("visit_social_attr: age / sex, nie %s" % P.visit_social_attr)
        if P.visit_social_attr == "sex" and not P.sex_on:
            raise ModelError("visit_social_attr = sex wymaga sex_on.")
        allowed = self.VISIT_PROFILES if P.visit_social_attr == "age" else ("F", "M")
        if not P.visit_social_groups or any(v not in allowed for v in P.visit_social_groups):
            raise ModelError("visit_social_groups: niepusta lista z %s" % " / ".join(allowed))
        if not (P.visit_social_tol_sd >= 0 and 0.0 <= P.visit_social_a_down < 1.0 and P.visit_social_a_up >= 0
                and 0.0 < P.visit_social_m_min <= 1.0):
            raise ModelError("R5: tol_sd >= 0, a_down w [0, 1), a_up >= 0, m_min w (0, 1].")
        rng = random.Random(zlib.crc32(("visit-social-%d" % self.seed).encode()))
        self.visit_social = {g: {"units": 0, "judged": 0, "over": 0, "share_sum": 0.0} for g in self.VISIT_PROFILES}
        for p in units:
            if self._visit_social_value(p) in P.visit_social_groups:
                p.visit_tol = min(1.0, max(0.0, rng.gauss(P.visit_social_tol_mu, P.visit_social_tol_sd)))
                self.visit_social[self.visit_profile(p)]["units"] += 1

    def _visit_social_judge(self, p, g):
        """R5: ocena wizyty przy wyjściu: średni udział innych > t_i → m_i × (1 − a_down), inaczej × (1 + a_up)."""
        P = self.p
        if p.soc_n == 0:
            return
        share = p.soc_sum / p.soc_n
        p.soc_sum, p.soc_n = 0.0, 0
        st = self.visit_social[g]
        st["judged"] += 1
        st["share_sum"] += share
        if share > p.visit_tol:
            st["over"] += 1
            p.visit_m = max(P.visit_social_m_min, p.visit_m * (1.0 - P.visit_social_a_down))
        else:
            p.visit_m = min(1.0, p.visit_m * (1.0 + P.visit_social_a_up))

    def _reflex_export_env(self):
        """env_results.csv: wiersz = profil wieku × przebieg (Moduł 9)."""
        P, e = self.p, self.env
        for g in ("regular", "frail", "aided"):
            ps = [p for p in self.players if p.profile() == g]
            if not ps:
                continue
            n = len(ps)
            r = sum(p.env_rest_n for p in ps)
            en = sum(p.env_edge_n for p in ps)
            self.env_rows.append([P.variant_name, self.seed, g, n, r / n,
                                  (sum(p.env_rest_L for p in ps) / r if r else "n/a"),
                                  (sum(p.env_rest_55 for p in ps) / r if r else "n/a"),
                                  (sum(p.env_rest_65 for p in ps) / r if r else "n/a"),
                                  (sum(p.env_rest_r for p in ps) / r if r else "n/a"),
                                  (sum(p.env_rest_A for p in ps) / r if r else "n/a"),
                                  (sum(p.env_rest_att for p in ps) / r if r else "n/a"),
                                  (sum(p.env_edge_L for p in ps) / en if en else "n/a"),
                                  sum(p.env_stops for p in ps) / n, e.park_L, len(e.zone_L), len(e.edge_L),
                                  len(e.edge_stop), P.noise_on, P.noise_l0, P.noise_beta_bench, P.noise_beta_path,
                                  P.noise_recovery_on, P.noise_r_min, P.noise_l0_shift_older,
                                  P.noise_r_older_female_mult, P.noise_visit_beta, P.env_bench_m, P.air_on,
                                  P.air_mode, P.air_class, P.att_on, P.att_w, P.att_older_mult, P.att_stop_on,
                                  P.att_stop_p, P.thermal_month])

    def _reflex_export_pr(self):
        """pr_results.csv: wiersz = profil wieku × przebieg (R4)."""
        P = self.p
        for g in ("regular", "frail", "aided"):
            ps = [p for p in self.players if p.profile() == g]
            if not ps:
                continue
            n, r = len(ps), sum(p.pr_rest_n for p in ps)
            self.pr_rows.append([P.variant_name, self.seed, g, n, r / n,
                                 (sum(p.pr_rest_sum for p in ps) / r if r else "n/a"),
                                 (sum(p.pr_rest_hi for p in ps) / r if r else "n/a"),
                                 len(self.pr_zone), P.pr_w, P.pr_default, P.pr_bench_m])

    def _reflex_export_visit(self):
        """visit_results.csv: wiersz = profil (regular / older / youth) × przebieg."""
        P = self.p
        for g in self.VISIT_PROFILES:
            st = self.visit_stat.get(g)
            if st is None:
                continue
            n, smp = max(1, st["persons"]), max(1, st["samples"])
            hp = "/".join("%.4f" % (st["hour_present"][h] / (n * st["hour_samples"][h])) if st["hour_samples"][h]
                          else "n/a" for h in range(24))
            self.visit_rows.append([P.variant_name, self.seed, g, st["persons"], st["units"],
                                    P.visit_calib if not P.visit_pool else P.visit_pool,
                                    self.visit_target[g], self.visit_lam0[g] * 3600.0 / P.cycle_seconds,
                                    st["present"] / (n * smp), st["entries"] / max(1, st["units"]),
                                    st["visit_cycles"] * P.cycle_seconds / 60.0 / max(1, st["entries"] + st["visits0"]),
                                    st["cap_walk"], st["cap_stay"], len(st["capped"]) / max(1, st["units"]), hp,
                                    P.visit_propensity_sigma, P.visit_day_type, P.visit_older_share,
                                    P.visit_child_alone_share, P.visit_heat_stay_on, P.dark_visit_on, P.dark_d,
                                    P.visit_cap_on, P.thermal_month, P.thermal_scenario])
            soc = self.visit_social
            if soc is not None and soc[g]["units"]:  # R5: osobny plik (kolumny visit_results.csv bez zmian)
                us = [q for q in self.visit_units if q.visit_tol >= 0 and self.visit_profile(q) == g]
                self.visit_social_rows.append([P.variant_name, self.seed, g, P.visit_social_attr, soc[g]["units"],
                                               soc[g]["judged"], soc[g]["over"] / max(1, soc[g]["judged"]),
                                               soc[g]["share_sum"] / max(1, soc[g]["judged"]),
                                               sum(q.visit_m for q in us) / len(us),
                                               sum(1 for q in us if q.visit_m < 1.0) / len(us),
                                               P.visit_social_tol_mu, P.visit_social_tol_sd, P.visit_social_a_down,
                                               P.visit_social_a_up, P.visit_social_m_min])

    def _bank_leave(self, p):
        p.in_park = False
        p.standing = False                       # Moduł 4d
        if p.mem_exh:                            # Moduł 5d: wizyta z wyczerpaniem obniża skłonność
            p.mem_exh = False
            p.mem_hits += 1
            p.mem_m *= 1.0 - self.p.visit_memory_beta
        p.resting = False
        p.wants_exit, p.dwell_left, p.goal = False, 0, None
        p.target_node = None
        p.path = None
        p.path_pos = 0.0
        if p.grp_adults or p.grp_children:       # Moduł 7: grupa wychodzi razem
            for q in p.grp_adults:
                self._bank_leave(q)
            for c in p.grp_children:
                c.in_park, c.resting = False, False

    def _bank_enter(self, p):
        P = self.p
        p.in_park = True
        p.exh_out = p.standing = False           # Moduł 4d
        p.visit_no += 1
        self.bank_entries += 1
        if self.dest_hops is not None:           # Moduł 6: wejście losowym wejściem, nowa wizyta
            self._dest_enter(p)
        elif self.bank_nodes:                    # wejście w losowym węźle sieci
            v = self.bank_rng.choice(self.bank_nodes)
            p.current_node = v
            p.location = self.network.vertices[v]
        if self.rest_next_hop is not None:       # po powrocie z domu wypoczęty (Z13: albo zmęczony drogą)
            p.energy = self.arrival_energy(p, self.bank_rng)
        if p.grp_adults or p.grp_children:       # Moduł 7: grupa wchodzi razem, energia każdego osobno
            for q in p.grp_adults:
                q.visit_no += 1
                self.bank_entries += 1
            for q in p.grp_adults + p.grp_children:
                q.in_park = True
                if self.rest_next_hop is not None:
                    q.energy = self.arrival_energy(q, self.group_rng)
            self._group_sync(p)

    def _reflex_visitor_bank(self):
        """Moduł 5: w parku odejście z p = 1/stay; w banku powrót z p dobranym tak, by w stanie
        ustalonym w parku był udział bank_present_share puli."""
        P, rng = self.p, self.bank_rng
        if P.visit_mode == "agent":
            self._reflex_visit_agents()
            self.bank_present_sum += sum(p.in_park for p in self.players)
            self.bank_samples += 1
            return
        q_leave = 1.0 / P.bank_mean_stay

        def q_ret(s):
            q = 1.0 if s >= 1.0 else min(1.0, q_leave * s / (1.0 - s))
            if self.dest_hops is not None and self.exit_walk_n and s < 1.0:   # Moduł 6: wizyta = pobyt + marsz
                q = min(1.0, s / ((1.0 - s) * (P.bank_mean_stay + self.exit_walk_sum / self.exit_walk_n)))
            return q
        s_reg = self.bank_share(self.cycle)
        sq = {False: (s_reg, q_ret(s_reg))}
        if P.visit_profile_on:                  # Moduł 5b: osobny udział dla starszych (frail, aided)
            s_old = self.bank_share(self.cycle, True)
            sq[True] = (s_old, q_ret(s_old))
        for p in self.players:
            if p.group_lead is not None:                # Moduł 7: członek grupy idzie za liderem
                continue
            s, q_return = sq[P.visit_profile_on and (p.frail or p.aided)]
            if p.in_park:
                if self.dest_hops is not None:          # Moduł 6: koniec wizyty = marsz do wyjścia
                    if p.through:                       # przechodzący wychodzi, gdy dojdzie
                        continue
                    if not p.wants_exit and s < 1.0 and rng.random() < q_leave:
                        p.wants_exit, p.dwell_left, p.exit_start = True, 0, self.cycle
                        p.goal, p.goal_kind = "exit", "exit"
                elif s < 1.0 and rng.random() < q_leave:
                    self._bank_leave(p)
            elif rng.random() < q_return:
                self._bank_enter(p)
        self.bank_present_sum += sum(p.in_park for p in self.players)
        self.bank_samples += 1

    def bank_metrics(self):
        """Średni udział puli w parku, wizyty na odwiedzającego, udział gier z partnerem poznanym
        na wcześniejszej wizycie (z punktu widzenia obu graczy)."""
        if self.bank_rng is None:
            return ["n/a"] * 3
        n = max(1, len(self.players))
        return [self.bank_present_sum / max(1, self.bank_samples * n),
                sum(p.visit_no for p in self.players) / n,
                self.bank_cross_visit / max(1, self.bank_games)]

    def _check_shade_params(self):
        """T5, T6: tylko przy thermal_on; zakresy parametrów."""
        P = self.p
        if (P.route_sun_on or P.dwell_shade_on) and self.thermal is None:
            raise ModelError("T5 (route_sun_on) i T6 (dwell_shade_on) wymagają thermal_on = true.")
        if P.route_sun_on:
            if P.route_sun_beta <= 0 or not (0.0 <= P.route_sun_tree_rho <= 1.0) or P.route_sun_walk_w < 0:
                raise ModelError("T5: route_sun_beta > 0, route_sun_tree_rho w [0, 1], route_sun_walk_w >= 0.")
            if P.route_sun_beta_older == 0:
                raise ModelError("T5: route_sun_beta_older > 0 albo < 0 (= jak wszyscy).")
        if P.dwell_shade_on and (P.dwell_shade_max < 1.0 or not (0.0 < P.dwell_shade_opt_older <= 1.0)):
            raise ModelError("T6: dwell_shade_max >= 1, dwell_shade_opt_older w (0, 1].")
        if P.dwell_reach_m < 0 or (P.dwell_reach_m > 0 and not P.dwell_shade_on):
            raise ModelError("NS4: dwell_reach_m >= 0, a > 0 wymaga dwell_shade_on = true.")
        if (P.visit_t_ref6 > -999.0) != (P.visit_t_ref6_typ > -999.0):
            raise ModelError("NK2: podaj oba visit_t_ref6 i visit_t_ref6_typ (albo żadnego).")
        self.shade_track = self.thermal is not None and (P.route_sun_on or P.shade_export)

    def route_tables(self, p):
        """T5: (rest_next_hop, bench_hops, bench_dist) dla agenta p (starsi osobno przy innym β)."""
        if self.route_older is not None and EnvMod.older(p):
            return self.route_older
        return self.rest_next_hop, self.bench_hops, self.bench_dist

    def _route_tables(self, cost):
        rest = self._next_hop_to(self.rest_zones, cost=cost)
        bh = bd = None
        if self.bench_hops is not None:
            bh, bd = {}, {}
            for z in self.rest_zones:
                d = {}
                bh[z] = self._next_hop_to([z], dist_out=d, cost=cost)
                bd[z] = d
        return rest, bh, bd

    def _route_rebuild(self):
        """T5: drogi do stref, ławek i celów z kosztem słońca; bez słońca (noc) po długościach.
        Przelicza tylko przy zmianie (liście, słońce); wynik w pamięci podręcznej."""
        P, th = self.p, self.thermal
        key = (th.leaf_on, th.sun_up())
        if key == self.route_key:
            return
        self.route_key = key
        if key not in self.route_cache:
            b, bo = P.route_sun_beta, P.route_sun_beta_older
            cost = th.route_cost(b) if key[1] and b != 1.0 else None
            reg = self._route_tables(cost)
            dest = None
            if self.dest_hops is not None:
                dest = {d: self._next_hop_to([d], skip=self.outside, cost=cost) for d in self.dests}
                dest["exit"] = self._next_hop_to(self.entrances, skip=self.outside, cost=cost)
            old = None
            if bo > 0 and bo != b:
                old = self._route_tables(th.route_cost(bo) if key[1] and bo != 1.0 else None)
            self.route_cache[key] = (reg, dest, old, cost)
        reg, dest, old, cost = self.route_cache[key]
        self.rest_next_hop = reg[0]
        if reg[1] is not None:
            self.bench_hops, self.bench_dist = reg[1], reg[2]
        if dest is not None:
            self.dest_hops = dest
        self.route_older, self.route_cost = old, cost

    def _next_hop_to(self, targets, skip=None, dist_out=None, cost=None):
        """Dijkstra z wielu źródeł po długościach krawędzi: dla każdego węzła sąsiad bliżej najbliższej strefy.
        skip: krawędzie (a, b) pomijane (obejście dla odwiedzających). cost(a, b, polilinia): koszt krawędzi
        zamiast długości (T5)."""
        import heapq
        net = self.network
        dist = {t: 0.0 for t in targets}
        hop = {}
        heap = [(0.0, t) for t in targets]
        heapq.heapify(heap)
        while heap:
            dv, v = heapq.heappop(heap)
            if dv > dist.get(v, math.inf):
                continue
            for u, pl in net.adj[v].items():
                if skip and (v, u) in skip:
                    continue
                du = dv + (_polyline_length(pl) if cost is None else cost(v, u, pl))
                if du < dist.get(u, math.inf):
                    dist[u] = du
                    hop[u] = v
                    heapq.heappush(heap, (du, u))
        if dist_out is not None:
            dist_out.update(dist)
        return hop

    # --- Moduł 4c: wybór ławki ------------------------------------------
    def _setup_benches(self, zones):
        """Odległości i następne węzły do każdej strefy osobno (Dijkstra z jednego źródła); bez losowań."""
        P = self.p
        if int(P.bench_seats) < 1:
            raise ModelError("bench_seats musi być >= 1, nie %s" % P.bench_seats)
        self.bench_hops, self.bench_dist = {}, {}
        for z in zones:
            d = {}
            self.bench_hops[z] = self._next_hop_to([z], dist_out=d)
            self.bench_dist[z] = d
            self.bench_cap[z] = int(P.bench_seats) * self.zone_mult.get(z, 1)

    def bench_occupancy(self, me):
        """Strefa -> liczba odpoczywających w parku (bez me)."""
        occ = {}
        gid = me.group_id if me is not None else -1
        for q in self.players:
            if q.resting and q.in_park and q is not me and (gid < 0 or q.group_id != gid):
                occ[q.current_node] = occ.get(q.current_node, 0) + 1
        for c in self.children:                  # Moduł 7: dzieci też zajmują miejsca
            if c.resting and c.in_park and c.group_lead is not me:
                occ[c.current_node] = occ.get(c.current_node, 0) + 1
        return occ

    def bench_target(self, p):
        """L2–L3: ławka o najmniejszym koszcie = droga − nadłożenie do pustej + kara za miejsce tuż obok obcego,
        tylko z wolnym miejscem; remis -> wcześniejsza na liście stref. None = wszystkie pełne."""
        P, v = self.p, p.current_node
        occ = self.bench_occupancy(p) if P.bench_choice_on else {}
        dec = p.decider()                    # Moduł 7: zmęczony członek grupy (bez grup: p)
        need = p.group_need()                # Moduł 7: miejsca potrzebne jednostce (bez grup: 1)
        detour = P.bench_empty_detour_aided_m if dec.aided else P.bench_empty_detour_m
        th = self.thermal if P.bench_thermal_w > 0 else None     # Moduł 4b (T1): dopasowanie cieplne
        th_det = th.detour_m(dec) * P.bench_thermal_w if th is not None else 0.0
        best, best_cost = None, 0.0
        bdist = self.route_tables(dec)[2]    # T5: postrzegana droga (starsi osobno przy innym β)
        for z in self.rest_zones:
            d = bdist[z].get(v)
            if d is None:
                continue
            cost = d
            if P.bench_choice_on:
                o, c = occ.get(z, 0), self.bench_cap[z]
                if o > 0 and o + need > c:   # za mało wolnych miejsc (pusta ławka zawsze; nadmiar grupy stoi)
                    continue
                if o == 0:
                    cost -= detour
                elif o + need > (c + 1) // 2:   # miejsca z odstępem (końce, co drugie) zajęte
                    cost += P.bench_adjacent_penalty_m
            if th is not None:
                cost -= th_det * th.match(dec, z)
            if self.env is not None:         # Moduł 9: hałas (N1) i atraktory (R1, R2)
                cost += self.env.bench_cost(dec, p, z)
            if self.pr_zone is not None:     # R4: prospect-refuge, waga × (1 + pr_w · pr)
                cost -= P.pr_bench_m * math.log(1.0 + P.pr_w * self.pr_zone.get(z, P.pr_default))
            if best is None or cost < best_cost:
                best, best_cost = z, cost
        return best

    def _pr_zones(self):
        """R4: średnie pole pr (0–1) ławek przy węźle strefy z rest_zone_file (jak EnvMod._zones)."""
        P = self.p
        if not (P.real_env and not P.well_mixed and P.rest_on and P.rest_zone_file):
            raise ModelError("R4 (pr_on) wymaga sieci ścieżek, rest_on i rest_zone_file z polem pr ławek.")
        if P.pr_w < 0 or not (0.0 <= P.pr_default <= 1.0):
            raise ModelError("R4: pr_w >= 0 i 0 <= pr_default <= 1.")
        with open(P.rest_zone_file, encoding="utf-8") as f:
            data = json.load(f)
        feats = data.get("features", []) if data.get("type") == "FeatureCollection" else [data]
        acc = {}
        for ft in feats:
            g = ft.get("geometry") if ft.get("type") == "Feature" else ft
            pr = ft.get("properties") or {}
            if not g or pr.get("layer") in ("roads", "obstacles", "boundary") or g.get("type") != "Point":
                continue
            v = self.network.closest_vertex(self.network.to_local(g["coordinates"][0], g["coordinates"][1]),
                                            largest_only=P.network_cleanup)
            if v is None:
                continue
            a = acc.setdefault(v, [0.0, 0])
            a[0] += float(pr["pr"]) if pr.get("pr") is not None else P.pr_default
            a[1] += 1
        if not any(ft.get("properties", {}).get("pr") is not None for ft in feats):
            self.warnings.append("OSTRZEŻENIE: R4 – plik ławek bez pola pr; wszystkie ławki = pr_default.")
        return {v: a[0] / a[1] for v, a in acc.items()}

    def bench_can_sit(self, p):
        """Czy agent siada w strefie, w której stoi: przy wyłączonym module zawsze (jak dotąd);
        przy włączonym, gdy to wybrana ławka albo wszystkie ławki są pełne (siada mimo to)."""
        if self.bench_hops is None:
            return True
        t = self.bench_target(p)
        return t is None or t == p.current_node

    def bench_seat_kind(self, p):
        """0 = pusta ławka, 1 = miejsce z odstępem, 2 = tuż obok obcego, 3 = ławka pełna (ponad pojemność)."""
        z = p.current_node
        o, c = self.bench_occupancy(p).get(z, 0), self.bench_cap[z]
        n = p.group_need()
        return 0 if o == 0 else (1 if o + n <= (c + 1) // 2 else (2 if o + n <= c else 3))

    def _reflex_export_bench(self):
        """bench_results.csv: wiersz = profil wieku; udziały odpoczynków wg zajętości ławki."""
        P = self.p
        for g in ("regular", "frail", "aided"):
            ps = [p for p in self.players if p.profile() == g]
            n = len(ps)
            if n == 0:
                continue
            k = [sum(p.bench_n[i] for p in ps) for i in range(4)]
            b = sum(k)
            self.bench_rows.append([P.variant_name, self.seed, g, n, b / n]
                                   + [(x / b if b else "n/a") for x in k]
                                   + [len(self.rest_zones), sum(self.bench_cap.values()), P.bench_seats,
                                      P.bench_empty_detour_m, P.bench_empty_detour_aided_m,
                                      P.bench_adjacent_penalty_m])

    def rest_metrics(self):
        """Udział agento-cykli w odpoczynku, udział gier z udziałem odpoczywającego, liczba odpoczynków."""
        if self.rest_next_hop is None:
            return ["n/a"] * 4
        rc = sum(p.rest_cycles for p in self.players)
        return [rc / max(1, self.cycle * len(self.players)), self.rest_games / max(1, self.nb_game),
                self.rest_bouts / max(1, len(self.players)),
                sum(p.frail for p in self.players) / max(1, len(self.players))]

    def _setup_families(self):
        """Rodziny: losowy podział na grupy family_size; korelacja strategii i skupienie przestrzenne."""
        P = self.p
        perm = list(self.players)
        self.rng.shuffle(perm)
        fs = max(1, int(P.family_size))
        for k in range(0, len(perm), fs):
            fam = perm[k:k + fs]
            fid = len(self.families)
            self.families.append(fam)
            for p in fam:
                p.family_id = fid
            if P.kin_strategy_correlation > 0:
                fam_char = self.rng.choice(fam).character
                for p in fam:
                    if self.rng.random() < P.kin_strategy_correlation and p.character != fam_char:
                        p.character = fam_char
                        p.apply_character_params()
            if P.kin_spatial_clustering > 0 and P.real_env and not P.well_mixed and fam[0].current_node is not None:
                anchor = fam[0].current_node
                for p in fam[1:]:
                    if self.rng.random() < P.kin_spatial_clustering:
                        p.current_node = anchor
                        p.location = self.network.vertices[anchor]

    # --- Moduł 7: grupy i dzieci --------------------------------------------
    def _group_shares(self):
        try:
            sh = [float(x) for x in str(self.p.group_size_shares).replace(";", ",").split(",") if x.strip()]
        except ValueError:
            raise ModelError("group_size_shares: liczby oddzielone przecinkami, nie %s" % self.p.group_size_shares)
        if not sh or any(x < 0 for x in sh) or sum(sh) <= 0:
            raise ModelError("group_size_shares: nieujemne udziały o dodatniej sumie: %s" % self.p.group_size_shares)
        t = sum(sh)
        return [x / t for x in sh]

    def _setup_groups(self):
        """Podział odwiedzających (bez przechodzących) na jednostki wg group_size_shares; w grupie 2+
        z p = child_share 1 (para) albo 1–2 (grupa 3+) miejsca zajmują dzieci dodane ponad compat_N.
        Osobny generator (seed przebiegu): reszta modelu losuje to samo co bez modułu."""
        P = self.p
        if not P.real_env or P.well_mixed:
            self.warnings.append("Moduł 7 (grupy i dzieci) działa tylko na sieci - pominięty.")
            return
        if P.kin_on:
            raise ModelError("Moduł 7 (grupy) nie jest łączony z Modułem 3 (kin_on).")
        if not (0.0 <= P.child_share <= 1.0) or P.group_speed_penalty < 0:
            raise ModelError("child_share w [0, 1], group_speed_penalty >= 0: %s, %s"
                             % (P.child_share, P.group_speed_penalty))
        if not (P.speed_factor_child > 0 and P.fatigue_factor_child >= 0):
            raise ModelError("speed_factor_child > 0, fatigue_factor_child >= 0")
        shares = self._group_shares()
        rng = self.group_rng = random.Random(zlib.crc32(("group-%d" % self.seed).encode()))
        pool = [p for p in self.players if not p.through]
        rng.shuffle(pool)
        i = 0
        while i < len(pool):
            u, k, acc = rng.random(), len(shares), 0.0
            for j, x in enumerate(shares):
                acc += x
                if u < acc:
                    k = j + 1
                    break
            nchild = 0
            if k >= 2 and rng.random() < P.child_share:
                nchild = 1 if k == 2 else rng.randint(1, 2)
            adults = pool[i:i + k - nchild]
            i += k - nchild
            if len(adults) + nchild < 2:
                adults[0].unit_type = "single"
                continue
            lead = adults[0]
            gid = len(self.group_leads)
            self.group_leads.append(lead)
            lead.group_id = gid
            lead.grp_adults = adults[1:]
            lead.unit_type = "with_child" if nchild else ("pair" if len(adults) == 2 else "group3")
            for q in lead.grp_adults:
                q.group_id, q.group_lead, q.unit_type = gid, lead, lead.unit_type
                q.in_park, q.visit_no = lead.in_park, lead.visit_no
            for _ in range(nchild):
                c = Child(self, "child%d" % len(self.children))
                c.group_lead = lead
                c.in_park = lead.in_park
                c.speed_factor = P.speed_factor_child
                if self.rest_next_hop is not None:
                    c.fatigue = max(0.005, rng.gauss(P.fatigue_regular_mean, P.fatigue_regular_sd)) / 100.0 \
                        * P.fatigue_factor_child
                    c.energy = self.arrival_energy(c, rng)
                self.children.append(c)
                lead.grp_children.append(c)
        if P.sex_on:
            self._setup_sex()                                     # Moduł 8: przed prędkością grupy
        for lead in self.group_leads:
            adults = [lead] + lead.grp_adults
            n = len(adults) + len(lead.grp_children)
            slow = min([q.speed_factor for q in adults] + [c.speed_factor for c in lead.grp_children])
            lead.group_factor = slow / lead.speed_factor * max(0.05, 1.0 - P.group_speed_penalty * (n - 1))
            lead.move_speed = P.player_speed * lead.speed_factor * lead.group_factor
            self._group_sync(lead)

    def _setup_sex(self):
        """Moduł 8: płeć z osobnego generatora. Starsi (frail, aided) wg female_share_older; z Modułem 7
        osoby same wg female_share_alone, dorośli w grupach z dzieckiem wg female_share_with_child,
        reszta tak, by udział wśród młodszych dorosłych wynosił female_share. Kobiety: prędkość ×
        speed_factor_female(_older) (tylko pieszo), zmęczenie × fatigue_factor_female, droga × arrival_dist_factor_female."""
        P = self.p
        for k in ("female_share", "female_share_older", "female_share_alone", "female_share_with_child"):
            if not 0.0 <= getattr(P, k) <= 1.0:
                raise ModelError("%s w [0, 1]: %s" % (k, getattr(P, k)))
        for k in ("speed_factor_female", "speed_factor_female_older"):
            if getattr(P, k) <= 0:
                raise ModelError("%s > 0: %s" % (k, getattr(P, k)))
        if P.fatigue_factor_female < 0 or P.arrival_dist_factor_female < 0:
            raise ModelError("fatigue_factor_female i arrival_dist_factor_female >= 0")
        rng = self.sex_rng = random.Random(zlib.crc32(("sex-%d" % self.seed).encode()))
        older = [p for p in self.players if p.frail or p.aided]
        young = [p for p in self.players if not (p.frail or p.aided)]
        share = {p: P.female_share for p in young}
        if self.group_rng is not None:                            # Moduł 7: skład wg typu jednostki
            alone = [p for p in young if p.unit_type == "single"]
            kid = [p for p in young if p.unit_type == "with_child"]
            rest = [p for p in young if p.unit_type not in ("single", "with_child")]
            for p in alone:
                share[p] = P.female_share_alone
            for p in kid:
                share[p] = P.female_share_with_child
            if rest:
                r = (P.female_share * len(young) - P.female_share_alone * len(alone)
                     - P.female_share_with_child * len(kid)) / len(rest)
                r = min(1.0, max(0.0, r))
                if not (0.0 < r < 1.0) and len(young) > 0:
                    self.warnings.append("Moduł 8: udział kobiet w pozostałych grupach obcięty do %.2f." % r)
                for p in rest:
                    share[p] = r
        for p in self.players:                                    # jedno losowanie na gracza, w kolejności
            u = rng.random()
            p.sex = "F" if u < (P.female_share_older if (p.frail or p.aided) else share[p]) else "M"
        for c in self.children:
            c.sex = "F" if rng.random() < 0.5 else "M"
        for p in self.players:
            if p.sex != "F":
                continue
            if p.mode == "walk":
                p.speed_factor *= P.speed_factor_female_older if (p.frail or p.aided) else P.speed_factor_female
                p.move_speed = P.player_speed * p.speed_factor
            if self.rest_next_hop is not None and (P.fatigue_factor_female != 1.0
                                                   or P.arrival_dist_factor_female != 1.0):
                p.fatigue *= P.fatigue_factor_female
                if p.arrivals:                                    # energia startowa z nowym zmęczeniem i drogą
                    p.arrival_energy_sum -= p.energy
                    p.arrivals -= 1
                    p.energy = self.arrival_energy(p, rng)

    def sex_coop_record(self, p1, p2, m1, m2):
        """Moduł 8 (P-h): udział C wg płci gracza i partnera (bez wpływu na strategie)."""
        for a, b, mv in ((p1, p2, m1), (p2, p1, m2)):
            v = self.sex_coop.setdefault((a.sex, b.sex), [0, 0])
            v[0] += mv == "C"
            v[1] += 1

    def _reflex_export_sex(self):
        """sex_results.csv: wiersz = płeć × profil (regular / frail / aided / child)."""
        P = self.p
        groups = []
        for sx in ("F", "M"):
            for prof in ("regular", "frail", "aided"):
                ps = [p for p in self.players if p.sex == sx and
                      (p.aided if prof == "aided" else (p.frail if prof == "frail" else not (p.frail or p.aided)))]
                groups.append((sx, prof, ps))
            groups.append((sx, "child", [c for c in self.children if c.sex == sx]))
        for sx, prof, ps in groups:
            n = len(ps)
            if n == 0:
                continue
            pc = max(1, sum(p.park_cycles for p in ps))
            pl = [p for p in ps if isinstance(p, Player)]
            games = sum(sum(p.met_count.values()) for p in pl)
            same = self.sex_coop.get((sx, sx), [0, 0])
            other = self.sex_coop.get((sx, "M" if sx == "F" else "F"), [0, 0])
            units = [p for p in pl if p.unit_type is not None]
            self.sex_rows.append([P.variant_name, self.seed, sx, prof, n,
                                  sum(p.speed_factor for p in ps) / n,
                                  sum(p.rest_bouts_n for p in ps) / n,
                                  sum(p.rest_cycles for p in ps) / pc,
                                  sum(p.low_energy_cycles for p in ps) / pc,
                                  games / len(pl) if pl else "n/a",
                                  (same[0] / same[1] if same[1] else "n/a") if prof != "child" else "n/a",
                                  (other[0] / other[1] if other[1] else "n/a") if prof != "child" else "n/a",
                                  (sum(1 for p in units if p.unit_type == "single") / len(units)) if units else "n/a",
                                  P.female_share, P.female_share_older, P.speed_factor_female,
                                  P.speed_factor_female_older, P.fatigue_factor_female, P.arrival_dist_factor_female,
                                  P.female_share_alone, P.female_share_with_child])

    def _group_sync(self, lead):
        """Członkowie i dzieci w tym samym miejscu sieci co lider (bez szyku: odstęp 0,5–0,8 m << vision_radius)."""
        for q in lead.grp_adults:
            q.in_park = lead.in_park
            q.current_node, q.prev_node, q.target_node = lead.current_node, lead.prev_node, lead.target_node
            q.path, q.path_pos = lead.path, lead.path_pos
            q.resting = lead.resting and lead.in_park
            if q._loc != lead._loc:
                q.location = lead._loc
        for c in lead.grp_children:
            c.in_park = lead.in_park
            c.current_node, c.prev_node, c.target_node = lead.current_node, lead.prev_node, lead.target_node
            c.resting = lead.resting and lead.in_park
            c.location = lead._loc

    def _group_walk_energy(self, lead):
        """Marsz grupy: każdy członek traci energię wg własnego zmęczenia (T3: i własnego k upału)."""
        P, th = self.p, self.thermal
        for q in lead.grp_adults + lead.grp_children:
            q.current_node, q.target_node = lead.current_node, lead.target_node
            hf = th.heat_factor(q) if th is not None else 1.0
            if th is not None and isinstance(q, Player):
                q.th_walk_cycles += 1
                q.th_heat_sum += hf
            q.energy = max(0.0, q.energy - q.fatigue * (lead.move_speed * lead.exh_mult) * hf)
            if q.energy < P.rest_threshold:
                q.low_energy_cycles += 1
                if q.energy == 0.0:
                    q.zero_energy_cycles += 1

    def _reflex_export_groups(self):
        """groups_results.csv: wiersz = typ jednostki (sam / para / grupa 3+ / z dzieckiem) i dzieci."""
        P = self.p
        rows = [(t, [p for p in self.players if p.unit_type == t]) for t in ("single", "pair", "group3", "with_child")]
        rows.append(("child", self.children))
        for t, ps in rows:
            n = len(ps)
            if n == 0:
                continue
            adults = [p for p in ps if isinstance(p, Player)]
            units = sum(1 for p in adults if p.group_lead is None)
            kids = sum(len(p.grp_children) for p in adults if p.group_lead is None) if t != "child" else n
            pc = max(1, sum(p.park_cycles for p in ps))
            games = sum(sum(p.met_count.values()) for p in adults)
            rep = sum(sum(v - 1 for v in p.met_count.values()) for p in adults)
            bn = [sum(p.bench_n[i] for p in adults) for i in range(4)]
            b = sum(bn)
            leads = [p for p in adults if p.group_lead is None]
            self.group_rows.append([P.variant_name, self.seed, t, units if t != "child" else "n/a", n, kids,
                                    (sum(p.move_speed for p in leads) / len(leads) / P.player_speed
                                     if leads else "n/a"),
                                    sum(p.rest_bouts_n for p in ps) / n,
                                    sum(p.rest_cycles for p in ps) / pc,
                                    sum(p.low_energy_cycles for p in ps) / pc,
                                    sum(p.zero_energy_cycles for p in ps) / pc,
                                    (bn[1] + bn[2] + bn[3]) / b if b else "n/a",
                                    games / len(adults) if adults else "n/a",
                                    rep / games if games else "n/a",
                                    str(P.group_size_shares).replace(",", "/"), P.group_speed_penalty, P.child_share,
                                    P.speed_factor_child, P.fatigue_factor_child])

    def payoff_of(self, my_move, opp_move):
        P = self.p
        return {("C", "C"): P.payoff_R, ("D", "D"): P.payoff_P, ("D", "C"): P.payoff_T,
                ("C", "D"): P.payoff_S}.get((my_move, opp_move), 0.0)

    def create_player(self, character=None, **attrs):
        pl = Player(self, "player%d" % len(self.players), character, **attrs)
        pl.idx = len(self.players)
        self.players.append(pl)
        if self._bucket is not None:
            self._grid.setdefault(self._key(pl._loc), set()).add(pl)
        return pl

    def create_game(self, p1, p2, pair_key, location=None):
        g = Game(self, p1, p2, pair_key, location)
        self.games.append(g)
        return g

    # --- funkcje globalne -------------------------------------------------
    def cell_at(self, pt):
        if pt is None:
            return None
        x, y = pt
        if x < 0 or y < 0 or x > self.width or y > self.height:
            return None
        P = self.p
        c = min(int(x / self.width * P.grid_cols), P.grid_cols - 1) if self.width > 0 else 0
        r = min(int(y / self.height * P.grid_rows), P.grid_rows - 1) if self.height > 0 else 0
        return self.cells[r * P.grid_cols + c]

    # --- indeks przestrzenny: ten sam wynik co pełne przeszukanie, w kolejności tworzenia agentów ---
    def _key(self, loc):
        return (int(loc[0] // self._bucket), int(loc[1] // self._bucket))

    def _rebuild_index(self, size):
        self._bucket = size
        self._grid = {}
        for p in self.players:
            self._grid.setdefault(self._key(p._loc), set()).add(p)

    def _moved(self, pl, old):
        if self._bucket is None or pl.idx is None:
            return
        k0, k1 = self._key(old), self._key(pl._loc)
        if k0 != k1:
            self._grid[k0].discard(pl)
            self._grid.setdefault(k1, set()).add(pl)

    def players_within(self, me, radius):
        size = float(radius) if radius > 0 else 1.0
        if self._bucket != size:
            self._rebuild_index(size)
        x, y = me._loc
        kx, ky = self._key(me._loc)
        r2 = radius * radius
        found = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in self._grid.get((kx + dx, ky + dy), ()):
                    if q is not me and q.in_park and (q._loc[0] - x) ** 2 + (q._loc[1] - y) ** 2 <= r2:
                        found.append(q)
        if self.p.partner_distance == "network" and self.p.real_env and not self.p.well_mixed:
            pm = self._net_pos(me)
            found = [q for q in found if self.network_distance(me, q, radius, pm) <= radius]
        found.sort(key=lambda q: q.idx)
        return found

    @staticmethod
    def pair_key(a, b):
        return (a.name + "|" + b.name) if a.name < b.name else (b.name + "|" + a.name)

    def disorder_bump_for(self, m1, m2):
        if m1 == "D" and m2 == "D":
            return self.p.disorder_bump_dd
        if m1 == "D" or m2 == "D":
            return self.p.disorder_bump_d
        return 0.0

    def payoffs_valid(self):
        P = self.p
        T, R, Pn, S = P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S
        if P.game_type == "PD":
            return T > R > Pn > S
        if P.game_type == "weak_PD":
            return T > R > Pn and Pn == S
        if P.game_type == "snowdrift":
            return T > R > S > Pn
        return False

    def payoffs_integer(self):
        P = self.p
        return all(v == round(v) for v in (P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S))

    @staticmethod
    def feedback_value(my_move, opp_move):
        # U6: wartości na sztywno, niezależne od macierzy wypłat (jak w PD.gaml). W snowdrift (T>R>S>P)
        # wzajemna defekcja jest najgorsza, a feedback ocenia C-D (-1.0) gorzej niż D-D (-0.8).
        # Działa tylko przez ruch środowiskowy i env_influence; compat_core je zeruje.
        return {("C", "C"): 0.1, ("D", "D"): -0.8, ("D", "C"): 1.0, ("C", "D"): -1.0}.get((my_move, opp_move), 0.0)

    def selected_player(self):
        if not self.players:
            return None
        return self.players[min(self.p.selected_index, len(self.players) - 1)]

    def average_feedback(self, cell):
        vals = [p.personal_feedback[cell] for p in self.players if cell in p.personal_feedback]
        return sum(vals) / len(vals) if vals else 0.0

    def normalized_visual_height(self, pl, _cache=None):
        vals = _cache if _cache is not None else [p.for_chart for p in self.players]
        if not vals:
            return 0.0
        lo, hi = min(vals), max(vals)
        return 0.0 if hi == lo else 10 * (pl.for_chart - lo) / (hi - lo)

    def recent_defection_rate(self, window):
        moves = [m for p in self.players for lst in p.my_moves_per_other.values()
                 for m in lst[-min(window, len(lst)):] if lst]
        return moves.count("D") / len(moves) if moves else 0.0

    def mean_for(self, ch):
        g = [p for p in self.players if p.character == ch and p.nb_games > 0]
        return sum(p.score / p.nb_games * 1000 for p in g) / len(g) if g else 0.0

    def mean_score_all(self):
        g = [p for p in self.players if p.nb_games > 0]
        return sum(p.score / p.nb_games * 1000 for p in g) / len(g) if g else 0.0

    def mean_for_classic(self):
        g = [p for p in self.players if p.nb_games > 0 and p.character in CLASSIC]
        return sum(p.score / p.nb_games * 1000 for p in g) / len(g) if g else 0.0

    def aqlearn_clique_fraction(self):
        aq = [p for p in self.players if p.character == "AQLEARN"]
        total = high = 0
        for p in aq:
            for q in aq:
                if p is not q:
                    total += 1
                    if p.social_feedback.get(q, 0.0) > 0.5:
                        high += 1
        return 0.0 if total == 0 else high / total

    def aqlearn_avg_distance(self):
        aq = [p for p in self.players if p.character == "AQLEARN"]
        if len(aq) < 2:
            return 0.0
        d = [_dist(aq[i].location, aq[j].location) for i in range(len(aq)) for j in range(i + 1, len(aq))]
        return sum(d) / len(d)

    # --- etap 1 -----------------------------------------------------------
    def apply_payoff_preset(self):
        if self.p.payoff_preset in PAYOFF_PRESETS:
            gt, pay = PAYOFF_PRESETS[self.p.payoff_preset]
            self.p.game_type = gt
            for k, v in pay.items():
                setattr(self.p, k, v)

    def apply_visit_pool(self):
        """W-t a: liczebność puli dziennej z izochron, przed utworzeniem agentów (nadpisuje compat_N albo skaluje nb_*,
        frail_share i aided_share). Pogoda działa później, przez p pójścia dziś (_visit_pool_draw)."""
        P = self.p
        if P.visit_pool != "isochrone":
            raise ModelError("visit_pool: \"\" / isochrone, nie %s" % P.visit_pool)
        if not (P.bank_on and P.visit_profile_on and P.visit_mode == "agent" and P.rest_on):
            raise ModelError("W-t (visit_pool = isochrone) wymaga bank_on, visit_profile_on, visit_mode = agent i rest_on "
                             "(bez rest_on nie ma profilu starszych, a pula ma osobną część 65+).")
        if P.visit_park not in VISIT_POOL_POP:
            raise ModelError("W-t: visit_park = %s, nie %s" % (" / ".join(VISIT_POOL_POP), P.visit_park))
        c = P.visit_catchment_share
        if not (c == -1.0 or 0.0 <= c <= 1.0) or P.visit_pool_headroom < 1.0 \
                or P.visit_pool_population < 0 or P.visit_pool_population_older < 0:
            raise ModelError("W-t: visit_catchment_share −1 albo [0, 1], visit_pool_headroom >= 1, mieszkańcy >= 0.")
        pop, pop_old = int(P.visit_pool_population), int(P.visit_pool_population_older)
        if pop == 0 and pop_old == 0:
            pop, pop_old = VISIT_POOL_POP[P.visit_park]
        cr, co = VISIT_CATCHMENT_PARK[P.visit_park] if c < 0 else (c, c)
        mf = P.visit_month_factors
        k = mf[(P.thermal_month - 1) % 12] / (sum(mf) / 12.0) * P.visit_pool_headroom
        n_reg = int(math.floor(pop * cr * P.visit_rate_per_day * k + 0.5))
        n_old = int(math.floor(pop_old * co * P.visit_rate_per_day_older * k + 0.5))
        n = n_reg + n_old
        if n < 2:
            raise ModelError("W-t: pula %d < 2 osoby." % n)
        if P.compat_core:
            P.compat_N = n
        else:                                      # skład strategii zachowany, zaokrąglenie skumulowane
            tot = sum(int(getattr(P, "nb_" + ch)) for ch in CREATION_ORDER)
            if tot <= 0:
                raise ModelError("W-t: brak agentów do przeskalowania (nb_* = 0).")
            acc = prev = 0
            for ch in CREATION_ORDER:
                acc += int(getattr(P, "nb_" + ch))
                cur = int(math.floor(acc * n / tot + 0.5))
                setattr(P, "nb_" + ch, cur - prev)
                prev = cur
        old_sh = n_old / n
        fa = P.frail_share + P.aided_share
        if fa > 0:
            P.aided_share = old_sh * P.aided_share / fa
            P.frail_share = old_sh - P.aided_share
        else:
            P.frail_share = old_sh
        self.visit_pool_n = (n_reg, n_old)

    def _visit_pool_draw(self, p, g):
        """W-t a: czy jednostka idzie dziś (p = M_w / headroom) i o której wchodzi (dystrybuanta f_g po koszykach)."""
        P, rng = self.p, self.visit_rng
        key = (g, bool(p.grp_children))
        if key not in self.visit_pool_cdf:
            fs, f_now = self._visit_day_factors(g, key[1])[:2]
            cdf, acc = [], 0.0
            for f in fs:
                acc += f
                cdf.append(acc)
            self.visit_pool_cdf[key] = cdf
            self.visit_pool_q[key] = min(1.0, (acc / sum(f_now) if sum(f_now) > 0 else 0.0) / P.visit_pool_headroom)
        cdf, q = self.visit_pool_cdf[key], self.visit_pool_q[key]
        if cdf[-1] > 0 and rng.random() < q * p.visit_m * p.mem_m:   # R5: × m_i, 5d: × m5d_i (1 przy wyłączonych)
            u = rng.random() * cdf[-1]
            b = next(i for i, x in enumerate(cdf) if x > u)
            p.visit_entry = b * 40 + int(rng.random() * 40)
            p.done_today = False
        else:
            p.visit_entry = -1
            p.done_today = True

    def _visit_day_factors(self, g, child=False):
        """f_g w koszykach po 40 cykli okna dnia: (scenariusz, bez pogody, dzień typowy roku = średni miesiąc, bez pogody)."""
        P = self.p
        n = int(math.ceil((P.clock_end_hour - P.clock_start_hour) * 3600.0 / P.cycle_seconds / 40))
        mf = P.visit_month_factors
        mr = mf[(P.thermal_month - 1) % 12] / (sum(mf) / 12.0)
        fs, f_now, f_typ = [], [], []
        env = P.visit_pool and self.env is not None and (P.air_on or P.noise_visit_beta > 0)
        for k in range(n):
            t = self.visit_clock(k * 40)[1]
            f = self.visit_factor(g, t, avail_child=child)
            ta = self.visit_ta(int(t) % 24)
            wr = self.visit_weather(ta[0], g == "older") / self.visit_weather(ta[1], g == "older") if ta else 1.0
            # Moduł 9 w trybie puli (A1, N4): mnożnik wejść tylko w scenariuszu, jak pogoda (w trybie λ działa na λ)
            fs.append(f * self.env.visit_mult(int(t) % 24) if env else f)
            f_now.append(f / wr)
            f_typ.append(f / wr / mr if mr > 0 else 0.0)
        return fs, f_now, f_typ

    def apply_compat_core(self):
        P = self.p
        P.nb_QLEARN = P.nb_AQLEARN = 0
        P.movement_sensitivity = 0.0
        P.env_influence_qlearn = 0.0
        P.social_sensitivity_aqlearn = 0.0
        P.social_learning_boost_aqlearn = 0.0
        P.broken_windows_sensitivity = 0.0
        P.character_strength_qlearn = 0.0
        P.unlimited_games = True
        P.classic_start_cooperate = True
        if P.compat_mix == "allc_alld":          # Moduł 3 / P4: bez wzajemności
            P.nb_ALLC = P.compat_N - P.compat_N // 2
            P.nb_ALLD = P.compat_N // 2
            P.nb_TFT = P.nb_FTFT = P.nb_TF2T = P.nb_GRIM = P.nb_WSLS = 0
        elif P.compat_mix == "tft_alld":
            P.nb_ALLD = int(round(P.compat_N * 0.2))
            P.nb_TFT = P.compat_N - P.nb_ALLD
            P.nb_ALLC = P.nb_FTFT = P.nb_TF2T = P.nb_GRIM = P.nb_WSLS = 0
        else:
            base, rest = divmod(P.compat_N, 7)
            for i, ch in enumerate(CLASSIC):
                setattr(P, "nb_" + ch, base + (1 if rest > i else 0))

    def core_violations(self):
        P, v = self.p, []
        if P.nb_QLEARN > 0 or P.nb_AQLEARN > 0 or any(p.character in LEARNERS for p in self.players):
            v.append("Q-learning")
        if P.movement_sensitivity != 0 or any(p.sensitivity != 0 for p in self.players):
            v.append("ruch środowiskowy")
        if P.social_sensitivity_aqlearn != 0 or any(p.social_sensitivity != 0 for p in self.players):
            v.append("ruch społeczny")
        if P.env_influence_qlearn != 0 or P.social_learning_boost_aqlearn != 0:
            v.append("uczenie środowiskowe/społeczne")
        if P.broken_windows_sensitivity != 0:
            v.append("rozbita szyba")
        if P.character_strength_qlearn != 0 or any(p.character_strength != 0 for p in self.players):
            v.append("kotwica")
        if not P.unlimited_games:
            v.append("limit gier")
        return v

    def _reflex_track_stability(self):
        P = self.p
        v = [self.share_of(c) for c in CLASSIC]
        d_c, d_d = self.nb_moves_C - self.stab_prev_C, self.nb_moves_D - self.stab_prev_D
        self.stab_prev_C, self.stab_prev_D = self.nb_moves_C, self.nb_moves_D
        v.append(0.0 if d_c + d_d == 0 else d_d / (d_c + d_d))
        if self.cycle > P.end_cycle / 2:
            t, y = self.cycle, v[2]
            self.tr = [self.tr[0] + 1, self.tr[1] + t, self.tr[2] + y, self.tr[3] + t * t, self.tr[4] + t * y]
        if self.cycle <= P.warmup:
            return
        if not self.stab_sum:
            self.stab_sum = [0.0] * len(v)
        self.stab_sum = [a + b for a, b in zip(self.stab_sum, v)]
        self.stab_samples += 1
        if self.stab_samples * P.sample_interval >= P.stab_window:
            mean_v = [x / self.stab_samples for x in self.stab_sum]
            # U3: stab_count/stabilized_at nie trafiają do CSV - pozostałość po kryterium okien;
            # "stabilized" liczy kryterium trendu (alld_trend_10k). Okna służą do średnich końcowych.
            if self.stab_prev:
                # stabilizacja oceniana na udziale ALLD (indeks 2) i udziale D (indeks 7)
                change = max(abs(mean_v[i] - self.stab_prev[i]) for i in (2, 7))
                self.stab_count = self.stab_count + 1 if change < P.stab_eps else 0
                if self.stab_count >= P.stab_k and self.stabilized_at < 0:
                    self.stabilized_at = self.cycle
            self.stab_prev = self.stab_last = mean_v
            self.stab_sum, self.stab_samples = [], 0
            dg = self.nb_game - self.win_games0
            self.exploit_last_window = 0.0 if dg == 0 else (self.nb_exploitations - self.win_expl0) / dg
            self.win_games0, self.win_expl0 = self.nb_game, self.nb_exploitations

    def alld_trend_10k(self):
        n, st_, sy, stt, sty = self.tr
        den = n * stt - st_ * st_
        return 0.0 if n < 2 or den == 0 else 10000 * (n * sty - st_ * sy) / den

    def _reflex_export_compat(self):
        P = self.p
        fin = self.stab_last or ([self.share_of(c) for c in CLASSIC] + [0.0])
        fixated = any(self.share_of(c) >= 1.0 for c in CLASSIC)
        self.compat_rows.append([
            P.variant_name, P.prediction, self.seed, P.compat_N, P.well_mixed, P.payoff_preset,
            P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S, P.evolution_on, P.mutation_rate, P.fermi_k,
            P.evolution_interval, P.dunbar_limit, P.vision_radius, P.player_speed, P.end_cycle] + list(fin) + [
            self.exploit_last_window, self.mean_for("ALLD") / 1000, self.mean_for("TFT") / 1000,
            self.mean_score_all() / 1000, self.mean_known_partners(), self.mean_distinct_partners_window(),
            self.mean_games_per_partner(),
            self.share_exceeding_dunbar(), fixated, abs(self.alld_trend_10k()) < P.stab_trend_eps,
            self.alld_trend_10k(),
            self.nb_character_changes]
            + ([P.network_variant] + [self.net_stats[k] for k in NET_STAT_KEYS]
               if (self.net_stats and not P.well_mixed) else ["n/a"] * (1 + len(NET_STAT_KEYS)))
            + [self.enc_share_remembered, self.enc_share_ever, self.enc_distinct]
            + ["n/a" if (P.well_mixed or not P.real_env) else self.network.edges_removed]
            + self._kin_columns()
            + [P.rest_on, (len(self.rest_zones) if P.rest_zone_file else P.rest_zone_count) if P.rest_on else "n/a",
               ("file" if P.rest_zone_file else P.rest_zone_placement) if P.rest_on else "n/a"] + self.rest_metrics()
            + [P.bank_on, P.bank_present_share if P.bank_on else "n/a", P.bank_mean_stay if P.bank_on else "n/a"]
            + self.bank_metrics()
            + [P.movement_mode, P.partner_distance]
            + ([len(self.dests), len(self.entrances), P.dest_dwell, P.dest_per_visit, P.dest_share]
               if self.dest_hops is not None else ["n/a"] * 5)
            + self.dest_metrics()
            + [P.bypass_on, P.through_share] + self.through_metrics())

    def _kin_columns(self):
        P = self.p
        cols = [P.payoff_mode, P.b, P.c, P.c / P.b if P.b else "n/a", P.kin_on]
        if not P.kin_on:
            return cols + ["n/a"] * (len(KIN_HEADER) - 5)
        na = lambda v: "n/a" if v is None else v
        s = self.kin_stats.summary()
        fw = self.kin_first_window or {}
        lw = self.kin_last_window or {}
        return cols + [P.family_size, P.family_r, P.kin_spatial_clustering, P.kin_strategy_correlation,
                       P.kin_imitation_bias, P.kin_matching_prob, P.fitness_mode, P.inclusive_variant,
                       na(s["r_hat_all"]), na(s["r_hat_kin"]), na(fw.get("r_hat_all")), na(lw.get("r_hat_all")),
                       na(s["kin_share"]), na(s["coop_kin"]), na(s["coop_str"]), na(s["r_hat_all_pooled"]),
                       self.p4_intervals, self.p4_agree / self.p4_intervals if self.p4_intervals else "n/a",
                       P.kin_matching_mode]

    # --- zdarzenie po grze i metryka stabilności spotkań ----------------------
    def on_game_played(self, g):
        """Punkt zaczepienia dla obserwatorów (Faza 7); dziś: metryka stabilności spotkań."""
        g.p1.record_encounter(g.p2, g.knew1_rem, g.knew1_ever, g.cell1)
        g.p2.record_encounter(g.p1, g.knew2_rem, g.knew2_ever, g.cell2)
        if self.bank_rng is not None:
            for a, b in ((g.p1, g.p2), (g.p2, g.p1)):
                v = a.first_met_visit.setdefault(b, a.visit_no)
                self.bank_games += 1
                self.bank_cross_visit += v < a.visit_no

    def _reflex_close_encounter_window(self):
        active = [p for p in self.players if p.enc_games > 0]
        if active:
            self.enc_share_remembered = sum(p.enc_rep_rem / p.enc_games for p in active) / len(active)
            self.enc_share_ever = sum(p.enc_rep_ever / p.enc_games for p in active) / len(active)
            self.enc_distinct = sum(len(p.enc_partners) for p in active) / len(active)
        else:
            self.enc_share_remembered = self.enc_share_ever = self.enc_distinct = 0.0
        for p in self.players:
            p.enc_games = p.enc_rep_rem = p.enc_rep_ever = 0
            p.enc_partners = set()
        for c in self.cells:
            c.close_window()

    def _reflex_count_persons(self):
        """Osoby w parku (z przechodzącymi i dziećmi) w komórce siatki, na początku cyklu; bez losowań."""
        P = self.p
        self.person_samples += 1
        cw, ch = self.width / P.grid_cols, self.height / P.grid_rows
        for p in self.players + self.children:
            if not p.in_park:
                continue
            x, y = p.location[:2]
            k = min(int(y / ch), P.grid_rows - 1) * P.grid_cols + min(int(x / cw), P.grid_cols - 1)
            acc = self.person_acc.setdefault(k, [0, 0, 0, 0])
            acc[0] += 1
            if not p.resting:
                acc[1] += 1
                # pobyt w celu ma tylko lider: członkowie i dzieci liczą się jako „w ruchu” (jak w mapach HW3),
                # a ostatnia kolumna pozwala ich odjąć
                if getattr(p, "dwell_left", 0) <= 0:
                    acc[2] += 1
                    if p.group_lead is not None and p.group_lead.dwell_left > 0:
                        acc[3] += 1

    def _reflex_export_person_cells(self):
        nv = "n/a" if self.p.well_mixed else self.p.network_variant
        for k in sorted(self.person_acc):
            self.person_rows.append([self.p.variant_name, self.seed, nv, k % self.p.grid_cols, k // self.p.grid_cols,
                                     self.person_samples] + self.person_acc[k])

    def _reflex_export_encounter_cells(self):
        nv = "n/a" if self.p.well_mixed else self.p.network_variant
        for c in self.cells:
            if c.total_games > 0:
                self.encounter_rows.append([self.p.variant_name, self.seed, nv, c.col, c.row, c.total_games,
                                            c.total_rep_rem / c.total_games, c.total_rep_ever / c.total_games,
                                            c.last_share_rem, c.last_share_ever])

    def fermi_probability(self, pi_model, pi_self):
        x = -(pi_model - pi_self) / self.p.fermi_k
        if x > 50:
            return 0.0
        if x < -50:
            return 1.0
        return 1 / (1 + math.exp(x))

    def share_of(self, ch):
        return sum(1 for p in self.players if p.character == ch) / len(self.players) if self.players else 0.0

    def evolution_step(self):
        # synchronicznie: decyzje na starych charakterach i π, potem zmiana; okna zerowane u wszystkich
        # G1 update_timing "async": losowa kolejność, każda zmiana widoczna od razu dla kolejnych decyzji
        evolvable = self.p.evolvable_characters
        if self.p.kin_on:
            allc0 = self.share_of("ALLC")
            sxy, sxx = KinStats._within(self.kin_stats.blk_all)
        if self.p.update_timing == "async":
            order = [p for p in self.players if p.character in evolvable and p.in_park]
            self.rng.shuffle(order)
            for p in order:
                if p.character in evolvable:
                    p.change_character(p.update_choice())
        else:
            decisions = [(p, p.update_choice()) for p in self.players
                         if p.character in evolvable and p.in_park]
            for p, new_char in decisions:
                p.change_character(new_char)
        if self.p.kin_on:
            # test Hamiltona w interwale: znak zmiany udziału ALLC vs znak (r̂_k·b - c)
            d = self.share_of("ALLC") - allc0
            pred = (sxy / sxx) * self.p.b - self.p.c if sxx > 1e-12 else 0.0
            if 0.0 < allc0 < 1.0 and d != 0 and pred != 0:
                self.p4_intervals += 1
                self.p4_agree += int((d > 0) == (pred > 0))
            self.kin_stats.close_block()
            self.kin_window_stats.close_block()
        for p in self.players:
            p.window_payoff = 0.0
            p.window_games = 0
            p.window_kin_given = p.window_kin_received = 0.0

    def _reflex_export_timeseries(self):
        d_c, d_d = self.nb_moves_C - self.ts_prev_C, self.nb_moves_D - self.ts_prev_D
        self.ts_prev_C, self.ts_prev_D = self.nb_moves_C, self.nb_moves_D
        d_share = 0.0 if d_c + d_d == 0 else d_d / (d_c + d_d)
        P = self.p
        self.timeseries_rows.append([P.variant_name, self.seed, P.payoff_preset, P.compat_N, P.well_mixed,
                                     P.mutation_rate, P.dunbar_limit, P.player_speed, self.cycle]
                                    + [self.share_of(c) for c in TIMESERIES_CHARACTERS]
                                    + [d_share, self.nb_character_changes]
                                    + [P.payoff_mode, P.c / P.b if P.payoff_mode == "donation" else "n/a"]
                                    + ([P.kin_matching_mode, P.kin_matching_prob, P.fitness_mode] if P.kin_on
                                       else ["n/a"] * 3))

    def exploitation_rate(self):
        return self.nb_exploitations / self.nb_game if self.nb_game else 0.0

    def mean_games_per_partner(self):
        # U4: met_count (nieprzycinany) zamiast last_met_cycle, które przycina distinct_partners_in_window
        g = [p for p in self.players if p.met_count]
        return sum(p.nb_games / len(p.met_count) for p in g) / len(g) if g else 0.0

    def mean_known_partners(self):
        return sum(len(p.known_others) for p in self.players) / len(self.players) if self.players else 0.0

    def mean_distinct_partners_window(self):
        return (sum(p.distinct_partners_in_window() for p in self.players) / len(self.players)
                if self.players else 0.0)

    def share_exceeding_dunbar(self):
        if not self.players or self.p.dunbar_limit <= 0:
            return 0.0
        return (sum(1 for p in self.players if p.distinct_partners_in_window() > self.p.dunbar_limit)
                / len(self.players))

    # --- reflexy globalne -------------------------------------------------
    def _reflex_export_profiles(self):
        """profiles_results.csv: wiersz = profil wieku (przy rest_on) albo tryb ruchu (przy przechodzących)."""
        P = self.p
        groups = []
        if self.rest_next_hop is not None:
            for g in ("regular", "frail", "aided"):
                groups.append(("profile", g, [p for p in self.players if p.profile() == g]))
        if self.through_hops is not None:
            groups.append(("mode", "visitor", [p for p in self.players if not p.through]))
            for g in ("walk", "run", "bike"):
                groups.append(("mode", g, [p for p in self.players if p.through and p.mode == g]))
        par = [P.frail_share, P.aided_share, P.speed_factor_frail, P.speed_factor_aided, P.arrival_energy,
               P.through_share, P.through_run_share, P.through_bike_share, P.fast_play, P.move_carry_over]
        for kind, g, ps in groups:
            n = len(ps)
            if n == 0:
                continue
            games = sum(sum(p.met_count.values()) for p in ps)
            rep = sum(sum(v - 1 for v in p.met_count.values()) for p in ps)
            pc = max(1, sum(p.park_cycles for p in ps))
            arr = sum(p.arrivals for p in ps)
            trips = sum(p.trips for p in ps)
            self.profile_rows.append([P.variant_name, self.seed, kind, g, n, games / n,
                                      rep / games if games else "n/a",
                                      sum(p.rest_bouts_n for p in ps) / n,
                                      sum(p.rest_cycles for p in ps) / pc,
                                      sum(p.low_energy_cycles for p in ps) / pc,
                                      sum(p.zero_energy_cycles for p in ps) / pc,
                                      sum(p.low_energy_cycles for p in ps) / n,
                                      sum(p.zero_energy_cycles for p in ps) / n,
                                      sum(p.arrival_energy_sum for p in ps) / arr if arr else "n/a",
                                      trips / n, sum(p.trip_cycles for p in ps) / trips if trips else "n/a",
                                      sum(p.lost_games for p in ps) / n,
                                      sum(p.move_speed for p in ps) / n] + par)

    def _reflex_export_thermal(self):
        """thermal_results.csv: wiersz = profil wieku × przebieg (Moduł 4b)."""
        P, th = self.p, self.thermal
        par = [P.thermal_scenario, P.thermal_month, P.clock_start_hour, P.clock_end_hour, P.shade_t50,
               P.shade_slope, P.bench_thermal_w, P.bench_detour_m, P.dwell_mismatch_factor, P.utci_heat_threshold,
               P.k_heat_regular, P.k_heat_frail, P.k_heat_aided, P.path_shade_default,
               len(th._sun), len(th.edge_shade)]
        for g in ("regular", "frail", "aided"):
            ps = [p for p in self.players if p.profile() == g]
            n = len(ps)
            if n == 0:
                continue
            pc = max(1, sum(p.park_cycles for p in ps))
            rn = sum(p.th_rest_n for p in ps)
            wc = sum(p.th_walk_cycles for p in ps)
            det = sum(p.th_detour_sum for p in ps)
            dn = sum(p.th_detour_n for p in ps)
            self.thermal_rows.append([P.variant_name, self.seed, g, n,
                                      sum(p.rest_bouts_n for p in ps) / n,
                                      sum(p.rest_cycles for p in ps) / pc,
                                      sum(p.low_energy_cycles for p in ps) / pc,
                                      sum(p.th_rest_match_sum for p in ps) / rn if rn else "n/a",
                                      sum(p.th_rest_mismatch_n for p in ps) / rn if rn else "n/a",
                                      sum(p.th_heat_sum for p in ps) / wc if wc else "n/a",
                                      det / dn if dn else "n/a"] + par)

    def _reflex_export_shade(self):
        """shade_results.csv: wiersz = profil wieku × przebieg (T5 trasa w słońcu, T6 pobyt w cieniu)."""
        P, th = self.p, self.thermal
        par = [P.route_sun_on, P.route_sun_beta, P.route_sun_beta_older, P.route_sun_tree_rho, P.route_sun_walk_w,
               P.route_sun_min_dutci, P.dwell_shade_on, P.dwell_shade_max, P.dwell_shade_opt_older,
               P.thermal_scenario, P.thermal_month, P.path_shade_default, len(th.edge_shade)]
        for g in ("regular", "frail", "aided"):
            ps = [p for p in self.players if p.profile() == g]
            n = len(ps)
            if n == 0:
                continue
            pc = max(1, sum(p.park_cycles for p in ps))
            ln = sum(p.sh_len for p in ps)
            rn = sum(p.sh_rest_n for p in ps)
            bouts = sum(p.rest_bouts_n for p in ps)
            dn = sum(p.th_detour_n for p in ps)
            self.shade_rows.append([P.variant_name, self.seed, g, n, bouts / n,
                                    sum(p.rest_cycles for p in ps) / pc, ln / n,
                                    sum(p.sh_sun for p in ps) / ln if ln else "n/a",
                                    sum(p.sh_mult_sum for p in ps) / rn if rn else "n/a",
                                    sum(p.sh_extra_sum for p in ps) / bouts if bouts else "n/a",
                                    sum(p.th_detour_sum for p in ps) / dn if dn else "n/a"] + par)

    def _reflex_export_metrics(self):
        self.ablation_rows.append([self.p.variant_name, self.mean_score_all(), self.mean_for("QLEARN"),
                                   self.mean_for("AQLEARN"), self.mean_for_classic(),
                                   self.aqlearn_clique_fraction(), self.aqlearn_avg_distance()])

    def _reflex_fingerprint(self):
        score_sum = score_weighted = loc_sum = q_sum = 0.0
        for i, p in enumerate(sorted(self.players, key=lambda a: a.name), start=1):
            score_sum += p.score
            score_weighted += i * p.score
            loc_sum += i * (p.location[0] + p.location[1])
            q_sum += sum(sum(m.values()) for m in p.q_c_per_other.values())
            q_sum -= sum(sum(m.values()) for m in p.q_d_per_other.values())
        disorder_sum = sum(c.disorder for c in self.cells)
        self.fingerprint_rows.append([self.p.variant_name, self.p.unlimited_games, self.seed, self.cycle,
                                      self.nb_game, self.nb_moves_C, self.nb_moves_D, score_sum,
                                      score_weighted, loc_sum, q_sum, disorder_sum])

    def _reflex_perf(self):
        now = time.perf_counter() * 1000.0
        if self.cycle > 0:
            ms = (now - self.perf_last_time) / self.p.perf_interval
            self.perf_rows.append([self.p.variant_name, len(self.players), self.cycle, ms])
        self.perf_last_time = now

    def step(self):
        P = self.p
        # licznik osób przed wszystkim innym: stan po poprzednim cyklu
        if P.person_export and self.cycle > P.warmup and self.cycle % P.person_every == 0:
            self._reflex_count_persons()
        if P.person_export and self.cycle == P.end_cycle:
            self._reflex_export_person_cells()
        # świat
        if self.thermal is not None:
            self.thermal.update(self.cycle)
        self.forgets_last_cycle = self.nb_forgets_total - self.nb_forgets_prev
        self.nb_forgets_prev = self.nb_forgets_total
        if P.evolution_on and self.cycle > 0 and self.cycle % P.evolution_interval == 0:
            self.evolution_step()
        if self.cycle > 0 and self.cycle % P.encounter_window == 0:
            self._reflex_close_encounter_window()
        if P.encounter_export and self.cycle == P.end_cycle:
            self._reflex_export_encounter_cells()
        if P.kin_on and self.cycle > 0 and self.cycle % P.kin_window == 0:
            summ = self.kin_window_stats.summary()
            if self.kin_first_window is None:
                self.kin_first_window = summ
            self.kin_last_window = summ
            self.kin_window_stats = KinStats()
        if P.kin_on and P.kin_export and self.cycle % P.sample_interval == 0:
            for fam in self.families:
                n = len(fam)
                self.family_rows.append([P.variant_name, self.seed, self.cycle, fam[0].family_id, n,
                                         sum(p.character == "ALLC" for p in fam) / n,
                                         sum(p.character == "ALLD" for p in fam) / n])
        if P.compat_export and self.cycle > 0 and self.cycle % P.sample_interval == 0:
            self._reflex_track_stability()
        if P.compat_export and self.cycle == P.end_cycle:
            self._reflex_export_compat()
        if P.timeseries_export and self.cycle % P.sample_interval == 0:
            self._reflex_export_timeseries()
        if self.cycle == P.end_cycle:
            self._reflex_export_metrics()
        if P.profile_export and self.cycle == P.end_cycle:
            self._reflex_export_profiles()
        if P.bench_export and self.bench_hops is not None and self.cycle == P.end_cycle:
            self._reflex_export_bench()
        if P.thermal_export and self.thermal is not None and self.cycle == P.end_cycle:
            self._reflex_export_thermal()
        if P.shade_export and self.thermal is not None and self.cycle == P.end_cycle:
            self._reflex_export_shade()
        if P.group_export and self.group_rng is not None and self.cycle == P.end_cycle:
            self._reflex_export_groups()
        if P.sex_export and self.sex_rng is not None and self.cycle == P.end_cycle:
            self._reflex_export_sex()
        if P.visit_export and self.visit_rng is not None and self.cycle == P.end_cycle:
            self._reflex_export_visit()
        if P.env_export and self.env is not None and self.cycle == P.end_cycle:
            self._reflex_export_env()
        if P.pr_export and self.pr_zone is not None and self.cycle == P.end_cycle:
            self._reflex_export_pr()
        if P.regression_export and self.cycle == P.regression_cycle:
            self._reflex_fingerprint()
        if P.perf_log and self.cycle % P.perf_interval == 0:
            self._reflex_perf()
        # environment_cell: decay_disorder when every(10)
        if self.cycle % 10 == 0:
            for c in self.cells:
                c.apply_decay(self)
        # game
        self.games = [g for g in self.games if g.step()]
        if self.bank_rng is not None:
            self._reflex_visitor_bank()
        # player
        for pl in list(self.players):
            if pl.in_park:
                pl.park_cycles += 1
                for c in pl.grp_children:          # Moduł 7: dzieci w parku razem z liderem
                    c.park_cycles += 1
                pl.step()
        if self.group_leads:                     # Moduł 7: członkowie na końcu cyklu tam, gdzie lider
            for lead in self.group_leads:
                self._group_sync(lead)
        self.cycle += 1

    def run(self, n):
        for _ in range(n):
            self.step()
        return self

    # --- dane do wizualizacji (web/index.html) ------------------------------
    def snapshot(self, personal_for=None):
        P = self.p
        heights = [p.for_chart for p in self.players]
        sel = self.selected_player()
        cells_summary, cells_personal, cells_disorder = {}, {}, {}
        touched = set()
        for p in self.players:
            touched.update(c.index for c in p.personal_feedback)
        for idx in touched:
            cells_summary[idx] = self.average_feedback(self.cells[idx])
        if sel is not None:
            for c, v in sel.personal_feedback.items():
                cells_personal[c.index] = v
        cells_enc = {}
        for c in self.cells:
            if c.disorder > 1e-4:
                cells_disorder[c.index] = c.disorder
            if c.last_share_rem >= 0:
                cells_enc[c.index] = c.last_share_rem

        def links(pl):
            cand = [q for q, v in pl.social_feedback.items() if abs(v) > P.social_link_threshold]
            cand.sort(key=lambda q: -abs(pl.social_feedback[q]))
            return [[q.location[0], q.location[1], pl.social_feedback[q]] for q in cand[:3]]

        players = []
        for i, p in enumerate(self.players):
            players.append({
                "i": i, "name": p.name, "ch": p.character, "x": p.location[0], "y": p.location[1],
                "h": self.normalized_visual_height(p, heights), "fc": p.for_chart,
                "score": p.score, "games": p.nb_games, "known": len(p.known_others),
                "links": links(p) if P.show_social_links else [],
                "rest": p.resting, "frail": p.frail, "energy": round(p.energy, 3), "in_park": p.in_park,
            })
        return json.dumps({
            "cycle": self.cycle, "w": self.width, "h": self.height,
            "rest_zones": [list(self.network.vertices[z]) for z in self.rest_zones],
            "cols": P.grid_cols, "rows": P.grid_rows,
            "sel": P.selected_index if sel is not None else -1,
            "sel_ch": sel.character if sel is not None else None,
            "players": players,
            "summary": cells_summary, "personal": cells_personal, "disorder": cells_disorder,
            "encounters": cells_enc, "enc_rem": self.enc_share_remembered, "enc_ever": self.enc_share_ever,
            "nb_game": self.nb_game, "moves_C": self.nb_moves_C, "moves_D": self.nb_moves_D,
            "exploit": self.exploitation_rate(),
            "shares": {c: self.share_of(c) for c in CHARACTERS},
            "changes": self.nb_character_changes,
            "known": self.mean_known_partners(),
            "distinct": self.mean_distinct_partners_window(),
            "forgets": self.forgets_last_cycle,
            "exceed": self.share_exceeding_dunbar(),
        })

    def network_json(self):
        return json.dumps({"lines": self.network.polylines if self.p.real_env else [],
                           "source": self.network.source, "w": self.width, "h": self.height})


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

TIMESERIES_CHARACTERS = ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS", "QLEARN", "AQLEARN"]

KIN_HEADER = ["payoff_mode", "b", "c", "c_over_b", "kin_on", "family_size", "family_r", "kin_spatial_clustering",
              "kin_strategy_correlation", "kin_imitation_bias", "kin_matching_prob", "fitness_mode",
              "inclusive_variant", "r_hat_all", "r_hat_kin", "r_hat_first_window", "r_hat_last_window",
              "kin_interaction_share", "coop_with_kin", "coop_with_strangers", "r_hat_all_pooled",
              "p4_intervals", "p4_sign_agreement", "kin_matching_mode"]

NET_STAT_KEYS = ["net_nodes", "net_edges", "net_mean_degree", "net_avg_path", "net_density",
                 "net_betw_max", "net_betw_mean"]

COMPAT_HEADER = ["variant_name", "prediction", "seed", "compat_N", "well_mixed", "payoff_preset",
                 "payoff_T", "payoff_R", "payoff_P", "payoff_S", "evolution_on", "mutation_rate", "fermi_k",
                 "evolution_interval", "dunbar_limit", "vision_radius", "player_speed", "end_cycle",
                 "share_TFT", "share_ALLC", "share_ALLD", "share_FTFT", "share_TF2T", "share_GRIM", "share_WSLS",
                 "d_share", "exploit_last_window", "payoff_ALLD", "payoff_TFT", "payoff_all", "known_partners",
                 "distinct_partners", "games_per_partner", "exceeding_dunbar", "fixated", "stabilized", "alld_trend_10k",
                 "nb_character_changes", "network_variant"] + NET_STAT_KEYS + [
                 "enc_share_remembered", "enc_share_ever", "enc_distinct", "net_edges_removed"] + KIN_HEADER + [
                 "rest_on", "rest_zone_count", "rest_zone_placement", "rest_time_share", "rest_games_share",
                 "rest_bouts_per_agent", "frail_share_realised",
                 "bank_on", "bank_present_share", "bank_mean_stay", "bank_present_realised", "bank_visits_per_agent",
                 "bank_cross_visit_share", "movement_mode", "partner_distance", "dest_count", "entrance_count",
                 "dest_dwell", "dest_per_visit", "dest_share", "dest_dwell_share", "dest_arrivals_per_agent", "dest_exits_per_agent",
                 "bypass_on", "through_share", "through_trips_per_agent", "through_bypass_share"]

PROFILE_HEADER = ["variant_name", "seed", "group_type", "group", "n_agents", "games_per_agent", "repeat_share",
                  "rest_bouts_per_agent", "rest_cycle_share", "low_energy_share", "zero_energy_share",
                  "low_energy_cycles_per_agent", "zero_energy_cycles_per_agent", "mean_arrival_energy",
                  "trips_per_agent", "mean_trip_cycles", "lost_games_per_agent", "mean_move_speed",
                  "frail_share", "aided_share", "speed_factor_frail", "speed_factor_aided", "arrival_energy",
                  "through_share", "through_run_share", "through_bike_share", "fast_play", "move_carry_over"]

BENCH_HEADER = ["variant_name", "seed", "profile", "n_agents", "rest_bouts_per_agent",
                "share_empty_bench", "share_gap_seat", "share_adjacent_seat", "share_full_bench",
                "n_benches", "n_seats", "bench_seats", "bench_empty_detour_m", "bench_empty_detour_aided_m",
                "bench_adjacent_penalty_m"]
THERMAL_HEADER = ["variant_name", "seed", "group", "n_agents", "rest_bouts_per_agent", "rest_cycle_share",
                  "low_energy_share", "mean_rest_match", "rest_mismatch_share", "mean_heat_factor", "mean_detour_m",
                  "thermal_scenario", "thermal_month", "clock_start_hour", "clock_end_hour", "shade_t50",
                  "shade_slope", "bench_thermal_w", "bench_detour_m", "dwell_mismatch_factor",
                  "utci_heat_threshold", "k_heat_regular", "k_heat_frail", "k_heat_aided", "path_shade_default",
                  "zones_with_sun_data", "edges_with_shade_data"]

SHADE_HEADER = ["variant_name", "seed", "group", "n_agents", "rest_bouts_per_agent", "rest_cycle_share",
                "walked_m_per_agent", "sun_share_walked", "mean_dwell_mult", "extra_rest_cycles_per_bout",
                "mean_detour_m", "route_sun_on", "route_sun_beta", "route_sun_beta_older", "route_sun_tree_rho",
                "route_sun_walk_w", "route_sun_min_dutci", "dwell_shade_on", "dwell_shade_max",
                "dwell_shade_opt_older", "thermal_scenario", "thermal_month", "path_shade_default",
                "edges_with_shade_data"]

SEX_HEADER = ["variant_name", "seed", "sex", "profile", "n_agents", "mean_speed_factor", "rest_bouts_per_agent",
              "rest_cycle_share", "low_energy_share", "games_per_agent", "coop_with_same_sex", "coop_with_other_sex",
              "share_alone", "female_share", "female_share_older", "speed_factor_female", "speed_factor_female_older",
              "fatigue_factor_female", "arrival_dist_factor_female", "female_share_alone", "female_share_with_child"]
VISIT_HEADER = ["variant_name", "seed", "profile", "n_persons", "n_units", "visit_calib", "calib_target",
                "lambda0_per_hour", "present_share_realised", "entries_per_unit", "mean_visit_min", "cap_walk_hits",
                "cap_stay_hits", "share_units_capped", "present_share_by_hour", "visit_propensity_sigma",
                "visit_day_type", "visit_older_share", "visit_child_alone_share", "visit_heat_stay_on",
                "dark_visit_on", "dark_d", "visit_cap_on", "thermal_month", "thermal_scenario"]
ENV_HEADER = ["variant_name", "seed", "profile", "n_agents", "rest_bouts_per_agent", "mean_rest_noise_db",
              "share_rests_ge55", "share_rests_ge65", "mean_rest_recovery_factor", "mean_rest_att_score",
              "share_rests_with_att", "mean_edge_noise_db", "att_stops_per_agent", "park_median_noise_db",
              "zones_with_noise_data", "edges_with_noise_data", "edges_with_att_stop", "noise_on", "noise_l0",
              "noise_beta_bench", "noise_beta_path", "noise_recovery_on", "noise_r_min", "noise_l0_shift_older",
              "noise_r_older_female_mult", "noise_visit_beta", "env_bench_m", "air_on", "air_mode", "air_class",
              "att_on", "att_w", "att_older_mult", "att_stop_on", "att_stop_p", "thermal_month"]
PR_HEADER = ["variant_name", "seed", "profile", "n_agents", "rest_bouts_per_agent", "mean_rest_pr",
             "share_rests_pr_ge_075", "zones_with_pr", "pr_w", "pr_default", "pr_bench_m"]
GROUP_HEADER = ["variant_name", "seed", "unit_type", "n_units", "n_persons", "n_children",
                "mean_unit_speed_factor", "rest_bouts_per_person", "rest_cycle_share", "low_energy_share",
                "zero_energy_share", "share_rests_with_strangers", "games_per_adult", "repeat_game_share",
                "group_size_shares", "group_speed_penalty", "child_share", "speed_factor_child",
                "fatigue_factor_child"]

VISIT_SOCIAL_HEADER = ["variant_name", "seed", "profile", "visit_social_attr", "sensitive_units", "visits_judged",
                       "share_visits_over_tolerance", "mean_other_share_seen", "mean_propensity_mult_end",
                       "share_units_mult_below_1", "tol_mu", "tol_sd", "a_down", "a_up", "m_min"]

CSV_HEADERS = {
    "visit_social_results.csv": VISIT_SOCIAL_HEADER,
    "groups_results.csv": GROUP_HEADER,
    "sex_results.csv": SEX_HEADER,
    "visit_results.csv": VISIT_HEADER,
    "env_results.csv": ENV_HEADER,
    "pr_results.csv": PR_HEADER,
    "thermal_results.csv": THERMAL_HEADER,
    "shade_results.csv": SHADE_HEADER,
    "profiles_results.csv": PROFILE_HEADER,
    "bench_results.csv": BENCH_HEADER,
    "family_timeseries.csv": ["variant_name", "seed", "cycle", "family_id", "size", "share_ALLC", "share_ALLD"],
    "encounter_cells.csv": ["variant_name", "seed", "network_variant", "col", "row", "total_games",
                            "share_repeat_remembered", "share_repeat_ever", "last_window_share_remembered",
                            "last_window_share_ever"],
    "person_cells.csv": ["variant_name", "seed", "network_variant", "col", "row", "samples", "persons",
                         "persons_not_resting", "persons_moving", "members_at_dest"],
    "compat_results.csv": COMPAT_HEADER,
    "character_timeseries.csv": ["variant_name", "seed", "payoff_preset", "compat_N", "well_mixed",
                                 "mutation_rate", "dunbar_limit", "player_speed", "cycle"] + ["share_" + c for c in TIMESERIES_CHARACTERS]
                                + ["d_share_window", "nb_character_changes", "payoff_mode", "c_over_b",
                                   "kin_matching_mode", "kin_matching_prob", "fitness_mode"],
    "PD.csv": ["nb_game", "cycle", "p1", "p2", "p1_move", "p2_move", "p1.score", "p2.score"],
    "ablation_results.csv": ["variant_name", "mean_score_all", "mean_for_QLEARN", "mean_for_AQLEARN",
                             "mean_for_classic", "aqlearn_clique_fraction", "aqlearn_avg_distance"],
    "regression_fingerprint.csv": ["variant_name", "unlimited_games", "seed", "cycle", "nb_game",
                                   "nb_moves_C", "nb_moves_D", "score_sum", "score_weighted",
                                   "loc_sum", "q_sum", "disorder_sum"],
    "perf.csv": ["variant_name", "N", "cycle", "ms_per_cycle"],
}


def to_csv(name, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_HEADERS[name])
    w.writerows(rows)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# eksperymenty batch z PD.gaml
# ---------------------------------------------------------------------------

_ABL = dict(log_games=False)
BATCH_EXPERIMENTS = {
    "A_baseline": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="A_baseline", nb_QLEARN=20, nb_AQLEARN=0, movement_sensitivity=0.0,
        env_influence_qlearn=0.0, social_sensitivity_aqlearn=0.0, social_learning_boost_aqlearn=0.0)),
    "B_env_movement": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="B_env_movement", nb_QLEARN=20, nb_AQLEARN=0, movement_sensitivity=2.0,
        env_influence_qlearn=0.0, social_sensitivity_aqlearn=0.0, social_learning_boost_aqlearn=0.0)),
    "C_social_movement": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="C_social_movement", nb_QLEARN=0, nb_AQLEARN=20, movement_sensitivity=2.0,
        env_influence_qlearn=0.0, social_sensitivity_aqlearn=1.5, social_learning_boost_aqlearn=0.0)),
    "D_social_learning": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="D_social_learning", nb_QLEARN=0, nb_AQLEARN=20, movement_sensitivity=2.0,
        env_influence_qlearn=0.0, social_sensitivity_aqlearn=1.5, social_learning_boost_aqlearn=2.0)),
    "E1_classic_TFT": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="E1_classic_TFT", nb_TFT=20, movement_sensitivity=2.0)),
    "E2_classic_WSLS": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="E2_classic_WSLS", nb_WSLS=20, movement_sensitivity=2.0)),
    "E3_classic_GRIM": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="E3_classic_GRIM", nb_GRIM=20, movement_sensitivity=2.0)),
    "F_broken_windows_anchor": dict(repeat=30, until="end_cycle", params=dict(
        _ABL, variant_name="F_broken_windows_anchor", nb_AQLEARN=20, movement_sensitivity=2.0,
        social_sensitivity_aqlearn=1.5, social_learning_boost_aqlearn=2.0, broken_windows_sensitivity=0.4,
        base_character_qlearn="TFT", character_strength_qlearn=0.6)),
    "R0_regression": dict(repeat=3, until="regression_cycle", seed=20261123, among={"unlimited_games": [False, True]},
                          params=dict(
        _ABL, variant_name="R0_regression", regression_export=True, regression_cycle=2000,
        nb_QLEARN=6, nb_AQLEARN=6, nb_TFT=2, nb_ALLC=2, nb_ALLD=2, nb_FTFT=2, nb_TF2T=2, nb_GRIM=2,
        nb_WSLS=2, movement_sensitivity=2.0, env_influence_qlearn=0.5, social_sensitivity_aqlearn=1.5,
        social_learning_boost_aqlearn=2.0, broken_windows_sensitivity=0.4, character_strength_qlearn=0.6)),
}

_S1 = dict(log_games=False, compat_core=True, compat_export=True, timeseries_export=True, end_cycle=20000,
           vision_radius=30, network_cleanup=True,
           partner_window=10 ** 9)
for _space, _wm in (("space", False), ("wellmixed", True)):
    BATCH_EXPERIMENTS["S1_P12_" + _space] = dict(
        repeat=15, until="end_cycle", seed=20261123,
        among={"mutation_rate": [0.0, 0.01], "payoff_preset": ["PD_classic", "weak_PD", "snowdrift"],
               "compat_N": [200, 500]},
        params=dict(_S1, variant_name="S1_P12_" + _space, prediction="P1P2", compat_mix="equal",
                    evolution_on=True, well_mixed=_wm, end_cycle=100000))
    BATCH_EXPERIMENTS["S1_P3_" + _space] = dict(
        repeat=15, until="end_cycle", seed=20261123,
        among={"dunbar_limit": [0, 5, 15, 50, 150], "payoff_preset": ["PD_classic", "weak_PD", "snowdrift"],
               "compat_N": [200, 500]},
        params=dict(_S1, variant_name="S1_P3_" + _space, prediction="P3", compat_mix="tft_alld",
                    evolution_on=False, well_mixed=_wm))


BATCH_EXPERIMENTS["S1_P1_mobility"] = dict(
    repeat=15, until="end_cycle", seed=20261123,
    among={"player_speed": [0.5, 0.1], "mutation_rate": [0.0, 0.01],
           "payoff_preset": ["PD_classic", "weak_PD", "snowdrift"], "compat_N": [200, 500]},
    params=dict(_S1, variant_name="S1_P1_mobility", prediction="P1P2", compat_mix="equal",
                evolution_on=True, well_mixed=False, end_cycle=100000))


BATCH_EXPERIMENTS["S2_pairs"] = dict(
    repeat=15, until="end_cycle", seed=20261123,
    among={"dunbar_limit": [0, 5, 15, 50, 150], "mutation_rate": [0.0, 0.01],
           "payoff_preset": ["PD_classic", "weak_PD", "snowdrift"], "compat_N": [200]},
    params=dict(_S1, variant_name="S2_pairs", prediction="S2", compat_mix="equal", evolution_on=True,
                well_mixed=False, end_cycle=100000, player_speed=0.1))


# plan minimalny (CLAUDE.md): rdzeń z prędkością 0,1, N = 200, 10 powtórzeń
_PM = dict(_S1, player_speed=0.1, compat_N=200)
for _space, _wm in (("space", False), ("wellmixed", True)):
    BATCH_EXPERIMENTS["PM2_P12_" + _space] = dict(
        repeat=10, until="end_cycle", seed=20261123,
        among={"mutation_rate": [0.0, 0.01], "payoff_preset": ["PD_classic", "snowdrift"], "compat_N": [200]},
        params=dict(_PM, variant_name="PM2_P12_" + _space, prediction="P1P2", compat_mix="equal",
                    evolution_on=True, well_mixed=_wm, end_cycle=100000))
    BATCH_EXPERIMENTS["PM2_P3_" + _space] = dict(
        repeat=10, until="end_cycle", seed=20261123,
        among={"dunbar_limit": [0, 5, 15, 50, 150], "payoff_preset": ["PD_classic", "snowdrift"], "compat_N": [200]},
        params=dict(_PM, variant_name="PM2_P3_" + _space, prediction="P3", compat_mix="tft_alld",
                    evolution_on=False, well_mixed=_wm, end_cycle=20000))
BATCH_EXPERIMENTS["PM3_P1_network"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"network_variant": ["baseline", "fragmented", "connected"], "compat_N": [200]},
    params=dict(_PM, variant_name="PM3_P1_network", prediction="P1P2", compat_mix="equal", evolution_on=True,
                mutation_rate=0.01, payoff_preset="PD_classic", well_mixed=False, end_cycle=100000))
BATCH_EXPERIMENTS["PM3_P3_network"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"dunbar_limit": [0, 5, 15, 50, 150], "network_variant": ["baseline", "fragmented", "connected"],
           "compat_N": [200]},
    params=dict(_PM, variant_name="PM3_P3_network", prediction="P3", compat_mix="tft_alld", evolution_on=False,
                payoff_preset="PD_classic", well_mixed=False, end_cycle=20000))
BATCH_EXPERIMENTS["PM4_heatmap"] = dict(
    repeat=1, until="end_cycle", seed=20261123,
    among={"network_variant": ["baseline", "fragmented", "connected"], "compat_N": [200]},
    params=dict(_PM, variant_name="PM4_heatmap", prediction="heatmap", compat_mix="equal", evolution_on=True,
                mutation_rate=0.01, payoff_preset="PD_classic", well_mixed=False, end_cycle=20000,
                encounter_export=True, timeseries_export=False))


# P3 i heatmapa przy prędkości 2 (przy 0,1 agent ma ok. 5 różnych partnerów - limit Dunbara nie działa)
for _name in ("PM2_P3_space", "PM3_P3_network", "PM4_heatmap"):
    _spec = BATCH_EXPERIMENTS[_name]
    BATCH_EXPERIMENTS[_name + "_speed2"] = dict(_spec, params=dict(_spec["params"], player_speed=2.0,
                                                                  variant_name=_name + "_speed2"))


# Moduł 3 / P4 (well_mixed, ALLC/ALLD, gra dawcy b = 1): kalibracja z doborem wg strategii (r̂ = α z konstrukcji)
# i właściwy test z rodzinami (r̂ zmierzone); ewoluują tylko ALLC i ALLD
_P4 = dict(_PM, prediction="P4", compat_mix="allc_alld", evolution_on=True, well_mixed=True, kin_on=True,
           payoff_mode="donation", b=1.0, pair_cooldown=0, kin_strategy_correlation=1.0, family_size=10,
           family_r=0.5, mutation_rate=0.01, evolvable_characters=["ALLC", "ALLD"], end_cycle=10000,
           timeseries_export=True)
_ALPHAS = [round(0.1 * i, 1) for i in range(10)]
BATCH_EXPERIMENTS["PM5_P4_strategy"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"kin_matching_prob": _ALPHAS, "c": [0.3, 0.5], "compat_N": [200]},
    params=dict(_P4, variant_name="PM5_P4_strategy", kin_matching_mode="strategy", fitness_mode="own"))
BATCH_EXPERIMENTS["PM5_P4_family"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"kin_matching_prob": _ALPHAS, "c": [0.3, 0.5], "fitness_mode": ["own", "inclusive"], "compat_N": [200]},
    params=dict(_P4, variant_name="PM5_P4_family", kin_matching_mode="family"))


# para P1+P3 na wariantach sieci (bonus 7): ewolucja z mutacją + limit Dunbara, PD; prędkość 0,1 (P1)
# i 2 (P3 - przy 0,1 agent ma ok. 5 różnych partnerów, limit nie działa)
BATCH_EXPERIMENTS["PM7_P1P3_network"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"dunbar_limit": [0, 5, 15, 50, 150], "network_variant": ["baseline", "fragmented", "connected"],
           "player_speed": [0.1, 2.0], "compat_N": [200]},
    params=dict(_PM, variant_name="PM7_P1P3_network", prediction="S2", compat_mix="equal", evolution_on=True,
                mutation_rate=0.01, payoff_preset="PD_classic", well_mixed=False, end_cycle=100000))


# pary z P2 na wariantach sieci: bez mutacji (część P2 "ALLC wymiera"), limit Dunbara, PD
BATCH_EXPERIMENTS["PM8_P2_network"] = dict(
    repeat=10, until="end_cycle", seed=20261123,
    among={"dunbar_limit": [0, 5, 15], "network_variant": ["baseline", "fragmented", "connected"],
           "player_speed": [0.1, 2.0], "compat_N": [200]},
    params=dict(_PM, variant_name="PM8_P2_network", prediction="S2", compat_mix="equal", evolution_on=True,
                mutation_rate=0.0, payoff_preset="PD_classic", well_mixed=False, end_cycle=100000))


# pełny przegląd (bonus 8): N = 500, trzy macierze, sieci x prędkość x limit x mutacja, 15 powtórzeń
# (bez szeregów czasowych - rozmiar pliku)
BATCH_EXPERIMENTS["PM9_full_N500"] = dict(
    repeat=15, until="end_cycle", seed=20261123,
    among={"payoff_preset": ["PD_classic", "weak_PD", "snowdrift"], "mutation_rate": [0.0, 0.01],
           "dunbar_limit": [0, 5, 15], "network_variant": ["baseline", "fragmented", "connected"],
           "player_speed": [0.1, 2.0], "compat_N": [500]},
    params=dict(_PM, variant_name="PM9_full_N500", prediction="S2", compat_mix="equal", evolution_on=True,
                well_mixed=False, end_cycle=100000, compat_N=500, timeseries_export=False))


# Moduł 4 (pilotaż): strefy odpoczynku przy wysokiej mobilności (prędkość 2 - mało gier na partnera bez stref);
# PM10_rest_off to ta sama konfiguracja bez modułu (te same seedy - porównanie w parach)
_REST = dict(_PM, prediction="P1P2", compat_mix="equal", evolution_on=True, mutation_rate=0.01, well_mixed=False,
             end_cycle=100000, player_speed=2.0, timeseries_export=False,
             synthetic_grid=32)   # park dla N = 200 jak w stage1.py (park_grid_for(200)); bez tego 10 x 10
BATCH_EXPERIMENTS["PM10_rest_off"] = dict(
    repeat=3, until="end_cycle", seed=20261123,
    among={"payoff_preset": ["PD_classic", "snowdrift"], "compat_N": [200]},
    params=dict(_REST, variant_name="PM10_rest_off", rest_on=False))
BATCH_EXPERIMENTS["PM10_rest_on"] = dict(
    repeat=3, until="end_cycle", seed=20261123,
    among={"payoff_preset": ["PD_classic", "snowdrift"], "rest_zone_placement": ["dispersed", "central", "peripheral"],
           "rest_zone_count": [5, 10, 20], "compat_N": [200]},
    params=dict(_REST, variant_name="PM10_rest_on", rest_on=True))

# eksperyment właściwy po kalibracji (rest_recovery 0,005); macierz przez --set payoff_preset=...
BATCH_EXPERIMENTS["PM11_rest_off"] = dict(
    repeat=10, until="end_cycle", seed=20261123, among={"compat_N": [200]},
    params=dict(_REST, variant_name="PM11_rest_off", rest_on=False))
BATCH_EXPERIMENTS["PM11_rest_on"] = dict(
    repeat=5, until="end_cycle", seed=20261123,
    among={"rest_zone_placement": ["dispersed", "central", "peripheral"], "rest_zone_count": [5, 10, 20],
           "compat_N": [200]},
    params=dict(_REST, variant_name="PM11_rest_on", rest_on=True))


def park_grid_for(n_agents):
    """Syntetyczny park skalowany z populacją: ta sama gęstość co 20 agentów na siatce 10x10."""
    return max(10, int(round(10 * math.sqrt(n_agents / 20.0))))


class BatchRun:
    """Batch krok po kroku (żeby przeglądarka mogła pokazywać postęp)."""

    def __init__(self, name, repeat=None, end_cycle=None, geojson=None, network=None, seed=None, overrides=None):
        spec = BATCH_EXPERIMENTS[name]
        for k in (overrides or {}):
            if k not in DEFAULTS:
                raise KeyError("Nieznany parametr: " + k)
        self.name = name
        self.repeat = repeat if repeat is not None else spec["repeat"]
        base = dict(spec["params"])
        if end_cycle is not None:
            base[spec["until"]] = end_cycle
            base["end_cycle"] = end_cycle if spec["until"] == "end_cycle" else base.get("end_cycle", DEFAULTS["end_cycle"])
        among = spec.get("among", {})
        combos = [dict(zip(among.keys(), vals)) for vals in itertools.product(*among.values())] or [{}]
        exp_seed = seed if seed is not None else spec.get("seed")
        seeder = random.Random(exp_seed) if exp_seed is not None else random.Random()
        seeds = [seeder.randrange(2 ** 31) for _ in range(self.repeat)]   # keep_seed: te same dla kombinacji
        base.update(overrides or {})
        self.network = network or (PathNetwork.from_geojson(
            geojson, drop_loops=base.get("network_cleanup", False),
            crs=base.get("geojson_crs", DEFAULTS["geojson_crs"])) if geojson else None)
        self._networks = {}
        # parametry z --set wygrywają także z kombinacjami among
        self.jobs = [(dict(dict(base, **c), **(overrides or {})), s) for c in combos for s in seeds]
        self.until_key = spec["until"]
        self.ablation_rows, self.fingerprint_rows, self.perf_rows, self.timeseries_rows = [], [], [], []
        self.compat_rows, self.encounter_rows, self.family_rows, self.profile_rows = [], [], [], []
        self.bench_rows = []
        self.thermal_rows = []
        self.group_rows = []
        self.sex_rows = []
        self.visit_rows = []
        self.visit_social_rows = []
        self.env_rows = []
        self.shade_rows = []
        self.pr_rows = []
        self.person_rows = []
        self.done = 0
        self.current = None

    @property
    def total(self):
        return len(self.jobs)

    def advance(self, max_cycles=2000):
        """Wykonuje do max_cycles kroków; zwraca True, gdy cały batch skończony."""
        budget = max_cycles
        while budget > 0 and self.done < len(self.jobs):
            if self.current is None:
                params, s = self.jobs[self.done]
                net = self.network
                if net is None:
                    key = (params.get("synthetic_grid", DEFAULTS["synthetic_grid"]),
                           params.get("synthetic_spacing", DEFAULTS["synthetic_spacing"]))
                    if key not in self._networks:
                        self._networks[key] = PathNetwork.synthetic(n=key[0], spacing=key[1])
                    net = self._networks[key]
                self.current = Model(Params(**params), seed=s, network=net)
            m = self.current
            limit = getattr(m.p, self.until_key)
            while budget > 0 and not (m.cycle > limit):   # until: cycle > ...
                m.step()
                budget -= 1
            if m.cycle > limit:
                self.ablation_rows += m.ablation_rows
                self.fingerprint_rows += m.fingerprint_rows
                self.perf_rows += m.perf_rows
                self.timeseries_rows += m.timeseries_rows
                self.compat_rows += m.compat_rows
                self.encounter_rows += m.encounter_rows
                self.family_rows += m.family_rows
                self.profile_rows += m.profile_rows
                self.bench_rows += m.bench_rows
                self.thermal_rows += m.thermal_rows
                self.group_rows += m.group_rows
                self.sex_rows += m.sex_rows
                self.visit_rows += m.visit_rows
                self.visit_social_rows += m.visit_social_rows
                self.env_rows += m.env_rows
                self.shade_rows += m.shade_rows
                self.pr_rows += m.pr_rows
                self.person_rows += m.person_rows
                self.done += 1
                self.current = None
        return self.done >= len(self.jobs)

    def progress(self):
        cur = self.current.cycle if self.current else 0
        limit = self.jobs[min(self.done, len(self.jobs) - 1)][0].get(self.until_key, DEFAULTS[self.until_key])
        return json.dumps({"done": self.done, "total": len(self.jobs), "cycle": cur, "limit": limit})


# plik CSV -> atrybut z wierszami (BatchRun i Model)
BATCH_OUTPUTS = [("ablation_results.csv", "ablation_rows"), ("regression_fingerprint.csv", "fingerprint_rows"),
                 ("perf.csv", "perf_rows"), ("character_timeseries.csv", "timeseries_rows"),
                 ("compat_results.csv", "compat_rows"), ("encounter_cells.csv", "encounter_rows"),
                 ("family_timeseries.csv", "family_rows"), ("profiles_results.csv", "profile_rows"),
                 ("bench_results.csv", "bench_rows"), ("thermal_results.csv", "thermal_rows"),
                 ("groups_results.csv", "group_rows"), ("sex_results.csv", "sex_rows"),
                 ("visit_results.csv", "visit_rows"), ("env_results.csv", "env_rows"),
                 ("visit_social_results.csv", "visit_social_rows"), ("pr_results.csv", "pr_rows"),
                 ("shade_results.csv", "shade_rows"), ("person_cells.csv", "person_rows")]


def batch_outputs(b):
    """Niepuste zestawy wierszy batcha: [(nazwa_pliku, wiersze)]."""
    return [(name, getattr(b, attr)) for name, attr in BATCH_OUTPUTS if getattr(b, attr)]


def run_batch(name, **kw):
    b = BatchRun(name, **kw)
    while not b.advance(10 ** 9):
        pass
    return b


# --- U10: równoległy batch (tylko CLI; w Pyodide nie ma procesów) ----------------
_WORKER_NETWORKS = {}


def _batch_worker(job):
    """Jeden przebieg batcha w procesie roboczym; funkcja na poziomie modułu (pickle)."""
    params, seed, geojson, until_key = job
    if geojson:
        key = ("geojson", params.get("network_cleanup", False), params.get("geojson_crs", "auto"))
        if key not in _WORKER_NETWORKS:
            _WORKER_NETWORKS[key] = PathNetwork.from_geojson(geojson, drop_loops=key[1], crs=key[2])
    else:
        key = (params.get("synthetic_grid", DEFAULTS["synthetic_grid"]),
               params.get("synthetic_spacing", DEFAULTS["synthetic_spacing"]))
        if key not in _WORKER_NETWORKS:
            _WORKER_NETWORKS[key] = PathNetwork.synthetic(n=key[0], spacing=key[1])
    m = Model(Params(**params), seed=seed, network=_WORKER_NETWORKS[key])
    limit = getattr(m.p, until_key)
    while not (m.cycle > limit):
        m.step()
    return {attr: getattr(m, attr) for _, attr in BATCH_OUTPUTS}


def run_batch_parallel(name, workers=None, geojson=None, **kw):
    """Te same joby i seedy co BatchRun, przebiegi w osobnych procesach; wiersze w kolejności jobów
    (ex.map ją zachowuje), więc wynik identyczny z run_batch."""
    from concurrent.futures import ProcessPoolExecutor   # import tutaj: Pyodide nie ma procesów
    b = BatchRun(name, geojson=geojson, **kw)
    jobs = [(p, s, geojson, b.until_key) for p, s in b.jobs]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_batch_worker, jobs):
            for _, attr in BATCH_OUTPUTS:
                getattr(b, attr).extend(res[attr])
            b.done += 1
    return b


# ---------------------------------------------------------------------------
# testy (odpowiedniki experiment ... type: test z PD.gaml)
# ---------------------------------------------------------------------------

def _test_model(**overrides):
    # jak test experiment w GAMA: global.init bez agentów (wszystkie nb_* = 0)
    # U8: stały seed wyprowadzony z nazwy testu - testy statystyczne są powtarzalne
    name = sys._getframe(1).f_code.co_name
    return Model(Params(**overrides), seed=zlib.crc32(name.encode("utf-8")))


def _game(m, a, b, key):
    return m.create_game(a, b, key)


def t_disorder_decay():
    m = _test_model()
    c = m.cells[0]
    c.disorder = 1.0
    for _ in range(10):
        c.apply_decay(m)
    assert abs(c.disorder - m.p.disorder_decay ** 10) < 0.001


def t_disorder_bump_asymmetry():
    m = _test_model()
    assert m.disorder_bump_for("D", "D") == m.p.disorder_bump_dd
    assert m.disorder_bump_for("D", "C") == m.p.disorder_bump_d
    assert m.disorder_bump_for("C", "D") == m.p.disorder_bump_d
    assert m.disorder_bump_for("C", "C") == 0.0
    assert m.disorder_bump_for("D", "D") > m.disorder_bump_for("D", "C")


def t_broken_windows_affects_classic():
    m = _test_model(broken_windows_sensitivity=0.5)
    p = m.create_player("ALLC")
    here = m.cell_at(p.location)
    here.disorder = 0.0
    low = sum(p.strategy(p) == "D" for _ in range(1000))
    here.disorder = 1.0
    high = sum(p.strategy(p) == "D" for _ in range(1000))
    assert low == 0
    assert high > 400


def t_reputation_state_dimension():
    m = _test_model(generalization_threshold=3)
    p, opp = m.create_player(), m.create_player()
    p.setup_lists()
    here = m.cell_at(p.location)
    assert "SAFE" in p.get_state(opp)
    p.register_betrayal(here)
    assert "SAFE" in p.get_state(opp)
    p.register_betrayal(here)
    assert "SAFE" in p.get_state(opp)
    p.register_betrayal(here)
    assert "RISKY" in p.get_state(opp)


def t_anchor_decay():
    m = _test_model(broken_windows_sensitivity=0.0, anchor_decay_rate=0.15)
    p = m.create_player("QLEARN", character_strength=0.8)
    opp = m.create_player("QLEARN", character_strength=0.8)
    p.setup_lists()
    s0 = p.effective_anchor_strength(opp)
    assert abs(s0 - 0.8) < 0.001
    p.lists_per_other[opp] += ["C"] * 5
    s5 = p.effective_anchor_strength(opp)
    assert abs(s5 - 0.8 * math.exp(-0.15 * 5)) < 0.001
    assert s5 < s0


def t_anchor_erosion_by_disorder():
    m = _test_model(anchor_decay_rate=0.0)
    p = m.create_player("QLEARN", character_strength=0.8)
    opp = m.create_player("QLEARN", character_strength=0.8)
    p.setup_lists()
    m.p.broken_windows_sensitivity = 2.0
    m.cell_at(p.location).disorder = 1.0
    assert p.effective_anchor_strength(opp) == 0.0


def t_pending_action_sync():
    m = _test_model(anchor_decay_rate=0.0, broken_windows_sensitivity=0.0)
    kw = dict(base_character="ALLD", character_strength=1.0, epsilon=0.0)
    p, opp = m.create_player("QLEARN", **kw), m.create_player("QLEARN", **kw)
    p.setup_lists()
    played = p.QLEARN(opp)
    assert played == "D"
    assert p.pending_action[opp] == played


def t_pending_action_sync_broken_windows():
    m = _test_model()
    kw = dict(character_strength=0.0, epsilon=0.0, initial_cooperation_bias=1.0)
    p, opp = m.create_player("QLEARN", **kw), m.create_player("QLEARN", **kw)
    p.setup_lists()
    m.p.broken_windows_sensitivity = 1.0
    m.cell_at(p.location).disorder = 1.0
    for _ in range(200):
        played = p.strategy(opp)
        assert p.pending_action[opp] == played


def t_anchor_not_applied_to_classic():
    m = _test_model(character_strength_qlearn=0.9)
    classic, learner = m.create_player("TFT"), m.create_player("QLEARN")
    classic.apply_character_params()
    learner.apply_character_params()
    assert classic.character_strength == 0.0
    assert learner.character_strength == 0.9


def t_disorder_persists_not_just_noise():
    m = _test_model()
    hot, cold = m.cells[0], m.cells[49]
    hot.disorder = cold.disorder = 0.0
    for _ in range(20):
        hot.disorder += m.p.disorder_bump_dd
        hot.apply_decay(m)
        cold.apply_decay(m)
    assert hot.disorder > cold.disorder
    assert hot.disorder > 0.3


def t_reputation_creates_self_fulfilling_bias():
    m = _test_model(generalization_threshold=3, broken_windows_sensitivity=0.0)
    kw = dict(epsilon=0.0, character_strength=0.0, env_influence=0.0)
    p, opp = m.create_player("QLEARN", **kw), m.create_player("QLEARN", **kw)
    p.setup_lists()
    here = m.cell_at(p.location)
    p.lists_per_other[opp] += ["C"] * 10
    p.my_moves_per_other[opp] += ["C"] * 10
    p.q_c_per_other[opp]["C|C|SAFE"] = 5.0
    p.q_d_per_other[opp]["C|C|SAFE"] = 1.0
    p.q_c_per_other[opp]["C|C|RISKY"] = 0.0
    p.q_d_per_other[opp]["C|C|RISKY"] = 3.0
    assert p.get_state(opp) == "C|C|SAFE"
    assert p.QLEARN(opp) == "C"
    for _ in range(3):
        p.register_betrayal(here)
    assert p.get_state(opp) == "C|C|RISKY"
    assert p.QLEARN(opp) == "D"


def t_new_state_uses_cooperation_bias():
    m = _test_model(broken_windows_sensitivity=0.0)
    kw = dict(epsilon=0.0, character_strength=0.0, initial_cooperation_bias=0.8)
    p, opp = m.create_player("QLEARN", **kw), m.create_player("QLEARN", **kw)
    p.setup_lists()
    played = p.QLEARN(opp)
    p.lists_per_other[opp].append("C")
    p.my_moves_per_other[opp].append(played)
    p.update_q(opp, m.p.payoff_R)
    next_s = p.get_state(opp)
    assert abs(p.q_c_per_other[opp][next_s] - 0.8) < 0.001
    assert abs(p.q_d_per_other[opp][next_s] - 0.2) < 0.001


def t_tie_broken_randomly():
    m = _test_model(broken_windows_sensitivity=0.0)
    kw = dict(epsilon=0.0, character_strength=0.0, initial_cooperation_bias=0.5)
    p, opp = m.create_player("QLEARN", **kw), m.create_player("QLEARN", **kw)
    p.setup_lists()
    c = sum(p.QLEARN(opp) == "C" for _ in range(1000))
    assert 400 < c < 600


def t_anchor_shifts_early_behavior():
    m = _test_model(anchor_decay_rate=0.15, broken_windows_sensitivity=0.0)
    pa = m.create_player("QLEARN", base_character="ALLC", character_strength=0.9, epsilon=0.0,
                         initial_cooperation_bias=0.1)
    pb = m.create_player("QLEARN", base_character="ALLC", character_strength=0.0, epsilon=0.0,
                         initial_cooperation_bias=0.1)
    opp = m.create_player()
    pa.setup_lists()
    pb.setup_lists()
    ca = cb = 0
    for _ in range(100):
        ca += pa.QLEARN(opp) == "C"
        cb += pb.QLEARN(opp) == "C"
    assert ca > cb


def t_payoff_validation():
    m = _test_model()
    P = m.p
    P.game_type = "PD"
    P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S = 9.0, 5.0, 1.0, 0.0
    assert m.payoffs_valid() and m.payoffs_integer()
    P.game_type = "weak_PD"
    assert not m.payoffs_valid()
    P.payoff_T, P.payoff_R, P.payoff_P, P.payoff_S = 1.6, 1.0, 0.0, 0.0
    assert m.payoffs_valid() and not m.payoffs_integer()
    P.game_type = "snowdrift"
    assert not m.payoffs_valid()
    P.payoff_T, P.payoff_R, P.payoff_S, P.payoff_P = 4.0, 3.0, 2.0, 0.0
    assert m.payoffs_valid()
    P.game_type = "PD"
    assert not m.payoffs_valid()


def t_classic_start_switch():
    m = _test_model(broken_windows_sensitivity=0.0)
    tft, tf2t, wsls, opp = (m.create_player(c) for c in ("TFT", "TF2T", "WSLS", "ALLC"))
    for pl in m.players:
        pl.setup_lists()
    m.p.classic_start_cooperate = True
    d_on = sum(pl.strategy(opp) == "D" for _ in range(100) for pl in (tft, tf2t, wsls))
    assert d_on == 0
    m.p.classic_start_cooperate = False
    d_off = sum(pl.strategy(opp) == "D" for _ in range(100) for pl in (tft, tf2t, wsls))
    assert 100 < d_off < 200


def t_lazy_partner_init():
    m = _test_model(log_games=False, unlimited_games=True)
    a, b = m.create_player("TFT"), m.create_player("TFT")
    assert b not in a.lists_per_other
    _game(m, a, b, "t")
    assert len(a.lists_per_other[b]) == 1 and len(b.lists_per_other[a]) == 1
    assert a.known_others == [b]


def t_forget_clears_all_maps():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0, dunbar_limit=0)
    a, b = m.create_player("QLEARN"), m.create_player("QLEARN")
    a.setup_lists()
    _game(m, a, b, "t")
    maps = lambda pl: (pl.lists_per_other, pl.my_moves_per_other, pl.q_c_per_other, pl.q_d_per_other,
                       pl.pending_state, pl.pending_action, pl.social_feedback)
    assert all(b in mp for mp in maps(a)) and b in a.known_others
    a.forget_partner(b)
    assert all(b not in mp for mp in maps(a)) and b not in a.known_others
    assert a.nb_forgotten == 1
    assert a in b.lists_per_other and a in b.known_others


def t_lru_keeps_most_recent():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0, dunbar_limit=2)
    a, b, c, d = (m.create_player("ALLC") for _ in range(4))
    _game(m, a, b, "ab1")
    _game(m, a, c, "ac1")
    assert a.known_others == [b, c]
    _game(m, a, b, "ab2")
    assert a.known_others == [c, b]
    _game(m, a, d, "ad1")
    assert a.known_others == [b, d]
    assert c not in a.lists_per_other and b in a.lists_per_other
    assert len(a.lists_per_other[b]) == 2
    m.p.dunbar_limit = 1
    _game(m, a, c, "ac2")
    assert a.known_others == [c]


def t_anchor_full_after_forget():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0, anchor_decay_rate=0.15)
    a = m.create_player("QLEARN", character_strength=0.8)
    b = m.create_player("QLEARN", character_strength=0.8)
    for i in range(1, 6):
        _game(m, a, b, "ab%d" % i)
    assert a.effective_anchor_strength(b) < 0.8
    a.forget_partner(b)
    a.ensure_partner(b)
    assert abs(a.effective_anchor_strength(b) - 0.8) < 0.001


def t_pending_action_sync_with_dunbar():
    m = _test_model(log_games=False, unlimited_games=True, dunbar_limit=1, broken_windows_sensitivity=1.0)
    a = m.create_player("QLEARN", epsilon=0.0, initial_cooperation_bias=1.0)
    opps = [m.create_player("ALLC"), m.create_player("ALLC")]
    for c in m.cells:
        c.disorder = 0.5
    for i in range(1, 51):
        opp = opps[i % 2]
        _game(m, a, opp, "g%d" % i)
        assert a.pending_action[opp] == a.my_moves_per_other[opp][-1]
        assert len(a.known_others) == 1
    assert a.nb_forgotten == 49


def t_disorder_clamp():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0)
    a, b = m.create_player("ALLD"), m.create_player("ALLD")
    cell_a = m.cell_at(a.location)
    m.p.disorder_clamp = True
    for i in range(20):
        _game(m, a, b, "c%d" % i)
    assert cell_a.disorder == 1.0
    m.p.disorder_clamp = False
    for i in range(20):
        _game(m, a, b, "u%d" % i)
    assert cell_a.disorder > 1.0


def t_exploitation_counter():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0)
    c, d1, d2 = m.create_player("ALLC"), m.create_player("ALLD"), m.create_player("ALLD")
    _game(m, c, d1, "cd")
    assert m.nb_exploitations == 1
    _game(m, d1, d2, "dd")
    assert m.nb_exploitations == 1
    assert abs(m.exploitation_rate() - 0.5) < 1e-9


def t_fermi_rule():
    m = _test_model(fermi_k=0.5, mutation_rate=0.0)
    me = m.create_player("ALLC", window_payoff=0.0, window_games=10)
    rich = m.create_player("ALLD", window_payoff=90.0, window_games=10)
    equal = m.create_player("TFT", window_payoff=0.0, window_games=10)
    adopt_rich = sum(me.evolution_choice(rich) == "ALLD" for _ in range(1000))
    adopt_equal = sum(me.evolution_choice(equal) == "TFT" for _ in range(1000))
    assert adopt_rich > 990
    assert 430 < adopt_equal < 570
    assert abs(m.fermi_probability(3.0, 3.0) - 0.5) < 1e-9


def t_no_imitation_undefined_or_not_evolvable():
    m = _test_model(mutation_rate=0.0)
    idle = m.create_player("ALLC", window_games=0)
    rich = m.create_player("ALLD", window_payoff=90.0, window_games=10)
    learner = m.create_player("QLEARN", window_payoff=90.0, window_games=10)
    me = m.create_player("ALLC", window_games=10)
    for _ in range(200):
        assert idle.evolution_choice(rich) == "ALLC"
        assert me.evolution_choice(learner) == "ALLC"


def t_mutation_only_evolvable():
    m = _test_model(mutation_rate=1.0, evolvable_characters=["ALLC", "ALLD"])
    me = m.create_player("ALLC")
    assert all(me.evolution_choice(None) in ("ALLC", "ALLD") for _ in range(500))


def t_grim_since_takeover():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0)
    p, opp = m.create_player("TFT"), m.create_player("ALLD")
    _game(m, p, opp, "g1")
    assert "D" in p.lists_per_other[opp]
    p.change_character("GRIM")
    assert p.character == "GRIM" and len(p.lists_per_other[opp]) == 1
    assert p.GRIM(opp) == "C"
    _game(m, p, opp, "g2")
    assert p.GRIM(opp) == "D"


def t_evolution_step():
    m = _test_model(evolution_on=True, well_mixed=True, fermi_k=0.01, mutation_rate=0.0)
    for _ in range(5):
        m.create_player("ALLC", window_payoff=0.0, window_games=10)
    for _ in range(5):
        m.create_player("ALLD", window_payoff=90.0, window_games=10)
    learner = m.create_player("QLEARN", window_games=10)
    m.evolution_step()
    assert learner.character == "QLEARN"
    assert all(p.window_games == 0 for p in m.players)
    assert sum(p.character == "ALLD" for p in m.players) >= 5


def t_update_imitate_best():
    # G1: najlepszy sąsiad przejmowany deterministycznie; gorszy lub równy - nie
    m = _test_model(evolution_on=True, well_mixed=True, mutation_rate=0.0, update_rule="imitate_best")
    me = m.create_player("ALLC", window_payoff=30.0, window_games=10)
    m.create_player("TFT", window_payoff=40.0, window_games=10)
    m.create_player("ALLD", window_payoff=50.0, window_games=10)
    m.create_player("QLEARN", window_payoff=90.0, window_games=10)   # nie podlega ewolucji - pomijany
    assert all(me.update_choice() == "ALLD" for _ in range(50))
    top = m.create_player("GRIM", window_payoff=95.0, window_games=10)
    assert top.update_choice() == "GRIM"


def t_update_async_sees_changes():
    # G1: async - zmiana widoczna od razu; sync - decyzje na starych charakterach
    for timing in ("sync", "async"):
        m = _test_model(evolution_on=True, well_mixed=True, mutation_rate=0.0, update_rule="imitate_best",
                        update_timing=timing)
        for _ in range(5):
            m.create_player("ALLC", window_payoff=0.0, window_games=10)
        m.create_player("ALLD", window_payoff=90.0, window_games=10)
        m.evolution_step()
        assert sum(p.character == "ALLD" for p in m.players) == 6
        assert all(p.window_games == 0 for p in m.players)


def t_update_params_validated():
    for bad in (dict(update_rule="moran"), dict(update_timing="random")):
        try:
            _test_model(**bad)
        except ModelError:
            continue
        raise AssertionError(bad)


def t_well_mixed_pairing():
    m = _test_model(well_mixed=True, unlimited_games=True, log_games=False, vision_radius=1)
    a = m.create_player("ALLC", _loc=(0.0, 0.0))
    m.create_player("ALLC", _loc=(m.width, m.height))
    a.reflex_do_you_wanna_play()
    assert a.nb_games == 1


def t_pending_action_sync_all_modules():
    m = _test_model(log_games=False, unlimited_games=True, dunbar_limit=2, evolution_on=True,
                    mutation_rate=0.3, well_mixed=True, broken_windows_sensitivity=1.0)
    a = m.create_player("QLEARN", epsilon=0.0, initial_cooperation_bias=1.0)
    opps = [m.create_player("ALLC") for _ in range(3)]
    for c in m.cells:
        c.disorder = 0.5
    for i in range(1, 61):
        opp = opps[i % 3]
        _game(m, a, opp, "g%d" % i)
        assert a.pending_action[opp] == a.my_moves_per_other[opp][-1]
        if i % 10 == 0:
            m.evolution_step()
    assert a.character == "QLEARN"


def t_compat_core_disables_noncore():
    m = _test_model(nb_QLEARN=5, nb_AQLEARN=5, movement_sensitivity=2.0, env_influence_qlearn=0.5,
                    social_sensitivity_aqlearn=1.5, social_learning_boost_aqlearn=2.0,
                    broken_windows_sensitivity=0.4, character_strength_qlearn=0.6, unlimited_games=False,
                    log_games=False)
    assert len(m.core_violations()) == 7
    m.p.compat_N, m.p.compat_mix = 200, "equal"
    m.apply_compat_core()
    assert m.p.nb_QLEARN == 0 and m.p.broken_windows_sensitivity == 0.0
    assert sum(getattr(m.p, "nb_" + c) for c in CLASSIC) == 200 and m.p.classic_start_cooperate
    # pełny model z compat_core: nawet przy "zabrudzonych" parametrach powstaje czysty rdzeń
    full = Model(Params(compat_core=True, compat_N=70, nb_QLEARN=5, movement_sensitivity=2.0,
                        broken_windows_sensitivity=0.4, character_strength_qlearn=0.6, log_games=False), seed=1)
    assert full.core_violations() == []
    assert len(full.players) == 70 and all(p.character in CLASSIC for p in full.players)
    m.p.compat_mix = "tft_alld"
    m.apply_compat_core()
    assert m.p.nb_ALLD == 40 and m.p.nb_TFT == 160
    assert sum(getattr(m.p, "nb_" + c) for c in ("ALLC", "FTFT", "TF2T", "GRIM", "WSLS")) == 0


def t_payoff_presets():
    for pr in PAYOFF_PRESETS:
        m = _test_model(payoff_preset=pr, unlimited_games=True)
        assert m.payoffs_valid()


def t_stability_detection():
    # agenci rozproszeni w ogromnym świecie, bez gier: udziały stałe -> trend 0, stabilizacja
    m = Model(Params(compat_core=True, compat_N=14, compat_export=True, vision_radius=0, real_env=False,
                     world_size=100000, warmup=100,
                     stab_window=200, stab_k=3, end_cycle=2000, log_games=False), seed=3)
    m.run(2001)
    assert m.nb_game == 0
    row = m.compat_rows[0]
    assert len(row) == len(COMPAT_HEADER) and row[COMPAT_HEADER.index("stabilized")] is True
    assert row[COMPAT_HEADER.index("alld_trend_10k")] == 0.0


def t_trend_criterion():
    # sztuczny szereg: ALLD rośnie liniowo o 0,05 na 10 000 cykli -> trend 0,05, brak stabilizacji
    m = _test_model(end_cycle=20000)
    for t in range(10100, 20001, 100):
        y = 0.3 + 0.05 * (t / 10000.0)
        m.tr = [m.tr[0] + 1, m.tr[1] + t, m.tr[2] + y, m.tr[3] + t * t, m.tr[4] + t * y]
    assert abs(m.alld_trend_10k() - 0.05) < 1e-6
    assert not abs(m.alld_trend_10k()) < m.p.stab_trend_eps


def t_network_variants():
    base = PathNetwork.synthetic(n=12)
    c0, n0, e0 = base.components(), len([v for v in base.adj if base.adj[v]]), len(PathNetwork._edges(base.adj))
    frag = base.variant("fragmented", random.Random(7), fraction=0.2)
    assert frag.components() == c0
    assert frag.edges_removed == e0 - len(PathNetwork._edges(frag.adj)) > 0
    assert len([v for v in frag.adj if frag.adj[v]]) == n0          # żaden węzeł nie znika
    assert len(PathNetwork._edges(frag.adj)) < e0
    conn = base.variant("connected", random.Random(7), count=10, max_length=100.0)
    assert len(PathNetwork._edges(conn.adj)) == e0 + 10
    assert conn.components() <= c0
    # ten sam seed -> ta sama sieć; inny seed -> zwykle inna
    again = base.variant("fragmented", random.Random(7), fraction=0.2)
    assert PathNetwork._edges(again.adj) == PathNetwork._edges(frag.adj)
    assert base.variant("baseline", random.Random(1)) is base
    # sieć-drzewo (ścieżka): nie ma czego usunąć bez rozcięcia -> 0 usuniętych mimo fraction 0.5
    tree = PathNetwork([[(i, 0.0), (i + 1.0, 0.0)] for i in range(10)], 10, 1, "t")
    assert tree.variant("fragmented", random.Random(1), fraction=0.5).edges_removed == 0


def t_network_stats_known_graph():
    # ścieżka 4 węzłów: a-b-c-d; średnia najkrótsza ścieżka = (1+2+3+1+1+2+2+1+1+3+2+1)/12 = 20/12
    net = PathNetwork([[(0, 0), (1, 0)], [(1, 0), (2, 0)], [(2, 0), (3, 0)]], 3, 1, "test")
    st = net.stats(100)
    assert st["net_nodes"] == 4 and st["net_edges"] == 3
    assert abs(st["net_avg_path"] - 20 / 12) < 1e-9
    assert abs(st["net_mean_degree"] - 1.5) < 1e-9
    # betweenness środkowych węzłów: 2 pary przez każdy, norm = 3 -> 2/3
    assert abs(st["net_betw_max"] - 2 / 3) < 1e-9


def t_encounter_metric():
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0, dunbar_limit=1)
    a, b, c = (m.create_player("ALLC") for _ in range(3))
    _game(m, a, b, "g1")      # nowy
    _game(m, a, b, "g2")      # pamiętany i znany
    _game(m, a, c, "g3")      # nowy; b zapomniany
    _game(m, a, b, "g4")      # niepamiętany, ale znany
    assert (a.enc_games, a.enc_rep_rem, a.enc_rep_ever) == (4, 1, 2)
    assert len(a.enc_partners) == 2 and a.met_count[b] == 3
    cell = m.cell_at(a.location)
    assert cell.enc_games >= 4
    m._reflex_close_encounter_window()
    # a: pamiętany 1/4, znany 2/4; b (gry g1, g2, g4; pamięta a cały czas): 2/3 i 2/3; c: 0/1 i 0/1
    assert abs(m.enc_share_remembered - (1 / 4 + 2 / 3 + 0) / 3) < 1e-9
    assert abs(m.enc_share_ever - (2 / 4 + 2 / 3 + 0) / 3) < 1e-9
    assert abs(m.enc_distinct - (2 + 1 + 1) / 3) < 1e-9
    assert a.enc_games == 0 and cell.last_share_rem >= 0


def t_hooks_preserve_behaviour():
    m = _test_model()
    me = m.create_player("ALLC", window_payoff=12.0, window_games=4)
    other = m.create_player("ALLD")
    assert me.compute_pi() == 3.0 and other.compute_pi() == 0.0
    me.init_beliefs_for(other)
    assert me.lists_per_other[other] == [] and me.q_c_per_other[other] == {}
    m.p.movement_mode = "schelling"
    try:
        me.choose_direction([0])
        assert False
    except ModelError:
        pass


def t_batch_collects_all_outputs():
    # U1: BatchRun przenosi wszystkie wiersze, łącznie z encounter_rows (PM4_heatmap)
    b = run_batch("PM4_heatmap", repeat=1, end_cycle=300)
    names = [n for n, _ in batch_outputs(b)]
    assert "compat_results.csv" in names and "encounter_cells.csv" in names
    assert len(b.compat_rows) == 3 and b.encounter_rows
    assert all(len(r) == len(CSV_HEADERS["encounter_cells.csv"]) for r in b.encounter_rows)


def t_person_cells_count_only():
    # licznik osób: suma = obecni w obejściach, przebieg bez zmian względem wyłączonego
    base = dict(real_env=True, nb_TFT=30, nb_ALLD=30, unlimited_games=True, group_on=True, child_share=0.5, rest_on=True, warmup=100, person_every=10,
                end_cycle=400, compat_export=True)
    off, on = (Model(dict(base, person_export=v), seed=3).run(401) for v in (False, True))
    assert off.person_rows == [] and off.compat_rows == on.compat_rows
    assert [p.location for p in off.players] == [p.location for p in on.players]
    assert on.children and on.person_samples == 30
    assert sum(r[6] for r in on.person_rows) == 30 * (len(on.players) + len(on.children))
    assert all(len(r) == len(CSV_HEADERS["person_cells.csv"]) and r[6] >= r[7] >= r[8] >= r[9] for r in on.person_rows)


def t_network_cleanup():
    # U2: odcinki głównej sieci + zamknięty pierścień (izolowany wierzchołek) + mała odłączona składowa
    main = [[(x * 20.0, 50.0), (x * 20.0 + 20.0, 50.0)] for x in range(10)]
    ring = [[(100.0, 10.0), (110.0, 10.0), (110.0, 20.0), (100.0, 10.0)]]
    island = [[(10.0, 90.0), (20.0, 90.0)]]
    polys = main + ring + island
    raw = PathNetwork(polys, 200.0, 100.0, "test")
    assert any(not raw.adj[v] for v in raw.adj)                      # pętla -> wierzchołek bez krawędzi
    clean = PathNetwork(polys, 200.0, 100.0, "test", drop_loops=True)
    assert all(clean.adj[v] for v in clean.adj)
    assert len(clean.largest_component()) == 11
    for net, cleanup in ((raw, False), (clean, True)):
        m = Model(Params(nb_TFT=200, network_cleanup=cleanup, log_games=False), seed=5, network=net)
        stuck = [p for p in m.players if not net.adj[p.current_node]]
        on_island = [p for p in m.players if p.current_node not in net.largest_component()]
        if cleanup:
            assert not stuck and not on_island
        else:
            assert stuck and on_island                                  # zachowanie jak w PD.gaml


def t_games_per_partner_unaffected_by_window():
    # U4: przycięcie okna partnerów (partner_window) nie zmienia gier na partnera
    m = _test_model(log_games=False, unlimited_games=True, broken_windows_sensitivity=0.0, partner_window=1)
    a, b, c = (m.create_player("ALLC") for _ in range(3))
    for i in range(4):
        _game(m, a, b, "ab%d" % i)
    _game(m, a, c, "ac")
    m.cycle = 10
    before = m.mean_games_per_partner()
    m.mean_distinct_partners_window()              # przycina last_met_cycle
    assert m.mean_games_per_partner() == before
    assert abs(before - (5 / 2 + 4 / 1 + 1 / 1) / 3) < 1e-9


def t_snowdrift_feedback_warning():
    # U6: ostrzeżenie tylko gdy snowdrift + ruch/uczenie środowiskowe; compat_core je zeruje
    warn = _test_model(payoff_preset="snowdrift", unlimited_games=True, movement_sensitivity=2.0)
    assert any("feedback" in w for w in warn.warnings)
    core = _test_model(payoff_preset="snowdrift", compat_core=True, compat_N=0)
    assert not any("feedback" in w for w in core.warnings)
    pd = _test_model(movement_sensitivity=2.0)
    assert not any("feedback" in w for w in pd.warnings)


def t_geojson_crs():
    # U8: mały lokalny układ metryczny - "auto" bierze go za lon/lat, "projected" zostawia metry
    gj = {"type": "LineString", "coordinates": [[10.0, 20.0], [50.0, 20.0], [50.0, 60.0]]}
    auto = PathNetwork.from_geojson(gj)
    proj = PathNetwork.from_geojson(gj, crs="projected")
    assert abs(proj.width - 40.0) < 1e-9 and abs(proj.height - 40.0) < 1e-9
    assert auto.width > 1000                      # potraktowane jako stopnie -> tysiące km
    try:
        PathNetwork.from_geojson(gj, crs="utm")
        assert False
    except ModelError:
        pass


def t_batch_overrides():
    # U8: --set nadpisuje parametry batcha (także te z among)
    b = BatchRun("A_baseline", repeat=1, end_cycle=5, overrides={"nb_QLEARN": 3, "vision_radius": 55})
    assert all(p["nb_QLEARN"] == 3 and p["vision_radius"] == 55 for p, _ in b.jobs)
    b2 = BatchRun("R0_regression", repeat=1, end_cycle=5, overrides={"unlimited_games": True})
    assert all(p["unlimited_games"] is True for p, _ in b2.jobs)


def t_parallel_batch_matches_sequential():
    # U10: tryb równoległy daje identyczne wiersze w tej samej kolejności (pomijany w przeglądarce)
    if sys.platform == "emscripten":
        return
    # A_baseline nie ma stałego seedu (keep_seed: false, jak w PD.gaml) - seed podany jawnie
    seq = run_batch("A_baseline", repeat=2, end_cycle=200, seed=123)
    par = run_batch_parallel("A_baseline", workers=2, repeat=2, end_cycle=200, seed=123)
    assert seq.ablation_rows and par.ablation_rows == seq.ablation_rows
    seq2 = run_batch("PM4_heatmap", repeat=1, end_cycle=150)
    par2 = run_batch_parallel("PM4_heatmap", workers=2, repeat=1, end_cycle=150)
    for _, attr in BATCH_OUTPUTS:
        assert getattr(par2, attr) == getattr(seq2, attr), attr


def _kin_model(**kw):
    base = dict(compat_core=True, compat_mix="allc_alld", compat_N=200, well_mixed=True, evolution_on=True,
                evolution_interval=10 ** 9, payoff_mode="donation", b=1.0, c=0.3, kin_on=True, family_size=10,
                log_games=False)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def t_kin_off_regression():
    # kin_on = false: parametry modułu 3 nic nie zmieniają (te same losowania, te same wyniki)
    p = dict(nb_TFT=6, nb_ALLD=6, nb_ALLC=6, unlimited_games=True, vision_radius=40, log_games=False,
             evolution_on=True, mutation_rate=0.05, evolution_interval=50)
    a = Model(Params(**p), seed=3).run(400)
    b = Model(Params(**p, family_size=3, family_r=0.9, kin_matching_prob=0.7, kin_imitation_bias=0.5,
                     kin_strategy_correlation=1.0, fitness_mode="inclusive"), seed=3).run(400)
    assert (a.nb_game, a.nb_moves_D, [q.character for q in a.players], [q.score for q in a.players]) == \
           (b.nb_game, b.nb_moves_D, [q.character for q in b.players], [q.score for q in b.players])


def t_donation_matrix():
    m = _kin_model(b=2.0, c=0.5)
    assert (m.p.payoff_T, m.p.payoff_R, m.p.payoff_P, m.p.payoff_S) == (2.0, 1.5, 0.0, -0.5)
    assert any("Gra dawcy" in w for w in m.warnings)
    for b, c in ((1.0, 1.0), (1.0, 1.5), (1.0, 0.0)):
        try:
            _kin_model(b=b, c=c)
            assert False, (b, c)
        except ModelError:
            pass


def t_kin_requires_evolution():
    try:
        _kin_model(evolution_on=False)
        assert False
    except ModelError as e:
        assert "evolution_on" in str(e)


def t_family_id_stable():
    m = _kin_model(kin_strategy_correlation=1.0)
    p = m.players[0]
    fid = p.family_id
    assert fid >= 0 and all(len(f) == 10 for f in m.families)
    p.change_character("ALLD" if p.character == "ALLC" else "ALLC")
    assert p.family_id == fid and p in m.families[fid]


def t_kin_matching_shares():
    # α = 1: każda gra inicjowana z krewnym; α = 0: udział krewnych ≈ (fs - 1) / (N - 1)
    one = _kin_model(kin_matching_prob=1.0).run(300)
    assert one.kin_stats.summary()["kin_share"] > 0.99
    zero = _kin_model(kin_matching_prob=0.0).run(300)
    assert abs(zero.kin_stats.summary()["kin_share"] - 9 / 199) < 0.02


def t_r_hat_matches_alpha():
    # rodziny jednorodne (korelacja 1), ALLC/ALLD, bez zmian strategii, bez blokady rewanżu: r̂ ≈ α
    for alpha in (0.0, 0.3, 0.6, 0.9):
        m = _kin_model(kin_matching_prob=alpha, kin_strategy_correlation=1.0, pair_cooldown=0).run(400)
        r = m.kin_stats.summary()["r_hat_all"]
        assert abs(r - alpha) < 0.03, (alpha, r)


def t_strategy_matching_r_hat():
    # kontrola P4: partner z tą samą strategią z prawdopodobieństwem α -> r̂ ≈ α bez względu na rodziny
    for alpha in (0.3, 0.7):
        m = _kin_model(kin_matching_prob=alpha, kin_matching_mode="strategy", pair_cooldown=0).run(400)
        assert abs(m.kin_stats.summary()["r_hat_all"] - alpha) < 0.03, alpha
    try:
        _kin_model(kin_matching_mode="xyz")
        assert False, "zły kin_matching_mode przepuszczony"
    except ModelError:
        pass


def t_pair_cooldown_suppresses_kin_games():
    # blokada rewanżu (10 cykli) tłumi gry z krewnymi (tylko 9 krewnych) -> r̂ < α; stąd pair_cooldown = 0 w P4
    blocked = _kin_model(kin_matching_prob=0.6, kin_strategy_correlation=1.0).run(300)
    assert blocked.kin_stats.summary()["kin_share"] < 0.5
    assert blocked.kin_stats.summary()["r_hat_all"] < 0.5


def t_r_hat_known_values():
    s = KinStats()
    for x, y in ((1, 1), (1, 0), (0, 0), (0, 0)):          # nachylenie = 0,5
        KinStats._add(s.all, x, y)
    assert abs(KinStats.r_hat(s.all) - 0.5) < 1e-12
    s2 = KinStats()
    for m1, m2 in (("C", "C"), ("D", "D"), ("C", "C"), ("D", "D")):   # pełna korelacja
        s2.record(m1, m2, kin=True)
    assert abs(KinStats.r_hat(s2.all) - 1.0) < 1e-12 and s2.summary()["kin_share"] == 1.0
    assert KinStats.r_hat(KinStats().all) is None


def t_r_hat_within_blocks():
    # blok A: same C, blok B: same D (zmiana składu, brak korelacji w bloku), blok C: nachylenie 0,5
    s = KinStats()
    for block in (((1, 1), (1, 1)), ((0, 0), (0, 0)), ((1, 1), (1, 0), (0, 0), (0, 0))):
        for x, y in block:
            KinStats._add(s.all, x, y)
            KinStats._add(s.blk_all, x, y)
        s.close_block()
    assert abs(KinStats.r_hat(s.all) - 0.75) < 1e-12                      # łącznie: zawyżone
    assert abs(KinStats.r_hat_within(s.blk_all, s.fe_all) - 0.5) < 1e-12  # w blokach: 0,5
    t = KinStats()
    for block in (((1, 1), (1, 1)), ((0, 0), (0, 0))):
        for x, y in block:
            KinStats._add(t.blk_all, x, y)
        t.close_block()
    assert KinStats.r_hat_within(t.blk_all, t.fe_all) is None            # brak zmienności w blokach


def t_inclusive_equals_own_at_r0():
    for variant in ("add", "strip"):
        m = _kin_model(fitness_mode="inclusive", inclusive_variant=variant, family_r=0.0, kin_matching_prob=0.5).run(200)
        for p in m.players[:30]:
            m.p.fitness_mode = "own"
            own = p.compute_pi()
            m.p.fitness_mode = "inclusive"
            assert abs(p.compute_pi() - own) < 1e-12


def t_inclusive_components():
    # gra dawcy b=1, c=0.3: krewny ALLC daje partnerowi +1 (skutek), ALLD daje 0
    m = _kin_model(fitness_mode="inclusive", family_r=0.5)
    fam = next(f for f in m.families if len(f) >= 2)
    a, b = fam[0], fam[1]
    a.character, b.character = "ALLC", "ALLD"
    for p in (a, b):
        p.window_payoff = p.window_games = 0
        p.window_kin_given = p.window_kin_received = 0.0
    _game(m, a, b, "k1")
    assert (a.window_kin_given, a.window_kin_received) == (1.0, 0.0)
    assert (b.window_kin_given, b.window_kin_received) == (0.0, 1.0)
    m.p.inclusive_variant = "add"
    assert abs(a.compute_pi() - (-0.3 + 0.5 * 1.0)) < 1e-12           # add
    assert abs(b.compute_pi() - (1.0 + 0.5 * 0.0)) < 1e-12            # add: otrzymane zostaje w π_own
    m.p.inclusive_variant = "strip"
    assert abs(b.compute_pi() - (1.0 + 0.5 * (0.0 - 1.0))) < 1e-12     # strip


def t_smoke_full_run():
    # nie ma odpowiednika w GAML: przebieg całego modelu na syntetycznej sieci bez błędów
    m = Model(Params(nb_QLEARN=4, nb_AQLEARN=4, nb_TFT=2, nb_ALLC=2, nb_ALLD=2, nb_FTFT=2, nb_TF2T=2,
                     nb_GRIM=2, nb_WSLS=2, vision_radius=40, social_sensitivity_aqlearn=1.5,
                     social_learning_boost_aqlearn=2.0, broken_windows_sensitivity=0.4,
                     character_strength_qlearn=0.6, env_influence_qlearn=0.5, dunbar_limit=3,
                     log_games=True, end_cycle=300), seed=7)
    m.run(301)
    assert m.nb_game > 0 and len(m.ablation_rows) == 1
    assert all(len(p.known_others) <= 3 for p in m.players)
    json.loads(m.snapshot())


def _rest_model(**kw):
    base = dict(compat_core=True, compat_N=200, compat_mix="equal", network_cleanup=True, synthetic_grid=32,
                vision_radius=30, player_speed=2.0, log_games=False, rest_on=True)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def t_rest_off_is_inert():
    m = _rest_model(rest_on=False)
    assert m.rest_next_hop is None and not m.rest_zones
    assert all(p.energy == 1.0 and p.fatigue == 0.0 and not p.frail for p in m.players)
    m.run(50)
    assert all(p.energy == 1.0 and not p.resting for p in m.players) and m.rest_games == 0


def t_rest_same_population_with_and_without():
    # osobny generator modułu: te same strategie i węzły startowe przy tym samym seedzie
    a = Model(Params(compat_core=True, compat_N=200, network_cleanup=True, synthetic_grid=32), seed=7)
    b = Model(Params(compat_core=True, compat_N=200, network_cleanup=True, synthetic_grid=32, rest_on=True), seed=7)
    assert [(p.character, p.current_node) for p in a.players] == [(p.character, p.current_node) for p in b.players]


def t_rest_two_fatigue_groups():
    m = _rest_model(compat_N=1000, synthetic_grid=70)
    frail = [p.fatigue * 100 for p in m.players if p.frail]
    reg = [p.fatigue * 100 for p in m.players if not p.frail]
    assert abs(len(frail) / 1000 - 0.2) < 0.04
    assert abs(sum(reg) / len(reg) - 0.07) < 0.003 and abs(sum(frail) / len(frail) - 0.2) < 0.01
    assert min(frail + reg) >= 0.005


def t_rest_next_hop_reaches_zone():
    m = _rest_model()
    for v in m.network.largest_component():
        steps = 0
        while v not in m.rest_zone_set:
            v = m.rest_next_hop[v]
            steps += 1
            assert steps < 10000
    assert len(m.rest_zones) == 10 and len(m.rest_zone_set) == 10


def t_rest_placement():
    net_c = _rest_model(rest_zone_placement="central")
    net_p = _rest_model(rest_zone_placement="peripheral")
    comp = net_c.network.largest_component()
    cx = sum(net_c.network.vertices[v][0] for v in comp) / len(comp)
    cy = sum(net_c.network.vertices[v][1] for v in comp) / len(comp)
    mean_r = lambda m: sum(_dist(m.network.vertices[z], (cx, cy)) for z in m.rest_zones) / len(m.rest_zones)
    assert mean_r(net_c) < 0.5 * mean_r(net_p)
    try:
        _rest_model(rest_zone_placement="nowhere")
        assert False, "brak błędu dla złego rozmieszczenia"
    except ModelError:
        pass


def t_rest_tired_agent_walks_to_zone_and_recovers():
    m = _rest_model()
    p = m.players[0]
    for q in m.players[1:]:
        q.energy, q.fatigue = 1.0, 0.0          # reszta się nie męczy
    p.energy, p.fatigue = 0.1, 0.0
    for _ in range(20000):
        m.step()
        if p.resting:
            break
    assert p.resting and p.current_node in m.rest_zone_set and m.rest_bouts == 1
    loc = p.location
    e0 = p.energy
    m.step()
    assert p.location == loc and abs(p.energy - (e0 + m.p.rest_recovery)) < 1e-9
    for _ in range(1000):
        m.step()
        if not p.resting:
            break
    assert not p.resting and p.energy >= m.p.rest_target


def t_rest_energy_falls_with_distance():
    m = _rest_model()
    p = m.players[0]
    p.energy, p.fatigue = 1.0, 0.001
    m.step()
    m.step()
    assert abs(p.energy - (1.0 - 0.001 * 2.0)) < 1e-9 or abs(p.energy - (1.0 - 0.001 * 4.0)) < 1e-9


def t_rest_games_counted():
    m = _rest_model(player_speed=0.5, fatigue_regular_mean=2.0, fatigue_frail_mean=4.0, rest_recovery=0.0005)
    m.run(3000)
    rt, rg, bouts, fr = m.rest_metrics()
    assert rt > 0.2 and rg > 0.2 and bouts > 0.5 and 0.1 < fr < 0.3
    row_m = _rest_model(compat_export=True, end_cycle=200)
    row_m.run(201)
    assert len(row_m.compat_rows[0]) == len(COMPAT_HEADER)


def t_rest_ignored_when_well_mixed():
    m = _rest_model(well_mixed=True)
    assert m.rest_next_hop is None and any("Moduł 4" in w for w in m.warnings)


def _bank_model(**kw):
    base = dict(compat_core=True, compat_N=400, compat_mix="equal", network_cleanup=True, synthetic_grid=32,
                vision_radius=30, player_speed=2.0, log_games=False, bank_on=True, bank_present_share=0.25,
                bank_mean_stay=200)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def t_bank_off_is_inert():
    m = _bank_model(bank_on=False)
    assert m.bank_rng is None and all(p.in_park and p.visit_no == 0 for p in m.players)
    m.run(50)
    assert all(p.in_park for p in m.players) and m.bank_metrics() == ["n/a"] * 3


def t_bank_same_population_with_and_without():
    a = Model(Params(compat_core=True, compat_N=200, network_cleanup=True, synthetic_grid=32), seed=7)
    b = Model(Params(compat_core=True, compat_N=200, network_cleanup=True, synthetic_grid=32, bank_on=True), seed=7)
    assert [(p.character, p.current_node) for p in a.players] == [(p.character, p.current_node) for p in b.players]


def t_bank_present_share_holds():
    m = _bank_model(synthetic_grid=10)            # gęsto: spotkania z wcześniejszych wizyt się zdarzają
    assert sum(p.in_park for p in m.players) == 100
    m.run(3000)
    share, visits, cross = m.bank_metrics()
    assert 0.22 < share < 0.28, share
    assert visits > 2.5 and cross > 0.01, (visits, cross)


def t_bank_absent_do_not_move_or_play():
    m = _bank_model()
    m.run(20)
    out = [p for p in m.players if not p.in_park]
    snap = {p.idx: (p.location, p.nb_games, p.character) for p in out}
    m.bank_rng = random.Random(0)
    m.p.bank_mean_stay = 10 ** 9                   # nikt nie wychodzi
    m.p.bank_present_share = 1e-12                 # i prawie nikt nie wraca
    m.run(30)
    for p in out:
        if not p.in_park:
            assert (p.location, p.nb_games, p.character) == snap[p.idx]
    here = [p for p in m.players if p.in_park]
    assert all(q.in_park for p in here[:20] for q in m.players_within(p, 30))


def t_bank_memory_survives_absence():
    m = _bank_model(bank_mean_stay=100)
    m.run(1500)
    back = [p for p in m.players if p.visit_no >= 2 and p.in_park and p.met_count]
    assert back
    p = back[0]
    known = dict(p.met_count)
    m._bank_leave(p)
    m.run(5)
    m._bank_enter(p)
    assert all(p.met_count.get(q, 0) >= n for q, n in known.items())
    assert p.visit_no >= 3 and p.current_node in m.bank_nodes


def t_bank_rejects_bad_params():
    for kw in (dict(bank_present_share=0.0), dict(bank_present_share=1.5), dict(bank_mean_stay=0),
               dict(kin_on=True, evolution_on=True)):
        try:
            _bank_model(**kw)
        except ModelError:
            continue
        raise AssertionError("brak błędu dla %s" % kw)


def t_bank_well_mixed_uses_present_only():
    m = _bank_model(well_mixed=True, bank_mean_stay=10 ** 9)
    m.run(50)
    here = {p for p in m.players if p.in_park}
    assert all(g.p1 in here and g.p2 in here for g in m.games)


def t_bank_with_rest_zones_and_export():
    m = _bank_model(rest_on=True, compat_export=True, end_cycle=300)
    m.run(301)
    row = m.compat_rows[0]
    assert len(row) == len(COMPAT_HEADER)
    h = dict(zip(COMPAT_HEADER, row))
    assert h["bank_on"] is True and 0.0 < h["bank_present_realised"] < 1.0
    assert not any(p.resting for p in m.players if not p.in_park)


def t_geojson_layers_only_roads_are_paths():
    road = lambda c: {"type": "Feature", "properties": {"layer": "roads"},
                      "geometry": {"type": "LineString", "coordinates": c}}
    fc = {"type": "FeatureCollection", "features": [
        road([[0, 0], [100, 0]]), road([[100, 0], [100, 50]]),
        {"type": "Feature", "properties": {"layer": "obstacles"},   # żywopłot jako linia
         "geometry": {"type": "LineString", "coordinates": [[100, 50], [200, 50]]}},
        {"type": "Feature", "properties": {"layer": "boundary"},
         "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [100, 50], [0, 50], [0, 0]]]}}]}
    net = PathNetwork.from_geojson(fc, crs="projected")
    n_edges = lambda n: sum(len(v) for v in n.adj.values()) // 2
    assert len(net.vertices) == 3 and n_edges(net) == 2, (len(net.vertices), n_edges(net))
    # bez warstw wszystko jak dawniej (każda linia jest ścieżką)
    for f in fc["features"]:
        f["properties"] = {}
    assert n_edges(PathNetwork.from_geojson(fc, crs="projected")) == 3


def t_rest_zones_from_geojson_file():
    import tempfile, os
    lines = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString",
         "coordinates": [[17.000, 51.100], [17.002, 51.100], [17.004, 51.100]]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString",
         "coordinates": [[17.002, 51.100], [17.002, 51.102]]}}]}
    pts = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"kind": "bench"}, "geometry": {"type": "Point", "coordinates": [17.0041, 51.1001]}},
        {"type": "Feature", "properties": {"kind": "bench"}, "geometry": {"type": "Point", "coordinates": [17.0040, 51.1000]}},
        {"type": "Feature", "properties": {"kind": "picnic_table"},
         "geometry": {"type": "Point", "coordinates": [17.0021, 51.1019]}}]}
    fd, path = tempfile.mkstemp(suffix=".geojson")
    with os.fdopen(fd, "w") as f:
        json.dump(pts, f)
    try:
        net = PathNetwork.from_geojson(lines)
        m = Model(Params(compat_core=True, compat_N=20, rest_on=True, rest_zone_file=path, compat_export=True,
                         end_cycle=5), seed=1, network=net)
        ends = {tuple(round(c, 3) for c in m.network.vertices[z]) for z in m.rest_zones}
        e_end = tuple(round(c, 3) for c in net.to_local(17.004, 51.100))
        n_end = tuple(round(c, 3) for c in net.to_local(17.002, 51.102))
        assert len(m.rest_zones) == 2 and ends == {e_end, n_end}, (ends, e_end, n_end)
        m.run(6)
        h = dict(zip(COMPAT_HEADER, m.compat_rows[0]))
        assert h["rest_zone_count"] == 2 and h["rest_zone_placement"] == "file"
        v = net.variant("fragmented", random.Random(0))
        assert v.geo == net.geo
        # zapis stref do GeoJSON wraca do współrzędnych pliku (lon, lat węzłów)
        out = json.loads(m.rest_zones_geojson())
        got = sorted(tuple(round(c, 6) for c in f["geometry"]["coordinates"]) for f in out["features"])
        assert got == [(17.002, 51.102), (17.004, 51.1)], got
        assert all(f["properties"]["layer"] == "rest_zones" for f in out["features"])
    finally:
        os.remove(path)


def _dest_model(**kw):
    base = dict(compat_core=True, compat_N=150, compat_mix="equal", network_cleanup=True, synthetic_grid=16,
                vision_radius=30, player_speed=2.0, log_games=False, movement_mode="destinations",
                dest_count=4, dest_dwell=20, dest_per_visit=2.0)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def t_dest_off_is_inert():
    m = _dest_model(movement_mode="default")
    assert m.dest_hops is None and m.dest_rng is None and m.dest_metrics() == ["n/a"] * 3
    m.run(30)
    assert all(p.goal is None and p.dwell_cycles == 0 for p in m.players)


def t_dest_same_population_with_and_without():
    a = _dest_model(movement_mode="default")
    b = _dest_model()
    assert [(p.character, p.current_node) for p in a.players] == [(p.character, p.current_node) for p in b.players]


def t_dest_agents_reach_destinations_and_exits():
    m = _dest_model()
    assert len(m.dests) == 4 and m.entrances and all(p.goal is not None for p in m.players)
    m.run(1500)
    share, arr, ex = m.dest_metrics()
    assert arr > 1.0 and ex > 0.3 and 0.0 < share < 1.0, (share, arr, ex)
    # pobyt tylko w węzłach celów
    for p in m.players:
        if p.dwell_left > 0:
            assert p.current_node in m.dests


def t_dest_next_hop_moves_closer():
    m = _dest_model()
    d = m.dests[0]
    hops = m.dest_hops[d]
    assert d not in hops and all(u in m.network.adj[v] for v, u in hops.items())


def t_dest_entrances_from_boundary():
    import tempfile
    m = _dest_model(movement_mode="default")
    net = m.network
    # sieć syntetyczna nie ma GeoJSON: sprawdzamy _point_in_ring i _dist_to_ring wprost
    ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
    assert _point_in_ring((5, 5), ring) and not _point_in_ring((15, 5), ring)
    assert abs(_dist_to_ring((5, 5), ring) - 5) < 1e-9 and abs(_dist_to_ring((12, 5), ring) - 2) < 1e-9
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"layer": "roads"},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [100, 0]]}},
        {"type": "Feature", "properties": {"layer": "roads"},
         "geometry": {"type": "LineString", "coordinates": [[100, 0], [200, 0]]}},
        {"type": "Feature", "properties": {"layer": "roads"},
         "geometry": {"type": "LineString", "coordinates": [[100, 0], [100, 100]]}},
        {"type": "Feature", "properties": {"layer": "boundary"},
         "geometry": {"type": "Polygon", "coordinates": [[[-10, -50], [150, -50], [150, 150], [-10, 150], [-10, -50]]]}}]}
    net = PathNetwork.from_geojson(gj)
    with tempfile.NamedTemporaryFile("w", suffix=".geojson", delete=False) as fh:
        json.dump(gj, fh)
    m = Model(Params(compat_core=True, compat_N=6, network_cleanup=True, movement_mode="destinations",
                     dest_count=2, entrance_file=fh.name, entrance_dist=20.0), seed=1, network=net)
    ent = sorted(tuple(round(c) for c in net.to_geo(*net.vertices[v])) for v in m.entrances)
    assert ent == [(0, 0), (100, 0)], ent       # (0,0) ślepy koniec 10 m od obrysu, z (100,0) ścieżka wychodzi do (200,0)
    os.unlink(fh.name)


def _bypass_park():
    """Kwadrat 100 x 100 m: krzyż ścieżek, wejścia w środkach boków, obejście po obwodzie.
    Droga parkiem z (0,50) do (50,0) idzie łukiem przez (25,90), więc obejście (100 m) jest krótsze."""
    import tempfile
    L = lambda c, layer="roads": {"type": "Feature", "properties": {"layer": layer},
                                  "geometry": {"type": "LineString", "coordinates": c}}
    gj = {"type": "FeatureCollection", "features": [
        L([[0, 50], [25, 90], [50, 50]]), L([[50, 50], [100, 50]]), L([[50, 0], [50, 50]]), L([[50, 50], [50, 100]]),
        {"type": "Feature", "properties": {"layer": "boundary"},
         "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]]}},
        L([[0, 50], [0, 0], [50, 0]], "bypass"), L([[50, 0], [100, 0], [100, 50]], "bypass"),
        L([[100, 50], [100, 100], [50, 100]], "bypass"), L([[50, 100], [0, 100], [0, 50]], "bypass")]
        + [{"type": "Feature", "properties": {"layer": "entrances"}, "geometry": {"type": "Point", "coordinates": c}}
           for c in ([0, 50], [50, 0], [100, 50], [50, 100])]}
    fh = tempfile.NamedTemporaryFile("w", suffix=".geojson", delete=False)
    json.dump(gj, fh)
    fh.close()
    return PathNetwork.from_geojson(gj, crs="projected"), fh.name


def _bypass_model(net, fn, **kw):
    base = dict(compat_core=True, compat_N=40, network_cleanup=True, movement_mode="destinations", dest_count=2,
                dest_dwell=5, entrance_file=fn, player_speed=2.0, log_games=False)
    base.update(kw)
    return Model(Params(**base), seed=7, network=net)


def t_bypass_off_is_inert():
    net, fn = _bypass_park()
    a, b = _bypass_model(net, fn), _bypass_model(net, fn, bypass_on=False, through_share=0.0)
    assert a.outside is None and a.through_hops is None and a.through_metrics() == ["n/a"] * 2
    a.run(200); b.run(200)
    assert [p.location for p in a.players] == [p.location for p in b.players]
    assert sum(len(nb) for nb in net.adj.values()) == 8          # sieć wejściowa bez obejścia
    os.unlink(fn)


def t_bypass_only_for_through_walkers():
    net, fn = _bypass_park()
    m = _bypass_model(net, fn, bypass_on=True, through_share=0.5)
    assert len(m.outside) == 8 and sum(len(nb) for nb in net.adj.values()) == 8   # kopia, wejściowa nietknięta
    assert all((v, u) not in m.outside for d, h in m.dest_hops.items() for v, u in h.items())
    for _ in range(600):
        m.step()
        for p in m.players:
            if not p.through and p.prev_node is not None and p.target_node is not None:
                assert (p.prev_node, p.target_node) not in m.outside
    trips, share = m.through_metrics()
    assert trips > 0.5 and 0.0 <= share <= 1.0, (trips, share)   # na przeciwległe wejście krócej przez park
    os.unlink(fn)


def t_through_opposite_and_shorter_route():
    net, fn = _bypass_park()
    m = _bypass_model(net, fn, bypass_on=True, through_share=1.0)
    geo = lambda v: tuple(round(c) for c in m.network.to_geo(*m.network.vertices[v]))
    opp = {geo(e): geo(f) for e, f in m.opposite.items()}
    assert opp[(0, 50)] == (100, 50) and opp[(50, 0)] == (50, 100), opp
    v = {geo(e): e for e in m.entrances}
    hop = m.through_hops[v[(50, 0)]][v[(0, 50)]]
    assert (v[(0, 50)], hop) in m.outside           # obejście krótsze niż łuk przez park
    assert all(p.through for p in m.players)
    os.unlink(fn)


def t_through_share_validated():
    net, fn = _bypass_park()
    for kw in (dict(through_share=1.5), dict(bypass_on=True, entrance_file="")):
        try:
            _bypass_model(net, fn, **kw)
        except ModelError:
            continue
        raise AssertionError(kw)
    os.unlink(fn)


def t_dest_share_mixes_walkers():
    m = _dest_model(dest_share=0.5)
    k = sum(p.purposeful for p in m.players)
    assert 50 < k < 100, k
    assert all(p.goal is None for p in m.players if not p.purposeful)
    m.run(500)
    assert all(p.dwell_cycles == 0 for p in m.players if not p.purposeful)
    assert any(p.dwell_cycles > 0 for p in m.players if p.purposeful)
    a, b = _dest_model(dest_share=0.0), _dest_model(dest_share=1.0)
    assert a.dests == b.dests and not any(p.purposeful for p in a.players)


def t_dest_bad_params_rejected():
    for kw in (dict(movement_mode="cele"), dict(partner_distance="manhattan"), dict(dest_dwell=0), dict(dest_share=1.5),
               dict(dest_per_visit=0.5), dict(dest_placement="edge")):
        try:
            _dest_model(**kw)
        except ModelError:
            continue
        raise AssertionError(kw)


def t_dest_with_bank_leaves_through_exit():
    m = _dest_model(compat_N=400, bank_on=True, bank_present_share=0.25, bank_mean_stay=200)
    left = []
    orig = m._bank_leave

    def spy(p):
        if m.cycle > 0:
            left.append(p.current_node)
        orig(p)
    m._bank_leave = spy
    m.run(1500)
    assert left and all(v in m.entrance_set for v in left)
    share = m.bank_metrics()[0]
    assert 0.15 < share < 0.35, share
    assert all(p.goal_kind in ("dest", "exit") for p in m.players if p.in_park)


def t_network_distance_filters_euclid():
    m = _dest_model(movement_mode="default", partner_distance="network")
    m.run(20)
    n_net = n_euc = 0
    for p in m.players[:60]:
        net_found = m.players_within(p, 30)
        m.p.partner_distance = "euclid"
        euc_found = m.players_within(p, 30)
        m.p.partner_distance = "network"
        assert set(net_found) <= set(euc_found)
        for q in net_found:
            assert m.network_distance(p, q, 30) >= _dist(p.location, q.location) - 1e-6
        n_net += len(net_found)
        n_euc += len(euc_found)
    assert n_net <= n_euc


def t_network_distance_same_edge():
    m = _dest_model(movement_mode="default")
    a, b = m.players[0], m.players[1]
    v = a.current_node
    u = m.network.neighbors(v)[0]
    L = _polyline_length(m.network.adj[v][u])
    for p, pos in ((a, 0.3 * L), (b, 0.8 * L)):
        p.prev_node, p.target_node, p.current_node = v, u, u
        p.path, p.path_pos = m.network.adj[v][u], pos
    assert abs(m.network_distance(a, b, 1e9) - 0.5 * L) < 1e-6
    b.prev_node, b.target_node, b.path = u, v, m.network.adj[u][v]
    b.path_pos = 0.2 * L                          # ten sam punkt co 0,8 L w drugą stronę
    assert abs(m.network_distance(a, b, 1e9) - 0.5 * L) < 1e-6


# --- profile wieku (Z1, Z2, Z13) i tryby przechodzących (Z11) -----------------------------

def _prof_model(**kw):
    base = dict(compat_core=True, compat_N=200, compat_mix="equal", network_cleanup=True, synthetic_grid=24,
                vision_radius=30, player_speed=2.0, log_games=False, rest_on=True)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def _through_model(**kw):
    base = dict(compat_core=True, compat_N=150, compat_mix="equal", network_cleanup=True, synthetic_grid=16,
                vision_radius=30, player_speed=2.0, log_games=False, movement_mode="destinations",
                dest_count=4, dest_dwell=20, dest_per_visit=2.0, through_share=0.4)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")))


def t_profile_aided_keeps_frail_draw():
    # jedno losowanie profilu: frail ten sam z aided i bez; aided tylko wśród nie-frail
    a = _prof_model()
    b = _prof_model(aided_share=0.1)
    assert [p.frail for p in a.players] == [p.frail for p in b.players]
    assert not any(p.aided for p in a.players)
    n = sum(p.aided for p in b.players)
    assert 5 <= n <= 40 and not any(p.aided and p.frail for p in b.players)
    assert all(p.move_speed == 2.0 for p in b.players)        # mnożniki domyślnie 1


def t_profile_speed_survives_character_change():
    m = _prof_model(aided_share=0.1, speed_factor_frail=0.85, speed_factor_aided=0.7,
                    evolution_on=True, evolution_interval=10, mutation_rate=0.5)
    m.run(60)
    assert m.nb_character_changes > 0
    for p in m.players:
        f = 0.7 if p.aided else (0.85 if p.frail else 1.0)
        assert abs(p.move_speed - 2.0 * f) < 1e-12, (p.profile(), p.move_speed)


def t_profile_aided_fatigue_and_validation():
    m = _prof_model(aided_share=0.15)
    fa = [p.fatigue for p in m.players if p.aided]
    ff = [p.fatigue for p in m.players if p.frail]
    assert sum(fa) / len(fa) > 3 * sum(ff) / len(ff)
    for kw in (dict(frail_share=0.6, aided_share=0.5), dict(aided_share=-0.1), dict(speed_factor_aided=0.0),
               dict(arrival_energy="home"), dict(fast_play="dodge"), dict(through_run_share=0.7, through_bike_share=0.5)):
        try:
            _prof_model(**kw)
        except ModelError:
            continue
        raise AssertionError("przyjęto %s" % kw)


def t_profile_arrival_energy_distance():
    u = _prof_model()
    assert all(0.3 <= p.energy <= 1.0 for p in u.players)
    d = _prof_model(arrival_energy="distance", arrival_dist_mean=500.0)
    reg = [p.energy for p in d.players if not p.frail]
    fr = [p.energy for p in d.players if p.frail]
    assert sum(fr) / len(fr) < sum(reg) / len(reg) - 0.2
    assert any(p.energy < 0.3 for p in d.players)              # część wchodzi już zmęczona
    t = _prof_model(arrival_energy="distance", arrival_transit_share=1.0, arrival_transit_dist=50.0)
    assert all(abs(p.energy - max(0.0, 1.0 - p.fatigue * 50.0)) < 1e-12 for p in t.players)
    s = _prof_model(arrival_energy="distance", arrival_dist_mean_frail=0.0)
    assert all(p.energy == 1.0 for p in s.players if p.frail)


def t_profile_low_energy_counters():
    m = _prof_model(aided_share=0.2, rest_zone_count=2, rest_zone_placement="peripheral")
    m.run(300)
    la = sum(p.low_energy_cycles for p in m.players if p.aided) / max(1, sum(p.aided for p in m.players))
    lr = sum(p.low_energy_cycles for p in m.players if p.profile() == "regular") / max(
        1, sum(p.profile() == "regular" for p in m.players))
    assert la > lr and all(p.zero_energy_cycles <= p.low_energy_cycles for p in m.players)


def t_profile_recovery_and_dwell():
    m = _prof_model(rest_recovery_frail=0.001)
    fr = next(p for p in m.players if p.frail)
    rg = next(p for p in m.players if not p.frail)
    assert fr.rest_recovery_rate() == 0.001 and rg.rest_recovery_rate() == m.p.rest_recovery
    d = _dest_model(rest_on=True, dest_dwell_factor_frail=3.0, dest_dwell=30)
    d.run(1500)
    def mean_dwell(ps):
        a = sum(p.dwell_cycles for p in ps)
        return a / max(1, sum(1 for _ in ps))
    fr = [p for p in d.players if p.frail]
    rg = [p for p in d.players if not p.frail]
    assert mean_dwell(fr) > 1.5 * mean_dwell(rg)


def t_through_modes_speed_and_population():
    a = _through_model()
    b = _through_model(through_run_share=0.3, through_bike_share=0.3, speed_factor_run=2.3, speed_factor_bike=4.0)
    assert [(p.character, p.through) for p in a.players] == [(p.character, p.through) for p in b.players]
    assert all(p.mode == "walk" for p in a.players)
    assert not any(p.mode != "walk" for p in b.players if not p.through)
    for p in b.players:
        f = {"walk": 1.0, "run": 2.3, "bike": 4.0}[p.mode]
        assert abs(p.move_speed - 2.0 * f) < 1e-12
    assert any(p.mode == "run" for p in b.players) and any(p.mode == "bike" for p in b.players)


def t_through_fast_play_skip_and_exclude():
    for fp in ("skip", "exclude"):
        m = _through_model(through_bike_share=0.5, speed_factor_bike=4.0, fast_play=fp, unlimited_games=True)
        seen = []
        m.on_game_played = lambda g, _f=m.on_game_played: (seen.append((g.p1.mode, g.p2.mode)), _f(g))
        m.run(400)
        assert seen and all(a == "walk" and b == "walk" for a, b in seen), fp
        lost = sum(p.lost_games for p in m.players)
        assert (lost > 0) if fp == "skip" else (lost == 0), (fp, lost)
    m = _through_model(through_bike_share=0.5, speed_factor_bike=4.0, fast_play="play", unlimited_games=True)
    seen = []
    m.on_game_played = lambda g, _f=m.on_game_played: (seen.append((g.p1.mode, g.p2.mode)), _f(g))
    m.run(400)
    assert any("bike" in s for s in seen)


def t_move_carry_over_keeps_nominal_speed():
    # siatka z krawędziami 5 m i prędkość 8 m/cykl: bez przenoszenia agent staje w każdym węźle (<= 5 m/cykl)
    lines = []
    for i in range(20):
        for j in range(20):
            if i + 1 < 20:
                lines.append([(5.0 * i, 5.0 * j), (5.0 * i + 5.0, 5.0 * j)])
            if j + 1 < 20:
                lines.append([(5.0 * i, 5.0 * j), (5.0 * i, 5.0 * j + 5.0)])
    net = PathNetwork(lines, 100.0, 100.0, "grid5")

    def dist_per_cycle(carry):
        m = Model(Params(nb_TFT=10, player_speed=8.0, log_games=False, move_carry_over=carry, vision_radius=0),
                  seed=3, network=net)
        moved = [0.0]
        for p in m.players:
            adv = p._advance
            p._advance = lambda d, _a=adv: (lambda left: (moved.__setitem__(0, moved[0] + d - left), left)[1])(_a(d))
        m.run(50)
        return moved[0] / (50 * len(m.players))
    off, on = dist_per_cycle(False), dist_per_cycle(True)
    assert off <= 5.0 + 1e-9 and abs(on - 8.0) < 0.05, (off, on)


def t_move_carry_over_stops_at_goal():
    m = _through_model(through_bike_share=1.0, speed_factor_bike=4.0, move_carry_over=True)
    m.run(800)
    assert m.through_trips > 0
    bikes = [p for p in m.players if p.mode == "bike"]
    assert bikes and all(p.location in [m.network.vertices[v] for v in m.network.adj] or p.path for p in bikes)


def t_run_loop_visits_dests_then_leaves():
    m = _through_model(through_run_share=1.0, speed_factor_run=2.3, run_loop=True, bank_on=True,
                       bank_present_share=0.5, bank_mean_stay=200)
    runners = [p for p in m.players if p.mode == "run" and p.in_park]
    assert runners and all(p.goal_kind == "dest" and 2 <= p.dests_left <= 4 for p in runners)
    m.run(1500)
    assert sum(p.trips for p in m.players if p.mode == "run") > 0
    assert all(p.dwell_cycles == 0 for p in m.players if p.mode == "run")


def t_profile_export_rows():
    m = _dest_model(rest_on=True, aided_share=0.1, through_share=0.3, through_bike_share=0.5, speed_factor_bike=4.0,
                    fast_play="skip", profile_export=True, end_cycle=300)
    m.run(301)
    groups = [(r[2], r[3]) for r in m.profile_rows]
    assert ("profile", "regular") in groups and ("profile", "aided") in groups and ("mode", "bike") in groups
    assert all(len(r) == len(PROFILE_HEADER) for r in m.profile_rows)
    assert "profiles_results.csv" in dict(batch_outputs(m))
    m2 = _dest_model(end_cycle=50)
    m2.run(51)
    assert m2.profile_rows == []


def t_fast_fatigue_factor_scales_fatigue():
    kw = dict(rest_on=True, aided_share=0.1, through_share=0.5, through_run_share=0.3, through_bike_share=0.3,
              speed_factor_run=2.3, speed_factor_bike=4.0, arrival_energy="distance")
    a = _dest_model(**kw)
    b = _dest_model(fatigue_factor_run=0.5, fatigue_factor_bike=0.0, **kw)
    for p, q in zip(a.players, b.players):
        assert p.mode == q.mode
        k = {"run": 0.5, "bike": 0.0}.get(p.mode, 1.0)
        assert abs(q.fatigue - k * p.fatigue) < 1e-15
        if p.energy > 0:
            assert abs(q.energy - min(1.0, 1.0 - k * (1.0 - p.energy))) < 1e-12
    assert any(p.mode == "bike" for p in b.players)
    c = _dest_model(fatigue_factor_run=1.0, fatigue_factor_bike=1.0, **kw)
    assert [(p.fatigue, p.energy) for p in a.players] == [(p.fatigue, p.energy) for p in c.players]


def t_fast_regular_only_keeps_elderly_walking():
    kw = dict(rest_on=True, frail_share=0.3, aided_share=0.2, through_share=0.6, through_run_share=0.3,
              through_bike_share=0.4, speed_factor_run=2.3, speed_factor_bike=4.0)
    a = _dest_model(**kw)
    b = _dest_model(fast_regular_only=True, **kw)
    assert any(p.mode != "walk" and (p.frail or p.aided) for p in a.players)
    assert all(p.mode == "walk" for p in b.players if p.frail or p.aided)
    assert all(p.mode == q.mode for p, q in zip(a.players, b.players) if not (p.frail or p.aided))


def t_bench_off_matches_rest_only():
    # Moduł 4c wyłączony: parametry ławek nie zmieniają przebiegu
    a = _rest_model(frail_share=0.5, compat_N=120)
    b = _rest_model(frail_share=0.5, compat_N=120, bench_seats=1, bench_empty_detour_m=500.0)
    a.run(400)
    b.run(400)
    assert b.bench_hops is None and b.bench_rows == []
    assert [(p.location, p.energy, p.score) for p in a.players] == [(p.location, p.energy, p.score) for p in b.players]


def t_bench_target_rules():
    m = _rest_model(bench_choice_on=True, compat_N=60, rest_zone_count=3)
    z0, z1, z2 = m.rest_zones
    p = m.players[0]
    p.resting = False
    for q in m.players:
        q.resting = False
    p.current_node = z0
    assert m.bench_target(p) == z0                     # stoi przy pustej ławce
    sitters = [q for q in m.players[1:4]]
    for q in sitters:                                  # ławka z0 pełna (3 miejsca)
        q.resting, q.in_park, q.current_node = True, True, z0
    t = m.bench_target(p)
    assert t in (z1, z2) and not m.bench_can_sit(p)
    for q in m.players[1:]:
        q.resting = False
    sitters[0].resting = True                          # jedna osoba: jest miejsce z odstępem
    assert m.bench_seat_kind(p) == 1
    sitters[1].resting = True                          # dwie osoby: zostaje środek, tuż obok obcego
    assert m.bench_seat_kind(p) == 2
    d1 = m.bench_dist[z1][z0]
    m.p.bench_adjacent_penalty_m = d1 + 1.0            # pusta z1 lepsza niż środek z0
    assert m.bench_target(p) in (z1, z2)
    m.p.bench_adjacent_penalty_m = 0.0
    m.p.bench_empty_detour_m = 0.0
    assert m.bench_target(p) == z0                     # bez kar: najbliższa z wolnym miejscem


def t_bench_empty_preferred_within_detour():
    m = _rest_model(bench_choice_on=True, compat_N=60, rest_zone_count=4)
    p = m.players[0]
    for q in m.players:
        q.resting = False
    z = m.rest_zones
    # węzeł bliżej z[0] niż z[1], różnica < 30 m
    best = None
    for v in m.network.adj:
        d0, d1 = m.bench_dist[z[0]].get(v), m.bench_dist[z[1]].get(v)
        if d0 is not None and d1 is not None and 0 < d1 - d0 < 25 and v not in z:
            if all(m.bench_dist[w].get(v, 1e18) > d1 for w in z[2:]):
                best = v
                break
    if best is None:
        return                                         # układ siatki bez takiego węzła: nic do sprawdzenia
    p.current_node = best
    assert m.bench_target(p) == z[0]
    q = m.players[1]
    q.resting, q.in_park, q.current_node = True, True, z[0]
    assert m.bench_target(p) == z[1]                   # zajęta bliższa -> pusta dalsza (do 30 m)
    m.p.bench_empty_detour_m = 0.0
    assert m.bench_target(p) == z[0]


def t_bench_capacity_respected_in_run():
    m = _rest_model(bench_choice_on=True, frail_share=0.6, compat_N=200, rest_zone_count=10,
                    rest_recovery=0.002, bench_export=True, end_cycle=1500)
    over = 0
    for _ in range(1501):
        m.step()
        occ = m.bench_occupancy(None)
        over += sum(max(0, o - m.bench_cap[z]) for z, o in occ.items())
    k = [sum(p.bench_n[i] for p in m.players) for i in range(4)]
    assert sum(k) == m.rest_bouts > 0
    assert k[3] == 0 or over > 0                       # ponad pojemność tylko gdy wszystkie pełne
    assert k[0] > 0 and k[1] + k[2] > 0
    assert m.bench_rows and all(len(r) == len(BENCH_HEADER) for r in m.bench_rows)
    assert "bench_results.csv" in dict(batch_outputs(m))


def t_bench_file_multiplicity():
    import tempfile
    lines = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString",
         "coordinates": [[17.000, 51.100], [17.002, 51.100], [17.004, 51.100]]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString",
         "coordinates": [[17.002, 51.100], [17.002, 51.102]]}}]}
    pts = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [17.0041, 51.1001]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [17.0040, 51.1000]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [17.0021, 51.1019]}}]}
    fd, path = tempfile.mkstemp(suffix=".geojson")
    with os.fdopen(fd, "w") as f:
        json.dump(pts, f)
    try:
        net = PathNetwork.from_geojson(lines)
        m = Model(Params(compat_core=True, compat_N=20, rest_on=True, rest_zone_file=path, bench_choice_on=True),
                  seed=1, network=net)
        caps = sorted(m.bench_cap[z] for z in m.rest_zones)
        assert caps == [3, 6], caps                    # dwie ławki przy jednym węźle = 6 miejsc
    finally:
        os.unlink(path)



# --- Moduł 4b: temperatura, słońce i cień ---
def t_thermal_requires_rest():
    try:
        _rest_model(rest_on=False, thermal_on=True)
    except ModelError:
        return
    raise AssertionError("thermal_on bez rest_on powinien być błędem")


def t_thermal_clock_wraps_window():
    m = _rest_model(compat_N=20, thermal_on=True, clock_start_hour=9.0, clock_end_hour=11.0, cycle_seconds=1800.0)
    hours = []
    for c in range(6):
        m.thermal.update(c)
        hours.append(m.thermal.hour)
    assert hours == [9, 9, 10, 10, 9, 9], hours


def t_thermal_match_follows_personal_threshold():
    m = _rest_model(compat_N=20, thermal_on=True, thermal_t_air=20.0)
    th, z = m.thermal, m.rest_zones[0]
    th._sun[z] = (0.9, 0.9)
    p = m.players[0]
    p.th_t50 = 27.0                      # 20 °C < 27 °C: chce słońca
    assert abs(th.match(p, z) - 0.9) < 1e-12
    p.th_t50 = 15.0                      # 20 °C > 15 °C: chce cienia
    assert abs(th.match(p, z) - 0.1) < 1e-12
    # udział chcących cienia ≈ krzywa logistyczna (T50 = 27, s = 4,5): przy 27 °C ok. połowa
    m2 = _rest_model(compat_N=2000, thermal_on=True, rest_zone_count=3)
    share = sum(q.th_t50 < 27.0 for q in m2.players) / len(m2.players)
    assert 0.45 < share < 0.55, share


def t_thermal_off_is_inert_for_bench_target():
    a = _rest_model(compat_N=80, frail_share=0.5)
    b = _rest_model(compat_N=80, frail_share=0.5, shade_t50=5.0, k_heat_frail=1.0, dwell_mismatch_factor=0.0)
    a.run(300)
    b.run(300)
    assert b.thermal is None and b.thermal_rows == []
    assert [(p.location, p.energy) for p in a.players] == [(p.location, p.energy) for p in b.players]


def t_thermal_t1_prefers_matching_zone_within_detour():
    m = _rest_model(compat_N=40, thermal_on=True, thermal_t_air=10.0, rest_zone_count=4, bench_detour_m=50.0)
    p = m.players[0]
    p.th_t50 = 27.0                      # chce słońca
    z, bd = m.rest_zones, m.bench_dist
    for zz in z:
        m.thermal._sun[zz] = (0.0, 0.0)  # wszystkie w cieniu ...
    m.thermal._sun[z[1]] = (1.0, 1.0)    # ... oprócz z[1]
    found = False
    for v in m.network.adj:
        ds = {zz: bd[zz].get(v) for zz in z}
        if v in z or any(d is None for d in ds.values()):
            continue
        d0 = min(ds.values())
        if ds[z[1]] > d0 and ds[z[1]] - d0 < 45:
            p.current_node = v
            assert m.bench_target(p) == z[1]          # dalsza, ale w słońcu
            m.p.bench_thermal_w = 0.0
            assert m.bench_target(p) != z[1]
            m.p.bench_thermal_w = 1.0
            found = True
            break
    assert found


def t_thermal_t2_shorter_rest_when_mismatched():
    m = _rest_model(compat_N=20, thermal_on=True, thermal_t_air=10.0, dwell_mismatch_factor=0.5)
    p, z = m.players[0], m.rest_zones[0]
    p.th_t50 = 27.0
    m.thermal._sun[z] = (0.0, 0.0)       # cień, a agent chce słońca
    end = m.thermal.rest_end(p, z)
    assert abs(end - (m.p.rest_threshold + (m.p.rest_target - m.p.rest_threshold) * 0.5)) < 1e-12
    m.thermal._sun[z] = (1.0, 1.0)
    assert m.thermal.rest_end(p, z) == m.p.rest_target
    assert p.th_rest_n == 2 and p.th_rest_mismatch_n == 1


def t_thermal_t3_heat_factor_and_shade():
    m = _rest_model(compat_N=20, thermal_on=True, thermal_t_air=30.0, thermal_sun_gain=10.0, k_heat_regular=0.01)
    p = next(q for q in m.players if not q.frail and not q.aided)
    a = next(iter(m.network.adj))
    b = next(iter(m.network.adj[a]))
    p.current_node, p.target_node = a, b
    assert abs(m.thermal.heat_factor(p) - (1 + 0.01 * (40 - 26))) < 1e-12      # słońce: UTCI 40
    m.thermal.edge_shade[(min(a, b), max(a, b))] = (1.0, 0.0)
    assert abs(m.thermal.heat_factor(p) - (1 + 0.01 * (30 - 26))) < 1e-12      # cień: UTCI 30
    m.thermal.leaf_on = False
    assert abs(m.thermal.heat_factor(p) - (1 + 0.01 * (40 - 26))) < 1e-12      # bez liści: shade_leafless 0


def t_thermal_export_rows():
    m = _rest_model(compat_N=60, frail_share=0.3, thermal_on=True, thermal_export=True, end_cycle=200,
                    thermal_full_day=False)
    m.run(201)
    assert {r[2] for r in m.thermal_rows} >= {"regular", "frail"}
    assert all(len(r) == len(THERMAL_HEADER) for r in m.thermal_rows)


def t_thermal_full_day_sets_end_cycle():
    # przebieg = jedno okno dnia: 6–22 h przy 1,5 s = 38 400 cykli; zegar dochodzi do 21 h, bez zawijania
    m = _rest_model(compat_N=20, thermal_on=True)
    assert m.p.end_cycle == 38400, m.p.end_cycle
    m.thermal.update(0)
    assert m.thermal.hour == 6, m.thermal.hour
    m.thermal.update(m.p.end_cycle - 1)
    assert m.thermal.hour == 21, m.thermal.hour
    off = _rest_model(compat_N=20, thermal_on=True, thermal_full_day=False, end_cycle=500)
    assert off.p.end_cycle == 500

def t_visit_profile_off_is_inert():
    a, b = _bank_model(), _bank_model(visit_profile_on=False, visit_month_factors=[0.1] * 12)
    a.run(300); b.run(300)
    assert a.bank_metrics() == b.bank_metrics() and a.p.end_cycle == b.p.end_cycle


def t_visit_profile_share_follows_hour_and_month():
    m = _bank_model(visit_profile_on=True, thermal_month=1, bank_present_share=0.5)
    assert m.p.end_cycle == 38400                       # przebieg = cały dzień 6–22 h
    assert abs(m.bank_share(0) - 0.5 * 0.4 * 0.2) < 1e-12           # 6:00, styczeń
    c10 = int(4 * 3600 / m.p.cycle_seconds)                          # 10:00
    assert abs(m.bank_share(c10) - 0.5 * 0.4 * 1.0) < 1e-12
    july = _bank_model(visit_profile_on=True, thermal_month=7, bank_present_share=0.5)
    assert abs(july.bank_share(c10) - 0.5) < 1e-12
    try:
        _bank_model(visit_profile_on=True, visit_hour_factors=[1.0] * 23)
        assert False, "zła długość tabeli godzin nie została odrzucona"
    except ModelError:
        pass


def t_visit_profile_older_and_weather():
    c10 = int(4 * 3600 / 1.5)                                        # 10:00
    m = _bank_model(visit_profile_on=True, thermal_month=7, bank_present_share=0.5)
    assert m.bank_share(c10, True) == 0.5 * 1.0 and m.bank_share(int(13 * 3600 / 1.5), True) < m.bank_share(int(13 * 3600 / 1.5))
    f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parki", "termika", "thermal_hourly.csv")
    kw = dict(compat_N=40, bank_on=True, bank_present_share=0.5, visit_profile_on=True, thermal_on=True,
              thermal_file=f, thermal_month=7)
    typ, hot = _rest_model(thermal_scenario="typowy", **kw), _rest_model(thermal_scenario="upal", **kw)
    c15 = int(9 * 3600 / 1.5)                                        # 15:00, szczyt upału
    assert abs(typ.bank_share(c15) - 0.5 * 0.9) < 1e-9               # dzień typowy: mnożnik pogody = 1
    r_reg, r_old = hot.bank_share(c15) / typ.bank_share(c15), hot.bank_share(c15, True) / typ.bank_share(c15, True)
    assert r_old < r_reg < 1.0, (r_reg, r_old)                       # upał: mniej ludzi, starszych jeszcze mniej


def t_visit_profile_presence_tracks_target():
    # obecność w parku podąża za profilem: o 10:00 więcej osób niż o 6:00 (krótkie wizyty, szybkie dopasowanie)
    m = _bank_model(compat_N=200, visit_profile_on=True, thermal_month=7, bank_present_share=0.5, bank_mean_stay=50)
    early = []
    while m.cycle < 400:
        m.step(); early.append(sum(p.in_park for p in m.players))
    while m.cycle < int(4 * 3600 / m.p.cycle_seconds):
        m.step()
    late = []
    for _ in range(400):
        m.step(); late.append(sum(p.in_park for p in m.players))
    assert sum(late) / len(late) > 3 * sum(early[100:]) / len(early[100:]), (sum(early), sum(late))
# --- Moduł 7: grupy i dzieci ---------------------------------------------------------
def t_group_off_is_inert():
    m = _rest_model(compat_N=60)
    assert m.group_rng is None and m.group_leads == [] and m.children == []
    assert all(p.group_id == -1 and p.group_factor == 1.0 for p in m.players)


def t_group_partition_and_children():
    m = _rest_model(compat_N=300, group_on=True, frail_share=0.2)
    n_units = {t: sum(p.unit_type == t for p in m.players) for t in ("single", "pair", "group3", "with_child")}
    assert all(v > 0 for v in n_units.values()), n_units
    assert len(m.players) == 300                       # dzieci ponad compat_N
    assert m.children and all(c.group_lead in m.group_leads for c in m.children)
    for lead in m.group_leads:
        n = 1 + len(lead.grp_adults) + len(lead.grp_children)
        assert 2 <= n <= 5 and lead.group_lead is None
        assert all(q.group_lead is lead and q.group_id == lead.group_id for q in lead.grp_adults)
        if lead.unit_type == "with_child":
            assert lead.grp_children and len(lead.grp_children) <= (1 if n == 2 else 2)
        slow = min([lead.speed_factor] + [q.speed_factor for q in lead.grp_adults]
                   + [m.p.speed_factor_child] * len(lead.grp_children))
        assert abs(lead.move_speed - m.p.player_speed * slow * (1 - m.p.group_speed_penalty * (n - 1))) < 1e-9
    singles = sum(p.unit_type == "single" for p in m.players)
    units = singles + len(m.group_leads)
    assert 0.2 < singles / units < 0.5                 # udział jednostek 1-osobowych ok. 0,34


def t_group_moves_together_no_internal_games():
    m = _rest_model(compat_N=150, group_on=True, frail_share=0.3, bench_choice_on=True, rest_recovery=0.004,
                    group_export=True, end_cycle=800)
    internal = []
    orig = m.create_game

    def spy(p1, p2, key, loc=None):
        if p1.group_id >= 0 and p1.group_id == p2.group_id:
            internal.append(key)
        return orig(p1, p2, key, loc)
    m.create_game = spy
    rested = 0
    for _ in range(801):
        m.step()
        for lead in m.group_leads:
            for q in lead.grp_adults + lead.grp_children:
                assert q.location == lead.location and q.resting == lead.resting
            rested += lead.resting
    assert not internal and rested > 0 and m.nb_game > 0
    assert all(c.rest_cycles == c.group_lead.rest_cycles for c in m.children)   # dziecko odpoczywa z grupą
    assert m.group_rows and all(len(r) == len(GROUP_HEADER) for r in m.group_rows)
    assert {r[2] for r in m.group_rows} >= {"single", "pair", "child"}


def t_group_bench_needs_seats():
    m = _rest_model(compat_N=40, group_on=True, group_size_shares="0,1", child_share=0.0, bench_choice_on=True,
                    bench_seats=3)
    lead = m.group_leads[0]
    z = m.rest_zones
    lead.current_node = z[0]
    other = next(p for p in m.players if p.group_id not in (-1, lead.group_id) and p.group_lead is None)
    other.resting, other.in_park, other.current_node = True, True, z[0]
    for q in other.grp_adults:
        q.resting, q.in_park, q.current_node = True, True, z[0]
    assert m.bench_occupancy(lead).get(z[0]) == 2
    assert m.bench_target(lead) != z[0]                # 2 zajęte + para > 3 miejsca
    assert m.bench_occupancy(other).get(z[0]) is None  # własna grupa się nie liczy


def t_group_rest_by_tired_member():
    m = _rest_model(compat_N=40, group_on=True, group_size_shares="0,1", child_share=1.0)
    lead = m.group_leads[0]
    c = lead.grp_children[0]
    lead.energy, c.energy = 0.9, m.p.rest_threshold / 2
    assert lead.need_energy() == c.energy and lead.decider() is lead
    lead.current_node, lead.target_node, lead.path = m.rest_zones[0], None, None
    assert lead.reflex_rest() and lead.rest_who is c and c.resting
    while lead.reflex_rest():
        pass
    assert c.energy >= m.p.rest_target - 1e-12


def t_group_kin_blocked():
    try:
        _rest_model(compat_N=20, group_on=True, kin_on=True, evolution_on=True)
    except ModelError:
        return
    raise AssertionError("group_on + kin_on powinno być zablokowane")



def t_sex_off_is_inert():
    m = _rest_model(compat_N=60, group_on=True)
    assert m.sex_rng is None and all(p.sex is None for p in m.players) and all(c.sex is None for c in m.children)
    m.run(30)
    assert m.sex_coop == {} and m.sex_rows == []


def t_sex_shares_and_speed():
    m = _rest_model(compat_N=1500, sex_on=True, frail_share=0.2, aided_share=0.1, female_share_older=0.4,
                    sex_export=True, end_cycle=40)
    young = [p for p in m.players if not (p.frail or p.aided)]
    old = [p for p in m.players if p.frail or p.aided]
    fy = sum(p.sex == "F" for p in young) / len(young)
    fo = sum(p.sex == "F" for p in old) / len(old)
    assert abs(fy - 0.5) < 0.05 and abs(fo - 0.4) < 0.07, (fy, fo)
    P = m.p
    for p in m.players:
        base = P.speed_factor_aided if p.aided else (P.speed_factor_frail if p.frail else 1.0)
        f = (P.speed_factor_female_older if (p.frail or p.aided) else P.speed_factor_female) if p.sex == "F" else 1.0
        assert abs(p.speed_factor - base * f) < 1e-12 and abs(p.move_speed - P.player_speed * p.speed_factor) < 1e-12
    m.run(41)
    assert m.sex_rows and all(len(r) == len(SEX_HEADER) for r in m.sex_rows)
    assert {r[2] for r in m.sex_rows} == {"F", "M"}
    assert sum(v[1] for v in m.sex_coop.values()) == 2 * m.nb_game or m.nb_game == 0


def t_sex_neutral_factors_keep_run():
    """Płeć z osobnego generatora: przy mnożnikach 1,0 przebieg (gry, ruchy, energia) taki sam jak bez modułu."""
    kw = dict(compat_N=120, frail_share=0.3, group_on=True, end_cycle=300)
    a = _rest_model(**kw)
    b = _rest_model(sex_on=True, speed_factor_female=1.0, speed_factor_female_older=1.0, **kw)
    a.run(301)
    b.run(301)
    assert a.nb_game == b.nb_game
    assert [(p._loc, p.score, p.energy) for p in a.players] == [(p._loc, p.score, p.energy) for p in b.players]
    assert any(p.sex == "F" for p in b.players)


def t_sex_group_composition():
    m = _rest_model(compat_N=3000, group_on=True, sex_on=True, frail_share=0.0)
    def fem(ps):
        return sum(p.sex == "F" for p in ps) / len(ps)
    alone = [p for p in m.players if p.unit_type == "single"]
    kid = [p for p in m.players if p.unit_type == "with_child"]
    assert abs(fem(alone) - 0.34) < 0.06 and abs(fem(kid) - 0.6) < 0.06, (fem(alone), fem(kid))
    assert abs(fem(m.players) - 0.5) < 0.04
    for lead in m.group_leads:                         # prędkość grupy z prędkościami po płci
        n = 1 + len(lead.grp_adults) + len(lead.grp_children)
        slow = min([lead.speed_factor] + [q.speed_factor for q in lead.grp_adults]
                   + [m.p.speed_factor_child] * len(lead.grp_children))
        assert abs(lead.move_speed - m.p.player_speed * slow * (1 - m.p.group_speed_penalty * (n - 1))) < 1e-9


def t_sex_bad_params_blocked():
    for kw in (dict(female_share=1.2), dict(speed_factor_female=0.0), dict(fatigue_factor_female=-1.0)):
        try:
            _rest_model(compat_N=20, sex_on=True, **kw)
        except ModelError:
            continue
        raise AssertionError("niepoprawne parametry Modułu 8 powinny być zablokowane: %s" % kw)


# --- Moduł 5c: decyzja o wyjściu podejmowana przez agenta -----------------------------------------
def _visit_model(**kw):
    base = dict(visit_profile_on=True, visit_mode="agent", thermal_month=7, bank_mean_stay=1000, compat_N=200)
    base.update(kw)
    return _bank_model(**base)


def t_visit_agent_pool_mode_is_inert():
    # visit_mode = pool: parametry 5c nie zmieniają niczego (to samo co 5b)
    a = _bank_model(visit_profile_on=True, thermal_month=7, end_cycle=400, thermal_full_day=False)
    b = _bank_model(visit_profile_on=True, thermal_month=7, end_cycle=400, thermal_full_day=False,
                    visit_propensity_sigma=0.9, visit_child_alone_share=0.5, dark_visit_on=True,
                    visit_calib="rate", visit_older_share=0.3)
    a.run(400); b.run(400)
    assert a.bank_metrics() == b.bank_metrics() and b.visit_rng is None and b.visit_rows == []


def t_visit_agent_requires_profile_and_valid_params():
    for kw in (dict(visit_profile_on=False), dict(visit_mode="x"), dict(visit_calib="x"), dict(visit_day_type="x"),
               dict(visit_older_share=1.0), dict(dark_d=1.5), dict(visit_cap_walk_min=[100.0]),
               dict(visit_avail_workday=[1.0] * 23), dict(visit_propensity_sigma=-0.1)):
        try:
            _visit_model(**kw)
        except ModelError:
            continue
        raise AssertionError("niepoprawne parametry Modułu 5c powinny być zablokowane: %s" % kw)


def t_visit_agent_share_calibration_hits_target():
    m = _visit_model(visit_cap_on=False, bank_present_share=0.1, visit_export=True, visit_share_ref="share")
    assert abs(m._visit_expect("regular", m.visit_lam0["regular"])[0] - 0.1) < 1e-6
    while m.cycle <= m.p.end_cycle:
        m.step()
    row = m.visit_rows[0]
    assert len(row) == len(VISIT_HEADER) and row[2] == "regular"
    assert abs(row[8] - 0.1) < 0.02, row[8]                     # zrealizowany średni udział ≈ cel


def t_visit_agent_rate_calibration():
    # GUS = średnia roku: w lipcu (S = 1, średnia S ≈ 0,758) cel × S(m)/średnia S; bez pogody
    m = _visit_model(visit_calib="rate", visit_rate_per_day=0.5, visit_cap_on=False)
    mf = m.p.visit_month_factors
    tgt = 0.5 * mf[6] / (sum(mf) / 12.0)
    assert abs(m.visit_target["regular"] - tgt) < 1e-9 and abs(m._visit_expect("regular", m.visit_lam0["regular"])[1] - tgt) < 1e-6
    jan = _visit_model(visit_calib="rate", visit_rate_per_day=0.5, visit_cap_on=False, thermal_month=1)
    assert abs(jan.visit_target["regular"] / m.visit_target["regular"] - mf[0] / mf[6]) < 1e-9   # sezon się nie znosi
    lam_free = _visit_model(visit_calib="rate", visit_rate_per_day=0.5, visit_day_type="free").visit_lam0["regular"]
    assert lam_free < m.visit_lam0["regular"]                    # w dzień roboczy mniej godzin -> większe λ₀


def t_visit_agent_propensity_lognormal_mean_one():
    m = _visit_model(compat_N=3000, visit_propensity_sigma=0.5)
    a = [p.visit_a for p in m.visit_units]
    mean = sum(a) / len(a)
    assert abs(mean - 1.0) < 0.05 and min(a) > 0 and max(a) > 2.0, mean
    assert all(p.visit_a == 1.0 for p in _visit_model(visit_propensity_sigma=0.0).visit_units)


def t_visit_agent_workday_availability():
    m = _visit_model()
    c = int(4 * 3600 / m.p.cycle_seconds)                           # 10:00
    f = _visit_model(visit_day_type="free")
    assert abs(m.visit_factor("regular", 10.5) / f.visit_factor("regular", 10.5) - 0.4) < 1e-12
    assert m.visit_factor("older", 10.5) == f.visit_factor("older", 10.5)
    assert m.visit_factor("regular", 10.5, avail_child=True) == 0.05 / 0.4 * m.visit_factor("regular", 10.5)
    assert c > 0


def t_visit_agent_darkness_factor():
    m = _visit_model(thermal_month=12, dark_visit_on=True)
    P = m.p
    assert m.visit_dark(12.0, 0.62) == 1.0 and m.visit_dark(20.0, 0.62) == 0.62
    mid = (P.sun_set_by_month[11] + P.sun_dusk_by_month[11]) / 2
    assert abs(m.visit_dark(mid, 0.62) - 0.81) < 1e-9
    off = _visit_model(thermal_month=12)
    assert abs(m.visit_factor("regular", 19.5) / off.visit_factor("regular", 19.5) - 0.62) < 1e-12
    assert m.visit_factor("regular", 12.5) == off.visit_factor("regular", 12.5)


def t_visit_agent_heat_shortens_stay():
    f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parki", "termika", "thermal_hourly.csv")
    kw = dict(compat_N=40, bank_on=True, visit_profile_on=True, visit_mode="agent", thermal_on=True, thermal_file=f,
              thermal_month=7)
    typ, hot = _rest_model(thermal_scenario="typowy", **kw), _rest_model(thermal_scenario="upal", **kw)
    off = _rest_model(thermal_scenario="upal", visit_heat_stay_on=False, **kw)
    c15 = 15.5
    stay = typ.p.visit_stay_min * 60.0 / typ.p.cycle_seconds                      # C2: pobyt 5c w minutach
    assert abs(typ.visit_mu("regular", c15) - 1.0 / stay) < 1e-15                  # dzień typowy: bez zmiany
    old = _rest_model(thermal_scenario="typowy", visit_stay_min=-1.0, **kw)        # −1 = bank_mean_stay (przed 12.12)
    assert abs(old.visit_mu("regular", c15) - 1.0 / old.p.bank_mean_stay) < 1e-15
    assert hot.visit_mu("older", c15) > hot.visit_mu("regular", c15) > off.visit_mu("regular", c15)


def t_visit_agent_daily_cap_blocks_return():
    m = _visit_model(compat_N=60, bank_present_share=0.6, bank_mean_stay=20000, visit_cap_stay_min=10.0,
                     visit_export=True)
    while m.cycle < 2000:
        m.step()
    capped = [p for p in m.visit_units if p.done_today]
    assert capped and all(not p.in_park for p in capped)
    assert all(p.day_park <= 10.0 * 60 / m.p.cycle_seconds + 1 for p in m.visit_units)


def t_visit_agent_older_share_target():
    m = _rest_model(compat_N=400, frail_share=0.2, bank_on=True, bank_present_share=0.1, visit_profile_on=True,
                    visit_mode="agent", visit_older_share=0.4, visit_cap_on=False, thermal_month=7, visit_share_ref="share")
    t = m.visit_target
    n_old, n = m.visit_stat["older"]["persons"], len(m.players)
    assert abs(t["older"] * n_old / (0.1 * n) - 0.4) < 1e-9
    assert abs((t["older"] * n_old + t["regular"] * (n - n_old)) / n - 0.1) < 1e-9
    z = _rest_model(compat_N=400, frail_share=0.2, bank_on=True, visit_profile_on=True, visit_mode="agent",
                    visit_park="zachodni", visit_cap_on=False, thermal_month=7, visit_share_ref="share")
    assert abs(z.visit_target["older"] * z.visit_stat["older"]["persons"] / (z.p.bank_present_share * n) - 0.413) < 1e-9


def t_visit_agent_share_ref_5b_matches_pool_mean():
    # cel = średnia s(t) z 5b w oknie dnia, więc przełączenie 5b -> 5c nie zmienia średniej liczby osób
    m = _visit_model(bank_present_share=0.25)
    n = int(math.ceil(16 * 3600 / m.p.cycle_seconds / 40))
    mean5b = sum(m.bank_share(k * 40) for k in range(n)) / n
    assert abs(m.visit_target["regular"] - mean5b) < 1e-12 and mean5b < 0.25
    try:
        _visit_model(visit_park="xyz")
        assert False
    except ModelError:
        pass


def t_visit_agent_youth_and_groups():
    m = _rest_model(compat_N=300, group_on=True, bank_on=True, visit_profile_on=True, visit_mode="agent",
                    visit_child_alone_share=0.5, thermal_month=7, end_cycle=300, thermal_full_day=False)
    ys = [p for p in m.players if p.youth]
    assert ys and all(p.group_id == -1 and not (p.frail or p.aided) for p in ys)
    assert all(p.group_lead is None for p in m.visit_units)
    for _ in range(300):
        m.step()
    for lead in m.group_leads:
        assert all(q.in_park == lead.in_park for q in lead.grp_adults)
        assert all(c.in_park == lead.in_park for c in lead.grp_children)


def t_visit_pool_isochrone_size_and_older_share():
    # W-t a: pula = mieszkańcy × Huff × GUS × S(m)/średnia S × zapas; udział starszych w puli; skład strategii zachowany
    m = _visit_model(visit_pool="isochrone", visit_park="zachodni", frail_share=0.15, aided_share=0.05, end_cycle=10,
                     thermal_full_day=False, rest_on=True)
    mf = m.p.visit_month_factors
    k = mf[6] / (sum(mf) / 12.0) * 1.25
    nr = int(math.floor(24459 * 0.657 * 0.135 * k + 0.5))
    no = int(math.floor(6813 * 0.705 * 0.254 * k + 0.5))
    assert m.visit_pool_n == (nr, no) and m.p.compat_N == nr + no == len(m.players), (m.visit_pool_n, len(m.players))
    assert abs(m.p.frail_share + m.p.aided_share - no / (nr + no)) < 1e-12 and abs(m.p.aided_share / m.p.frail_share - 1 / 3.0) < 1e-9
    c = _visit_model(visit_pool="isochrone", visit_park="zachodni", visit_catchment_share=0.5, end_cycle=10,
                     thermal_full_day=False, rest_on=True)
    assert c.visit_pool_n == (int(math.floor(24459 * 0.5 * 0.135 * k + 0.5)), int(math.floor(6813 * 0.5 * 0.254 * k + 0.5)))
    n = _visit_model(visit_pool="isochrone", visit_park="staszica", compat_core=False, nb_TFT=30, nb_ALLD=10,
                     end_cycle=10, thermal_full_day=False, rest_on=True)
    tot = sum(n.visit_pool_n)
    assert n.p.nb_TFT + n.p.nb_ALLD == tot and abs(n.p.nb_TFT - 0.75 * tot) <= 1
    for bad in (dict(visit_park=""), dict(visit_mode="pool"), dict(visit_catchment_share=1.5), dict(visit_pool="x"),
                dict(rest_on=False)):
        try:
            _visit_model(**dict(dict(visit_pool="isochrone", visit_park="zachodni", rest_on=True), **bad))
        except ModelError:
            continue
        raise AssertionError("W-t: niepoprawne parametry przyjęte: %s" % bad)


def t_visit_social_neutral_is_inert():
    # R5 z a_down = a_up = 0: ocena składu liczona, ale przebieg identyczny jak bez R5 (osobny generator tolerancji)
    kw = dict(rest_on=True, frail_share=0.3, bank_mean_stay=100, end_cycle=1500, thermal_full_day=False)
    a = _visit_model(**kw)
    b = _visit_model(visit_social_on=True, visit_social_a_down=0.0, visit_social_a_up=0.0, **kw)
    a.run(1500); b.run(1500)
    assert a.bank_metrics() == b.bank_metrics() and a.visit_social is None
    assert b.visit_social["older"]["units"] > 0 and b.visit_social["older"]["judged"] > 0
    assert all(p.visit_m == 1.0 for p in b.visit_units)


def t_visit_social_judge_rule():
    # R5: udział innych > t → m × 0,75; ≤ t → m × 1,25 do 1; dolna granica m_min
    m = _visit_model(visit_social_on=True, rest_on=True, frail_share=0.3, end_cycle=10, thermal_full_day=False)
    p = next(q for q in m.visit_units if q.visit_tol >= 0)
    assert m.visit_profile(p) == "older"
    p.visit_tol, p.visit_m = 0.5, 1.0
    p.soc_sum, p.soc_n = 1.2, 2                    # średnio 0,6 > 0,5
    m._visit_social_judge(p, "older")
    assert abs(p.visit_m - 0.75) < 1e-12 and p.soc_n == 0
    p.soc_sum, p.soc_n = 0.8, 2                    # 0,4 ≤ 0,5
    m._visit_social_judge(p, "older")
    assert abs(p.visit_m - 0.9375) < 1e-12
    m._visit_social_judge(p, "older")              # brak próbek: bez zmiany
    assert abs(p.visit_m - 0.9375) < 1e-12
    p.soc_sum, p.soc_n = 0.4, 1
    m._visit_social_judge(p, "older")
    assert p.visit_m == 1.0
    for _ in range(40):
        p.soc_sum, p.soc_n = 1.0, 1
        m._visit_social_judge(p, "older")
    assert p.visit_m == m.p.visit_social_m_min
    assert all(q.visit_tol < 0 for q in m.visit_units if m.visit_profile(q) != "older")
    for bad in (dict(visit_mode="pool"), dict(visit_social_attr="x"), dict(visit_social_attr="sex"),
                dict(visit_social_groups=["x"]), dict(visit_social_a_down=1.0), dict(visit_social_m_min=0.0)):
        try:
            _visit_model(**dict(dict(visit_social_on=True, rest_on=True, frail_share=0.3, end_cycle=10,
                                     thermal_full_day=False), **bad))
        except ModelError:
            continue
        raise AssertionError("R5: niepoprawne parametry przyjęte: %s" % bad)


def t_visit_social_barrier_lowers_older_entries():
    # R5 przy t = 0 (każda wizyta ponad tolerancją): starsi wracają rzadziej, pozostali bez zmiany reguły
    kw = dict(rest_on=True, frail_share=0.3, bank_mean_stay=60, end_cycle=3000, thermal_full_day=False,
              visit_cap_on=False, visit_stay_min=-1.0)     # krótkie pobyty w cyklach (C2: domyślnie 60 min)
    a = _visit_model(**kw)
    b = _visit_model(visit_social_on=True, visit_social_tol_mu=0.0, visit_social_tol_sd=0.0, **kw)
    a.run(3000); b.run(3000)
    ea = a.visit_stat["older"]["entries"] / a.visit_stat["older"]["units"]
    eb = b.visit_stat["older"]["entries"] / b.visit_stat["older"]["units"]
    assert eb < 0.9 * ea, (ea, eb)
    assert b.visit_social["older"]["over"] == b.visit_social["older"]["judged"] > 0


def t_visit_pool_air_mult():
    # Moduł 9 w puli: dzień w klasie PIJP 5 (×0,62) obniża p pójścia dziś ×0,62; wyłączone powietrze = bez zmian
    kw = dict(visit_pool="isochrone", visit_park="zachodni", end_cycle=10, thermal_full_day=False, rest_on=True)
    a = _visit_model(**kw)
    b = _visit_model(air_on=True, air_mode="class", air_class=5, **kw)
    for g, v in a.visit_target.items():
        assert abs(b.visit_target[g] - 0.62 * v) < 1e-12, (g, v, b.visit_target[g])


def t_visit_pool_one_visit_per_day():
    # W-t a: każda jednostka wchodzi najwyżej raz; bez pogody idzie 1/zapas jednostek; pory wejścia wg profilu godzin
    m = _visit_model(visit_pool="isochrone", visit_park="grabiszynski", visit_catchment_share=0.1, cycle_seconds=15.0,
                     bank_mean_stay=100, visit_cap_on=False, rest_on=True)
    m.run(m.p.end_cycle)
    ent = sum(st["entries"] for st in m.visit_stat.values())
    units = len(m.visit_units)
    walkers = sum(1 for p in m.visit_units if p.visit_entry >= 0)
    assert ent == walkers <= units, (ent, walkers, units)          # każdy idący wchodzi dokładnie raz
    assert abs(walkers / units - 1 / 1.25) < 4 * math.sqrt(0.16 / units) + 0.01, walkers / units
    assert all(abs(v - 0.8) < 1e-12 for v in m.visit_target.values())
    hrs = [6 + int(p.visit_entry * 15.0 / 3600.0) for p in m.visit_units if p.visit_entry >= 0
           and m.visit_profile(p) == "regular"]
    assert sum(1 for h in hrs if h < 7) < sum(1 for h in hrs if 16 <= h < 17)       # 6–7: 0,2 vs 16–17: 1,0


# --- Moduł 9: hałas, powietrze, atraktory ---
def _env_model(park="staszica", **kw):
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parki", "srodowisko")
    with open(os.path.join(d, "park_%s.geojson" % park), encoding="utf-8") as f:
        g = json.load(f)
    g["features"] = [x for x in g["features"] if x["properties"].get("layer") == "roads"]
    net = PathNetwork.from_geojson(g, drop_loops=True)
    base = dict(compat_core=True, compat_N=60, network_cleanup=True, player_speed=2.0, log_games=False,
                rest_on=True, rest_zone_file=os.path.join(d, "park_%s_lawki_srodowisko.geojson" % park),
                frail_share=0.3)
    base.update(kw)
    return Model(Params(**base), seed=zlib.crc32(sys._getframe(1).f_code.co_name.encode("utf-8")), network=net)


def t_env_off_is_inert():
    m = _env_model()
    assert m.env is None and m.bench_hops is None
    m.run(100)
    assert all(p.env_stops == 0 and p.env_rest_n == 0 and p.env_edge_n == 0 for p in m.players)


def t_env_data_loaded():
    m = _env_model(noise_on=True, att_on=True, att_stop_on=True)
    e = m.env
    assert e.zone_L and e.edge_L and e.edge_stop and e.zone_att, (len(e.zone_L), len(e.edge_L))
    assert all(50.0 <= v <= 80.0 for v in e.zone_L.values())
    assert 55.0 <= e.park_L <= 75.0, e.park_L     # Staszica: cały ≥ 55 dB LDWN
    assert m.bench_hops is not None               # wybór ławki włączony przez N1/R1


def t_env_noise_recovery_curve():
    m = _env_model(noise_on=True)
    e = m.env
    p = m.players[0]
    p.frail = p.aided = False
    for L, r in ((45.0, 1.0), (50.0, 1.0), (65.0, 1.0 - 0.5 * 0.37), (80.0, 0.63), (90.0, 0.63)):
        e.zone_L[-1] = L
        assert abs(e.recovery(p, -1) - r) < 1e-9, (L, e.recovery(p, -1))
    # H-f a: jedna krzywa; wrażliwość tylko na żądanie
    p.frail, p.sex = True, "F"
    e.zone_L[-1] = 80.0
    assert abs(e.recovery(p, -1) - 0.63) < 1e-9
    m.p.noise_r_older_female_mult = 1.3
    assert abs(e.recovery(p, -1) - (1 - 0.37 * 1.3)) < 1e-9
    m.p.noise_recovery_on = False
    assert e.recovery(p, -1) == 1.0


def t_env_bench_cost_signs():
    m = _env_model(noise_on=True, att_on=True)
    e = m.env
    p = m.players[0]
    p.frail = p.aided = False
    e.zone_L[-1], e.zone_L[-2] = 65.0, 50.0
    e.zone_att[-1] = [0.0] * 5
    e.zone_att[-2] = [1.0, 0.0, 0.0, 0.0, 0.0]          # woda przed ławką
    c_loud, c_quiet = e.bench_cost(p, p, -1), e.bench_cost(p, p, -2)
    assert abs(c_loud - 30.0 * 0.05 * 10) < 1e-9          # 10 dB ponad L0 = 15 m kary
    assert abs(c_quiet + 30.0 * math.log(1.5)) < 1e-9     # A = 1, w = 0,5
    p.frail = True                                         # R2: starsi woda × 1,2
    assert abs(e.bench_cost(p, p, -2) + 30.0 * math.log(1.6)) < 1e-9


def t_env_quiet_benches_preferred():
    """N1: przy silnej wadze hałasu odpoczynki przenoszą się na cichsze ławki."""
    a = _env_model(park="zachodni", compat_N=80, noise_on=True, noise_beta_bench=0.0, noise_beta_path=0.0,
                   noise_recovery_on=False, env_export=True, end_cycle=1500)
    b = _env_model(park="zachodni", compat_N=80, noise_on=True, noise_beta_bench=1.0, noise_beta_path=0.0,
                   noise_recovery_on=False, env_export=True, end_cycle=1500)
    for m in (a, b):
        while m.cycle <= m.p.end_cycle:
            m.step()
    la = sum(p.env_rest_L for p in a.players) / max(1, sum(p.env_rest_n for p in a.players))
    lb = sum(p.env_rest_L for p in b.players) / max(1, sum(p.env_rest_n for p in b.players))
    ha = sum(p.env_rest_65 for p in a.players) / max(1, sum(p.env_rest_n for p in a.players))
    hb = sum(p.env_rest_65 for p in b.players) / max(1, sum(p.env_rest_n for p in b.players))
    assert sum(p.env_rest_n for p in b.players) > 20 and lb < la - 1.0 and hb < ha, (la, lb, ha, hb)
    assert b.env_rows and len(b.env_rows[0]) == len(ENV_HEADER)


def t_env_att_stop():
    m = _env_model(park="szczytnicki", compat_N=60, att_stop_on=True, att_stop_p=1.0, rest_on=False,
                   rest_zone_file="")
    m.run(400)
    st = sum(p.env_stops for p in m.players)
    assert st > 0, st
    cyc = int(round(45 / 1.5))
    assert all(0 <= p.env_stop_left <= 40 for p in m.players)
    assert cyc > 0


def t_env_stop_does_not_change_other_draws():
    """R3 losuje osobnym generatorem: przy p_stop = 0 przebieg identyczny jak bez modułu."""
    a = _env_model(rest_on=False, rest_zone_file="")
    b = _env_model(rest_on=False, rest_zone_file="", att_stop_on=True, att_stop_p=0.0)
    a.run(300)
    b.run(300)
    assert [p.location for p in a.players] == [p.location for p in b.players]
    assert a.nb_game == b.nb_game


def t_env_air_requires_5c():
    try:
        _env_model(air_on=True, air_mode="class")
        raise AssertionError("brak błędu")
    except ModelError:
        pass


def t_env_air_class_multiplier():
    m = _env_model(bank_on=True, visit_mode="agent", visit_profile_on=True, air_on=True, air_mode="class",
                   air_class=5)
    assert m.env.visit_mult(12) == 0.62
    m.p.air_mode, m.p.air_on = "table", False
    assert m.env.visit_mult(12) == 1.0


def t_env_air_table():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parki", "srodowisko", "air_hourly.csv")
    m = _env_model(bank_on=True, visit_mode="agent", visit_profile_on=True, air_on=True, air_file=d,
                   thermal_month=3)
    v = [m.env.visit_mult(h) for h in range(24)]
    assert all(0.9 < x <= 1.0 for x in v) and min(v) < 0.995, v


# --- T5, T6 (R1 i R3 przeglądu ABM 7.12): trasa w słońcu, cień wydłuża pobyt ---------------------------

def t_shade_requires_thermal():
    for kw in (dict(route_sun_on=True), dict(dwell_shade_on=True)):
        try:
            _rest_model(compat_N=20, **kw)
            raise AssertionError("brak błędu dla %s" % kw)
        except ModelError:
            pass


def t_shade_neutral_is_identical():
    """β = 1 i mnożnik pobytu 1: przebieg identyczny jak sam moduł 4b (także z wyborem ławki)."""
    kw = dict(compat_N=60, thermal_on=True, thermal_t_air=30.0, bench_choice_on=True, end_cycle=400,
              thermal_full_day=False, rest_zone_count=6, path_shade_default=0.3)
    a = _rest_model(**kw)
    b = _rest_model(route_sun_on=True, route_sun_beta=1.0, dwell_shade_on=True, dwell_shade_max=1.0,
                    shade_export=True, **kw)
    for m in (a, b):
        m.run(400)
    assert [p.location for p in a.players] == [p.location for p in b.players]
    assert a.rest_bouts > 0 and a.nb_game == b.nb_game and a.rest_bouts == b.rest_bouts


def t_shade_route_cost_formula():
    m = _rest_model(compat_N=20, thermal_on=True, route_sun_on=True, route_sun_beta=1.16)
    th = m.thermal
    a = next(iter(m.network.adj))
    b, pl = next(iter(m.network.adj[a].items()))
    L = _polyline_length(pl)
    th.edge_shade[(min(a, b), max(a, b))] = (1.0, 0.0)
    assert abs(th.edge_sun(a, b) - 0.5) < 1e-12                     # pełny cień drzewa = ρ słońca
    assert abs(th.route_cost(1.16)(a, b, pl) - L * 1.08) < 1e-9
    th.leaf_on = False                                              # bez liści: shade_leafless = 0
    assert abs(th.route_cost(1.16)(a, b, pl) - L * 1.16) < 1e-9
    assert th.route_cost(1.0)(a, b, pl) == L


def t_shade_route_avoids_sun():
    """T5: przy β > 1 droga do strefy omija odcinki w słońcu, jeśli jest równie krótka w cieniu."""
    m = _rest_model(compat_N=20, thermal_on=True, route_sun_on=True, route_sun_beta=3.0, path_shade_default=1.0,
                    rest_zone_count=1)
    z = m.rest_zones[0]
    plain = m._next_hop_to([z])
    v = max(plain, key=lambda u: _dist(m.network.vertices[u], m.network.vertices[z]))
    sunny = set()
    u = v
    while u != z:                                   # najkrótsza droga po długości: w słońcu
        w = plain[u]
        sunny.add((min(u, w), max(u, w)))
        m.thermal.edge_shade[(min(u, w), max(u, w))] = (0.0, 0.0)
        u = w
    m.route_key, m.route_cache = None, {}
    m._route_rebuild()
    u, used, steps = v, 0, 0
    while u != z and steps < 10000:
        w = m.rest_next_hop[u]
        used += (min(u, w), max(u, w)) in sunny
        u, steps = w, steps + 1
    assert u == z and used < len(sunny), (used, len(sunny))


def t_shade_older_own_tables():
    m = _rest_model(compat_N=40, frail_share=0.5, thermal_on=True, route_sun_on=True, route_sun_beta=1.2,
                    route_sun_beta_older=0.8, bench_choice_on=True, rest_zone_count=4)
    old = next(p for p in m.players if p.frail)
    reg = next(p for p in m.players if not p.frail and not p.aided)
    assert m.route_older is not None
    assert m.route_tables(old) is m.route_older and m.route_tables(reg)[0] is m.rest_next_hop
    m2 = _rest_model(compat_N=20, thermal_on=True, route_sun_on=True, route_sun_beta=1.2)
    assert m2.route_older is None                    # β starszych = β wszystkich


def t_shade_no_sun_no_cost():
    """Bez słońca (UTCI słońce = cień, np. wieczór) T5 nie działa."""
    m = _rest_model(compat_N=20, thermal_on=True, thermal_sun_gain=0.0, route_sun_on=True, route_sun_beta=2.0)
    assert not m.thermal.sun_up() and m.route_cost is None
    a = next(iter(m.network.adj))
    b = next(iter(m.network.adj[a]))
    assert m.thermal.walk_logit(m.players[0], a, b) == 0.0


def t_shade_dwell_mult():
    m = _rest_model(compat_N=20, thermal_on=True, dwell_shade_on=True, dwell_shade_max=3.0)
    th = m.thermal
    p = m.players[0]
    p.th_t50, th.t_air = 20.0, 30.0                 # chce cienia
    p.frail = p.aided = False
    th._sun[-1] = (0.0, 0.0)
    assert abs(th.dwell_mult(p, -1) - 3.0) < 1e-12
    p.frail = True                                  # starsi: optimum 60% cienia (Li 2024)
    assert abs(th.dwell_mult(p, -1) - (1 + 2 * (1 - 0.4 / 0.6))) < 1e-12
    th._sun[-1] = (0.4, 0.4)
    assert abs(th.dwell_mult(p, -1) - 3.0) < 1e-12
    p.th_t50 = 35.0                                 # chce słońca: komfort = udział słońca
    assert abs(th.dwell_mult(p, -1) - (1 + 2 * 0.4)) < 1e-12


def t_ns4_reach_takes_best_zone():
    # G3 NS4: przy zasięgu komfort = najlepsza strefa w promieniu; 0 = tylko ta ławka
    m = _rest_model(compat_N=20, thermal_on=True, dwell_shade_on=True, dwell_shade_max=3.0, rest_zone_count=6)
    th = m.thermal
    p = m.players[0]
    p.th_t50, th.t_air = 20.0, 30.0                 # chce cienia
    p.frail = p.aided = False
    zs = m.rest_zones
    v = zs[0]
    for u in zs:
        th._sun[u] = (1.0, 1.0)                     # wszystkie w pełnym słońcu
    th._sun[v] = (1.0, 1.0)
    assert abs(th.dwell_mult(p, v) - 1.0) < 1e-12
    xv, yv = m.network.vertices[v]
    far = max(zs[1:], key=lambda u: (m.network.vertices[u][0] - xv) ** 2 + (m.network.vertices[u][1] - yv) ** 2)
    th._sun[far] = (0.0, 0.0)                       # cień tylko w najdalszej strefie
    d = math.dist(m.network.vertices[far], (xv, yv))
    m.p.dwell_reach_m = d + 1.0
    assert abs(th.dwell_mult(p, v) - 3.0) < 1e-12
    th._reach = {}
    m.p.dwell_reach_m = d - 1.0
    assert far not in th.reach_zones(v) and abs(th.dwell_mult(p, v) - 1.0) < 1e-12


def t_g3_params_validated():
    for bad in (dict(dwell_reach_m=30.0), dict(visit_t_ref6=15.0)):
        try:
            _rest_model(compat_N=10, thermal_on=True, **bad)
        except ModelError:
            continue
        raise AssertionError(bad)


def t_tg2_nk2_thresholds():
    # G3 TG2: osobne progi starszych; NK2: przesunięcie tylko dla Ta scenariusza
    m = _bank_model(visit_profile_on=True, thermal_month=7)
    assert m.visit_thresholds(True) == (20.0, 25.0) == m.visit_thresholds(False)
    m.p.visit_cold_t_older, m.p.visit_heat_t_older = 17.0, 20.0
    assert m.visit_thresholds(True) == (17.0, 20.0) and m.visit_thresholds(False) == (20.0, 25.0)
    assert m.visit_weather(22.0, True) < m.visit_weather(22.0, False)
    m.p.visit_t_ref6, m.p.visit_t_ref6_typ = 23.0, 20.0           # ciepły tydzień: progi +0,99 °C
    tc, th = m.visit_thresholds(False, True)
    assert abs(tc - 20.99) < 1e-9 and abs(th - 25.99) < 1e-9 and m.visit_thresholds(False) == (20.0, 25.0)


def t_shade_dwell_longer():
    kw = dict(compat_N=80, thermal_on=True, thermal_t_air=32.0, end_cycle=800, thermal_full_day=False,
              rest_zone_count=6, shade_export=True)
    a = _rest_model(**kw)
    b = _rest_model(dwell_shade_on=True, dwell_shade_max=3.0, **kw)
    for m in (a, b):
        while m.cycle <= m.p.end_cycle:
            m.step()
    ra = sum(p.rest_cycles for p in a.players) / max(1, sum(p.rest_bouts_n for p in a.players))
    rb = sum(p.rest_cycles for p in b.players) / max(1, sum(p.rest_bouts_n for p in b.players))
    assert sum(p.sh_extra_sum for p in b.players) > 0 and rb > ra, (ra, rb)
    assert b.shade_rows and all(len(r) == len(SHADE_HEADER) for r in b.shade_rows)
    assert all(r[8] == "n/a" for r in a.shade_rows)  # bez T6: brak mnożnika


def _pr_bench_file(vals):
    """Plik ławek Staszica z polem pr = vals(i) (None = bez pola); tymczasowy, do testów R4."""
    import tempfile
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parki", "srodowisko")
    with open(os.path.join(d, "park_staszica_lawki_srodowisko.geojson"), encoding="utf-8") as f:
        g = json.load(f)
    for i, ft in enumerate(g["features"]):
        v = vals(i)
        if v is not None:
            ft["properties"]["pr"] = v
    fd, path = tempfile.mkstemp(suffix=".geojson")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(g, f)
    return path


def t_pr_off_is_inert():
    m = _env_model()
    assert m.pr_zone is None and m.bench_hops is None


def t_pr_data_loaded_and_enables_bench_choice():
    path = _pr_bench_file(lambda i: (i % 5) / 4.0)
    try:
        m = _env_model(pr_on=True, rest_zone_file=path)
        assert m.pr_zone and all(0.0 <= v <= 1.0 for v in m.pr_zone.values())
        assert m.bench_hops is not None and set(m.pr_zone) <= set(m.rest_zones)
        m.run(50)
    finally:
        os.remove(path)


def t_pr_missing_field_warns_and_uses_default():
    m = _env_model(pr_on=True, pr_default=0.3)
    assert all(v == 0.3 for v in m.pr_zone.values())
    assert any("R4" in w for w in m.warnings)


def t_pr_high_weight_picks_refuge_bench():
    path = _pr_bench_file(lambda i: 1.0 if i == 0 else 0.0)
    try:
        m = _env_model(pr_on=True, rest_zone_file=path, pr_w=1.0, pr_bench_m=1e6)
        z1 = [z for z, v in m.pr_zone.items() if v > 0]
        assert z1
        top = max(m.pr_zone[z] for z in z1)
        for p in m.players[:10]:
            t = m.bench_target(p)
            assert t is None or m.pr_zone.get(t) == top, (t, m.pr_zone.get(t))
    finally:
        os.remove(path)


def t_pr_export_row():
    path = _pr_bench_file(lambda i: (i % 3) / 2.0)
    try:
        m = _env_model(pr_on=True, rest_zone_file=path, pr_export=True, end_cycle=300)
        m.run(301)
        assert m.pr_rows and all(len(r) == len(PR_HEADER) for r in m.pr_rows)
        assert sum(p.pr_rest_n for p in m.players) > 0
    finally:
        os.remove(path)


def t_pr_requires_bench_file():
    try:
        _env_model(pr_on=True, rest_zone_file="")
    except ModelError:
        return
    raise AssertionError("pr_on bez rest_zone_file powinno być zablokowane")


def t_exhaust_off_is_inert():
    # Moduł 4d wyłączony: mnożnik 1, brak wyjść z wyczerpania (regresja pełna: skrypt regresja.py w PR)
    m = _rest_model(frail_share=0.3, fatigue_frail_mean=1.0, end_cycle=300)
    m.run(300)
    assert all(p.exh_mult == 1.0 and not p.exh_out and p.exh_leaves == 0 for p in m.players)


def t_exhaust_slows_walk_linearly():
    m = _rest_model(exhaust_on=True, exhaust_speed_min=0.5, rest_zone_count=1)
    p = next(q for q in m.players if q.group_lead is None and not q.grp_adults and not q.grp_children)
    P = m.p
    for e, want in ((1.0, 1.0), (P.rest_threshold, 1.0), (P.rest_threshold / 2, 0.75), (0.0, 0.5)):
        p.energy, p.resting = e, False
        p.step()
        assert abs(p.exh_mult - want) < 1e-12, (e, p.exh_mult)


def t_exhaust_rejects_bad_params():
    for kw in (dict(exhaust_speed_min=0.0), dict(exhaust_speed_min=1.5), dict(exhaust_leave_energy=0.5)):
        try:
            _rest_model(exhaust_on=True, **kw)
        except ModelError:
            continue
        raise AssertionError(kw)


def t_exhaust_ends_visit_in_5c():
    # wyczerpany (energia 0) kończy wizytę w kroku 5c i tego dnia nie wraca; bez 4d tego nie ma
    m = _visit_model(rest_on=True, frail_share=0.5, fatigue_frail_mean=3.0, fatigue_frail_sd=0.0, rest_zone_count=1,
                     exhaust_on=True, end_cycle=3000, thermal_full_day=False)
    m.run(3000)
    left = [p for p in m.visit_units if p.exh_leaves > 0]
    assert left and sum(st.get("exhaust", 0) for st in m.visit_stat.values()) == sum(p.exh_leaves for p in m.players)
    off = _visit_model(rest_on=True, frail_share=0.5, fatigue_frail_mean=3.0, fatigue_frail_sd=0.0,
                       rest_zone_count=1, end_cycle=3000, thermal_full_day=False)
    off.run(3000)
    assert all(p.exh_leaves == 0 for p in off.players)



def t_exhaust_stand_recovers_without_leaving():
    # 4d na stojąco: wyczerpany staje, odzyskuje × exhaust_stand_recovery do rest_threshold, nie kończy wizyty
    kw = dict(rest_on=True, frail_share=0.5, fatigue_frail_mean=3.0, fatigue_frail_sd=0.0, rest_zone_count=1,
              exhaust_on=True, exhaust_stand_on=True, end_cycle=3000, thermal_full_day=False)
    m = _visit_model(**kw)
    m.run(3000)
    assert sum(p.stand_bouts for p in m.players) > 0
    assert all(p.exh_leaves == 0 for p in m.players)
    p = next(q for q in m.players if q.group_lead is None and not q.grp_adults and not q.grp_children
             and q.in_park and not q.wants_exit and q.dwell_left == 0)
    p.energy, p.standing, p.resting = 0.0, True, False
    r = m.p.exhaust_stand_recovery * p.rest_recovery_rate()
    p.step()
    assert abs(p.energy - r) < 1e-12 and p.standing
    p.energy = m.p.rest_threshold - r / 2
    p.step()
    assert not p.standing


def t_exhaust_stand_rejects_bad_recovery():
    for v in (0.0, 1.5):
        try:
            _rest_model(exhaust_on=True, exhaust_stand_on=True, exhaust_stand_recovery=v)
        except ModelError:
            continue
        raise AssertionError(v)




def t_visit_memory_discourages_after_exhaustion():
    # 5d: wizyta z wyczerpaniem → m5d × (1 − β) przy wyjściu; nowy dzień: ubytek × 0,5^(1/h); λ × m5d
    kw = dict(rest_on=True, frail_share=0.5, fatigue_frail_mean=3.0, fatigue_frail_sd=0.0, rest_zone_count=1,
              exhaust_on=True, end_cycle=3000, thermal_full_day=False, visit_memory_on=True,
              visit_memory_beta=0.5, visit_memory_halflife=2.0)
    m = _visit_model(**kw)
    m.run(3000)
    hit = [p for p in m.visit_units if p.mem_hits > 0]
    assert hit and all(abs(p.mem_m - 0.5 ** p.mem_hits) < 1e-12 for p in hit if m.visit_day == 0)
    p = hit[0]
    g = m.visit_profile(p)
    lam = m._visit_lambda(p, g, m.cycle)
    m5, p.mem_m = p.mem_m, 1.0
    assert abs(m._visit_lambda(p, g, m.cycle) * m5 - lam) < 1e-15
    p.mem_m = 0.5
    m.visit_day = -1                       # wymuś nowy dzień w następnym kroku 5c
    m._reflex_visit_agents()
    assert abs(p.mem_m - (1.0 - 0.5 * 0.5 ** 0.5)) < 1e-12
    off = _visit_model(**dict(kw, visit_memory_on=False))
    off.run(3000)
    assert all(q.mem_m == 1.0 and q.mem_hits == 0 for q in off.players)


def t_visit_memory_rejects_bad_config():
    for kw in (dict(visit_memory_beta=1.5), dict(visit_memory_halflife=0.0), dict(rest_on=False)):
        try:
            _visit_model(**dict(dict(rest_on=True, visit_memory_on=True), **kw))
        except ModelError:
            continue
        raise AssertionError(kw)


TESTS = [(name[2:], fn) for name, fn in sorted(globals().items()) if name.startswith("t_") and callable(fn)]


def run_self_tests():
    results = []
    for name, fn in TESTS:
        try:
            fn()
            results.append((name, True, ""))
        except AssertionError as e:
            results.append((name, False, "asercja nie przeszła " + str(e)))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, "%s: %s" % (type(e).__name__, e)))
    return results


def run_self_tests_json():
    return json.dumps([{"name": n, "ok": ok, "msg": msg} for n, ok, msg in run_self_tests()])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_value(v):
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="SIPD – port PD.gaml do Pythona")
    ap.add_argument("--test", action="store_true", help="uruchom testy")
    ap.add_argument("--experiment", choices=sorted(BATCH_EXPERIMENTS), help="eksperyment batch")
    ap.add_argument("--repeat", type=int)
    ap.add_argument("--end-cycle", type=int, help="nadpisuje end_cycle (lub regression_cycle dla R0)")
    ap.add_argument("--geojson", help="plik sieci ścieżek (drogi.geojson); bez niego sieć syntetyczna")
    ap.add_argument("--gui-demo", action="store_true", help="pojedynczy przebieg z parametrami --set")
    ap.add_argument("--cycles", type=int, default=1000)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--set", nargs="*", default=[], metavar="NAZWA=WARTOŚĆ",
                    help="nadpisanie parametrów (--gui-demo i --experiment)")
    ap.add_argument("--out", default=".", help="katalog na pliki CSV")
    ap.add_argument("--workers", type=int, default=1, help="procesy dla --experiment (1 = sekwencyjnie)")
    a = ap.parse_args(argv)

    geo = open(a.geojson, encoding="utf-8").read() if a.geojson else None
    import os

    def save(name, rows):
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(to_csv(name, rows))
        print("zapisano", path, "(%d wierszy)" % len(rows))

    if a.test:
        res = run_self_tests()
        for n, ok, msg in res:
            print(("OK   " if ok else "FAIL ") + n + ("" if ok else "  -> " + msg))
        failed = sum(not ok for _, ok, _ in res)
        print("%d/%d testów przeszło" % (len(res) - failed, len(res)))
        return 1 if failed else 0
    if a.experiment:
        t0 = time.time()
        overrides = {k: _parse_value(v) for k, v in (s.split("=", 1) for s in a.set)}
        kw = dict(repeat=a.repeat, end_cycle=a.end_cycle, geojson=geo, seed=a.seed, overrides=overrides)
        b = (run_batch_parallel(a.experiment, workers=a.workers, **kw) if a.workers and a.workers > 1
             else run_batch(a.experiment, **kw))
        print("%s: %d przebiegów, %.1f s" % (a.experiment, b.total, time.time() - t0))
        for name, rows in batch_outputs(b):
            save(name, rows)
        return 0
    if a.gui_demo:
        overrides = {k: _parse_value(v) for k, v in (s.split("=", 1) for s in a.set)}
        m = Model(Params(**overrides), seed=a.seed, geojson=geo)
        for w in m.warnings:
            print(w)
        t0 = time.time()
        m.run(a.cycles)
        dt = time.time() - t0
        print("cykli: %d, gier: %d, C/D: %d/%d, %.2f ms/cykl" % (m.cycle, m.nb_game, m.nb_moves_C,
                                                                m.nb_moves_D, 1000 * dt / max(1, m.cycle)))
        for ch in CHARACTERS:
            if any(p.character == ch for p in m.players):
                print("  %-8s średnio %.1f pkt/1000 gier" % (ch, m.mean_for(ch)))
        if m.game_log:
            save("PD.csv", m.game_log)
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
