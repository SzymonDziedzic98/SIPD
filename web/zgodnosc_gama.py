"""Test zgodności kodu: models/SIPD.gaml i web/sipd.py na tych samych losowaniach, gra po grze.

GAMA i Python mają różne generatory, więc zwykły przebieg porównuje się tylko statystycznie. Tutaj obie wersje
dostają ten sam ciąg liczb losowych (generator Wichmanna-Hilla, same liczby całkowite < 2^31), a każde losowanie
w GAML (flip, one_of, rnd, gauss, shuffle, among, rnd_choice) jest w KOPII modelu podmienione na odczyt z tego ciągu.
Pliki models/SIPD.gaml i web/sipd.py się nie zmieniają. Jeżeli reguły, ich kolejność i liczba losowań są takie same,
dziennik gier (numer, cykl, kto z kim, ruchy, wyniki) i położenia na końcu są identyczne; pierwsza różnica
pokazuje regułę, która się nie zgadza.

Użycie: python3 web/zgodnosc_gama.py GAMA_HOME KATALOG_WYNIKOW [przypadek ...]
Zmienne: CYCLES (domyślnie 2000), JVMS (4), LIMIT_S (900). PARK = ścieżka GeoJSON dla przypadków „park_”;
HW3_PARK = plik GeoJSON parku z warstwami roads, entrances i bypass dla przypadków „hw3_” (bez niego są pomijane);
POZA_SWIATEM = 1: w kopii testowej sąsiedzi spoza granicy świata są dobierani osobno (zob. docs/zgodnosc_gaml_python.md);
TRACE = do którego cyklu porównywać położenia agentów cykl po cyklu (domyślnie wcale)."""
import csv, json, math, os, re, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gama_export as ge
import sipd

GAML = os.path.join(HERE, "..", "models", "SIPD.gaml")
MIX = dict(unlimited_games=True, nb_QLEARN=0, nb_AQLEARN=0, nb_TFT=8, nb_ALLC=8, nb_ALLD=8, nb_FTFT=8, nb_TF2T=8, nb_GRIM=8, nb_WSLS=8)


# ---------- wspólny ciąg losowań: Python ----------
class Stream:
    """Zastępuje random.Random; wszystkie generatory modelu czytają z jednego ciągu, w kolejności wywołań."""
    def __init__(self):
        self.x, self.y, self.z = 1, 2, 3
        self.n = 0

    def random(self):
        self.n += 1
        self.x = 171 * self.x % 30269
        self.y = 172 * self.y % 30307
        self.z = 170 * self.z % 30323
        t = self.x / 30269.0 + self.y / 30307.0 + self.z / 30323.0
        return t - int(t)

    def uniform(self, a, b):
        return a + (b - a) * self.random()

    def gauss(self, m, s):
        t = 0.0
        for _ in range(12):
            t += self.random()
        return m + s * (t - 6.0)

    normalvariate = gauss

    def expovariate(self, lam):
        return -math.log(1.0 - self.random()) / lam

    def _sorted(self, seq):
        """Kolejność elementów wspólna z GAML: węzły sieci wg współrzędnych, gracze wg numeru."""
        seq = list(seq)
        if seq and isinstance(seq[0], tuple):                      # krawędzie (węzeł, węzeł)
            k = lambda i: self.net.vertices[i][0] + 0.000123 * self.net.vertices[i][1]
            return sorted(seq, key=lambda e: k(e[0]) + k(e[1]))
        if seq and isinstance(seq[0], int):
            v = self.net.vertices
            return sorted(seq, key=lambda i: v[i][0] + 0.000123 * v[i][1])
        return sorted(seq, key=lambda q: q.idx) if seq and hasattr(seq[0], "idx") else seq

    def choice(self, seq):
        seq = self._sorted(seq)
        return seq[int(self.random() * len(seq))]

    def choices(self, seq, weights):
        u = self.random() * sum(weights)
        acc = 0.0
        for c, w in zip(seq, weights):
            acc += w
            if u < acc:
                return [c]
        return [seq[-1]]

    def shuffle(self, l):
        if l and isinstance(l[0], tuple):
            l[:] = self._sorted(l)
        for i in range(len(l) - 1, 0, -1):
            j = int(self.random() * (i + 1))
            l[i], l[j] = l[j], l[i]

    def sample(self, seq, k):
        l = list(seq) if isinstance(seq, range) else self._sorted(seq)      # range = numery graczy
        self.shuffle(l)
        return l[:k]

    def randint(self, a, b):
        return a + int(self.random() * (b - a + 1))

    def randrange(self, a, b=None):
        return int(self.random() * a) if b is None else a + int(self.random() * (b - a))


# ---------- wspólny ciąg losowań: kopia GAML ----------
RP = """	int rp_x <- 1; int rp_y <- 2; int rp_z <- 3; int rp_n <- 0;
	float rp_u {
		rp_n <- rp_n + 1;
		rp_x <- (171 * rp_x) mod 30269; rp_y <- (172 * rp_y) mod 30307; rp_z <- (170 * rp_z) mod 30323;
		float t <- rp_x / 30269.0 + rp_y / 30307.0 + rp_z / 30323.0;
		return t - floor(t);
	}
	bool rp_flip(float p) { return rp_u() < p; }
	float rp_r(float a, float z) { return a + (z - a) * rp_u(); }
	int rp_i(int a, int z) { return a + int(floor(rp_u() * (z - a + 1))); }
	float rp_g(float m, float s) { float t <- 0.0; loop times: 12 { t <- t + rp_u(); } return m + s * (t - 6.0); }
	player rp_pl(list<player> l) { list<player> q <- l sort_by each.index; return q[int(floor(rp_u() * length(q)))]; }
	string rp_st(list<string> l) { return l[int(floor(rp_u() * length(l)))]; }
	float rp_key(point a) { return a.x + 0.000123 * a.y; }
	int rp_in(list<int> l0) { list<int> l <- l0 sort_by rp_key(nodes[each]); return l[int(floor(rp_u() * length(l)))]; }
	point rp_pt(list<point> l0) { list<point> l <- l0 sort_by rp_key(each); return l[int(floor(rp_u() * length(l)))]; }
	point rp_w(map<point, float> w) {
		float u <- rp_u() * sum(w.values);
		float acc <- 0.0;
		loop k over: w.keys { acc <- acc + w[k]; if u < acc { return k; } }
		return last(w.keys);
	}
	list<player> rp_sh(list<player> l) {
		list<player> q <- copy(l);
		loop i from: length(q) - 1 to: 1 step: -1 {
			int j <- int(floor(rp_u() * (i + 1)));
			player t <- q[i]; q[i] <- q[j]; q[j] <- t;
		}
		return q;
	}
	list<int> rp_shi(list<int> l) {
		list<int> q <- l sort_by rp_key(nodes[each]);
		loop i from: length(q) - 1 to: 1 step: -1 {
			int j <- int(floor(rp_u() * (i + 1)));
			int t <- q[i]; q[i] <- q[j]; q[j] <- t;
		}
		return q;
	}
	list<path_segment> rp_she(list<path_segment> l) {
		list<path_segment> q <- l sort_by (rp_key(first(each.shape.points)) + rp_key(last(each.shape.points)));
		loop i from: length(q) - 1 to: 1 step: -1 {
			int j <- int(floor(rp_u() * (i + 1)));
			path_segment t <- q[i]; q[i] <- q[j]; q[j] <- t;
		}
		return q;
	}
	list<list<point>> rp_shc(list<list<point>> l) {
		list<list<point>> q <- l sort_by (rp_key(each[0]) + rp_key(each[1]));
		loop i from: length(q) - 1 to: 1 step: -1 {
			int j <- int(floor(rp_u() * (i + 1)));
			list<point> t <- q[i]; q[i] <- q[j]; q[j] <- t;
		}
		return q;
	}
	reflex rp_trace when: cycle <= @TRACE@ {
		loop p over: player {
			save [cycle, p.name, p.location.x, p.location.y, p.energy, rp_n] rewrite: false to: "../results/trace.csv" format: "csv" header: false;
		}
	}
	reflex rp_end when: cycle = end_cycle {
		loop p over: player {
			save [p.name, p.location.x, p.location.y, p.character, p.energy, p.score, p.nb_games, p.in_park, rp_n]
				rewrite: false to: "@POS@" format: "csv" header: false;
		}
	}
"""
ONE_OF = {"fam": "pl", "rel": "pl", "tops": "pl", "nearby": "pl", "evolvable_characters": "st", "entrances": "in",
          "entrances - cur": "in", "cands": "in", "bank_nodes": "pt"}


def with_stream(g, pos):
    """Kopia GAML z losowaniami z ciągu. Nieznane miejsce losowania przerywa test."""
    i = g.index("\nexperiment ")
    s, tail = g[:i], g[i:]
    s = "\n".join(ln for ln in s.split("\n") if not ln.lstrip().startswith("//"))

    def one(m):
        x = m.group(1)
        if x == "pool":
            x_kind = "in" if s[:m.start()].rfind("list<int> pool") > s[:m.start()].rfind("list<player> pool") else "pl"
        else:
            x_kind = ONE_OF[x]
        return "world.rp_%s(%s)" % (x_kind, x)
    s = re.sub(r"\bone_of\(([^()]*)\)", one, s)
    s = re.sub(r"\bflip\(", "world.rp_flip(", s)
    s = re.sub(r"\bgauss\(", "world.rp_g(", s)
    s = re.sub(r"\brnd\(1\.0\)", "world.rp_u()", s)
    s = re.sub(r"\brnd\((\d+, \d+)\)", r"world.rp_i(\1)", s)
    s = re.sub(r"\brnd\(", "world.rp_r(", s)
    s = s.replace("rnd_choice(weights)", "world.rp_w(weights)")
    s = s.replace("k among pool", "copy_between(world.rp_shi(pool), 0, k)")
    s = s.replace("k among list(player)", "copy_between(world.rp_sh(list(player)), 0, k)")
    s = re.sub(r"\bshuffle\((player where|list\(player\))", r"world.rp_sh(\1", s)
    s = s.replace("shuffle(list(path_segment))", "world.rp_she(list(path_segment))").replace("shuffle(cand)", "world.rp_shc(cand)")
    left = re.findall(r"[^\n]*\b(?:flip|rnd|gauss|one_of|shuffle|rnd_choice|among)\b(?:\(| \w+)[^\n]*", re.sub(r"//[^\n]*|rp_\w+", "", s))
    if left:
        raise ValueError("GAML: losowanie spoza ciągu: %s" % left[:3])
    # kolejność sąsiadów węzła jest w obu wersjach dowolna: w teście wspólna, wg współrzędnych
    a = "map<point, float> weights <- map<point, float>([]);\n\t\tloop c over: candidates {"
    assert s.count(a) == 1
    s = s.replace(a, a.replace("candidates {", "(candidates sort_by (each.x + 0.000123 * each.y)) {"))
    a = "create player {\n"
    assert s.count(a) == 1
    # port losuje przy tworzeniu gracza także kierunek i położenie
    s = s.replace(a, a + "\t\t\t\t\twander_heading <- world.rp_u() * 360.0;\n\t\t\t\t\tfloat rp_px <- world.rp_u() * world.shape.width;\n"
                  "\t\t\t\t\tlocation <- {rp_px, world.rp_u() * world.shape.height};\n")
    s = re.sub(r"\n\s*write \"\" \+ nb_game[^\n]*", "", s)
    if os.environ.get("POZA_SWIATEM") == "1":        # at_distance w GAMA gubi czasem agenta poza granicą świata (obejście)
        a = "((player at_distance(vision_radius)) - [self])"
        assert a in s
        s = s.replace(a, "(remove_duplicates((player at_distance(vision_radius)) + (player where ((each.location.x < 0 or each.location.y < 0 "
                      "or each.location.x > world.shape.width or each.location.y > world.shape.height) and each distance_to self <= vision_radius))) - [self])")
    s = re.sub(r"\tbool log_games <- [^;]*;", "\tbool log_games <- true;", s)
    a = "\treflex track_forgets {\n"                  # po group_sync, przed pozostałymi refleksami global
    assert s.count(a) == 1
    s = s.replace(a, RP.replace("@POS@", pos).replace("@TRACE@", os.environ.get("TRACE", "-1")) + a)
    return s + tail


# ---------- przypadki ----------
def cases():
    # agenci z jednego węzła idą co 2 m, więc przy promieniu 10 m odległość bywa równa promieniowi co do zaokrąglenia
    # i wynik zależy od ostatniej cyfry; promień 10,37 m usuwa takie remisy z testu (reguł nie zmienia)
    net = dict(real_env=True, network_cleanup=True, vision_radius=10.37)
    wm = dict(MIX, well_mixed=True)
    ev = dict(evolution_on=True, evolution_interval=100, mutation_rate=0.01)
    kin = dict(ev, kin_on=True, payoff_mode="donation", nb_TFT=0, nb_FTFT=0, nb_TF2T=0, nb_GRIM=0, nb_WSLS=0,
               nb_ALLC=30, nb_ALLD=30, evolvable_characters=["ALLC", "ALLD"], family_size=6)
    count = dict(person_export=True, person_every=7, warmup=200)
    P = os.path.join(HERE, "parki")
    # ławki i odcinki parku Staszica z polami słońca, cienia, hałasu, atraktorów i pr; tylko z siecią "plik_"
    data = dict(rest_on=True, frail_share=0.3, aided_share=0.1, thermal_file=os.path.join(P, "termika", "thermal_hourly.csv"),
                rest_zone_file=os.path.join(P, "prospect_refuge", "park_staszica_lawki_pr.geojson"), thermal_full_day=False)
    visits = dict(MIX, rest_on=True, frail_share=0.2, aided_share=0.2, movement_mode="destinations", bank_on=True,
                  visit_mode="agent", visit_profile_on=True, thermal_full_day=False, bank_mean_stay=60,
                  bank_present_share=0.6, visit_share_ref="share", unlimited_games=True)
    return {
        "wm_klasyczne": wm,
        "wm_ewolucja": dict(wm, **ev),
        "wm_dunbar": dict(wm, dunbar_limit=5, **ev),
        "wm_kin": dict(wm, **dict(kin, kin_matching_prob=0.5, fitness_mode="inclusive")),
        "wm_strategy": dict(wm, **dict(kin, kin_matching_prob=0.5, kin_matching_mode="strategy", kin_strategy_correlation=0.5)),
        "siec_ruch": dict(MIX, **net),
        "siec_ewolucja": dict(MIX, dunbar_limit=5, **dict(net, **ev)),
        "siec_kin": dict(MIX, **dict(net, **dict(kin, kin_spatial_clustering=0.7, kin_imitation_bias=0.3))),
        "siec_uczace": dict(MIX, nb_QLEARN=10, nb_AQLEARN=10, **net),
        "siec_przenoszenie": dict(MIX, move_carry_over=True, player_speed=25.0, **net),
        "siec_najlepszy": dict(MIX, update_rule="imitate_best", **dict(net, **ev)),
        "siec_async": dict(MIX, update_timing="async", **dict(net, **ev)),
        "limit_gier": dict(MIX, unlimited_games=False, **net),
        "siec_strefy": dict(MIX, rest_on=True, frail_share=0.3, **net),
        "siec_rozrzedzona": dict(MIX, network_variant="fragmented", **net),
        "siec_skroty": dict(MIX, network_variant="connected", **net),
        "siec_odl_sieciowa": dict(MIX, partner_distance="network", **net),
        "siec_cele": dict(MIX, rest_on=True, frail_share=0.3, movement_mode="destinations", dest_dwell=20, **net),
        "siec_przechodzacy": dict(MIX, rest_on=True, frail_share=0.3, movement_mode="destinations", through_share=0.4,
                                  through_run_share=0.3, through_bike_share=0.3, fast_play="skip", arrival_energy="distance", **net),
        "siec_bank": dict(MIX, rest_on=True, frail_share=0.3, movement_mode="destinations", bank_on=True, bank_mean_stay=60, **net),
        "siec_wyczerpanie": dict(MIX, rest_on=True, frail_share=0.3, aided_share=0.2, exhaust_on=True, exhaust_stand_on=True,
                                 rest_zone_count=2, player_speed=6.0, fatigue_regular_mean=0.5, **net),
        "siec_wizyty": dict(visits, **net),
        "siec_wizyty_wyjscie": dict(visits, exhaust_on=True, exhaust_leave_on=True, player_speed=8.0, fatigue_aided_mean=3.0, fatigue_frail_mean=2.0,
                                    rest_zone_count=1, visit_memory_on=True, **net),
        "siec_grupy": dict(MIX, rest_on=True, frail_share=0.3, group_on=True, child_share=0.4, bench_choice_on=True, **net),
        "siec_grupy_wizyty": dict(visits, group_on=True, child_share=0.4, visit_child_alone_share=0.1, sex_on=True, **net),
        "bez_sieci": dict(MIX, real_env=False, network_cleanup=False, world_size=150, vision_radius=10.37),
        "siec_rozbite_okna": dict(MIX, nb_QLEARN=10, nb_AQLEARN=10, broken_windows_sensitivity=0.5, **net),
        "siec_termika": dict(MIX, thermal_on=True, thermal_full_day=False, rest_on=True, frail_share=0.3, aided_share=0.1, **net),
        "plik_slonce": dict(MIX, thermal_on=True, thermal_scenario="upal", route_sun_on=True, dwell_shade_on=True, bench_choice_on=True,
                            **dict(net, **data)),
        "plik_wiosna": dict(MIX, thermal_on=True, thermal_month=4, route_sun_on=True, **dict(net, **data)),
        "plik_srodowisko": dict(MIX, noise_on=True, att_on=True, att_stop_on=True, pr_on=True, bench_choice_on=True, **dict(net, **data)),
        "plik_wszystko": dict(visits, **dict(net, **dict(data, thermal_on=True, visit_weather_on=True, noise_on=True, noise_visit_beta=0.05,
                              air_on=True, air_file=os.path.join(P, "srodowisko", "air_hourly.csv"), pr_on=True, dark_visit_on=True,
                              visit_heat_stay_on=True, group_on=True, child_share=0.3, sex_on=True, exhaust_on=True))),
        "siec_halas": dict(MIX, rest_on=True, frail_share=0.3, noise_on=True, att_on=True, **net),
        "siec_plec": dict(MIX, rest_on=True, frail_share=0.3, sex_on=True, **net),
        # licznik osób w komórkach (person_cells.csv): grupy z dziećmi i cele, wizyty, odpoczynek na stojąco
        "siec_licznik_cele": dict(MIX, rest_on=True, frail_share=0.3, group_on=True, child_share=0.4, movement_mode="destinations",
                                  dest_dwell=40, through_share=0.2, **dict(net, **count)),
        "siec_licznik_wizyty": dict(visits, group_on=True, child_share=0.4, exhaust_on=True, exhaust_stand_on=True, **dict(net, **count)),
        "hw3_baza": {}, "hw3_cele50": dict(dest_share=0.5), "hw3_grupy_cele50": dict(dest_share=0.5, group_on=True),
        "hw3_razem_cele50": dict(dest_share=0.5, group_on=True, visit_profile_on=True, visit_mode="agent", thermal_month=6, clock_start_hour=10.0,
                                 clock_end_hour=20.0, visit_day_type="free", rest_on=True, frail_share=0.3, speed_factor_frail=0.8),
        "siec_lawki": dict(MIX, rest_on=True, frail_share=0.3, aided_share=0.1, bench_choice_on=True, **net),
    }


def hw3(over, cycles):
    """Ustawienia map przewidywanej liczby osób (HW3, runda 24 i 50 dyskusji ekspertów) dla parku HW3_PARK -> (parametry, sieć).
    Różnice wobec map: promień 30,37 m (remisy) i warmup skrócony, gdy przebieg jest krótszy niż 6000 cykli."""
    park = os.environ["HW3_PARK"]
    with open(park, encoding="utf-8") as f:
        d = json.load(f)
    d["features"] = [x for x in d["features"] if x["properties"].get("layer") == "roads"]
    geo = json.dumps(d)
    net = sipd.PathNetwork.from_geojson(geo, drop_loops=True)
    km = sum(sipd._polyline_length(pl) for a in net.adj for pl in net.adj[a].values()) / 2 / 1000
    p = dict(sipd.BATCH_EXPERIMENTS["PM4_heatmap"]["params"], compat_N=round(round(km * 20) / 0.25), bank_on=True, bank_present_share=0.25,
             bank_mean_stay=2400, player_speed=2.0, network_variant="baseline", network_cleanup=True, movement_mode="destinations",
             dest_share=0.0, dest_count=max(3, round(km)), dest_placement="dispersed", entrance_file=park, entrance_dist=20.0, bypass_on=True,
             through_share=0.25, evolution_on=False, vision_radius=30.37, person_export=True, net_path_sources=100000,
             thermal_full_day=False)              # inaczej moduł 5c wydłuża przebieg do pełnej doby i licznik zapisuje dopiero wtedy
    if cycles < 6000:
        p["warmup"] = cycles // 4
    if over.get("rest_on"):
        p["rest_zone_count"] = max(2, round(10 * km))
    return dict(p, **over), geo


def run_gama(gama, out, sims, jvms=int(os.environ.get("JVMS", 4)), limit=int(os.environ.get("LIMIT_S", 900))):
    """sims: [(plik modelu, cykle)]. Kilka JVM, w każdej symulacje po kolei (-hpc 1): kilka symulacji naraz w jednej
    JVM gubi w GAMA 2025.6.4 argumenty akcji („target agent is nil”) i zawiesza proces (24.12.2026)."""
    procs = []
    for j in range(min(jvms, len(sims))):
        d = os.path.join(out, "jvm%d" % j)
        os.makedirs(d, exist_ok=True)
        plan = os.path.join(d, "plan.xml")
        with open(plan, "w") as f:
            f.write("<Experiment_plan>\n")
            for i, (model, cycles) in enumerate(sims[j::jvms]):
                f.write('<Simulation id="%d" sourcePath="%s" finalStep="%d" experiment="%s" seed="1"><Parameters/><Outputs/></Simulation>\n'
                        % (i + 1, model, cycles + 1, ge.EXPERIMENT))
            f.write("</Experiment_plan>\n")
        log = open(os.path.join(d, "gama.log"), "w")
        procs.append(subprocess.Popen(["bash", os.path.join(gama, "headless", "gama-headless.sh"), "-hpc", "1", plan, os.path.join(d, "out")],
                                      cwd=d, stdout=log, stderr=log, start_new_session=True))
    t = time.time()
    while any(q.poll() is None for q in procs) and time.time() - t < limit:
        time.sleep(0.5)
    for q in procs:
        if q.poll() is None:
            os.killpg(q.pid, signal.SIGTERM)
            q.wait()


def run_python(params, geo):
    st = Stream()
    P = sipd.Params(**params)                    # sieć przed podmianą: syntetyczna też losuje, a GAMA dostaje ją w SHP
    net = (sipd.PathNetwork.from_geojson(geo, drop_loops=P.network_cleanup, crs=P.geojson_crs) if geo
           else sipd.PathNetwork.synthetic(n=P.synthetic_grid, spacing=P.synthetic_spacing))

    st.net = net

    class Shim:
        Random = staticmethod(lambda *_a: st)
        randrange = staticmethod(lambda *_a: 0)
    old, sipd.random = sipd.random, Shim
    old_w = sipd.Player.weighted_next_node
    sipd.Player.weighted_next_node = lambda self, c: old_w(self, sorted(
        c, key=lambda v: self.model.network.vertices[v][0] + 0.000123 * self.model.network.vertices[v][1]))
    try:
        m = sipd.Model(dict(params), seed=1, network=net)
        m.run(m.p.end_cycle + 1)
    finally:
        sipd.random, sipd.Player.weighted_next_node = old, old_w
    return m, st


def rows(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [r for r in csv.reader(f) if r and not r[0].startswith("nb_game")]


def same(a, b, tol):
    a = re.sub(r"^player\((\d+)\)$", r"player\1", str(a))
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return str(a).strip("'\"").lower() == str(b).strip("'\"").lower()


def compare_row(m, d, h):
    """Wiersz wyników (compat_results.csv): wszystkie kolumny poza seedem -> lista różnic."""
    with open(os.path.join(d, "results", "compat_results_%s.csv" % h)) as f:
        g = [r for r in csv.reader(f) if r and "share_ALLD" not in r][-1]
    p = m.compat_rows[-1]
    if len(g) != len(p):
        return ["liczba kolumn: GAMA %d, Python %d" % (len(g), len(p))]
    return ["%s: GAMA %s, Python %s" % (k, x, y) for k, x, y in zip(sipd.COMPAT_HEADER, g, p)
            if k != "seed" and not same(x, y, 1e-6)
            # świat bez sieci: GAML wpisuje opis nieużywanej sieci, port „n/a” (samo sprawozdanie, nie reguła)
            and (m.p.real_env or not (k.startswith("net_") or k == "network_variant"))]


def compare_persons(m, d, h):
    """person_cells.csv: te same komórki i te same liczby osób -> lista różnic."""
    g = {(int(r[3]), int(r[4])): [int(v) for v in r[5:]] for r in rows(os.path.join(d, "results", "person_cells_%s.csv" % h))}
    p = {(r[3], r[4]): r[5:] for r in m.person_rows}
    if not p:
        return ["person_cells: brak zliczeń w Pythonie"]
    # drugi sposób liczenia, niezależny od modelu: wzór na komórkę ze skryptów HW3 na położeniach po każdym kroku
    if {k: v[1:4] for k, v in p.items()} != m.persons_outside:
        return ["person_cells: licznik w porcie różni się od zliczenia z zewnątrz"]
    return ["person_cells %s: GAMA %s, Python %s" % (k, g.get(k), p.get(k)) for k in sorted(set(g) | set(p)) if g.get(k) != p.get(k)]


def count_outside(m):
    """Zliczenie jak w skryptach map HW3 (runda 50): po kroku, z zewnątrz modelu."""
    if not hasattr(m, "persons_outside"):
        m.persons_outside = {}
    if m.p.person_export and m.p.warmup < m.cycle <= m.p.end_cycle and m.cycle % m.p.person_every == 0:
        cw, ch = m.width / m.p.grid_cols, m.height / m.p.grid_rows
        for a in list(m.players) + list(m.children):
            if a.in_park:
                k = (min(int(a.location[0] / cw), m.p.grid_cols - 1), min(int(a.location[1] / ch), m.p.grid_rows - 1))
                c = m.persons_outside.setdefault(k, [0, 0, 0])
                c[0] += 1
                c[1] += not a.resting
                c[2] += not a.resting and getattr(a, "dwell_left", 0) <= 0


def compare(m, st, games, pos):
    if games and all(v.strip() == "nil" for v in games[-1]):       # wiersz urwany przy zatrzymaniu symulacji
        games = games[:-1]
    games = [g for g in games if int(g[1]) <= m.p.end_cycle]     # GAMA bywa zatrzymana w trakcie następnego cyklu
    n = min(len(games), len(m.game_log))
    bad = next((i for i in range(n) if not all(same(x, y, 1e-6) for x, y in zip(games[i], m.game_log[i]))), None)
    if bad is not None:
        return False, "pierwsza różnica w grze %d: GAMA %s | Python %s" % (bad + 1, games[bad], m.game_log[bad])
    if len(games) != len(m.game_log):
        return False, "liczba gier: GAMA %d, Python %d (wspólne są zgodne)" % (len(games), len(m.game_log))
    # w GAMA stan jest zapisany na początku ostatniego cyklu, a Python kończy po nim: porównanie położeń w MID
    exp = m.mid
    if len(pos) != len(exp):
        return False, "stan końcowy: GAMA %d wierszy, Python %d" % (len(pos), len(exp))
    dmax = 0.0
    for g, p in zip(pos, exp):
        dmax = max(dmax, abs(float(g[1]) - p[1]), abs(float(g[2]) - p[2]), abs(float(g[4]) - p[4]))
        if not all(same(x, y, 1e-6) for x, y in zip(g, p)):
            return False, "stan końcowy: GAMA %s | Python %s" % (g, p)
    return True, "gier %d, losowań %d, największa różnica położenia/energii %.1e" % (n, int(pos[0][8]), dmax)


def main(gama, out, names):
    out = os.path.abspath(out)
    src = open(GAML, encoding="utf-8").read()
    cs, sims, runs = cases(), [], []
    cycles = int(os.environ.get("CYCLES", 2000))
    park = os.environ.get("PARK", os.path.join(HERE, "parki", "park_staszica.geojson"))
    if not names:
        names = [k for k in cs if not k.startswith("hw3_") or "HW3_PARK" in os.environ]
    for name in names:
        src_net = (park if name.startswith("park_") else
                   os.path.join(HERE, "parki", "termika", "park_staszica_sciezki_cien.geojson") if name.startswith("plik_") else None)
        geo = open(src_net, encoding="utf-8").read() if src_net else None
        case = cs[name.replace("park_", "siec_", 1) if name.startswith("park_") else name]
        if name.startswith("hw3_"):
            case, geo = hw3(case, cycles)
        P = dict(sipd.Params(**dict(case, end_cycle=cycles, log_games=True, compat_export=True)).as_dict())
        files, report, info = ge.build(sipd, P, geo, src, lambda q: open(q, encoding="utf-8").read())
        d = os.path.join(out, name)
        for sub in ("models", "includes", "results"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        for f in os.listdir(os.path.join(d, "results")):
            os.remove(os.path.join(d, "results", f))
        model = info["model_file"]
        files[model] = with_stream(files[model], "../results/pos.csv")
        for fn, data in files.items():
            with open(os.path.join(d, fn), "wb") as f:
                f.write(data.encode() if isinstance(data, str) else data)
        sims.append((os.path.join(d, model), cycles))
        runs.append((name, P, geo, d, info["hash"], [r[0] for r in report if r[2] == "python"]))
    t = time.time()
    run_gama(gama, out, sims)
    print("GAMA: %d przebiegów w %.0f s" % (len(sims), time.time() - t))
    ok = 0
    for name, P, geo, d, h, only_py in runs:
        step0 = sipd.Model.step

        def step(self):
            if self.cycle <= int(os.environ.get("TRACE", -1)):
                self.trace = getattr(self, "trace", []) + [(self.cycle, p.name, p.location[0], p.location[1], p.energy, self.rng.n) for p in self.players]
            if self.cycle == self.p.end_cycle:
                self.mid = [(p.name, p.location[0], p.location[1], p.character, p.energy, p.score, p.nb_games, p.in_park, self.rng.n)
                            for p in self.players]
            step0(self)
            count_outside(self)
        sipd.Model.step = step
        try:
            m, st = run_python(P, geo)
        finally:
            sipd.Model.step = step0
        good, txt = compare(m, st, rows(os.path.join(d, "results", "PD_%s.csv" % h)), rows(os.path.join(d, "results", "pos.csv")))
        diff = compare_row(m, d, h) if good else []
        if good and m.p.person_export:
            diff += compare_persons(m, d, h)
            txt += ", osoby w %d komórkach (%d zliczeń)" % (len(m.person_rows), sum(r[6] for r in m.person_rows))
        if diff:
            good, txt = False, "przebieg zgodny, ale inne miary: " + "; ".join(diff[:6])
        ok += good
        for g, p in zip(rows(os.path.join(d, "results", "trace.csv")), getattr(m, "trace", [])):
            if not all(same(x, y, 1e-6) for x, y in zip(g, p)):
                print("   ślad (cykl, agent, x, y, energia, losowań): GAMA %s | Python %s" % (g, p))
                break
        print("%-18s %s  %s" % (name, "IDENTYCZNE" if good else "RÓŻNE", txt), flush=True)
    print("Zgodne: %d z %d" % (ok, len(runs)))
    return ok == len(runs)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(0 if main(sys.argv[1], sys.argv[2], sys.argv[3:]) else 1)
