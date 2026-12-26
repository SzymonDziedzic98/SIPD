/**
* Name: PD
* Based on the internal skeleton template.
* Author: szydzi7681
* Tags:
*/

model PD

global {
	/** Insert the global definitions, variables and actions here */
	string network_file <- "../includes/gis/drogi.geojson";   // sieć ścieżek (też pliki z QGIS; później labirynt)
	// granica świata (obwiednia); "" = obwiednia sieci. Sieć syntetyczna portu ma świat szerszy niż węzły (pakiet daje plik)
	string boundary_file <- "";
	file park_boundary_shapefile <- file(boundary_file = "" ? network_file : boundary_file);
	file park_paths_shapefile <- file(network_file);
	graph path_network;

	bool real_env <- true;
	bool port_wander <- true;              // ruch bez sieci jak w porcie; false = wander z GAMA (do 24.12.2026)
	bool unlimited_games <- false;

	bool show_social_links <- true;
	float social_link_threshold <- 0.3;

	int nb_game <- 0;
	map<string, game> active_pairs <- [];

	list<string> characters <- ["TFT","QLEARN","AQLEARN","ALLC","ALLD","FTFT","TF2T","GRIM","WSLS"];
	list<string> character_pool;

	int nb_QLEARN <- 0;
	int nb_AQLEARN <- 0;
	int nb_TFT <- 0;
	int nb_ALLC <- 0;
	int nb_ALLD <- 0;
	int nb_FTFT <- 0;
	int nb_TF2T <- 0;
	int nb_GRIM <- 0;
	int nb_WSLS <- 0;

	float env_influence_qlearn <- 0.0;
	float social_sensitivity_aqlearn <- 0.0;
	float social_learning_boost_aqlearn <- 0.0;
	float movement_sensitivity <- 2.0;
	float broken_windows_sensitivity <- 0.0;
	float disorder_bump_dd <- 0.15;   // obopólna, jawna defekcja - mocniejszy sygnał
	float disorder_bump_d <- 0.08;    // pojedyncza defekcja
	float disorder_decay <- 0.98;
	bool decay_before_players <- true;     // kolejność jak w porcie; false = GAML do 24.12.2026 (wygaszanie po ruchu graczy)
	bool disorder_clamp <- false;     // true: disorder ograniczony do [0, 1] (bez tego rośnie bez limitu)
	int generalization_threshold <- 3;

	string base_character_qlearn <- "TFT";
	float character_strength_qlearn <- 0.0;
	float anchor_decay_rate <- 0.15;  // wykładniczy zanik kotwicy - ustaliliśmy, że lepiej pasuje do "punktu krytycznego" niż harmoniczny

	float disorder_bump_for(string m1, string m2) {
	    if m1 = "D" and m2 = "D" { return disorder_bump_dd; }
	    if m1 = "D" or m2 = "D" { return disorder_bump_d; }
	    return 0.0;
	}

	float recent_defection_rate(int window) {
	    list<string> recent_moves <- [];
	    loop p over: player {
	        loop lst over: p.my_moves_per_other.values {
	            recent_moves <- recent_moves + last(min(window, length(lst)), lst);
	        }
	    }
	    if empty(recent_moves) { return 0.0; }
	    int d_count <- length(recent_moves where (each = "D"));
	    return d_count / length(recent_moves);
	}

	int end_cycle <- 50000;
	string variant_name <- "unset";
	bool log_games <- true;  // zapis każdej gry do konsoli i PD.csv - wyłączane w batchach

	// --- diagnostyka: odcisk przebiegu (test regresyjny nr 1) i pomiar wydajności ---
	// nic tu nie losuje i nie wpływa na dynamikę
	int nb_moves_C <- 0;
	int nb_moves_D <- 0;
	int nb_exploitations <- 0;        // gry C-D: jedna strona wyzyskana (miara zysku oszustów, P3)
	bool regression_export <- false;
	int regression_cycle <- 2000;
	bool perf_log <- false;
	int perf_interval <- 100;
	float perf_last_time <- 0.0;

	float vision_radius <- 10.0;   // rdzeń zgodności 30 m (Fotios, Yang i Uttley 2015, s. 558–560)
	int world_size <- 10;

	geometry shape <- real_env ? envelope(park_boundary_shapefile) : square(world_size);

	// wypłaty jako float (słaby PD / snowdrift); wartości domyślne = wersja JASSS
	float payoff_R <- 5.0;
	float payoff_P <- 1.0;
	float payoff_T <- 9.0;
	float payoff_S <- 0.0;
	string game_type <- "PD";   // "PD": T>R>P>S, "weak_PD": T>R>P=S, "snowdrift": T>R>S>P

	// TFT/TF2T/WSLS przy pierwszym spotkaniu: false = losowo 50/50 (JASSS), true = C (klasycznie)
	bool classic_start_cooperate <- false;

	// --- Moduł 1: limit Dunbara ---
	int dunbar_limit <- 0;        // 0 = brak limitu (moduł wyłączony)
	int partner_window <- 500;    // okno (cykle) dla metryki "różni partnerzy na agenta"
	int nb_forgets_total <- 0;
	int nb_forgets_prev <- 0;
	int forgets_last_cycle <- 0;  // zapomnienia w poprzednim cyklu (reflex świata biegnie przed graczami)

	// udział gier C-D wśród wszystkich gier - do P3 (zysk oszustów przy zapominaniu)
	float exploitation_rate {
		return nb_game = 0 ? 0.0 : nb_exploitations / nb_game;
	}

	// średnio gier na jednego różnego partnera (miara "iterowania" gry); wymaga dużego partner_window
	// U4: met_count (nieprzycinany) zamiast last_met_cycle, które przycina distinct_partners_in_window
	float mean_games_per_partner {
		list<player> g <- player where (!empty(each.met_count));
		return empty(g) ? 0.0 : mean(g collect (each.nb_games / length(each.met_count)));
	}

	float mean_known_partners {
		return empty(player) ? 0.0 : mean(player collect length(each.known_others));
	}

	float mean_distinct_partners_window {
		return empty(player) ? 0.0 : mean(player collect each.distinct_partners_in_window());
	}

	// udział agentów, którzy w oknie spotkali więcej różnych partnerów niż dunbar_limit;
	// bliski 0 => limit w tej konfiguracji praktycznie nie działa
	float share_exceeding_dunbar {
		if empty(player) or dunbar_limit <= 0 { return 0.0; }
		return length(player where (each.distinct_partners_in_window() > dunbar_limit)) / length(player);
	}

	// Moduł 7: pierwszy refleks global = koniec poprzedniego cyklu: członkowie grup tam, gdzie lider (jak w porcie).
	// W trakcie cyklu członek dołącza dopiero we własnym kroku, więc inni widzą go do tego czasu w starym miejscu
	reflex group_sync when: group_active and group_sync_cycle_end {
		loop lead over: group_leads { ask lead { do group_push(); } }
	}

	// Licznik osób w komórkach (tylko odczyt stanu, bez losowań i zapytań przestrzennych; domyślnie wyłączony).
	// Po wygrzaniu (warmup) co person_every cykli, na początku cyklu, czyli w stanie po poprzednim: osoby w parku
	// (z przechodzącymi i dziećmi) w komórce siatki; na końcu przebiegu person_cells.csv, jak w porcie.
	bool person_export <- false;
	int person_every <- 20;
	int person_samples <- 0;                  // liczba obejść
	map<int, list<int>> person_acc <- [];     // komórka -> [osoby, bez odpoczywających, w ruchu, członkowie stojący z liderem w celu]

	reflex count_persons when: person_export and cycle > warmup and cycle mod person_every = 0 {
		person_samples <- person_samples + 1;
		float cw <- world.shape.width / grid_cols;
		float ch <- world.shape.height / grid_rows;
		loop p over: player {
			if p.in_park {
				int n <- 1 + length(p.ch_energy);      // dzieci są tam, gdzie lider, i odpoczywają razem z nim
				int k <- min(int(p.location.y / ch), grid_rows - 1) * grid_cols + min(int(p.location.x / cw), grid_cols - 1);
				list<int> acc <- (person_acc contains_key k) ? person_acc[k] : [0, 0, 0, 0];
				acc[0] <- acc[0] + n;
				if !p.resting {
					acc[1] <- acc[1] + n;
					// pobyt w celu ma tylko lider: członkowie i dzieci liczą się jako „w ruchu” (jak w mapach HW3),
					// a ostatnia kolumna pozwala ich odjąć
					acc[2] <- acc[2] + (p.dwell_left > 0 ? n - 1 : n);
					acc[3] <- acc[3] + (p.dwell_left > 0 ? n - 1 : ((p.group_lead != nil and p.group_lead.dwell_left > 0) ? 1 : 0));
				}
				person_acc[k] <- acc;
			}
		}
	}

	reflex export_person_cells when: person_export and cycle = end_cycle {
		loop k over: person_acc.keys sort_by each {
			list<int> a <- person_acc[k];
			save [variant_name, seed, well_mixed ? "n/a" : network_variant, k mod grid_cols, int(k / grid_cols), person_samples,
				a[0], a[1], a[2], a[3]] to: "../results/person_cells.csv" rewrite: false format: "csv" header: false;
		}
	}

	reflex track_forgets {
		forgets_last_cycle <- nb_forgets_total - nb_forgets_prev;
		nb_forgets_prev <- nb_forgets_total;
	}

	// --- Moduł 2: ewolucyjna zmiana strategii (imitacja Fermiego + mutacja) ---
	bool evolution_on <- false;
	int evolution_interval <- 100;   // co ile cykli
	float fermi_k <- 0.5;            // szum selekcji K
	float mutation_rate <- 0.0;
	// G1 (lektura 12.12): reguła i tryb aktualizacji; domyślne = dotychczasowy model
	string update_rule <- "fermi";     // "fermi" (losowy sąsiad, P Fermiego) | "imitate_best" (najlepszy sąsiad)
	string update_timing <- "sync";    // "sync" (decyzje na starych charakterach) | "async" (losowa kolejność, zmiana od razu)
	list<string> evolvable_characters <- ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"];
	bool well_mixed <- false;        // kontrola: pary i modele losowane z całej populacji, bez przestrzeni
	int nb_character_changes <- 0;

	// szeregi czasowe udziałów charakterów (osobny CSV, wiersz = próbkowany cykl)
	bool timeseries_export <- false;
	int sample_interval <- 100;
	int ts_prev_C <- 0;
	int ts_prev_D <- 0;

	float fermi_probability(float pi_model, float pi_self) {
		float x <- -(pi_model - pi_self) / fermi_k;
		if x > 50 { return 0.0; }
		if x < -50 { return 1.0; }
		return 1 / (1 + exp(x));
	}

	float share_of(string ch) {
		return empty(player) ? 0.0 : length(player where (each.character = ch)) / length(player);
	}

	// aktualizacja synchroniczna: najpierw wszystkie decyzje na starych charakterach i π, potem zmiana;
	// okno wypłat zerowane u wszystkich po aktualizacji
	reflex evolve when: evolution_on and cycle > 0 and every(evolution_interval) {
		do evolution_step();
	}

	action evolution_step {
		map<player, string> decisions <- map<player, string>([]);
		if update_timing != "async" {
			loop p over: player where (each.character in evolvable_characters and each.in_park) {
				decisions[p] <- p.update_choice();
			}
		}
		float allc0 <- 0.0;
		float sxy_k <- 0.0;
		float sxx_k <- 0.0;
		if kin_on {
			allc0 <- (player count (each.character = "ALLC")) / length(player);
			if blk_all[0] > 0 {
				sxy_k <- blk_all[3] - blk_all[1] * blk_all[2] / blk_all[0];
				sxx_k <- blk_all[4] - blk_all[1] * blk_all[1] / blk_all[0];
			}
		}
		if update_timing = "async" {
			// G1 async: losowa kolejność, każda zmiana widoczna od razu dla kolejnych decyzji
			list<player> order <- shuffle(player where (each.character in evolvable_characters and each.in_park));
			loop p over: order {
				if p.character in evolvable_characters {
					ask p { do change_character(update_choice()); }
				}
			}
		} else {
			loop p over: decisions.keys {
				string new_char <- decisions[p];
				ask p { do change_character(new_char); }
			}
		}
		if kin_on {
			// test Hamiltona w interwale: znak zmiany udziału ALLC vs znak (r̂_k·b − c)
			float d <- (player count (each.character = "ALLC")) / length(player) - allc0;
			float pred <- sxx_k > 1e-12 ? (sxy_k / sxx_k) * b - c : 0.0;
			if allc0 > 0 and allc0 < 1 and d != 0 and pred != 0 {
				p4_intervals <- p4_intervals + 1;
				if (d > 0) = (pred > 0) { p4_agree <- p4_agree + 1; }
			}
			do close_block(blk_all, fe_all);
			do close_block(blk_kin, fe_kin);
			do close_block(blk_win, fe_win);
		}
		ask player {
			window_payoff <- 0.0;
			window_games <- 0;
			window_kin_given <- 0.0;
			window_kin_received <- 0.0;
		}
	}

	// --- Moduł 3: pokrewieństwo (reguła Hamiltona); wymaga evolution_on ---
	string payoff_mode <- "classic";       // "classic" | "donation" (R = b-c, S = -c, T = b, P = 0)
	float b <- 1.0;
	float c <- 0.3;
	bool kin_on <- false;
	int family_size <- 10;
	float family_r <- 0.5;                 // nominalne r w rodzinie (fitness_mode "inclusive")
	float kin_spatial_clustering <- 0.0;   // 0 = losowe położenia, 1 = rodzina startuje w jednym węźle
	float kin_strategy_correlation <- 0.0; // P(członek dostaje strategię rodziny przy starcie)
	float kin_imitation_bias <- 0.0;       // P(model do imitacji spośród krewnych)
	float kin_matching_prob <- 0.0;        // α: P(partner spośród krewnych), tylko well_mixed
	string kin_matching_mode <- "family";  // "family" = krewni; "strategy" = ta sama strategia (kontrola P4, r̂ = α)
	string fitness_mode <- "own";          // "own" | "inclusive"
	string inclusive_variant <- "strip";   // "strip" (decyzja 19): π + r·(dane − otrzymane); "add" tylko do porównań
	bool kin_reward_learners <- false;     // QLEARN/AQLEARN: nagroda + r * wypłata krewnego (nie włączać bez zgody)
	int kin_window <- 1000;                // okno r̂ (cykle)
	bool kin_export <- false;              // family_timeseries.csv
	int pair_cooldown <- 10;               // ile cykli para nie może zagrać ponownie (dotąd stałe 10); 0 = bez blokady
	list<list<player>> families <- [];
	// sumy do r̂: n, Σx, Σy, Σxy, Σx² (x = mój ruch, y = ruch partnera, C = 1); cały przebieg i bieżące okno
	list<float> kin_all <- [0.0, 0.0, 0.0, 0.0, 0.0];
	list<float> kin_kin <- [0.0, 0.0, 0.0, 0.0, 0.0];
	list<float> kin_win <- [0.0, 0.0, 0.0, 0.0, 0.0];
	// r̂ w obrębie bloków o stałym składzie (blok = interwał ewolucji): sumy bieżącego bloku
	// i skumulowane [Sxy, Sxx] zamkniętych bloków; usuwa pozorną korelację ze zmian składu w czasie
	list<float> blk_all <- [0.0, 0.0, 0.0, 0.0, 0.0];
	list<float> blk_kin <- [0.0, 0.0, 0.0, 0.0, 0.0];
	list<float> blk_win <- [0.0, 0.0, 0.0, 0.0, 0.0];
	list<float> fe_all <- [0.0, 0.0];
	list<float> fe_kin <- [0.0, 0.0];
	list<float> fe_win <- [0.0, 0.0];
	int p4_intervals <- 0;                 // interwały ewolucji z testem znaku (P4)
	int p4_agree <- 0;
	int kin_games_total <- 0;
	int kin_games_kin <- 0;
	int kin_coop_kin <- 0;
	int kin_moves_kin <- 0;
	int kin_coop_str <- 0;
	int kin_moves_str <- 0;
	float r_hat_first_window <- -999.0;    // -999 = nieokreślone ("n/a" w CSV)
	float r_hat_last_window <- -999.0;

	// komunikat błędu konfiguracji modułu 3 ("" = poprawna)
	string kin_config_error {
		if !(payoff_mode in ["classic", "donation"]) { return "payoff_mode musi być classic albo donation."; }
		if !(kin_matching_mode in ["family", "strategy"]) { return "kin_matching_mode musi być family albo strategy."; }
		if payoff_mode = "donation" and !(b > c and c > 0) { return "Gra dawcy wymaga b > c > 0."; }
		if payoff_mode = "donation" and !unlimited_games { return "Gra dawcy wymaga unlimited_games = true."; }
		if kin_on and !evolution_on { return "Moduł 3 (kin_on) wymaga evolution_on = true - bez ewolucji pokrewieństwo nie wpływa na nic."; }
		return "";
	}

	float payoff_of(string my_move, string opp_move) {
		if my_move = "C" and opp_move = "C" { return payoff_R; }
		if my_move = "D" and opp_move = "D" { return payoff_P; }
		if my_move = "D" and opp_move = "C" { return payoff_T; }
		if my_move = "C" and opp_move = "D" { return payoff_S; }
		return 0.0;
	}

	// nachylenie regresji y na x z sum; -999, gdy x nie ma zmienności
	float r_hat(list<float> s) {
		float den <- s[0] * s[4] - s[1] * s[1];
		return (s[0] < 2 or den = 0) ? -999.0 : (s[0] * s[3] - s[1] * s[2]) / den;
	}

	// r̂ = Σ Sxy / Σ Sxx po blokach (z otwartym blokiem); -999, gdy x nie ma zmienności
	float r_hat_within(list<float> blk, list<float> fe) {
		float sxy <- fe[0];
		float sxx <- fe[1];
		if blk[0] > 0 {
			sxy <- sxy + blk[3] - blk[1] * blk[2] / blk[0];
			sxx <- sxx + blk[4] - blk[1] * blk[1] / blk[0];
		}
		return sxx <= 1e-12 ? -999.0 : sxy / sxx;
	}

	// zamyka blok przed zmianą składu populacji (krok ewolucji)
	action close_block(list<float> blk, list<float> fe) {
		if blk[0] > 0 {
			fe[0] <- fe[0] + blk[3] - blk[1] * blk[2] / blk[0];
			fe[1] <- fe[1] + blk[4] - blk[1] * blk[1] / blk[0];
		}
		loop i from: 0 to: 4 { blk[i] <- 0.0; }
	}

	action add_pair(list<float> s, float x, float y) {
		s[0] <- s[0] + 1; s[1] <- s[1] + x; s[2] <- s[2] + y; s[3] <- s[3] + x * y; s[4] <- s[4] + x * x;
	}

	action record_kin(string m1, string m2, bool kin) {
		float x1 <- m1 = "C" ? 1.0 : 0.0;
		float x2 <- m2 = "C" ? 1.0 : 0.0;
		kin_games_total <- kin_games_total + 1;
		loop pr over: [[x1, x2], [x2, x1]] {
			do add_pair(kin_all, pr[0], pr[1]);
			do add_pair(kin_win, pr[0], pr[1]);
			do add_pair(blk_all, pr[0], pr[1]);
			do add_pair(blk_win, pr[0], pr[1]);
			if kin {
				do add_pair(kin_kin, pr[0], pr[1]);
				do add_pair(blk_kin, pr[0], pr[1]);
			}
		}
		if kin {
			kin_games_kin <- kin_games_kin + 1;
			kin_coop_kin <- kin_coop_kin + int(x1 + x2);
			kin_moves_kin <- kin_moves_kin + 2;
		} else {
			kin_coop_str <- kin_coop_str + int(x1 + x2);
			kin_moves_str <- kin_moves_str + 2;
		}
	}

	// rodziny: losowy podział na grupy family_size; korelacja strategii; skupienie przestrzenne
	action setup_families {
		list<player> perm <- shuffle(list(player));
		int fs <- max(1, family_size);
		int k <- 0;
		loop while: k < length(perm) {
			list<player> fam <- copy_between(perm, k, min(k + fs, length(perm)));
			int fid <- length(families);
			families <+ fam;
			ask fam { family_id <- fid; }
			if kin_strategy_correlation > 0 {
				string fam_char <- one_of(fam).character;
				loop p over: fam {
					if flip(kin_strategy_correlation) and p.character != fam_char {
						ask p { character <- fam_char; do apply_character_params(); }
					}
				}
			}
			if kin_spatial_clustering > 0 and real_env and !well_mixed and first(fam).current_node != nil {
				point anchor <- first(fam).current_node;
				loop p over: fam - first(fam) {
					if flip(kin_spatial_clustering) {
						ask p { current_node <- anchor; location <- anchor; }
					}
				}
			}
			k <- k + fs;
		}
	}

	reflex close_kin_window when: kin_on and cycle > 0 and every(kin_window) {
		float r <- r_hat_within(blk_win, fe_win);
		if r_hat_first_window = -999.0 { r_hat_first_window <- r; }
		r_hat_last_window <- r;
		kin_win <- [0.0, 0.0, 0.0, 0.0, 0.0];
		blk_win <- [0.0, 0.0, 0.0, 0.0, 0.0];
		fe_win <- [0.0, 0.0];
	}

	reflex export_families when: kin_on and kin_export and every(sample_interval) {
		loop fam over: families {
			int n <- length(fam);
			save [variant_name, seed, cycle, first(fam).family_id, n,
				length(fam where (each.character = "ALLC")) / n, length(fam where (each.character = "ALLD")) / n]
				to: "../results/family_timeseries.csv" rewrite: false format: "csv" header: true;
		}
	}

	// --- Warstwa projektowa: warianty układu sieci ---
	string network_variant <- "baseline";   // "baseline" = sieć z pliku; "fragmented"; "connected"
	float edge_removal_fraction <- 0.2;     // fragmented: udział usuwanych krawędzi (bez rozcinania sieci)
	int shortcut_count <- 20;               // connected: liczba skrótów
	float shortcut_max_length <- 100.0;     // connected: maks. długość skrótu (m)
	int net_path_sources <- 100;            // średnia najkrótsza ścieżka liczona z tylu pierwszych węzłów
	// U2: true = usuwa zamknięte odcinki (pętle) i osadza agentów tylko na największej składowej;
	// false (domyślnie) = dotychczasowe zachowanie: closest_to po wszystkich wierzchołkach
	bool network_cleanup <- false;
	list<point> placement_vertices <- [];
	// geometria krawędzi w obu kierunkach (jak adj w porcie: z krawędzi równoległych krótsza)
	map<point, map<point, list<point>>> edge_geom <- [];
	// indeks grafu dla modułów 4-6: węzły jako liczby, sąsiedzi i długości krawędzi (jak adj w porcie)
	list<point> nodes <- [];
	map<point, int> node_idx <- [];
	list<list<int>> nadj <- [];
	list<list<float>> nlen <- [];

	// --- Moduł 4: strefy odpoczynku i zmęczenie (domyślnie wyłączony; jak _setup_rest_zones w porcie) ---
	bool rest_on <- false;
	int rest_zone_count <- 10;             // liczba stref (węzły sieci)
	string rest_zone_placement <- "dispersed";   // "dispersed" | "central" | "peripheral" | "random"
	string rest_zone_file <- "";           // SHP/GeoJSON z punktami (ten sam układ co sieć); niepusty = strefy z pliku
	float frail_share <- 0.2;              // udział osób starszych / schorowanych
	float fatigue_regular_mean <- 0.07;    // utrata energii na 100 m - zwykli
	float fatigue_regular_sd <- 0.015;
	float fatigue_frail_mean <- 0.2;       // starsi / schorowani
	float fatigue_frail_sd <- 0.05;
	float rest_threshold <- 0.3;           // poniżej tej energii agent idzie do najbliższej strefy
	float rest_recovery <- 0.005;          // odzysk energii na cykl
	float rest_target <- 1.0;              // energia, przy której agent wstaje
	// Moduł 4d: skutki wyczerpania (S, 20.12.2026); poniżej rest_threshold zwolnienie liniowo do exhaust_speed_min
	// przy energii 0 [założenie]; przy energii <= exhaust_leave_energy koniec wizyty, dziś bez powrotu (tylko 5c),
	// albo przy exhaust_stand_on odpoczynek na stojąco poza ławką do rest_threshold (S, 21.12.2026)
	bool exhaust_on <- false;
	float exhaust_speed_min <- 0.6;
	bool exhaust_leave_on <- true;
	float exhaust_leave_energy <- 0.0;
	bool exhaust_stand_on <- false;          // na stojąco zamiast końca wizyty [założenie]
	float exhaust_stand_recovery <- 0.5;     // odzysk na stojąco × odzysk na ławce [założenie]
	// profile wieku (Z1, Z2, Z13; tylko przy rest_on; wartości domyślne = model bez zmian, jak w porcie)
	// frail = starsi bez pomocy (ok. 350 m do odpoczynku), aided = z laską lub kulą (ok. 75 m)
	float speed_factor_frail <- 1.0;       // mnożnik prędkości frail (literatura: 0,75–0,9)
	float aided_share <- 0.0;              // udział aided (0 = brak profilu; przy 0 losowanie frail jak dotąd)
	float fatigue_aided_mean <- 0.93;      // utrata energii na 100 m - aided
	float fatigue_aided_sd <- 0.2;
	float speed_factor_aided <- 1.0;       // mnożnik prędkości aided (literatura: ok. 0,7)
	float dest_dwell_factor_frail <- 1.0;  // Z2: mnożnik średniego pobytu w celu
	float dest_dwell_factor_aided <- 1.0;
	float rest_recovery_frail <- -1.0;     // Z2: odzysk energii na cykl; < 0 = rest_recovery
	float rest_recovery_aided <- -1.0;
	string arrival_energy <- "uniform";    // Z13: "uniform" = rnd(rest_threshold, 1) jak dotąd; "distance" = 1 - zmęczenie × droga
	float arrival_dist_mean <- 500.0;      // średnia droga z domu do parku (m, rozkład wykładniczy)
	float arrival_dist_mean_frail <- -1.0; // < 0 = arrival_dist_mean
	float arrival_dist_mean_aided <- -1.0;
	float arrival_transit_share <- 0.0;    // udział przyjazdów komunikacją lub autem
	float arrival_transit_dist <- 50.0;    // droga od przystanku (m)
	bool profile_export <- false;          // profiles_results.csv (wiersz = profil lub tryb × przebieg)
	// --- Moduł 4c: wybór ławki (L1–L3; tylko przy rest_on; domyślnie wyłączony; jak bench_target w porcie) ---
	// zmęczony agent wybiera ławkę z wolnym miejscem: woli pustą, unika siadania tuż obok obcego
	bool bench_choice_on <- false;
	int bench_seats <- 3;                  // L1: miejsca na ławce (strefa z pliku: × liczba ławek przy węźle)
	float bench_empty_detour_m <- 30.0;    // L2: ile metrów dłuższej drogi agent nadłoży do pustej ławki [założenie]
	float bench_empty_detour_aided_m <- 10.0;  // L2: to samo dla aided [założenie]
	float bench_adjacent_penalty_m <- 200.0;   // L3: kara (m) za ławkę, na której trzeba siąść tuż obok obcego
	bool bench_export <- false;            // bench_results.csv (wiersz = profil × przebieg)
	bool bench_active <- false;
	// --- Moduł 7: grupy (pary, większe grupy) i dzieci (domyślnie wyłączony; jak _setup_groups w porcie) ---
	// odwiedzający (bez przechodzących) dzieleni na jednostki 1–5 osób; lider decyduje o ruchu, reszta idzie
	// z nim; dzieci (dane lidera, nie agenci) ponad compat_N, nie grają; członkowie nie grają ze sobą
	bool group_on <- false;
	bool group_sync_cycle_end <- true;     // członkowie dołączają do lidera na końcu cyklu (port); false = GAML do 24.12.2026
	// udział jednostek 1..5 osób (sekcja C3, 12.12): Pérez-Tejera i in. 2018, Whyte 1980, Moussaïd i in. 2010;
	// poprzedni wektor "0.34,0.30,0.18,0.12,0.06" jako wariant wrażliwości
	string group_size_shares <- "0.45,0.35,0.10,0.06,0.04";
	float group_speed_penalty <- 0.03;     // prędkość grupy × (1 - kara × (n - 1)) (Moussaïd 2010)
	float child_share <- 0.4;              // udział grup 2+ z dzieckiem [założenie]
	float speed_factor_child <- 0.8;       // mnożnik prędkości dziecka (Rygelová 2023)
	float fatigue_factor_child <- 1.0;     // zmęczenie dziecka × zmęczenie zwykłego dorosłego [założenie]
	bool group_export <- false;            // groups_results.csv
	bool group_active <- false;
	list<player> group_leads <- [];
	// --- Moduł 8: płeć (domyślnie wyłączony; jak _setup_sex w porcie; decyzje P-a..P-g = a, 2.12.2026) ---
	bool sex_on <- false;
	float female_share <- 0.5;             // udział kobiet wśród dorosłych [założenie; obserwacje 35–53%]
	float female_share_older <- 0.5;       // udział kobiet wśród starszych (frail, aided) [założenie]
	float speed_factor_female <- 0.95;     // prędkość kobiet × (Bohannon, Andrews 2011)
	float speed_factor_female_older <- 0.90;  // starsze kobiety × (K/M 0,90 w wieku 70–79)
	float fatigue_factor_female <- 1.0;    // zmęczenie na metr × [brak danych]
	float arrival_dist_factor_female <- 1.0;  // droga do parku × (czułość 0,8)
	float female_share_alone <- 0.34;      // Moduł 7: udział kobiet wśród osób samych (Barcelona)
	float female_share_with_child <- 0.6;  // Moduł 7: udział kobiet w grupach z dzieckiem [założenie]
	bool sex_export <- false;              // sex_results.csv
	bool sex_active <- false;
	map<string, list<int>> sex_coop <- map<string, list<int>>([]);   // "FM" itd. -> [liczba C, liczba ruchów]
	list<list<int>> bench_hop <- [];       // pozycja strefy -> węzeł -> następny węzeł w stronę tej strefy (-1 = brak)
	list<list<float>> bench_dist <- [];    // pozycja strefy -> węzeł -> odległość po sieci (-1 = nieosiągalny)
	list<int> bench_cap <- [];             // pozycja strefy -> liczba miejsc
	map<int, int> zone_mult <- [];         // węzeł strefy z pliku -> liczba ławek przy nim
	list<float> last_dist <- [];           // odległości z ostatniego wywołania next_hop_to
	// --- Moduł 4b: temperatura, słońce i cień (tylko przy rest_on; domyślnie wyłączony; jak ThermalEnv w porcie) ---
	// zegar doby: cykl -> godzina w oknie [clock_start_hour, clock_end_hour), po końcu okna od początku
	bool thermal_on <- false;
	string thermal_file <- "";             // CSV z thermal_prep.py (scenario, month, hour, t_air, utci_shade, utci_sun, ...)
	string thermal_scenario <- "typowy";   // typowy | pogodny | upal
	int thermal_month <- 7;
	float clock_start_hour <- 6.0;          // okno dnia w parku 6–22 (decyzja S 2.12: przebieg = cały dzień)
	float clock_end_hour <- 22.0;
	bool thermal_full_day <- true;          // przy thermal_on: end_cycle = jedno okno dnia (bez zawijania zegara)
	float cycle_seconds <- 1.5;            // czas cyklu (2 m na cykl = ok. 1,33 m/s; jak suplement CEUS)
	float thermal_t_air <- 20.0;           // bez pliku: stała temperatura powietrza
	float thermal_sun_gain <- 8.0;         // bez pliku: UTCI w słońcu = t_air + sun_gain (założenie)
	bool thermal_leaf_on <- true;          // bez pliku: liście na drzewach
	float shade_t50 <- 27.0;               // T1: próg „chcę cienia” (średnia), rozkład logistyczny (Xue i in. 2021)
	float shade_slope <- 4.5;
	float shade_t50_shift_frail <- 0.0;
	float shade_t50_shift_aided <- 0.0;
	float bench_thermal_w <- 1.0;          // T1: waga dopasowania cieplnego ławki (0 = bez T1)
	float bench_detour_m <- 50.0;          // T1: metry dłuższej drogi warte w pełni dopasowanej ławki
	float bench_detour_m_aided <- 20.0;
	float bench_sun_default <- 0.5;        // udział słońca strefy bez pól sun_summer / sun_spring
	float dwell_mismatch_factor <- 0.5;    // T2: udział odzysku od rest_threshold do rest_target przy niedopasowaniu
	float utci_heat_threshold <- 26.0;     // T3: zmęczenie × (1 + k × max(0, UTCI - próg)); 26 °C = dolna granica
	                                       // „moderate heat stress” UTCI (Bröde i in. 2012)
	float k_heat_regular <- 0.004;
	float k_heat_frail <- 0.008;
	float k_heat_aided <- 0.015;
	float path_shade_default <- 0.0;       // udział cienia odcinka bez pola shade / shade_leafless
	bool thermal_export <- false;          // thermal_results.csv
	// T5 (R1 przeglądu ABM 7.12): koszt trasy w słońcu (Melnikov i in. 2022); wymaga thermal_on; jak port
	// długość postrzegana = L · (1 + (β − 1) · s), s = 1 − ρ · cień odcinka (Melnikov 2022); β = 1 -> bez zmian
	bool route_sun_on <- false;
	float route_sun_beta <- 1.0;           // β słońca (Singapur 1,16); PR-b a: do kalibracji z Z8
	float route_sun_beta_older <- -1.0;    // β starszych (frail, aided); < 0 = jak route_sun_beta
	float route_sun_tree_rho <- 0.5;       // ρ: odcinek w cieniu drzewa liczy się jak (1 − ρ) słońca (Melnikov i in. 2022, E[ρ] = 0,5)
	float route_sun_walk_w <- 1.0;         // spacer bez celu: logit −(β − 1) · s · walk_w
	float route_sun_min_dutci <- 0.5;      // słońce „jest”, gdy UTCI słońce − cień > tyle °C
	// T6 (R3 przeglądu): cień wydłuża pobyt na ławce (Nguyen i in. 2026; Li 2024)
	bool dwell_shade_on <- false;
	float dwell_shade_max <- 2.0;          // mnożnik pobytu przy pełnym komforcie (wrażliwość 1–3,5)
	float dwell_shade_opt_older <- 0.6;    // starsi: komfort max przy tym udziale cienia ławki
	// G3 NS4 (Nikolopoulou i Steemers 2003): komfort T6 = najlepsza strefa w promieniu (m, linia prosta); 0 = ta ławka
	float dwell_reach_m <- 0.0;
	map<int, list<int>> th_reach <- [];    // NS4: węzeł ławki -> strefy w zasięgu (pamięć podręczna)
	bool shade_export <- false;            // shade_results.csv (T5, T6)
	bool route_ready <- false;             // T5: tablice dróg gotowe (po celach Modułu 6)
	string route_key <- "";                // T5: (liście, słońce) bieżących tablic
	bool route_older_on <- false;          // T5: starsi mają własne tablice (inne β)
	bool use_cost <- false;                // T5: next_hop_to po nlen_cost zamiast nlen
	list<list<float>> nlen_cost <- [];
	list<int> rest_hop_old <- [];
	list<list<int>> bench_hop_old <- [];
	list<list<float>> bench_dist_old <- [];
	bool shade_track <- false;             // T5/T6: liczniki shade_results.csv

	// --- Moduł 9: hałas, powietrze, atraktory (decyzje H, P, R; domyślnie wyłączony; jak EnvMod w porcie) ---
	// dane: web/parki/srodowisko/ z env_prep.py (sieć z polami noise_db, att_stop_n; ławki z noise_db, att_<typ>)
	bool noise_on <- false;                // hałas (SMH 2022, suma LDWN; H-a a, H-g a: stała mapa)
	float noise_default_db <- 50.0;        // odcinek / ławka bez wartości (poniżej progu mapy 55 dB)
	float noise_l0 <- 55.0;                // N1: próg „cichego obszaru” (dB)
	float noise_beta_bench <- 0.05;        // N1: waga ławki × exp(−β·max(0, L − L0)); wrażliwość 0–0,1 (H-b a)
	float noise_beta_path <- 0.05;         // N1: logit wyboru odcinka −β·max(0, L − L0)
	bool noise_recovery_on <- true;        // N2: odzysk energii × r(L) (Alvarsson 2010; H-c a)
	float noise_r_lo <- 50.0;              // N2: r = 1 do noise_r_lo dB, liniowo do noise_r_min przy noise_r_hi
	float noise_r_hi <- 80.0;
	float noise_r_min <- 0.63;
	float noise_l0_shift_older <- 0.0;     // H-f a: jedna krzywa; wrażliwość: starsi L0 − 3 dB
	float noise_r_older_female_mult <- 1.0;   // H-f a: wrażliwość: starsze kobiety (1 − r) × 1,3
	float noise_visit_beta <- 0.0;         // N4 (H-e b): tylko wrażliwość; λ × exp(−β·max(0, L_parku − L0))
	float env_bench_m <- 30.0;             // N1/R1: metry drogi za jednostkę log-wagi ławki [założenie]
	bool air_on <- false;                  // A1 (P-a c): tylko analiza wrażliwości; mnożnik λ w Module 5c
	string air_file <- "";                 // air_hourly.csv (month, hour, air_mult) z env_prep.py (P-b a)
	string air_mode <- "table";            // "table" = typowy dzień miesiąca z GIOŚ; "class" = cały dzień w klasie air_class
	int air_class <- 4;                    // 0 bardzo dobry … 5 bardzo zły
	list<float> air_mullan <- [1.0, 1.0, 0.94, 0.90, 0.78, 0.62];   // mnożnik wejść wg klasy PIJP (Mullan)
	bool att_on <- false;                  // R1/R2: atraktory w wyborze ławki (R-c a)
	float att_w <- 0.5;                    // R1: waga ławki × (1 + att_w · Σ a_typ · s_typ)
	float att_a_water <- 1.0;
	float att_a_fountain <- 1.0;
	float att_a_view <- 1.0;
	float att_a_artwork <- 0.6;
	float att_a_playground <- 0.2;         // plac zabaw: reszta
	float att_a_playground_carer <- 0.6;   // plac zabaw: opiekun z dzieckiem (Moduł 7)
	float att_older_mult <- 1.2;           // R2: starsi – woda i widok × 1,2
	bool att_stop_on <- false;             // R3 (R-d a): krótki postój przy atraktorze, analiza wrażliwości
	float att_stop_p <- 0.1;               // p postoju na atraktor w odległości <= 10 m od odcinka
	float att_stop_min_s <- 30.0;
	float att_stop_max_s <- 60.0;
	bool env_export <- false;              // env_results.csv
	// --- R4: prospect-refuge w wyborze ławki (Chun 2019; domyślnie wyłączony; jak Model._pr_zones w porcie) ---
	// pole pr (0–1, percentyl PRv w parku) ławek w rest_zone_file; PRv = max linia widoku 120° / min 240° (depthmapX)
	bool pr_on <- false;
	float pr_w <- 0.5;                     // waga ławki × (1 + pr_w · pr) [założenie]
	float pr_default <- 0.5;               // ławka bez pola pr
	float pr_bench_m <- 30.0;              // metry drogi za jednostkę log-wagi [założenie]
	bool pr_export <- false;               // pr_results.csv
	map<int, float> pr_zone <- [];         // węzeł strefy -> średnie pr ławek
	bool pr_active <- false;
	bool env_active <- false;
	map<int, float> env_zone_L <- [];      // węzeł strefy -> średni LDWN ławek
	map<int, list<float>> env_zone_att <- [];   // węzeł strefy -> średnie s_typ (water, fountain, view, artwork, playground)
	map<string, float> env_edge_L <- [];   // "a_b" (a < b) -> LDWN odcinka
	map<string, int> env_edge_stop <- [];  // "a_b" -> liczba atraktorów <= 10 m
	float env_park_L <- 50.0;              // N4: mediana L odcinków
	map<int, float> env_air <- [];         // godzina -> mnożnik (air_mode = table)
	bool thermal_active <- false;
	map<int, list<float>> th_rows <- [];       // godzina -> [t_air, utci_shade, utci_sun, leaf_on]
	map<int, float> th_t_typ <- [];            // Moduł 5b: godzina -> Ta dnia typowego (odniesienie)
	map<int, list<float>> th_zone_sun <- [];   // węzeł strefy -> [sun_summer, sun_spring] (średnia ławek)
	map<string, list<float>> th_edge_shade <- [];  // "a_b" (a < b) -> [shade, shade_leafless]
	int th_hour <- -1;
	float th_t_air <- 0.0;
	float th_utci_shade <- 0.0;
	float th_utci_sun <- 0.0;
	bool th_leaf_on <- true;
	bool rest_active <- false;             // moduł faktycznie działa (sieć, nie well_mixed)
	list<int> rest_zones <- [];
	list<int> rest_hop <- [];              // węzeł -> następny węzeł w stronę najbliższej strefy (-1 = brak)
	int rest_games <- 0;
	int rest_bouts <- 0;

	// --- Moduł 5: bank odwiedzających (rotacja; domyślnie wyłączony; jak _setup_bank w porcie) ---
	// compat_N = cała pula; w parku średnio bank_present_share z nich, reszta czeka w banku z pełną pamięcią
	bool bank_on <- false;
	bool bank_before_players <- true;      // kolejność jak w porcie; false = GAML do 24.12.2026 (rotacja po ruchu graczy)
	float bank_present_share <- 0.25;
	int bank_mean_stay <- 1000;            // średnia długość wizyty (cykle, rozkład geometryczny)
	// Moduł 5b: udział w parku zmienny w ciągu dnia i roku (wymaga bank_on; zegar jak w Module 4b)
	// s(t) = min(1, bank_present_share × visit_month_factors[thermal_month − 1] × visit_hour_factors[godzina])
	bool visit_profile_on <- false;
	// sezon: lato = 1, zima ok. 0,4 (Roemmich i Johnson 2014; Sumukadas i in. 2009; Wrocław łagodniejszy -> założenie)
	list<float> visit_month_factors <- [0.4, 0.45, 0.7, 0.95, 1.05, 1.0, 1.0, 1.0, 0.9, 0.75, 0.5, 0.4];
	// godziny 0–23: szczyt przed południem i późnym popołudniem (kształt jak Liang 2025; wartości założone)
	list<float> visit_hour_factors <- [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0, 0.9,
		0.7, 0.7, 0.8, 0.9, 1.0, 1.0, 0.9, 0.7, 0.5, 0.3, 0.1, 0.0];
	// starsi (frail, aided): szczyt rano i przed południem (wzorzec opisowy, wartości założone)
	list<float> visit_hour_factors_older <- [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.3, 0.6, 0.9, 1.0, 1.0, 0.9,
		0.6, 0.5, 0.6, 0.7, 0.7, 0.6, 0.5, 0.3, 0.15, 0.05, 0.0, 0.0];
	// pogoda (przy thermal_on z plikiem): f(Ta scenariusza) / f(Ta dnia typowego), dzień typowy = 1
	// f = (1 − cold·max(0, 20 − Ta)) × (1 − heat·max(0, Ta − 25)); cold z Klimek i in. 2022, heat założone
	bool visit_weather_on <- true;
	float visit_cold_slope <- 0.016;
	float visit_heat_t <- 25.0;
	float visit_heat_slope <- 0.03;
	float visit_heat_slope_older <- 0.06;
	// G3 TG2 (Togo 2005): progi f osobno dla starszych (frail, aided); −1 = jak wszyscy
	float visit_cold_t <- 20.0;            // próg zimna f (dotąd stałe 20 °C)
	float visit_cold_t_older <- -1.0;
	float visit_heat_t_older <- -1.0;
	// G3 NK2 (Nikolopoulou 2001): progi f dla Ta scenariusza + adapt_slope · (T6 − T6 dnia typowego); −999 = wył.
	float visit_t_ref6 <- -999.0;
	float visit_t_ref6_typ <- -999.0;
	float visit_adapt_slope <- 0.33;
	// --- Moduł 5c: każdy agent sam decyduje o wejściu (visit_mode = "agent"; wymaga bank_on i visit_profile_on) ---
	// wejście z domu: p = 1 − exp(−λ_i(t)), λ_i = λ₀_g · a_i · H_g(h) · S(m) · W_g(Ta) · G_g(dzień, h) · D_g(t) · X_płeć;
	// wyjście: p = 1 − exp(−μ(t)), μ = 1 / pobyt_g, przy upale × 1 / W_stay (jak w porcie)
	string visit_mode <- "pool";            // "pool" = Moduł 5b | "agent" = Moduł 5c
	string visit_calib <- "share";          // "share": średni udział = bank_present_share; "rate": wejścia na dzień
	float visit_rate_per_day <- 0.135;      // GUS BCL 2023: spaceruje ok. 13,5% osób 20–59
	float visit_rate_per_day_older <- 0.254;   // GUS BCL 2023: 25,4% osób 65+
	float visit_older_share <- -1.0;        // share: udział starszych wśród obecnych; −1 = jak w puli (W-r)
	string visit_park <- "";                // W-r c: park -> udział starszych wśród obecnych (gdy visit_older_share = −1)
	map<string, float> visit_park_older_share <- ["staszica"::0.290, "poludniowy"::0.362, "grabiszynski"::0.365,
		"szczytnicki"::0.378, "zachodni"::0.413];   // 65+ w 900 m × skłonność do spaceru (GUS BCL 2023)
	string visit_share_ref <- "5b";         // cel share: "5b" = średnia s(t) z 5b w oknie dnia; "share" = bank_present_share
	float visit_stay_factor_older <- 1.0;
	// sekcja C2 (12.12): średni pobyt w 5c w minutach (Ma, Brindley i Lange 2024; wrażliwość 30–90); −1 = bank_mean_stay
	float visit_stay_min <- 60.0;
	float visit_propensity_sigma <- 0.5;    // a_i lognormalny, średnia 1 (W-d) [założenie]
	string visit_day_type <- "workday";     // workday | free (W-f)
	list<float> visit_avail_workday <- [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4,
		1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0];   // [założenie: ok. 60% dorosłych pracuje 8–16]
	list<float> visit_avail_workday_older <- [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0,
		1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0];
	list<float> visit_avail_workday_child <- [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05,
		1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0];   // szkoła 8–14
	float visit_child_alone_share <- 0.0;   // W-g: dzieci przychodzące same (wśród samotnych dorosłych) [założenie]
	list<float> visit_hour_factors_youth <- [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.2, 0.3, 0.3, 0.4, 0.4, 0.5, 0.7, 1.0, 1.0,
		1.0, 1.0, 0.8, 0.5, 0.2, 0.0, 0.0, 0.0];
	bool visit_heat_stay_on <- true;        // W-i (S): upał skraca cały pobyt
	float visit_sex_factor_female <- 1.0;   // W-h: tylko wrażliwość
	bool dark_visit_on <- false;            // W-m..W-p: ciemność (Uttley i Fotios 2017: d = 0,62)
	float dark_d <- 0.62;
	float dark_d_female <- -1.0;            // W-o (wrażliwość): ONS wersja A 0,54
	float dark_d_male <- -1.0;              // ONS wersja A 0,70
	list<float> sun_dawn_by_month <- [7.188, 6.54, 5.589, 5.397, 4.366, 3.823, 4.148, 4.999, 5.865, 6.666, 6.517, 7.151];
	list<float> sun_rise_by_month <- [7.825, 7.112, 6.138, 5.98, 5.044, 4.6, 4.884, 5.621, 6.421, 7.222, 7.125, 7.812];
	list<float> sun_set_by_month <- [16.192, 17.092, 17.912, 19.757, 20.554, 21.13, 21.038, 20.271, 19.153, 18.028, 16.1, 15.753];
	list<float> sun_dusk_by_month <- [16.829, 17.665, 18.461, 20.34, 21.232, 21.907, 21.774, 20.892, 19.71, 18.583, 16.707, 16.414];
	bool visit_cap_on <- true;              // W-s: dzienne limity
	list<float> visit_cap_walk_min <- [145.0, 120.0, 100.0];   // marsz: zwykli, frail, aided (P99 NHANES)
	float visit_cap_stay_min <- 180.0;      // pobyt na dzień (GUS BCL 2023)
	bool visit_export <- false;             // visit_results.csv
	// W-t a (S 4.12.2026): pula dzienna z izochron 15 min (jak apply_visit_pool w porcie). Liczba agentów = Σ_g mieszkańcy_g
	// × udział parku_g (Huff) × p_dnia,g (GUS BCL 2023) × S(m) / średnia S × zapas; 1 agent = 1 osoba. Jednostka idzie dziś
	// z p = M_w / zapas (pogoda), wchodzi raz o porze z f_g(t), wychodzi jak w 5c i tego dnia nie wraca.
	string visit_pool <- "";                // "" = pula z compat_N / nb_* | "isochrone" = W-t a (wymaga visit_park)
	float visit_catchment_share <- -1.0;    // −1 = Huff wg parku (osobno < 65 i 65+)
	int visit_pool_population <- 0;         // < 65 w izochronie 1200 m; 0 = wg visit_park
	int visit_pool_population_older <- 0;   // 65+ w 900 m (spis 2021); 0 = wg visit_park
	float visit_pool_headroom <- 1.25;      // zapas puli na dni cieplejsze od typowego
	// R5 (S 7.12.2026; Picascia i Mitchell 2022): tolerancja składu odwiedzających; jednostka wrażliwa ocenia przy wyjściu
	// średni udział „innych” w czasie wizyty: > t_i → m_i × (1 − a_down), inaczej × (1 + a_up), m_i w [m_min, 1]; λ_i i p puli × m_i
	bool visit_social_on <- false;
	string visit_social_attr <- "age";      // age = profil wizyty | sex = F / M (wymaga sex_on)
	list<string> visit_social_groups <- ["older"];
	float visit_social_tol_mu <- 0.5;       // Picascia: 0,3–0,7
	float visit_social_tol_sd <- 0.05;
	float visit_social_a_down <- 0.25;
	float visit_social_a_up <- 0.25;
	float visit_social_m_min <- 0.05;
	// Moduł 5d (scenariusz wielodniowy, S 21.12.2026; domyślnie wyłączony): wizyta z energią (najniższą w grupie)
	// <= exhaust_leave_energy obniża m5d × (1 − beta); m5d wraca do 1 z połowicznym zanikiem halflife dni.
	// λ_i i p puli × m5d. Siła i czas trwania BEZ źródła – tylko przegląd wartości. Wymaga 5c i rest_on.
	bool visit_memory_on <- false;
	float visit_memory_beta <- 0.3;
	float visit_memory_halflife <- 7.0;
	map<string, list<float>> visit_social_cnt <- [];   // profil -> [jednostki, ocenione wizyty, ponad tolerancją, suma udziału]
	map<string, list<int>> visit_pool_pop <- ["staszica"::[27415, 3716], "poludniowy"::[23056, 4483],
		"grabiszynski"::[14836, 2899], "szczytnicki"::[22063, 4827], "zachodni"::[24459, 6813]];
	map<string, list<float>> visit_catchment_park <- ["staszica"::[0.326, 0.507], "poludniowy"::[0.488, 0.706],
		"grabiszynski"::[0.660, 0.740], "szczytnicki"::[0.730, 0.801], "zachodni"::[0.657, 0.705]];
	list<int> visit_pool_n <- [];
	map<string, float> visit_pool_q <- [];
	map<string, list<float>> visit_pool_cdf <- [];
	bool visit_active <- false;
	list<player> visit_units <- [];
	map<string, float> visit_lam0 <- [];
	map<string, float> visit_target <- [];
	map<string, list<int>> visit_cnt <- [];   // profil -> [osoby, jednostki, suma obecnych, próbki, wejścia, limit marszu, limit pobytu, cykle wizyt, wizyty na starcie]
	map<string, list<int>> visit_hour_present <- [];
	map<string, list<int>> visit_hour_samples <- [];
	list<player> visit_capped <- [];
	int visit_day <- 0;
	map<string, float> visit_fc <- [];      // pamięć podręczna H·S·W·G·D
	map<string, float> visit_mc <- [];      // pamięć podręczna μ
	list<float> gh_x <- [-3.1909932017815276, -2.266580584531843, -1.468553289216668, -0.7235510187528376, 0.0,
		0.7235510187528376, 1.468553289216668, 2.266580584531843, 3.1909932017815276];
	list<float> gh_w <- [3.960697726326438e-05, 0.004943624275536947, 0.08847452739437657, 0.4326515590025558,
		0.7202352156060509, 0.4326515590025558, 0.08847452739437657, 0.004943624275536947, 3.960697726326438e-05];
	bool bank_active <- false;
	list<point> bank_nodes <- [];
	float bank_present_sum <- 0.0;
	int bank_samples <- 0;
	int bank_entries <- 0;
	int bank_games <- 0;
	int bank_cross_visit <- 0;
	int exit_walk_sum <- 0;                // Moduł 6 + bank: marsze do wyjścia (cykle)
	int exit_walk_n <- 0;

	// --- Moduł 6: ruch z wejściami i celami (movement_mode = "destinations"; jak _setup_destinations w porcie) ---
	// agent wchodzi wejściem, idzie najkrótszą drogą do kolejnych celów, zostaje w każdym na chwilę, potem idzie
	// do najbliższego wejścia i wychodzi (z bankiem: do banku; bez banku: wraca losowym wejściem z nową wizytą)
	string dest_file <- "";                // SHP z punktami celów (układ sieci); pusty = dest_count węzłów
	int dest_count <- 10;
	string dest_placement <- "random";     // "random" | "dispersed" | "central" | "peripheral"
	int dest_dwell <- 200;                 // średni pobyt w celu (cykle, rozkład wykładniczy)
	float dest_per_visit <- 2.0;           // średnia liczba celów na wizytę (rozkład geometryczny, min. 1)
	float dest_share <- 1.0;               // udział odwiedzających z celami; reszta błądzi (spacer bez celu)
	// wejścia: SHP z punktami albo obrysem parku (wielokąty); przy obrysie wejściem jest węzeł wewnątrz, z którego
	// krawędź wychodzi poza obrys, albo ślepy koniec najwyżej entrance_dist m od obrysu; pusty = liście sieci na obrzeżu
	string entrance_file <- "";
	float entrance_dist <- 20.0;
	string partner_distance <- "euclid";   // "euclid" (linia prosta) | "network" (po ścieżkach)
	bool bypass_on <- false;               // obejście wokół parku (bypass_file): korzystają z niego tylko przechodzący
	string bypass_file <- "";              // SHP z liniami obejścia (warstwa "bypass" pliku wejść w porcie)
	float through_share <- 0.0;            // udział przechodzących: wejście -> przeciwległe wejście
	// Z11: tryb przechodzących (biegacze, rowerzyści); 0 = wszyscy idą pieszo jak dotąd
	float through_run_share <- 0.0;        // udział biegaczy wśród przechodzących
	float through_bike_share <- 0.0;       // udział rowerzystów wśród przechodzących
	float speed_factor_run <- 1.0;         // mnożnik prędkości biegacza (ok. 2,3; Smyth i Lawlor 2021)
	float speed_factor_bike <- 1.0;        // mnożnik prędkości rowerzysty (ok. 4; Pazdan i Kieć 2023)
	float fatigue_factor_run <- 1.0;       // mnożnik zmęczenia na metr – biegacze (1 = jak pieszy)
	float fatigue_factor_bike <- 1.0;      // mnożnik zmęczenia na metr – rowerzyści (1 = jak pieszy)
	bool fast_regular_only <- false;       // true = biegacze/rowerzyści tylko wśród profilu regular
	string fast_play <- "play";            // "play" = grają jak wszyscy; "skip" = nie grają, a pieszy, który ich wylosuje,
	                                       // w tym cyklu nie gra; "exclude" = niewidoczni dla gry
	bool run_loop <- false;                // biegacz: pętla przez 2–4 cele bez postoju zamiast przejścia na wprost
	// ruch: true = reszta dystansu cyklu przechodzi przez węzeł na następną krawędź (false = jak dotąd)
	bool move_carry_over <- false;
	bool dest_active <- false;
	list<int> dests <- [];
	list<int> entrances <- [];
	map<int, list<int>> dest_hops <- [];   // cel -> węzeł -> następny węzeł (-1 = brak)
	list<int> exit_hops <- [];             // do najbliższego wejścia
	map<string, bool> outside <- [];       // krawędzie obejścia "a|b" w obu kierunkach
	bool bypass_active <- false;
	map<int, int> opposite <- [];          // wejście -> przeciwległe
	map<int, list<int>> through_hops <- [];
	bool through_active <- false;
	int through_trips <- 0;
	int through_bypass_trips <- 0;
	int dest_arrivals <- 0;
	int dest_exits <- 0;
	map<int, map<int, float>> net_dist_cache <- [];   // partner_distance = network: węzeł -> {węzeł: odległość <= promień}
	int net_components_baseline <- 0;
	// charakterystyka sieci (raz na przebieg)
	int net_nodes <- 0;
	int net_edges <- 0;
	float net_mean_degree <- 0.0;
	float net_avg_path <- 0.0;              // w krokach (krawędziach)
	float net_density <- 0.0;
	float net_betw_max <- 0.0;              // betweenness węzłów, znormalizowana przez (n-1)(n-2)/2
	float net_betw_mean <- 0.0;
	int net_edges_removed <- 0;             // U5: faktycznie usunięte krawędzie (fragmented)

	// buduje sieć z pliku i stosuje wariant; ten sam seed -> ta sama modyfikacja
	action setup_network {
		ask path_segment { do die; }
		create path_segment from: park_paths_shapefile;
		ask path_segment where (each.shade_leafless < 0 and each.shade_leaf >= 0) { shade_leafless <- shade_leaf; }
		if network_cleanup {
			ask path_segment where (first(each.shape.points) = last(each.shape.points)) { do die; }
		}
		path_network <- as_edge_graph(path_segment);
		net_components_baseline <- length(connected_components_of(path_network));
		if network_variant = "fragmented" {
			do fragment_network();
		} else if network_variant = "connected" {
			do add_shortcuts();
		}
		path_network <- as_edge_graph(path_segment);
		do build_edge_geom();
		placement_vertices <- list<point>(path_network.vertices);
		if network_cleanup {
			list<list> comps <- connected_components_of(path_network);
			if !empty(comps) { placement_vertices <- list<point>(comps with_max_of (length(each))); }
		}
	}

	// ruch idzie wzdłuż wybranej krawędzi (jak port), a nie najkrótszą drogą w grafie (goto on:)
	action build_edge_geom {
		edge_geom <- [];
		loop sg over: path_segment {
			list<point> pts <- sg.shape.points;
			point a <- first(pts);
			point z <- last(pts);
			if a != z {
				float len <- polyline_length(pts);
				do put_edge(a, z, pts, len);
				do put_edge(z, a, reverse(pts), len);
			}
		}
		do build_node_index();
	}

	action build_node_index {
		nodes <- list<point>(path_network.vertices);
		node_idx <- [];
		loop i from: 0 to: length(nodes) - 1 { node_idx[nodes[i]] <- i; }
		nadj <- [];
		nlen <- [];
		loop i from: 0 to: length(nodes) - 1 {
			list<int> nb <- [];
			list<float> ln <- [];
			if (edge_geom contains_key nodes[i]) {
				map<point, list<point>> m <- edge_geom[nodes[i]];
				loop z over: m.keys {
					if (node_idx contains_key z) {
						nb <+ node_idx[z];
						ln <+ polyline_length(m[z]);
					}
				}
			}
			nadj <+ nb;
			nlen <+ ln;
		}
	}

	// Dijkstra z wielu źródeł po długościach krawędzi (jak _next_hop_to w porcie): dla każdego węzła sąsiad
	// bliżej najbliższego celu, -1 = brak (cel sam albo nieosiągalny). skip: krawędzie "a|b" pomijane.
	list<int> next_hop_to(list<int> targets, map<string, bool> skip) {
		int n <- length(nodes);
		list<float> dist <- list_with(n, -1.0);
		list<int> hop <- list_with(n, -1);
		list<float> hd <- [];                   // kopiec binarny: odległości
		list<int> hv <- [];                     // kopiec binarny: węzły
		loop t over: targets {
			dist[t] <- 0.0;
			hd <+ 0.0; hv <+ t;
		}
		loop while: !empty(hd) {
			// zdejmij minimum
			float dv <- hd[0];
			int v <- hv[0];
			int last_i <- length(hd) - 1;
			hd[0] <- hd[last_i]; hv[0] <- hv[last_i];
			remove index: last_i from: hd;
			remove index: last_i from: hv;
			int i <- 0;
			bool sifting <- true;
			loop while: sifting {
				int l <- 2 * i + 1;
				int r <- l + 1;
				int m <- i;
				if l < length(hd) and hd[l] < hd[m] { m <- l; }
				if r < length(hd) and hd[r] < hd[m] { m <- r; }
				if m = i { sifting <- false; } else {
					float td <- hd[i]; hd[i] <- hd[m]; hd[m] <- td;
					int tv <- hv[i]; hv[i] <- hv[m]; hv[m] <- tv;
					i <- m;
				}
			}
			if dv <= dist[v] {
				list<int> nb <- nadj[v];
				list<float> ln <- use_cost ? nlen_cost[v] : nlen[v];   // T5: koszt słońca
				loop k from: 0 to: length(nb) - 1 {
					if empty(nb) { break; }
					int u <- nb[k];
					if empty(skip) or !((skip contains_key (string(v) + "|" + string(u)))) {
						float du <- dv + ln[k];
						if dist[u] < 0 or du < dist[u] {
							dist[u] <- du;
							hop[u] <- v;
							// wstaw do kopca
							hd <+ du; hv <+ u;
							int j <- length(hd) - 1;
							loop while: j > 0 and hd[(j - 1) div 2] > hd[j] {
								int pj <- (j - 1) div 2;
								float td <- hd[pj]; hd[pj] <- hd[j]; hd[j] <- td;
								int tv <- hv[pj]; hv[pj] <- hv[j]; hv[j] <- tv;
								j <- pj;
							}
						}
					}
				}
			}
		}
		last_dist <- dist;
		return hop;
	}

	// count węzłów (jak _place_nodes w porcie): random, dispersed (najdalszy punkt), central, peripheral
	list<int> place_nodes(int count, string placement) {
		list<int> comp <- (network_cleanup ? placement_vertices : nodes) collect node_idx[each];
		comp <- comp where (!empty(nadj[each]));
		float cx <- mean(comp collect nodes[each].x);
		float cy <- mean(comp collect nodes[each].y);
		map<int, float> r <- [];
		loop v over: comp { r[v] <- sqrt((nodes[v].x - cx) ^ 2 + (nodes[v].y - cy) ^ 2); }
		float rmax <- max(r.values);
		if rmax <= 0 { rmax <- 1.0; }
		list<int> pool <- placement = "central" ? (comp where (r[each] <= 0.35 * rmax))
			: (placement = "peripheral" ? (comp where (r[each] >= 0.75 * rmax)) : comp);
		int k <- max(1, min(count, length(pool)));
		list<int> zones <- [];
		if placement = "random" {
			zones <- k among pool;
		} else {
			zones <- [one_of(pool)];
			map<int, float> d <- [];
			loop v over: pool { d[v] <- nodes[v] distance_to nodes[zones[0]]; }
			loop while: length(zones) < k {
				int nxt <- pool with_max_of (d[each]);
				zones <+ nxt;
				loop v over: pool { d[v] <- min(d[v], nodes[v] distance_to nodes[nxt]); }
			}
		}
		return zones;
	}

	// punkty z pliku (SHP/GeoJSON w układzie sieci) -> najbliższe węzły, bez powtórzeń (jak _rest_zones_from_file)
	list<int> nodes_from_file(string fpath) {
		list<int> res <- [];
		list<point> pool <- network_cleanup ? placement_vertices : nodes;
		loop g over: file(fpath).contents {
			point c <- geometry(g).location;
			int v <- node_idx[pool closest_to c];
			zone_mult[v] <- (zone_mult contains_key v ? zone_mult[v] : 0) + 1;
			if !(v in res) { res <+ v; }
		}
		if empty(res) { error "Plik " + fpath + " nie zawiera żadnego punktu."; }
		return res;
	}

	action setup_rest_zones {
		if !(rest_zone_placement in ["dispersed", "central", "peripheral", "random"]) {
			error "rest_zone_placement: dispersed / central / peripheral / random, nie " + rest_zone_placement;
		}
		if !real_env or well_mixed {
			write "Moduł 4 (strefy odpoczynku) działa tylko na sieci - pominięty.";
		} else {
			rest_zones <- rest_zone_file != "" ? nodes_from_file(rest_zone_file)
				: place_nodes(rest_zone_count, rest_zone_placement);
			rest_hop <- next_hop_to(rest_zones, map<string, bool>([]));
			rest_active <- true;
			if bench_choice_on or (thermal_on and bench_thermal_w > 0)   // 4c albo 4b (T1)
				or (noise_on and noise_beta_bench > 0) or (att_on and att_w > 0)   // albo 9 (N1, R1)
				or (pr_on and pr_w > 0) { do setup_benches(); }                    // albo R4
			ask player {
				if aided_share = 0.0 {
					frail <- flip(frail_share);                    // jak dotąd: ta sama sekwencja losowań
				} else {
					float u <- rnd(1.0);                           // jedno losowanie profilu
					frail <- u < frail_share;
					aided <- !frail and u < frail_share + aided_share;
				}
				float mu <- aided ? fatigue_aided_mean : (frail ? fatigue_frail_mean : fatigue_regular_mean);
				float sd <- aided ? fatigue_aided_sd : (frail ? fatigue_frail_sd : fatigue_regular_sd);
				fatigue <- max(0.005, gauss(mu, sd)) / 100.0;     // na metr
				energy <- draw_arrival_energy();                   // różny stan na starcie
				speed_factor <- aided ? speed_factor_aided : (frail ? speed_factor_frail : 1.0);
				move_speed <- player_speed * speed_factor;
			}
		}
	}


	// T5, T6: tylko przy thermal_on; zakresy (jak _check_shade_params)
	action check_shade_params {
		if (route_sun_on or dwell_shade_on) and !thermal_active {
			error "T5 (route_sun_on) i T6 (dwell_shade_on) wymagają thermal_on = true.";
		}
		if route_sun_on {
			if route_sun_beta <= 0 or route_sun_tree_rho < 0 or route_sun_tree_rho > 1 or route_sun_walk_w < 0 {
				error "T5: route_sun_beta > 0, route_sun_tree_rho w [0, 1], route_sun_walk_w >= 0.";
			}
			if route_sun_beta_older = 0 { error "T5: route_sun_beta_older > 0 albo < 0 (= jak wszyscy)."; }
		}
		if dwell_shade_on and (dwell_shade_max < 1.0 or dwell_shade_opt_older <= 0 or dwell_shade_opt_older > 1) {
			error "T6: dwell_shade_max >= 1, dwell_shade_opt_older w (0, 1].";
		}
		if dwell_reach_m < 0 or (dwell_reach_m > 0 and !dwell_shade_on) {
			error "NS4: dwell_reach_m >= 0, a > 0 wymaga dwell_shade_on = true.";
		}
		if (visit_t_ref6 > -999.0) != (visit_t_ref6_typ > -999.0) {
			error "NK2: podaj oba visit_t_ref6 i visit_t_ref6_typ (albo żadnego).";
		}
		shade_track <- thermal_active and (route_sun_on or shade_export);
	}

	// T5: nasłonecznienie odcinka s = 1 − ρ · cień (cień drzewa = (1 − ρ) słońca, Melnikov 2022)
	float th_edge_sun(int a, int b) {
		string key <- string(min(a, b)) + "_" + string(max(a, b));
		float sh <- path_shade_default;
		if th_edge_shade contains_key key { sh <- th_leaf_on ? th_edge_shade[key][0] : th_edge_shade[key][1]; }
		return 1.0 - route_sun_tree_rho * sh;
	}

	bool th_sun_up {
		return th_utci_sun - th_utci_shade > route_sun_min_dutci;
	}

	// T5: koszty krawędzi L · (1 + (β − 1) · s) dla next_hop_to (bez słońca albo β = 1: długości)
	action route_set_cost (float beta, bool up) {
		use_cost <- up and beta != 1.0;
		if !use_cost { return; }
		nlen_cost <- [];
		loop v from: 0 to: length(nodes) - 1 {
			list<float> row <- [];
			list<int> nb <- nadj[v];
			loop k from: 0 to: length(nb) - 1 {
				if empty(nb) { break; }
				row <+ nlen[v][k] * (1.0 + (beta - 1.0) * th_edge_sun(v, nb[k]));
			}
			add row to: nlen_cost;
		}
	}

	// T5: drogi do stref, ławek i celów z kosztem słońca; bez słońca (noc) po długościach (jak _route_rebuild)
	action route_rebuild {
		bool up <- th_sun_up();
		string key <- string(th_leaf_on) + "_" + string(up);
		if key = route_key { return; }
		route_key <- key;
		do route_set_cost(route_sun_beta, up);
		rest_hop <- next_hop_to(rest_zones, map<string, bool>([]));
		if bench_active {
			bench_hop <- []; bench_dist <- [];
			loop z over: rest_zones {
				add next_hop_to([z], map<string, bool>([])) to: bench_hop;
				add copy(last_dist) to: bench_dist;
			}
		}
		if dest_active {
			loop d over: dests { dest_hops[d] <- next_hop_to([d], outside); }
			exit_hops <- next_hop_to(entrances, outside);
		}
		route_older_on <- route_sun_beta_older > 0 and route_sun_beta_older != route_sun_beta;
		if route_older_on {
			do route_set_cost(route_sun_beta_older, up);
			rest_hop_old <- next_hop_to(rest_zones, map<string, bool>([]));
			bench_hop_old <- []; bench_dist_old <- [];
			if bench_active {
				loop z over: rest_zones {
					add next_hop_to([z], map<string, bool>([])) to: bench_hop_old;
					add copy(last_dist) to: bench_dist_old;
				}
			}
		}
		use_cost <- false;
	}

	// shade_results.csv: wiersz = profil wieku × przebieg (jak _reflex_export_shade)
	reflex export_shade when: shade_export and thermal_active and cycle = end_cycle {
		loop g over: ["regular", "frail", "aided"] {
			list<player> ps <- g = "regular" ? player where (!each.frail and !each.aided)
				: (g = "frail" ? player where each.frail : player where each.aided);
			int n <- length(ps);
			if n > 0 {
				int pc <- max(1, sum(ps collect each.park_cycles));
				float ln <- sum(ps collect each.sh_len);
				int rn <- sum(ps collect each.sh_rest_n);
				int bouts <- sum(ps collect each.rest_bouts_n);
				int dn <- sum(ps collect each.th_detour_n);
				save [variant_name, seed, g, n, bouts / n, sum(ps collect each.rest_cycles) / pc, ln / n,
					ln > 0 ? string(sum(ps collect each.sh_sun) / ln) : "n/a",
					rn > 0 ? string(sum(ps collect each.sh_mult_sum) / rn) : "n/a",
					bouts > 0 ? string(sum(ps collect each.sh_extra_sum) / bouts) : "n/a",
					dn > 0 ? string(sum(ps collect each.th_detour_sum) / dn) : "n/a",
					route_sun_on, route_sun_beta, route_sun_beta_older, route_sun_tree_rho, route_sun_walk_w,
					route_sun_min_dutci, dwell_shade_on, dwell_shade_max, dwell_shade_opt_older,
					thermal_scenario, thermal_month, path_shade_default, length(th_edge_shade)]
					to: "../results/shade_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	// pole liczbowe ławki z pliku; -1 = brak (wartości ujemne w pliku też znaczą brak). SHP ucina nazwy pól do 10 znaków
	float point_attr(geometry gg, string nm) {
		if (gg get nm) != nil { return float(gg get nm); }
		string sn <- length(nm) > 10 ? copy_between(nm, 0, 10) : nm;
		return (gg get sn) != nil ? float(gg get sn) : -1.0;
	}

	// Moduł 4b: dane godzinowe, słońce przy strefach, cień odcinków, progi T50 agentów (jak ThermalEnv.__init__)
	action setup_thermal {
		if !rest_on { error "Moduł 4b (thermal_on) wymaga rest_on = true (energia i strefy odpoczynku)."; }
		if clock_end_hour <= clock_start_hour or cycle_seconds <= 0 or shade_slope <= 0 {
			error "Moduł 4b: clock_end_hour > clock_start_hour, cycle_seconds > 0, shade_slope > 0.";
		}
		if !rest_active { return; }
		th_rows <- [];
		th_t_typ <- [];
		if thermal_file != "" {
			matrix mx <- matrix(csv_file(thermal_file, ",", true));
			loop r from: 0 to: mx.rows - 1 {
				if string(mx[0, r]) = "typowy" and int(mx[1, r]) = thermal_month {
					th_t_typ[int(mx[2, r])] <- float(mx[3, r]);
				}
				if string(mx[0, r]) = thermal_scenario and int(mx[1, r]) = thermal_month {
					th_rows[int(mx[2, r])] <- [float(mx[3, r]), float(mx[4, r]), float(mx[5, r]), float(mx[7, r])];
				}
			}
			if empty(th_rows) {
				error "Brak wierszy scenariusza " + thermal_scenario + ", miesiąc " + thermal_month + " w " + thermal_file;
			}
		}
		th_zone_sun <- [];
		if rest_zone_file != "" {
			map<int, list<float>> acc <- [];
			list<point> pool <- network_cleanup ? placement_vertices : nodes;
			loop g over: file(rest_zone_file).contents {
				geometry gg <- geometry(g);
				if point_attr(gg, "sun_summer") >= 0 {
					int v <- node_idx[pool closest_to gg.location];
					float ss <- point_attr(gg, "sun_summer");
					float sp <- point_attr(gg, "sun_spring") >= 0 ? point_attr(gg, "sun_spring") : ss;
					list<float> a <- acc contains_key v ? acc[v] : [0.0, 0.0, 0.0];
					acc[v] <- [a[0] + ss, a[1] + sp, a[2] + 1];
				}
			}
			loop v over: acc.keys { th_zone_sun[v] <- [acc[v][0] / acc[v][2], acc[v][1] / acc[v][2]]; }
		}
		th_edge_shade <- [];
		loop sg over: path_segment where (each.shade >= 0) {
			list<point> pts <- sg.shape.points;
			if (node_idx contains_key first(pts)) and (node_idx contains_key last(pts)) {
				int a <- node_idx[first(pts)];
				int b <- node_idx[last(pts)];
				if a != b {
					th_edge_shade[string(min(a, b)) + "_" + string(max(a, b))] <- [sg.shade, sg.shade_leafless >= 0 ? sg.shade_leafless : sg.shade];
				}
			}
		}
		// T1: własny próg T50 z rozkładu logistycznego (w GAMA z głównego generatora, w porcie z osobnego)
		ask player {
			float u <- min(max(rnd(1.0), 1e-9), 1 - 1e-9);
			th_t50 <- shade_t50 + shade_slope * ln(u / (1 - u))
				+ (aided ? shade_t50_shift_aided : (frail ? shade_t50_shift_frail : 0.0));
		}
		thermal_active <- true;
		th_hour <- -1;
		do thermal_update(0);
	}

	action thermal_update(int cyc) {
		float span <- clock_end_hour - clock_start_hour;
		float x <- cyc * cycle_seconds / 3600.0;
		float h <- clock_start_hour + (x - span * floor(x / span));
		int hour <- int(floor(h)) mod 24;
		if hour = th_hour { return; }
		th_hour <- hour;
		if thermal_file != "" {
			if !(th_rows contains_key hour) { error "Plik godzinowy nie ma godziny " + hour; }
			list<float> row <- th_rows[hour];
			th_t_air <- row[0]; th_utci_shade <- row[1]; th_utci_sun <- row[2]; th_leaf_on <- row[3] = 1.0;
		} else {
			th_t_air <- thermal_t_air; th_utci_shade <- thermal_t_air;
			th_utci_sun <- thermal_t_air + thermal_sun_gain; th_leaf_on <- thermal_leaf_on;
		}
		if route_ready { do route_rebuild(); }   // T5: drogi na nowo, gdy zmienia się słońce albo liście
	}

	float th_zone_sun_of(int v) {
		if !(th_zone_sun contains_key v) { return bench_sun_default; }
		return th_leaf_on ? th_zone_sun[v][0] : th_zone_sun[v][1];
	}

	// Moduł 9: dane hałasu, atraktorów i powietrza (jak EnvMod.__init__)
	action setup_env {
		if !real_env or well_mixed { error "Moduł 9 (noise_on / att_on) wymaga sieci ścieżek (real_env, bez well_mixed)."; }
		if (air_on or noise_visit_beta > 0) and !(bank_on and visit_mode = "agent") {
			error "Moduł 9: air_on i noise_visit_beta działają w Module 5c (bank_on, visit_mode = agent).";
		}
		if noise_r_hi <= noise_r_lo or noise_r_min < 0 or noise_r_min > 1 { error "Moduł 9: noise_r_hi > noise_r_lo i 0 <= noise_r_min <= 1."; }
		if att_stop_max_s < att_stop_min_s or att_stop_min_s < 0 { error "Moduł 9: 0 <= att_stop_min_s <= att_stop_max_s."; }
		if (noise_on or att_on) and !rest_on { write "OSTRZEŻENIE: Moduł 9 bez rest_on – działa tylko ruch (N1 odcinki, R3 postój)."; }
		env_zone_L <- [];
		env_zone_att <- [];
		if rest_on and rest_zone_file != "" {
			map<int, list<float>> acc <- [];
			list<point> pool <- network_cleanup ? placement_vertices : nodes;
			loop g over: file(rest_zone_file).contents {
				geometry gg <- geometry(g);
				int v <- node_idx[pool closest_to gg.location];
				float L <- point_attr(gg, "noise_db") >= 0 ? point_attr(gg, "noise_db") : noise_default_db;
				list<float> a <- acc contains_key v ? acc[v] : [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0];
				list<string> tt <- ["att_water", "att_fountain", "att_view", "att_artwork", "att_playground"];
				list<float> b <- [a[0] + L, a[1] + 1];
				loop k from: 0 to: 4 { b <+ a[k + 2] + max(0.0, point_attr(gg, tt[k])); }
				acc[v] <- b;
			}
			loop v over: acc.keys {
				env_zone_L[v] <- acc[v][0] / acc[v][1];
				env_zone_att[v] <- [acc[v][2] / acc[v][1], acc[v][3] / acc[v][1], acc[v][4] / acc[v][1],
					acc[v][5] / acc[v][1], acc[v][6] / acc[v][1]];
			}
		}
		env_edge_L <- [];
		env_edge_stop <- [];
		map<string, bool> all_e <- [];
		loop sg over: path_segment {
			list<point> pts <- sg.shape.points;
			if (node_idx contains_key first(pts)) and (node_idx contains_key last(pts)) {
				int a <- node_idx[first(pts)];
				int b <- node_idx[last(pts)];
				if a != b {
					string k <- string(min(a, b)) + "_" + string(max(a, b));
					all_e[k] <- true;
					if sg.noise_db >= 0 { env_edge_L[k] <- sg.noise_db; }
					if sg.att_stop_n > 0 { env_edge_stop[k] <- sg.att_stop_n; }
				}
			}
		}
		list<float> ls <- (all_e.keys collect (env_edge_L contains_key each ? env_edge_L[each] : noise_default_db)) sort_by each;
		env_park_L <- empty(ls) ? noise_default_db : ls[length(ls) div 2];
		env_air <- [];
		if air_on and air_mode = "table" {
			if air_file = "" { error "Moduł 9: air_mode = table wymaga air_file (air_hourly.csv)."; }
			matrix mx <- matrix(csv_file(air_file, ",", true));
			loop r from: 0 to: mx.rows - 1 {
				if int(mx[0, r]) = thermal_month { env_air[int(mx[1, r])] <- float(mx[2, r]); }
			}
			if length(env_air) != 24 { error "Moduł 9: " + air_file + " nie ma 24 godzin miesiąca " + thermal_month; }
		} else if air_on and air_mode != "class" {
			error "air_mode: table / class, nie " + air_mode;
		}
		env_active <- true;
	}

	float env_zone_noise (int z) { return env_zone_L contains_key z ? env_zone_L[z] : noise_default_db; }

	float env_edge_noise (int a, int b) {
		string k <- string(min(a, b)) + "_" + string(max(a, b));
		return env_edge_L contains_key k ? env_edge_L[k] : noise_default_db;
	}

	float env_l0 (bool older) { return noise_l0 + (older ? noise_l0_shift_older : 0.0); }

	// R1/R2: Σ a_typ · s_typ ławek strefy z (older = decydujący starszy, carer = jednostka z dzieckiem)
	float env_att_score (bool older, bool carer, int z) {
		if !(env_zone_att contains_key z) { return 0.0; }
		list<float> s <- env_zone_att[z];
		float om <- older ? att_older_mult : 1.0;
		return att_a_water * om * s[0] + att_a_fountain * s[1] + att_a_view * om * s[2] + att_a_artwork * s[3]
			+ (carer ? att_a_playground_carer : att_a_playground) * s[4];
	}

	// R4: średnie pr ławek przy węźle strefy (jak Model._pr_zones)
	action setup_pr {
		if !real_env or well_mixed or !rest_on or rest_zone_file = "" {
			error "R4 (pr_on) wymaga sieci ścieżek, rest_on i rest_zone_file z polem pr ławek.";
		}
		if pr_w < 0 or pr_default < 0 or pr_default > 1 { error "R4: pr_w >= 0 i 0 <= pr_default <= 1."; }
		pr_zone <- [];
		map<int, list<float>> acc <- [];
		list<point> pool <- network_cleanup ? placement_vertices : nodes;
		bool any_pr <- false;
		loop g over: file(rest_zone_file).contents {
			geometry gg <- geometry(g);
			int v <- node_idx[pool closest_to gg.location];
			float x <- pr_default;
			if point_attr(gg, "pr") >= 0 { x <- point_attr(gg, "pr"); any_pr <- true; }
			list<float> a <- acc contains_key v ? acc[v] : [0.0, 0.0];
			acc[v] <- [a[0] + x, a[1] + 1];
		}
		loop v over: acc.keys { pr_zone[v] <- acc[v][0] / acc[v][1]; }
		if !any_pr { write "OSTRZEŻENIE: R4 – plik ławek bez pola pr; wszystkie ławki = pr_default."; }
		pr_active <- true;
	}

	float pr_bench_cost (int z) {
		return - pr_bench_m * ln(1.0 + pr_w * (pr_zone contains_key z ? pr_zone[z] : pr_default));
	}

	// N1 + R1 jako metry drogi: env_bench_m × (−ln waga)
	float env_bench_cost (bool older, bool carer, int z) {
		float c <- 0.0;
		if noise_on and noise_beta_bench > 0 { c <- c + noise_beta_bench * max(0.0, env_zone_noise(z) - env_l0(older)); }
		if att_on and att_w > 0 { c <- c - ln(1.0 + att_w * env_att_score(older, carer, z)); }
		return env_bench_m * c;
	}

	// N2: mnożnik odzysku energii na ławce w strefie z
	float env_recovery (bool older, string sx, int z) {
		if !(noise_on and noise_recovery_on) { return 1.0; }
		float t <- min(1.0, max(0.0, (env_zone_noise(z) - noise_r_lo) / (noise_r_hi - noise_r_lo)));
		float drop <- t * (1.0 - noise_r_min);
		if older and sx = "F" { drop <- drop * noise_r_older_female_mult; }
		return max(0.0, 1.0 - drop);
	}

	// A1 i N4: mnożnik λ wejść (poza kalibracją λ₀)
	float env_visit_mult (int hour) {
		float f <- 1.0;
		if air_on { f <- f * (air_mode = "table" ? env_air[hour] : air_mullan[air_class]); }
		if noise_on and noise_visit_beta > 0 { f <- f * exp(-noise_visit_beta * max(0.0, env_park_L - noise_l0)); }
		return f;
	}

	// pr_results.csv: wiersz = profil wieku × przebieg (jak _reflex_export_pr)
	reflex export_pr when: pr_export and pr_active and cycle = end_cycle {
		loop g over: ["regular", "frail", "aided"] {
			list<player> ps <- g = "regular" ? player where (!each.frail and !each.aided)
				: (g = "frail" ? player where each.frail : player where each.aided);
			int n <- length(ps);
			if n > 0 {
				int r <- sum(ps collect each.pr_rest_n);
				save [variant_name, seed, g, n, r / n,
					r > 0 ? string(sum(ps collect each.pr_rest_sum) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.pr_rest_hi) / r) : "n/a",
					length(pr_zone), pr_w, pr_default, pr_bench_m]
					to: "../results/pr_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	// env_results.csv: wiersz = profil wieku × przebieg (jak _reflex_export_env)
	reflex export_env when: env_export and env_active and cycle = end_cycle {
		loop g over: ["regular", "frail", "aided"] {
			list<player> ps <- g = "regular" ? player where (!each.frail and !each.aided)
				: (g = "frail" ? player where each.frail : player where each.aided);
			int n <- length(ps);
			if n > 0 {
				int r <- sum(ps collect each.m9_rest_n);
				int en <- sum(ps collect each.m9_edge_n);
				save [variant_name, seed, g, n, sum(ps collect each.m9_rest_n) / n,
					r > 0 ? string(sum(ps collect each.m9_rest_L) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.m9_rest_55) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.m9_rest_65) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.m9_rest_r) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.m9_rest_A) / r) : "n/a",
					r > 0 ? string(sum(ps collect each.m9_rest_att) / r) : "n/a",
					en > 0 ? string(sum(ps collect each.m9_edge_L) / en) : "n/a",
					sum(ps collect each.m9_stops) / n, env_park_L, length(env_zone_L), length(env_edge_L),
					length(env_edge_stop), noise_on, noise_l0, noise_beta_bench, noise_beta_path, noise_recovery_on,
					noise_r_min, noise_l0_shift_older, noise_r_older_female_mult, noise_visit_beta, env_bench_m,
					air_on, air_mode, air_class, att_on, att_w, att_older_mult, att_stop_on, att_stop_p, thermal_month]
					to: "../results/env_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	reflex thermal_clock when: thermal_active {
		do thermal_update(cycle);
	}

	// thermal_results.csv: wiersz = profil wieku × przebieg (jak _reflex_export_thermal)
	reflex export_thermal when: thermal_export and thermal_active and cycle = end_cycle {
		loop g over: ["regular", "frail", "aided"] {
			list<player> ps <- g = "regular" ? player where (!each.frail and !each.aided)
				: (g = "frail" ? player where each.frail : player where each.aided);
			int n <- length(ps);
			if n > 0 {
				int pc <- max(1, sum(ps collect each.park_cycles));
				int rn <- sum(ps collect each.th_rest_n);
				int wc <- sum(ps collect each.th_walk_cycles);
				int dn <- sum(ps collect each.th_detour_n);
				save [variant_name, seed, g, n, sum(ps collect each.rest_bouts_n) / n,
					sum(ps collect each.rest_cycles) / pc, sum(ps collect each.low_energy_cycles) / pc,
					rn > 0 ? string(sum(ps collect each.th_rest_match_sum) / rn) : "n/a",
					rn > 0 ? string(sum(ps collect each.th_rest_mismatch_n) / rn) : "n/a",
					wc > 0 ? string(sum(ps collect each.th_heat_sum) / wc) : "n/a",
					dn > 0 ? string(sum(ps collect each.th_detour_sum) / dn) : "n/a",
					thermal_scenario, thermal_month, clock_start_hour, clock_end_hour, shade_t50, shade_slope,
					bench_thermal_w, bench_detour_m, dwell_mismatch_factor, utci_heat_threshold,
					k_heat_regular, k_heat_frail, k_heat_aided, path_shade_default,
					length(th_zone_sun), length(th_edge_shade)]
					to: "../results/thermal_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	// Moduł 7: energia dziecka przy wejściu (jak arrival_energy w porcie dla profilu regular)
	float child_arrival_energy(float fat) {
		if arrival_energy = "uniform" { return rnd(rest_threshold, 1.0); }
		float d <- 0.0;
		if rnd(1.0) < arrival_transit_share {
			d <- arrival_transit_dist;
		} else if arrival_dist_mean > 0 {
			d <- -arrival_dist_mean * ln(max(1.0e-12, 1.0 - rnd(1.0)));
		}
		return max(0.0, 1.0 - fat * d);
	}

	// Moduł 7: podział odwiedzających na jednostki (jak _setup_groups w porcie)
	action setup_groups {
		if !real_env or well_mixed {
			write "Moduł 7 (grupy i dzieci) działa tylko na sieci - pominięty.";
			return;
		}
		if kin_on { error "Moduł 7 (grupy) nie jest łączony z Modułem 3 (kin_on)."; }
		if child_share < 0 or child_share > 1 or group_speed_penalty < 0 {
			error "child_share w [0, 1], group_speed_penalty >= 0: " + child_share + ", " + group_speed_penalty;
		}
		if speed_factor_child <= 0 or fatigue_factor_child < 0 { error "speed_factor_child > 0, fatigue_factor_child >= 0"; }
		list<float> sh <- (group_size_shares split_with ",;") collect float(each);
		if empty(sh) or !empty(sh where (each < 0)) or sum(sh) <= 0 {
			error "group_size_shares: nieujemne udziały o dodatniej sumie: " + group_size_shares;
		}
		float tot <- sum(sh);
		sh <- sh collect (each / tot);
		list<player> pool <- shuffle(player where !each.through);
		int i <- 0;
		loop while: i < length(pool) {
			float u <- rnd(1.0);
			int k <- length(sh);
			float acc <- 0.0;
			bool found <- false;
			loop j from: 0 to: length(sh) - 1 {
				if !found {
					acc <- acc + sh[j];
					if u < acc { k <- j + 1; found <- true; }
				}
			}
			int nchild <- 0;
			if k >= 2 and flip(child_share) { nchild <- k = 2 ? 1 : rnd(1, 2); }
			int na <- min(k - nchild, length(pool) - i);
			list<player> adults <- copy_between(pool, i, i + na);
			i <- i + na;
			if length(adults) + nchild < 2 {
				ask adults[0] { unit_type <- "single"; }
			} else {
				player lead <- adults[0];
				int gid <- length(group_leads);
				group_leads <+ lead;
				string ut <- nchild > 0 ? "with_child" : (length(adults) = 2 ? "pair" : "group3");
				ask lead {
					group_id <- gid;
					grp_adults <- copy_between(adults, 1, length(adults));
					unit_type <- ut;
				}
				loop q over: lead.grp_adults {
					ask q {
						group_id <- gid; group_lead <- lead; unit_type <- ut;
						in_park <- lead.in_park; visit_no <- lead.visit_no;
					}
				}
				if nchild > 0 {                       // GAML: pętla from 1 to 0 liczyłaby w dół
					loop c from: 1 to: nchild {
						float fat <- 0.0;
						float e <- 1.0;
						if rest_active {
							fat <- max(0.005, gauss(fatigue_regular_mean, fatigue_regular_sd)) / 100.0 * fatigue_factor_child;
							e <- child_arrival_energy(fat);
						}
						ask lead { ch_fatigue <+ fat; ch_energy <+ e; ch_low <+ 0; ch_zero <+ 0; }
					}
				}
			}
		}
		group_active <- true;
		if sex_on { do setup_sex(); }                 // Moduł 8: przed prędkością grupy
		loop lead over: group_leads {
			list<player> adults <- [lead] + lead.grp_adults;
			int nchild <- length(lead.ch_energy);
			int n <- length(adults) + nchild;
			float slow <- min((adults collect each.speed_factor) + (nchild > 0 ? [speed_factor_child] : list<float>([])));
			ask lead {
				group_factor <- slow / speed_factor * max(0.05, 1.0 - group_speed_penalty * (n - 1));
				move_speed <- player_speed * speed_factor * group_factor;
				do group_push();
			}
		}
	}

	// Moduł 8: płeć (jak _setup_sex w porcie; GAML: wspólny generator, więc porównanie z portem statystyczne)
	action setup_sex {
		loop v over: [female_share, female_share_older, female_share_alone, female_share_with_child] {
			if v < 0 or v > 1 { error "Moduł 8: udziały kobiet w [0, 1]"; }
		}
		if speed_factor_female <= 0 or speed_factor_female_older <= 0 { error "speed_factor_female(_older) > 0"; }
		if fatigue_factor_female < 0 or arrival_dist_factor_female < 0 { error "fatigue_factor_female i arrival_dist_factor_female >= 0"; }
		list<player> young <- player where !(each.frail or each.aided);
		float r <- female_share;
		if group_active {
			int na <- length(young where (each.unit_type = "single"));
			int nk <- length(young where (each.unit_type = "with_child"));
			int nr <- length(young) - na - nk;
			if nr > 0 {
				r <- (female_share * length(young) - female_share_alone * na - female_share_with_child * nk) / nr;
				if r <= 0 or r >= 1 { write "Moduł 8: udział kobiet w pozostałych grupach obcięty."; }
				r <- min(1.0, max(0.0, r));
			}
		}
		loop p over: player {                           // jedno losowanie na gracza, w kolejności
			float sh <- female_share;
			if p.frail or p.aided { sh <- female_share_older; }
			else if group_active {
				sh <- p.unit_type = "single" ? female_share_alone : (p.unit_type = "with_child" ? female_share_with_child : r);
			}
			float u <- rnd(1.0);
			ask p { sex <- u < sh ? "F" : "M"; }
		}
		loop l over: group_leads {
			if !empty(l.ch_energy) {
				loop k from: 0 to: length(l.ch_energy) - 1 { ask l { ch_sex <+ flip(0.5) ? "F" : "M"; } }
			}
		}
		ask player where (each.sex = "F") {
			if travel_mode = "walk" {
				speed_factor <- speed_factor * ((frail or aided) ? speed_factor_female_older : speed_factor_female);
				move_speed <- player_speed * speed_factor;
			}
			if rest_active and (fatigue_factor_female != 1.0 or arrival_dist_factor_female != 1.0) {
				fatigue <- fatigue * fatigue_factor_female;
				if arrivals > 0 {                       // energia startowa z nowym zmęczeniem i drogą
					arrival_energy_sum <- arrival_energy_sum - energy;
					arrivals <- arrivals - 1;
					energy <- draw_arrival_energy();
				}
			}
		}
		sex_active <- true;
	}

	// sex_results.csv: wiersz = płeć × profil (jak _reflex_export_sex w porcie)
	reflex export_sex when: sex_export and sex_active and cycle = end_cycle {
		loop sx over: ["F", "M"] {
			string ox <- sx = "F" ? "M" : "F";
			list<int> same <- sex_coop contains_key (sx + sx) ? sex_coop[sx + sx] : [0, 0];
			list<int> oth <- sex_coop contains_key (sx + ox) ? sex_coop[sx + ox] : [0, 0];
			loop prof over: ["regular", "frail", "aided", "child"] {
				int n <- 0; int pc <- 0; int rb <- 0; int rc <- 0; int lo <- 0; int games <- 0;
				float spd <- 0.0;
				list<player> ps <- [];
				if prof = "child" {
					loop l over: group_leads {
						if !empty(l.ch_sex) {
							loop k from: 0 to: length(l.ch_sex) - 1 {
								if l.ch_sex[k] = sx {
									n <- n + 1; pc <- pc + l.ch_park_cycles; rb <- rb + l.ch_rest_bouts;
									rc <- rc + l.ch_rest_cycles; lo <- lo + l.ch_low[k]; spd <- spd + speed_factor_child;
								}
							}
						}
					}
				} else {
					ps <- player where (each.sex = sx and (prof = "aided" ? each.aided : (prof = "frail" ? each.frail : !(each.frail or each.aided))));
					n <- length(ps);
					if n > 0 {
						pc <- sum(ps collect each.park_cycles); rb <- sum(ps collect each.rest_bouts_n);
						rc <- sum(ps collect each.rest_cycles); lo <- sum(ps collect each.low_energy_cycles);
						spd <- sum(ps collect each.speed_factor);
						loop p over: ps { loop v over: p.met_count.values { games <- games + v; } }
					}
				}
				if n > 0 {
					pc <- max(1, pc);
					list<player> units <- ps where (each.unit_type != "");
					save [variant_name, seed, sx, prof, n, spd / n, rb / n, rc / pc, lo / pc,
						prof = "child" ? "n/a" : string(games / n),
						(prof = "child" or same[1] = 0) ? "n/a" : string(same[0] / same[1]),
						(prof = "child" or oth[1] = 0) ? "n/a" : string(oth[0] / oth[1]),
						empty(units) ? "n/a" : string(length(units where (each.unit_type = "single")) / length(units)),
						female_share, female_share_older, speed_factor_female, speed_factor_female_older,
						fatigue_factor_female, arrival_dist_factor_female, female_share_alone, female_share_with_child]
						to: "../results/sex_results.csv" rewrite: false format: "csv" header: false;
				}
			}
		}
	}

	// groups_results.csv: wiersz = typ jednostki i dzieci (jak _reflex_export_groups w porcie)
	reflex export_groups when: group_export and group_active and cycle = end_cycle {
		loop t over: ["single", "pair", "group3", "with_child", "child"] {
			list<player> ps <- t = "child" ? list<player>([]) : player where (each.unit_type = t);
			list<player> leads <- t = "child" ? group_leads where !empty(each.ch_energy) : ps where (each.group_lead = nil);
			int kids <- sum(leads collect length(each.ch_energy));
			int n <- t = "child" ? kids : length(ps);
			if n > 0 {
				int pc <- 0; int rb <- 0; int rc <- 0; int lo <- 0; int ze <- 0;
				if t = "child" {
					loop l over: leads {
						int nc <- length(l.ch_energy);
						pc <- pc + nc * l.ch_park_cycles; rb <- rb + nc * l.ch_rest_bouts; rc <- rc + nc * l.ch_rest_cycles;
						lo <- lo + sum(l.ch_low); ze <- ze + sum(l.ch_zero);
					}
				} else {
					pc <- sum(ps collect each.park_cycles); rb <- sum(ps collect each.rest_bouts_n);
					rc <- sum(ps collect each.rest_cycles); lo <- sum(ps collect each.low_energy_cycles);
					ze <- sum(ps collect each.zero_energy_cycles);
				}
				pc <- max(1, pc);
				int games <- 0; int rep <- 0;
				loop p over: ps { loop v over: p.met_count.values { games <- games + v; rep <- rep + v - 1; } }
				list<int> bn <- [0, 0, 0, 0];
				loop k from: 0 to: 3 { bn[k] <- sum(ps collect each.bench_n[k]); }
				int b <- sum(bn);
				save [variant_name, seed, t, t = "child" ? "n/a" : string(length(leads)), n, kids,
					empty(leads) or t = "child" ? "n/a" : string(sum(leads collect each.move_speed) / length(leads) / player_speed),
					rb / n, rc / pc, lo / pc, ze / pc,
					b > 0 ? string((bn[1] + bn[2] + bn[3]) / b) : "n/a",
					empty(ps) ? "n/a" : string(games / length(ps)), games > 0 ? string(rep / games) : "n/a",
					replace(group_size_shares, ",", "/"), group_speed_penalty, child_share, speed_factor_child, fatigue_factor_child]
					to: "../results/groups_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	// Moduł 4c: odległości i następne węzły do każdej strefy osobno (jak _setup_benches w porcie); bez losowań
	action setup_benches {
		if bench_seats < 1 { error "bench_seats musi być >= 1, nie " + bench_seats; }
		bench_hop <- []; bench_dist <- []; bench_cap <- [];
		loop z over: rest_zones {
			add next_hop_to([z], map<string, bool>([])) to: bench_hop;
			add copy(last_dist) to: bench_dist;
			add bench_seats * (zone_mult contains_key z ? zone_mult[z] : 1) to: bench_cap;
		}
		bench_active <- true;
	}

	// bench_results.csv: wiersz = profil wieku; udziały odpoczynków wg zajętości ławki (jak _reflex_export_bench)
	reflex export_bench when: bench_export and bench_active and cycle = end_cycle {
		loop g over: ["regular", "frail", "aided"] {
			list<player> ps <- g = "regular" ? player where (!each.frail and !each.aided)
				: (g = "frail" ? player where each.frail : player where each.aided);
			int n <- length(ps);
			if n > 0 {
				list<int> k <- [0, 0, 0, 0];
				loop i from: 0 to: 3 { k[i] <- sum(ps collect each.bench_n[i]); }
				int b <- sum(k);
				save [variant_name, seed, g, n, b / n,
					b > 0 ? string(k[0] / b) : "n/a", b > 0 ? string(k[1] / b) : "n/a",
					b > 0 ? string(k[2] / b) : "n/a", b > 0 ? string(k[3] / b) : "n/a",
					length(rest_zones), sum(bench_cap), bench_seats, bench_empty_detour_m,
					bench_empty_detour_aided_m, bench_adjacent_penalty_m]
					to: "../results/bench_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	action setup_bank {
		if !(bank_present_share > 0 and bank_present_share <= 1) { error "bank_present_share musi być w (0, 1]: " + bank_present_share; }
		if bank_mean_stay < 1 { error "bank_mean_stay musi być >= 1: " + bank_mean_stay; }
		if kin_on { error "Moduł 5 (bank) nie jest jeszcze łączony z Modułem 3 (kin_on)."; }
		if !(visit_mode in ["pool", "agent"]) { error "visit_mode: pool / agent, nie " + visit_mode; }
		if visit_mode = "agent" and !visit_profile_on {
			error "Moduł 5c (visit_mode = agent) wymaga visit_profile_on = true (tabele godzin i miesięcy).";
		}
		if visit_social_on and visit_mode != "agent" { error "R5 (visit_social_on) wymaga visit_mode = agent (Moduł 5c)."; }
		if visit_memory_on and (visit_mode != "agent" or !rest_on) { error "Moduł 5d (visit_memory_on) wymaga visit_mode = agent (5c) i rest_on = true."; }
		if visit_memory_on and !(visit_memory_beta >= 0 and visit_memory_beta <= 1 and visit_memory_halflife > 0) {
			error "Moduł 5d: visit_memory_beta w [0, 1], visit_memory_halflife > 0";
		}
		bank_active <- true;
		if real_env and !well_mixed {
			bank_nodes <- (network_cleanup ? placement_vertices : nodes) where (!empty(nadj[node_idx[each]]));
		}
		if visit_profile_on {
			if length(visit_month_factors) != 12 or length(visit_hour_factors) != 24 {
				error "Moduł 5b: visit_month_factors ma 12 wartości, visit_hour_factors 24.";
			}
			if clock_end_hour <= clock_start_hour or cycle_seconds <= 0 {
				error "Moduł 5b: clock_end_hour > clock_start_hour, cycle_seconds > 0.";
			}
		}
		list<player> present;
		if visit_profile_on {
			if length(visit_hour_factors_older) != 24 { error "Moduł 5b: visit_hour_factors_older ma 24 wartości."; }
			present <- [];
			loop pp over: list(player) {
				if flip(bank_share(0, pp.frail or pp.aided)) { present << pp; }
			}
		} else {
			int k <- round(bank_present_share * length(player));
			if k mod 2 = 1 and k - bank_present_share * length(player) = 0.5 { k <- k - 1; }   // połówki do parzystej, jak round w Pythonie
			present <- k among list(player);
		}
		ask player {
			if self in present { visit_no <- 1; } else { do bank_leave(); }
		}
	}

	// Moduł 5: w parku odejście z p = 1/stay; w banku powrót z p dobranym tak, by w stanie ustalonym
	// w parku był udział bank_present_share puli (jak _reflex_visitor_bank w porcie)
	// docelowy udział puli w parku; przy visit_profile_on zależny od miesiąca i godziny (jak bank_share w porcie)
	float bank_share (int cyc, bool older) {
		if !visit_profile_on { return bank_present_share; }
		float span <- clock_end_hour - clock_start_hour;
		float x <- cyc * cycle_seconds / 3600.0;
		int h <- int(clock_start_hour + (x - span * floor(x / span))) mod 24;
		list<float> hours <- older ? visit_hour_factors_older : visit_hour_factors;
		float f <- visit_month_factors[(thermal_month - 1) mod 12] * hours[h];
		if visit_weather_on and thermal_active and (th_rows contains_key h) and (th_t_typ contains_key h) {
			f <- f * visit_weather_s(th_rows[h][0], older, true) / visit_weather(th_t_typ[h], older);
		}
		return min(1.0, bank_present_share * f);
	}

	float visit_weather (float ta, bool older) {
		return visit_weather_s(ta, older, false);
	}

	// G3: progi krzywej f [zimno, upał]; TG2 osobne dla starszych; NK2 przesunięcie tylko dla Ta scenariusza
	list<float> visit_thresholds (bool older, bool scen) {
		float tc <- (older and visit_cold_t_older >= 0) ? visit_cold_t_older : visit_cold_t;
		float tw <- (older and visit_heat_t_older >= 0) ? visit_heat_t_older : visit_heat_t;
		if scen and visit_t_ref6 > -999.0 {
			float d <- visit_adapt_slope * (visit_t_ref6 - visit_t_ref6_typ);
			tc <- tc + d;
			tw <- tw + d;
		}
		return [tc, tw];
	}

	float visit_weather_s (float ta, bool older, bool scen) {
		float heat <- older ? visit_heat_slope_older : visit_heat_slope;
		list<float> tt <- visit_thresholds(older, scen);
		return max(0.05, 1.0 - visit_cold_slope * max(0.0, tt[0] - ta)) * max(0.05, 1.0 - heat * max(0.0, ta - tt[1]));
	}

	float bank_q_return (float sh, float q_leave) {
		float q <- sh >= 1.0 ? 1.0 : min(1.0, q_leave * sh / (1.0 - sh));
		if dest_active and exit_walk_n > 0 and sh < 1.0 {
			q <- min(1.0, sh / ((1.0 - sh) * (bank_mean_stay + exit_walk_sum / exit_walk_n)));
		}
		return q;
	}

	action visitor_bank_step {
		if visit_active {
			do visit_agents_step();
			bank_present_sum <- bank_present_sum + (player count each.in_park);
			bank_samples <- bank_samples + 1;
			return;
		}
		float q_leave <- 1.0 / bank_mean_stay;
		float sh_reg <- bank_share(cycle, false);
		float q_reg <- bank_q_return(sh_reg, q_leave);
		float sh_old <- visit_profile_on ? bank_share(cycle, true) : sh_reg;   // Moduł 5b: starsi osobno
		float q_old <- visit_profile_on ? bank_q_return(sh_old, q_leave) : q_reg;
		ask player where (each.group_lead = nil) {      // Moduł 7: członek grupy idzie za liderem
			bool old <- visit_profile_on and (frail or aided);
			float sh <- old ? sh_old : sh_reg;
			float q_return <- old ? q_old : q_reg;
			if in_park {
				if dest_active {
					if !through and !wants_exit and sh < 1.0 and flip(q_leave) {
						wants_exit <- true; dwell_left <- 0; exit_start <- cycle;
						goal <- -1; goal_kind <- "exit";
					}
				} else if sh < 1.0 and flip(q_leave) {
					do bank_leave();
				}
			} else if flip(q_return) {
				do bank_enter();
			}
		}
		bank_present_sum <- bank_present_sum + (player count each.in_park);
		bank_samples <- bank_samples + 1;
	}

	// --- Moduł 5c: decyzja o wyjściu do parku podejmowana przez agenta (jak w porcie) ---
	string visit_profile (player p) {
		return p.youth ? "youth" : ((p.frail or p.aided) ? "older" : "regular");
	}

	// godzina lokalna (liczba rzeczywista) w oknie clock_start_hour..clock_end_hour
	float visit_time (int cyc) {
		float span <- clock_end_hour - clock_start_hour;
		float x <- cyc * cycle_seconds / 3600.0;
		return clock_start_hour + (x - span * floor(x / span));
	}

	int visit_day_of (int cyc) {
		float span <- clock_end_hour - clock_start_hour;
		return int(floor(cyc * cycle_seconds / 3600.0 / span));
	}

	float visit_dark (float t, float d) {
		int m <- (thermal_month - 1) mod 12;
		float dw <- sun_dawn_by_month[m]; float sr <- sun_rise_by_month[m];
		float ss <- sun_set_by_month[m]; float dk <- sun_dusk_by_month[m];
		if t >= sr and t <= ss { return 1.0; }
		if t > ss and t < dk { return 1.0 - (1.0 - d) * (t - ss) / (dk - ss); }
		if t > dw and t < sr { return d + (1.0 - d) * (t - dw) / (sr - dw); }
		return d;
	}

	float visit_factor (string prof, float t, bool avail_child, float d) {
		int h <- int(t) mod 24;
		list<float> hours <- prof = "regular" ? visit_hour_factors : (prof = "older" ? visit_hour_factors_older : visit_hour_factors_youth);
		float f <- visit_month_factors[(thermal_month - 1) mod 12] * hours[h];
		if visit_weather_on and thermal_active and (th_rows contains_key h) and (th_t_typ contains_key h) {
			f <- f * visit_weather_s(th_rows[h][0], prof = "older", true) / visit_weather(th_t_typ[h], prof = "older");
		}
		if visit_day_type = "workday" {
			float g <- prof = "regular" ? visit_avail_workday[h] : (prof = "older" ? visit_avail_workday_older[h] : visit_avail_workday_child[h]);
			if avail_child { g <- min(g, visit_avail_workday_child[h]); }   // W-g: grupa z dzieckiem
			f <- f * g;
		}
		if dark_visit_on { f <- f * visit_dark(t, d < 0 ? dark_d : d); }
		return f;
	}

	float visit_mu (string prof, float t) {
		float stay <- visit_stay_min < 0 ? float(bank_mean_stay) : visit_stay_min * 60.0 / cycle_seconds;
		float mu <- 1.0 / (stay * (prof = "older" ? visit_stay_factor_older : 1.0));
		int h <- int(t) mod 24;
		if visit_heat_stay_on and visit_weather_on and thermal_active and (th_rows contains_key h) and (th_t_typ contains_key h) {
			float k <- prof = "older" ? visit_heat_slope_older : visit_heat_slope;
			float w0 <- max(0.3, 1.0 - k * max(0.0, th_rows[h][0] - visit_thresholds(prof = "older", true)[1]));
			float w1 <- max(0.3, 1.0 - k * max(0.0, th_t_typ[h] - visit_thresholds(prof = "older", false)[1]));
			mu <- mu * w1 / w0;
		}
		return mu;
	}

	float visit_fcache (string prof, int cyc) {
		string key <- prof + "_" + cyc;
		if !(visit_fc contains_key key) { visit_fc[key] <- visit_factor(prof, visit_time(cyc), false, -1.0); }
		return visit_fc[key];
	}

	float visit_mucache (string prof, int cyc) {
		string key <- prof + "_" + cyc;
		if !(visit_mc contains_key key) { visit_mc[key] <- visit_mu(prof, visit_time(cyc)); }
		return visit_mc[key];
	}

	// oczekiwany średni udział w parku i liczba wejść na jednostkę w oknie dnia (jak _visit_expect w porcie)
	list<float> visit_expect (string prof, float lam0) {
		int step <- 40;
		float sig <- visit_propensity_sigma;
		int n <- int(ceil((clock_end_hour - clock_start_hour) * 3600.0 / cycle_seconds / step));
		float pres <- 0.0; float ent <- 0.0;
		int nn <- sig <= 0 ? 1 : 9;
		loop j from: 0 to: nn - 1 {
			float a <- sig <= 0 ? 1.0 : exp(sig * sqrt(2.0) * gh_x[j] - sig * sig / 2.0);
			float w <- sig <= 0 ? 1.0 : gh_w[j] / sqrt(#pi);
			float pr <- -1.0;
			float sp <- 0.0; float se <- 0.0;
			loop k from: 0 to: n - 1 {
				float lam <- lam0 * a * visit_fcache(prof, k * step);
				float mu <- visit_mucache(prof, k * step);
				float pinf <- lam / (lam + mu);
				if pr < 0 { pr <- pinf; }
				float p1 <- pinf + (pr - pinf) * exp(-(lam + mu) * step);
				se <- se + lam * step * (1.0 - (pr + p1) / 2.0);
				sp <- sp + (pr + p1) / 2.0;
				pr <- p1;
			}
			pres <- pres + w * sp / n;
			ent <- ent + w * se;
		}
		return [pres, ent];
	}

	// W-t a: liczebność puli dziennej przed utworzeniem agentów (jak apply_visit_pool w porcie)
	action apply_visit_pool {
		if visit_pool != "isochrone" { error "visit_pool: \"\" / isochrone, nie " + visit_pool; }
		if !(bank_on and visit_profile_on and visit_mode = "agent" and rest_on) { error "W-t (visit_pool = isochrone) wymaga bank_on, visit_profile_on, visit_mode = agent i rest_on (bez rest_on nie ma profilu starszych)."; }
		if !(visit_pool_pop contains_key visit_park) { error "W-t: visit_park = staszica / poludniowy / grabiszynski / szczytnicki / zachodni, nie " + visit_park; }
		if !((visit_catchment_share = -1.0 or (visit_catchment_share >= 0 and visit_catchment_share <= 1)) and visit_pool_headroom >= 1.0
			and visit_pool_population >= 0 and visit_pool_population_older >= 0) {
			error "W-t: visit_catchment_share −1 albo [0, 1], visit_pool_headroom >= 1, mieszkańcy >= 0.";
		}
		int pop <- visit_pool_population; int pop_old <- visit_pool_population_older;
		if pop = 0 and pop_old = 0 { pop <- visit_pool_pop[visit_park][0]; pop_old <- visit_pool_pop[visit_park][1]; }
		float cr <- visit_catchment_share; float co <- visit_catchment_share;
		if cr < 0 { cr <- visit_catchment_park[visit_park][0]; co <- visit_catchment_park[visit_park][1]; }
		float k <- visit_month_factors[(thermal_month - 1) mod 12] / (sum(visit_month_factors) / 12.0) * visit_pool_headroom;
		int n_reg <- int(floor(pop * cr * visit_rate_per_day * k + 0.5));
		int n_old <- int(floor(pop_old * co * visit_rate_per_day_older * k + 0.5));
		int n <- n_reg + n_old;
		if n < 2 { error "W-t: pula " + n + " < 2 osoby."; }
		if compat_core {
			compat_N <- n;
		} else {                                   // skład strategii zachowany, zaokrąglenie skumulowane
			list<int> cur <- [nb_QLEARN, nb_AQLEARN, nb_TFT, nb_ALLC, nb_ALLD, nb_FTFT, nb_TF2T, nb_GRIM, nb_WSLS];
			int tot <- sum(cur);
			if tot <= 0 { error "W-t: brak agentów do przeskalowania (nb_* = 0)."; }
			list<int> nw <- [];
			int acc <- 0; int prev <- 0;
			loop i from: 0 to: 8 {
				acc <- acc + cur[i];
				int c2 <- int(floor(acc * n / tot + 0.5));
				nw <+ c2 - prev;
				prev <- c2;
			}
			nb_QLEARN <- nw[0]; nb_AQLEARN <- nw[1]; nb_TFT <- nw[2]; nb_ALLC <- nw[3]; nb_ALLD <- nw[4];
			nb_FTFT <- nw[5]; nb_TF2T <- nw[6]; nb_GRIM <- nw[7]; nb_WSLS <- nw[8];
		}
		float old_sh <- n_old / n;
		float fa <- frail_share + aided_share;
		if fa > 0 {
			aided_share <- old_sh * aided_share / fa;
			frail_share <- old_sh - aided_share;
		} else {
			frail_share <- old_sh;
		}
		visit_pool_n <- [n_reg, n_old];
		write "W-t: pula " + n + " (zwykli " + n_reg + ", starsi " + n_old + ")";
	}

	// f_g w koszykach po 40 cykli: [scenariusz, bez pogody, dzień typowy roku] (jak _visit_day_factors w porcie)
	list<list<float>> visit_day_factors (string g, bool child) {
		int n <- int(ceil((clock_end_hour - clock_start_hour) * 3600.0 / cycle_seconds / 40));
		float mr <- visit_month_factors[(thermal_month - 1) mod 12] / (sum(visit_month_factors) / 12.0);
		list<float> fs <- []; list<float> fn <- []; list<float> ft <- [];
		loop k from: 0 to: n - 1 {
			float t <- visit_time(k * 40);
			float f <- visit_factor(g, t, child, -1.0);
			int h <- int(t) mod 24;
			float wr <- 1.0;
			if visit_weather_on and thermal_active and (th_rows contains_key h) and (th_t_typ contains_key h) {
				wr <- visit_weather(th_rows[h][0], g = "older") / visit_weather(th_t_typ[h], g = "older");
			}
			// Moduł 9 w trybie puli (A1, N4): mnożnik wejść tylko w scenariuszu, jak pogoda (w trybie λ działa na λ)
			fs <+ (visit_pool != "" and env_active and (air_on or noise_visit_beta > 0)) ? f * env_visit_mult(h) : f;
			fn <+ f / wr;
			ft <+ (mr > 0 ? f / wr / mr : 0.0);
		}
		return [fs, fn, ft];
	}

	// W-t a: cykl wejścia dziś (−1 = nie idzie); p = M_w / zapas, pora z dystrybuanty f_g
	int visit_pool_draw (player p, string g) {
		bool child <- !empty(p.ch_energy);
		string key <- g + "_" + child;
		if !(visit_pool_cdf contains_key key) {
			list<list<float>> ff <- visit_day_factors(g, child);
			list<float> cdf <- [];
			float acc <- 0.0;
			loop f over: ff[0] { acc <- acc + f; cdf <+ acc; }
			visit_pool_cdf[key] <- cdf;
			float sn <- sum(ff[1]);
			visit_pool_q[key] <- min(1.0, (sn > 0 ? acc / sn : 0.0) / visit_pool_headroom);
		}
		list<float> cdf <- visit_pool_cdf[key];
		if last(cdf) > 0 and flip(visit_pool_q[key] * p.visit_m * p.mem_m) {   // R5: × m_i, 5d: × m5d_i (1 przy wyłączonych)
			float u <- rnd(1.0) * last(cdf);
			int b <- 0;
			loop while: b < length(cdf) - 1 and cdf[b] <= u { b <- b + 1; }
			return b * 40 + int(rnd(1.0) * 40);
		}
		return -1;
	}

	action setup_visit_agents {
		if !(visit_calib in ["share", "rate"]) { error "visit_calib: share / rate, nie " + visit_calib; }
		if !(visit_day_type in ["workday", "free"]) { error "visit_day_type: workday / free, nie " + visit_day_type; }
		if length(visit_avail_workday) != 24 or length(visit_avail_workday_older) != 24 or length(visit_avail_workday_child) != 24
			or length(visit_hour_factors_youth) != 24 { error "Moduł 5c: tabele godzin mają 24 wartości."; }
		if length(sun_dawn_by_month) != 12 or length(sun_rise_by_month) != 12 or length(sun_set_by_month) != 12
			or length(sun_dusk_by_month) != 12 { error "Moduł 5c: tabele słońca mają 12 wartości."; }
		if length(visit_cap_walk_min) != 3 { error "Moduł 5c: visit_cap_walk_min ma 3 wartości (zwykli, frail, aided)."; }
		if !(visit_propensity_sigma >= 0 and visit_child_alone_share >= 0 and visit_child_alone_share <= 1
			and visit_stay_factor_older > 0 and dark_d >= 0 and dark_d <= 1 and visit_sex_factor_female > 0) {
			error "Moduł 5c: σ >= 0, visit_child_alone_share i dark_d w [0, 1], visit_stay_factor_older > 0, visit_sex_factor_female > 0.";
		}
		if !(visit_older_share < 0 or (visit_older_share >= 0 and visit_older_share < 1)) { error "visit_older_share: −1 albo [0, 1): " + visit_older_share; }
		if visit_rate_per_day <= 0 or visit_rate_per_day_older <= 0 { error "visit_rate_per_day(_older) > 0"; }
		if visit_park != "" and !(visit_park_older_share contains_key visit_park) { error "visit_park: nieznany park " + visit_park; }
		if !(visit_share_ref in ["5b", "share"]) { error "visit_share_ref: 5b / share, nie " + visit_share_ref; }
		visit_active <- true;
		visit_units <- list(player) where (each.group_lead = nil and !each.through);
		if visit_child_alone_share > 0 {           // W-g (S): dzieci mogą przychodzić same
			loop p over: visit_units {
				if !(p.frail or p.aided) and empty(p.grp_adults) and empty(p.ch_energy) and flip(visit_child_alone_share) {
					ask p { youth <- true; }
				}
			}
		}
		float sig <- visit_propensity_sigma;
		loop p over: visit_units {                 // W-d: a_i lognormalny, średnia 1
			ask p { visit_a <- sig > 0 ? exp(sig * gauss(0.0, 1.0) - sig * sig / 2.0) : 1.0; }
		}
		if visit_social_on { do setup_visit_social; }
		map<string, int> size <- ["regular"::0, "older"::0, "youth"::0];
		loop p over: visit_units { string g <- visit_profile(p); size[g] <- size[g] + 1 + length(p.grp_adults); }
		int total <- size["regular"] + size["older"] + size["youth"];
		map<string, float> sg <- ["regular"::bank_present_share, "older"::bank_present_share, "youth"::bank_present_share];
		if visit_share_ref = "5b" {                // średnia s(t) z 5b w oknie dnia (dzieci: tabela zwykłych)
			int nst <- int(ceil((clock_end_hour - clock_start_hour) * 3600.0 / cycle_seconds / 40));
			loop g over: ["regular", "older", "youth"] {
				float acc <- 0.0;
				loop k from: 0 to: nst - 1 { acc <- acc + bank_share(k * 40, g = "older"); }
				sg[g] <- acc / nst;
			}
		}
		float s <- (size["regular"] * sg["regular"] + size["older"] * sg["older"] + size["youth"] * sg["youth"]) / max(1, total);
		float r <- visit_older_share >= 0 ? visit_older_share : (visit_park_older_share contains_key visit_park ? visit_park_older_share[visit_park] : -1.0);
		loop g over: ["regular", "older", "youth"] {
			if size[g] > 0 and visit_pool != "" {     // W-t a: bez λ₀; cel = p pójścia dziś
				visit_lam0[g] <- 0.0;
				list<list<float>> ff <- visit_day_factors(g, false);
				float sn <- sum(ff[1]);
				visit_target[g] <- sn > 0 ? min(1.0, sum(ff[0]) / sn / visit_pool_headroom) : 0.0;
				visit_cnt[g] <- [size[g], 0, 0, 0, 0, 0, 0, 0, 0];
				visit_hour_present[g] <- list_with(24, 0);
				visit_hour_samples[g] <- list_with(24, 0);
			} else if size[g] > 0 {
				float tgt;
				if visit_calib = "rate" {               // GUS = średnia roku: cel × ∫f scenariusza / ∫f dnia typowego roku
					list<list<float>> ff <- visit_day_factors(g, false);
					float st <- sum(ff[2]);
					tgt <- (g = "older" ? visit_rate_per_day_older : visit_rate_per_day) * (st > 0 ? sum(ff[0]) / st : 1.0);
				} else if r < 0 or size["older"] = 0 or size["older"] = total {
					tgt <- sg[g];
				} else if g = "older" {
					tgt <- r * s * total / size["older"];
				} else {
					tgt <- (1.0 - r) * s * total / (total - size["older"]);
				}
				visit_target[g] <- tgt;
				int idx <- visit_calib = "rate" ? 1 : 0;
				float lo <- 1e-12; float hi <- 1.0;
				if visit_expect(g, hi)[idx] < tgt {
					error "Moduł 5c: cel " + tgt + " dla profilu " + g + " nieosiągalny (za mało godzin z wejściami).";
				}
				loop times: 60 {
					float mid <- sqrt(lo * hi);
					if visit_expect(g, mid)[idx] < tgt { lo <- mid; } else { hi <- mid; }
				}
				visit_lam0[g] <- sqrt(lo * hi);
				visit_cnt[g] <- [size[g], 0, 0, 0, 0, 0, 0, 0, 0];
				visit_hour_present[g] <- list_with(24, 0);
				visit_hour_samples[g] <- list_with(24, 0);
			}
		}
		loop p over: visit_units {                 // obecność na starcie: λ/(λ + μ)
			string g <- visit_profile(p);
			visit_cnt[g][1] <- visit_cnt[g][1] + 1;
			if visit_pool != "" {                   // W-t a: wszyscy w domu, pora wejścia losowana na dziś
				int e <- visit_pool_draw(p, g);
				ask p { visit_entry <- e; done_today <- e < 0; }
				if p.in_park { ask p { do bank_leave(); } }
				continue;
			}
			float lam <- visit_lambda(p, g, 0);
			float mu <- visit_mucache(g, 0);
			if flip(lam / (lam + mu)) {
				ask p {
					if !in_park {
						in_park <- true;
						loop q over: grp_adults { ask q { in_park <- true; } }
					}
					visit_no <- max(1, visit_no);
					loop q over: grp_adults { ask q { visit_no <- myself.visit_no; } }
				}
				visit_cnt[g][8] <- visit_cnt[g][8] + 1;
			} else if p.in_park {
				ask p { do bank_leave(); }
			}
		}
	}

	// R5: wartość atrybutu jednostki
	string visit_social_value (player p) {
		return visit_social_attr = "age" ? visit_profile(p) : p.sex;
	}

	action setup_visit_social {
		if !(visit_social_attr in ["age", "sex"]) { error "visit_social_attr: age / sex, nie " + visit_social_attr; }
		if visit_social_attr = "sex" and !sex_on { error "visit_social_attr = sex wymaga sex_on."; }
		list<string> allowed <- visit_social_attr = "age" ? ["regular", "older", "youth"] : ["F", "M"];
		if empty(visit_social_groups) or !empty(visit_social_groups where !(each in allowed)) { error "visit_social_groups: wartości z " + allowed; }
		if !(visit_social_tol_sd >= 0 and visit_social_a_down >= 0 and visit_social_a_down < 1 and visit_social_a_up >= 0
			and visit_social_m_min > 0 and visit_social_m_min <= 1) { error "R5: tol_sd >= 0, a_down w [0, 1), a_up >= 0, m_min w (0, 1]."; }
		visit_social_cnt <- ["regular"::[0.0, 0.0, 0.0, 0.0], "older"::[0.0, 0.0, 0.0, 0.0], "youth"::[0.0, 0.0, 0.0, 0.0]];
		loop p over: visit_units {
			if visit_social_value(p) in visit_social_groups {
				float tl <- min([1.0, max([0.0, gauss(visit_social_tol_mu, visit_social_tol_sd)])]);
				ask p { visit_tol <- tl; }
				string g <- visit_profile(p);
				visit_social_cnt[g][0] <- visit_social_cnt[g][0] + 1;
			}
		}
	}

	action visit_social_judge (player p, string g) {
		if p.soc_n = 0 { return; }
		float sh <- p.soc_sum / p.soc_n;
		ask p { soc_sum <- 0.0; soc_n <- 0; }
		visit_social_cnt[g][1] <- visit_social_cnt[g][1] + 1;
		visit_social_cnt[g][3] <- visit_social_cnt[g][3] + sh;
		if sh > p.visit_tol {
			visit_social_cnt[g][2] <- visit_social_cnt[g][2] + 1;
			ask p { visit_m <- max([visit_social_m_min, visit_m * (1.0 - visit_social_a_down)]); }
		} else {
			ask p { visit_m <- min([1.0, visit_m * (1.0 + visit_social_a_up)]); }
		}
	}

	float visit_lambda (player p, string g, int cyc) {
		float f;
		if !empty(p.ch_energy) or (sex_on and dark_visit_on and (dark_d_female >= 0 or dark_d_male >= 0)) {
			float d <- -1.0;
			if sex_on and p.sex != "" { d <- p.sex = "F" ? dark_d_female : dark_d_male; }
			f <- visit_factor(g, visit_time(cyc), !empty(p.ch_energy), d);
		} else {
			f <- visit_fcache(g, cyc);
		}
		float lam <- visit_lam0[g] * p.visit_a * f;
		if p.visit_m != 1.0 { lam <- lam * p.visit_m; }   // R5
		if p.mem_m != 1.0 { lam <- lam * p.mem_m; }       // Moduł 5d
		if sex_on and p.sex = "F" { lam <- lam * visit_sex_factor_female; }
		if env_active and (air_on or noise_visit_beta > 0) { lam <- lam * env_visit_mult(int(visit_time(cyc)) mod 24); }   // Moduł 9: A1, N4
		return lam;
	}

	action visit_agents_step {
		int dd <- visit_day_of(cycle);
		if dd != visit_day {                       // nowy dzień (przebiegi wielodniowe, W-e)
			visit_day <- dd;
			if visit_memory_on {                   // Moduł 5d: m5d wraca do 1 (połowiczny zanik ubytku)
				float k <- 0.5 ^ (1.0 / visit_memory_halflife);
				ask visit_units { if mem_m != 1.0 { mem_m <- 1.0 - (1.0 - mem_m) * k; } }
			}
			ask visit_units { day_park <- 0; day_walk <- 0; done_today <- false; }
			if visit_pool != "" {
				loop p over: visit_units {
					int e <- visit_pool_draw(p, visit_profile(p));
					ask p { visit_entry <- e; done_today <- e < 0; }
				}
			}
		}
		float t <- visit_time(cycle);
		int h <- int(t) mod 24;
		float cs <- cycle_seconds / 60.0;
		float cap_stay <- visit_cap_stay_min / cs;
		map<string, int> comp <- [];
		int tot <- 0;
		if visit_social_on {                       // R5: skład obecnych (osoby) wg atrybutu, stan sprzed ruchu
			loop p over: visit_units where each.in_park {
				string v <- visit_social_value(p);
				comp[v] <- (comp contains_key v ? comp[v] : 0) + 1 + length(p.grp_adults);
			}
			tot <- sum(comp.values);
		}
		loop p over: visit_units {
			string g <- visit_profile(p);
			if p.in_park {
				if !(dest_active and p.wants_exit) {
					ask p {
						day_park <- day_park + 1;
						if !resting and !standing { day_walk <- day_walk + 1; }
					}
					if visit_social_on and p.visit_tol >= 0 {
						int rest <- tot - 1 - length(p.grp_adults);
						if rest > 0 {
							string v <- visit_social_value(p);
							float sh <- (tot - (comp contains_key v ? comp[v] : 0)) / rest;
							ask p { soc_sum <- soc_sum + sh; soc_n <- soc_n + 1; }
						}
					}
					visit_cnt[g][7] <- visit_cnt[g][7] + 1;
					bool leave <- false;
					if visit_cap_on {
						float cw <- visit_cap_walk_min[p.aided ? 2 : (p.frail ? 1 : 0)] / cs;
						if p.day_walk > cw {
							visit_cnt[g][5] <- visit_cnt[g][5] + 1; leave <- true;
						} else if p.day_park > cap_stay {
							visit_cnt[g][6] <- visit_cnt[g][6] + 1; leave <- true;
						}
						if leave {
							ask p { done_today <- true; }
							if !(p in visit_capped) { visit_capped << p; }
						}
					}
					if !leave and p.exh_out {               // Moduł 4d: wyczerpany kończy wizytę i dziś nie wraca
						ask p { exh_out <- false; exh_leaves <- exh_leaves + 1; done_today <- true; }
						leave <- true;
					}
					if !leave { leave <- flip(1.0 - exp(-visit_mucache(g, cycle))); }
					if leave and visit_pool != "" { ask p { done_today <- true; } }   // W-t a: jedna wizyta na dzień
					if leave and visit_social_on and p.visit_tol >= 0 { do visit_social_judge(p, g); }
					if leave {
						if dest_active {
							ask p { wants_exit <- true; dwell_left <- 0; exit_start <- cycle; goal <- -1; goal_kind <- "exit"; }
						} else {
							ask p { do bank_leave(); }
						}
					}
				}
			} else if !p.done_today and visit_pool != "" {
				if (t - clock_start_hour) * 3600.0 / cycle_seconds >= p.visit_entry {
					ask p { do bank_enter(); }
					visit_cnt[g][4] <- visit_cnt[g][4] + 1;
				}
			} else if !p.done_today {
				if flip(1.0 - exp(-visit_lambda(p, g, cycle))) {
					ask p { do bank_enter(); }
					visit_cnt[g][4] <- visit_cnt[g][4] + 1;
				}
			}
		}
		map<string, int> cnt <- ["regular"::0, "older"::0, "youth"::0];
		loop p over: visit_units where each.in_park { string g <- visit_profile(p); cnt[g] <- cnt[g] + 1 + length(p.grp_adults); }
		loop g over: visit_cnt.keys {
			visit_cnt[g][2] <- visit_cnt[g][2] + cnt[g];
			visit_cnt[g][3] <- visit_cnt[g][3] + 1;
			visit_hour_present[g][h] <- visit_hour_present[g][h] + cnt[g];
			visit_hour_samples[g][h] <- visit_hour_samples[g][h] + 1;
		}
	}

	// visit_results.csv: wiersz = profil × przebieg (jak _reflex_export_visit w porcie)
	reflex export_visit when: visit_export and visit_active and cycle = end_cycle {
		loop g over: ["regular", "older", "youth"] {
			if visit_cnt contains_key g {
				list<int> c <- visit_cnt[g];
				int n <- max(1, c[0]); int smp <- max(1, c[3]);
				string hp <- "";
				loop hh from: 0 to: 23 {
					string v <- visit_hour_samples[g][hh] > 0 ? string(visit_hour_present[g][hh] / (n * visit_hour_samples[g][hh])) : "n/a";
					hp <- hh = 0 ? v : hp + "/" + v;
				}
				int ncap <- length(visit_capped where (visit_profile(each) = g));
				save [variant_name, seed, g, c[0], c[1], visit_pool = "" ? visit_calib : visit_pool, visit_target[g], visit_lam0[g] * 3600.0 / cycle_seconds,
					c[2] / (n * smp), c[4] / max(1, c[1]), c[7] * cycle_seconds / 60.0 / max(1, c[4] + c[8]), c[5], c[6],
					ncap / max(1, c[1]), hp, visit_propensity_sigma, visit_day_type, visit_older_share, visit_child_alone_share,
					visit_heat_stay_on, dark_visit_on, dark_d, visit_cap_on, thermal_month, thermal_scenario]
					to: "../results/visit_results.csv" rewrite: false format: "csv" header: false;
				if visit_social_on and visit_social_cnt[g][0] > 0 {   // R5: osobny plik
					list<player> us <- visit_units where (each.visit_tol >= 0 and visit_profile(each) = g);
					list<float> sc <- visit_social_cnt[g];
					save [variant_name, seed, g, visit_social_attr, int(sc[0]), int(sc[1]), sc[2] / max([1.0, sc[1]]),
						sc[3] / max([1.0, sc[1]]), mean(us collect each.visit_m), length(us where (each.visit_m < 1.0)) / length(us),
						visit_social_tol_mu, visit_social_tol_sd, visit_social_a_down, visit_social_a_up, visit_social_m_min]
						to: "../results/visit_social_results.csv" rewrite: false format: "csv" header: false;
				}
			}
		}
	}

	list<string> bank_metrics {
		if !bank_active { return ["n/a", "n/a", "n/a"]; }
		int n <- max(1, length(player));
		return [string(bank_present_sum / max(1, bank_samples * n)), string(sum(player collect each.visit_no) / n),
			string(bank_cross_visit / max(1, bank_games))];
	}

	// komórka siatki dla punktu, jak cell_at w porcie: punkt na prawej/dolnej krawędzi świata należy do
	// ostatniej komórki (environment_cell(p) dawało tam nil i "ask on a nil agent" w game.init)
	environment_cell cell_at(point pt) {
		if pt = nil or pt.x < 0 or pt.y < 0 or pt.x > shape.width or pt.y > shape.height { return nil; }
		int col <- shape.width > 0 ? min(int(pt.x / shape.width * grid_cols), grid_cols - 1) : 0;
		int row <- shape.height > 0 ? min(int(pt.y / shape.height * grid_rows), grid_rows - 1) : 0;
		return environment_cell[col, row];
	}

	action setup_destinations {
		if !real_env or well_mixed {
			write "Moduł 6 (wejścia i cele) działa tylko na sieci - pominięty.";
			return;
		}
		if dest_dwell < 1 or dest_per_visit < 1 { error "dest_dwell i dest_per_visit muszą być >= 1: " + dest_dwell + ", " + dest_per_visit; }
		if !(dest_placement in ["dispersed", "central", "peripheral", "random"]) {
			error "dest_placement: dispersed / central / peripheral / random, nie " + dest_placement;
		}
		if dest_share < 0 or dest_share > 1 { error "dest_share musi być w [0, 1]: " + dest_share; }
		dests <- dest_file != "" ? nodes_from_file(dest_file) : place_nodes(dest_count, dest_placement);
		entrances <- find_entrances();
		if through_share < 0 or through_share > 1 { error "through_share musi być w [0, 1]: " + through_share; }
		if bypass_on { do add_bypass(); }
		loop d over: dests { dest_hops[d] <- next_hop_to([d], outside); }
		exit_hops <- next_hop_to(entrances, outside);
		dest_active <- true;
		if through_share > 0 {
			if length(entrances) < 2 { error "Przechodzący wymagają co najmniej dwóch wejść."; }
			ask player { through <- flip(through_share); }
			if through_run_share + through_bike_share > 0 {     // Z11: tryb przechodzącego
				ask player where each.through {
					float u <- rnd(1.0);
					travel_mode <- u < through_run_share ? "run" : (u < through_run_share + through_bike_share ? "bike" : "walk");
					if fast_regular_only and (frail or aided) { travel_mode <- "walk"; }   // starsi nie biegają ani nie jeżdżą
					speed_factor <- speed_factor * (travel_mode = "run" ? speed_factor_run : (travel_mode = "bike" ? speed_factor_bike : 1.0));
					move_speed <- player_speed * speed_factor;
					float kf <- travel_mode = "run" ? fatigue_factor_run : (travel_mode = "bike" ? fatigue_factor_bike : 1.0);
					if kf != 1.0 {                // zmęczenie na metr dla szybkiego trybu
						fatigue <- fatigue * kf;
						if arrival_energy = "distance" and energy > 0.0 { energy <- max(0.0, min(1.0, 1.0 - kf * (1.0 - energy))); }
					}
				}
			}
			do compute_opposite();
			loop e over: entrances { through_hops[e] <- next_hop_to([e], map<string, bool>([])); }
			through_active <- true;
		}
		if dest_share < 1.0 {
			ask player { purposeful <- flip(dest_share); }
		}
		ask player where each.in_park { do dest_start_trip(); }
	}

	// wejścia (jak _entrances w porcie)
	list<int> find_entrances {
		list<int> comp <- ((network_cleanup ? placement_vertices : nodes) collect node_idx[each]) where (!empty(nadj[each]));
		if entrance_file = "" {
			float cx <- mean(comp collect nodes[each].x);
			float cy <- mean(comp collect nodes[each].y);
			map<int, float> r <- [];
			loop v over: comp { r[v] <- sqrt((nodes[v].x - cx) ^ 2 + (nodes[v].y - cy) ^ 2); }
			float rmax <- max(r.values);
			if rmax <= 0 { rmax <- 1.0; }
			list<int> ent <- comp where (length(nadj[each]) = 1 and r[each] >= 0.75 * rmax);
			return empty(ent) ? place_nodes(8, "peripheral") : ent;
		}
		list<point> pts <- [];
		list<geometry> rings <- [];
		loop g over: file(entrance_file).contents {
			geometry gg <- geometry(g);
			if gg.attributes["layer"] in ["roads", "obstacles", "bypass"] { continue; }
			if length(gg.points) = 1 {
				pts <+ gg.location;
			} else if gg.area > 0 {
				rings <+ gg;
			}
		}
		list<int> ent <- [];
		list<point> pool <- network_cleanup ? placement_vertices : nodes;
		if !empty(pts) {
			loop pt over: pts {
				int v <- node_idx[pool closest_to pt];
				if !(v in ent) { ent <+ v; }
			}
		} else if !empty(rings) {
			map<int, bool> inside <- [];
			map<int, bool> near <- [];
			loop v over: comp {
				inside[v] <- !empty(rings where (each covers nodes[v]));
				near[v] <- min(rings collect (nodes[v] distance_to each.contour)) <= entrance_dist;
			}
			loop v over: comp {
				if inside[v] {
					bool crossing <- !empty(nadj[v] where (((inside contains_key each)) and !inside[each]));
					bool dead_end <- length(nadj[v]) = 1 and near[v];
					if crossing or dead_end { ent <+ v; }
				}
			}
			if empty(ent) { ent <- comp where near[each]; }
		}
		if empty(ent) { error "Plik wejść " + entrance_file + " nie daje żadnego wejścia."; }
		return ent;
	}

	// obejście: linie z bypass_file dołączone jako krawędzie między wejściami, bez nowych węzłów (jak _add_bypass)
	action add_bypass {
		if bypass_file = "" { error "bypass_on wymaga bypass_file (linie obejścia)."; }
		list<point> pool <- network_cleanup ? placement_vertices : nodes;
		int added <- 0;
		loop g over: file(bypass_file).contents {
			list<point> pl <- geometry(g).points;
			if length(pl) < 2 { continue; }
			point pa <- pool closest_to first(pl);
			point pb <- pool closest_to last(pl);
			if (pa distance_to first(pl)) > 0.5 or (pb distance_to last(pl)) > 0.5 {
				error "bypass_on: koniec obejścia nie trafia w węzeł sieci (wejście).";
			}
			int a <- node_idx[pa];
			int z <- node_idx[pb];
			if a = z or (z in nadj[a]) { continue; }
			list<point> line_pts <- [pa] + copy_between(pl, 1, length(pl) - 1) + [pb];
			float len <- polyline_length(line_pts);
			do put_edge(pa, pb, line_pts, len);
			do put_edge(pb, pa, reverse(line_pts), len);
			nadj[a] <- nadj[a] + z; nlen[a] <- nlen[a] + len;
			nadj[z] <- nadj[z] + a; nlen[z] <- nlen[z] + len;
			outside[string(a) + "|" + string(z)] <- true;
			outside[string(z) + "|" + string(a)] <- true;
			added <- added + 1;
		}
		if added = 0 and empty(outside) { error "bypass_on: brak linii obejścia w " + bypass_file; }
		bypass_active <- true;
	}

	// wejście -> przeciwległe: kierunek od środka parku najbliższy odwrotnemu (remis: dalsze) (jak _opposite_entrances)
	action compute_opposite {
		list<point> comp_pts <- placement_vertices;
		float cx <- mean(comp_pts collect each.x);
		float cy <- mean(comp_pts collect each.y);
		map<int, float> ang <- [];
		loop e over: entrances { ang[e] <- atan2(nodes[e].y - cy, nodes[e].x - cx) * #pi / 180; }
		loop e over: entrances {
			int best <- -1;
			float best_d <- 0.0;
			float best_dist <- 0.0;
			loop f over: entrances {
				if f != e {
					// reszta z dzielenia dla liczb rzeczywistych jak % w Pythonie (mod w GAML jest całkowitoliczbowe)
					float x <- ang[f] - ang[e];
					float d <- abs(x - floor(x / (2 * #pi)) * (2 * #pi) - #pi);
					d <- round(d * 1e6) / 1e6;
					float dd <- nodes[e] distance_to nodes[f];
					if best < 0 or d < best_d or (d = best_d and dd > best_dist) {
						best <- f; best_d <- d; best_dist <- dd;
					}
				}
			}
			opposite[e] <- best;
		}
	}

	int dest_next_hop(string kind, int gl, int nd) {
		if kind = "through" { return through_hops[gl][nd]; }
		if kind = "exit" { return exit_hops[nd]; }
		return dest_hops[gl][nd];
	}

	list<string> dest_metrics {
		if !dest_active { return ["n/a", "n/a", "n/a"]; }
		int n <- max(1, length(player));
		return [string(sum(player collect each.dwell_cycles) / max(1, n * cycle)), string(dest_arrivals / n), string(dest_exits / n)];
	}

	list<string> through_metrics {
		if !through_active { return ["n/a", "n/a"]; }
		return [string(through_trips / max(1, length(player))),
			through_trips > 0 ? string(through_bypass_trips / through_trips) : "n/a"];
	}

	// odległości sieciowe z węzła v do węzłów najwyżej radius (Dijkstra z odcięciem, zapamiętane; jak _dist_from)
	map<int, float> dist_from(int v, float radius) {
		if (net_dist_cache contains_key v) { return net_dist_cache[v]; }
		map<int, float> d <- [v::0.0];
		list<int> open <- [v];
		loop while: !empty(open) {
			int u <- open with_min_of (d[each]);
			open <- open - u;
			float du <- d[u];
			list<int> nb <- nadj[u];
			list<float> ln <- nlen[u];
			loop k from: 0 to: length(nb) - 1 {
				if empty(nb) { break; }
				int w <- nb[k];
				float dw <- du + ln[k];
				if dw <= radius and (!((d contains_key w)) or dw < d[w]) {
					d[w] <- dw;
					if !(w in open) { open <+ w; }
				}
			}
		}
		net_dist_cache[v] <- d;
		return d;
	}

	// odległość po sieci między położeniami [a, da, b, db] (jak network_distance w porcie; 1e9 = poza promieniem)
	float network_distance(list<float> pa, list<float> pb, float radius) {
		int a1 <- int(pa[0]); int a2 <- int(pa[2]);
		int b1 <- int(pb[0]); int b2 <- int(pb[2]);
		float best <- 1.0e9;
		if a1 != a2 and ((a1 = b1 and a2 = b2) or (a1 = b2 and a2 = b1)) {     // ta sama krawędź
			float pos_a <- a1 = b1 ? pa[1] : pa[3];
			best <- abs(pos_a - pb[1]);
		}
		loop ia over: [0, 2] {
			int u <- int(pa[ia]);
			float du <- pa[ia + 1];
			if du <= radius {
				map<int, float> dist_u <- dist_from(u, radius);
				loop ib over: [0, 2] {
					int w <- int(pb[ib]);
					if (dist_u contains_key w) { best <- min(best, du + dist_u[w] + pb[ib + 1]); }
				}
			}
		}
		return best <= radius + 1.0e-9 ? best : 1.0e9;
	}

	// profile wieku i tryby przechodzących: walidacja (jak _check_profile_params w porcie)
	action check_profile_params {
		if exhaust_on and !(exhaust_speed_min > 0 and exhaust_speed_min <= 1 and exhaust_leave_energy >= 0 and exhaust_leave_energy < rest_threshold) {
			error "Moduł 4d: exhaust_speed_min w (0, 1], exhaust_leave_energy w [0, rest_threshold)";
		}
		if exhaust_on and exhaust_stand_on and !(exhaust_stand_recovery > 0 and exhaust_stand_recovery <= 1) {
			error "Moduł 4d: exhaust_stand_recovery w (0, 1]";
		}
		if aided_share < 0 or aided_share > 1 or frail_share + aided_share > 1 {
			error "frail_share + aided_share musi być w [0, 1]: " + frail_share + " + " + aided_share;
		}
		if through_run_share < 0 or through_bike_share < 0 or through_run_share + through_bike_share > 1 {
			error "through_run_share + through_bike_share musi być w [0, 1]: " + through_run_share + " + " + through_bike_share;
		}
		if speed_factor_frail <= 0 or speed_factor_aided <= 0 or speed_factor_run <= 0 or speed_factor_bike <= 0
			or dest_dwell_factor_frail <= 0 or dest_dwell_factor_aided <= 0 {
			error "mnożniki prędkości i pobytu muszą być > 0";
		}
		if fatigue_factor_run < 0 or fatigue_factor_bike < 0 { error "mnożniki zmęczenia muszą być >= 0"; }
		if !(fast_play in ["play", "skip", "exclude"]) { error "fast_play: play / skip / exclude, nie " + fast_play; }
		if !(arrival_energy in ["uniform", "distance"]) { error "arrival_energy: uniform / distance, nie " + arrival_energy; }
		if arrival_transit_share < 0 or arrival_transit_share > 1 or arrival_dist_mean < 0 or arrival_transit_dist < 0 {
			error "arrival_transit_share w [0, 1], arrival_dist_mean i arrival_transit_dist >= 0";
		}
		if (aided_share > 0 or speed_factor_frail != 1.0 or arrival_energy != "uniform") and !rest_on {
			write "Profile wieku działają tylko przy rest_on = true - pominięte.";
		}
		if bench_choice_on and !rest_on { write "Moduł 4c (wybór ławki) działa tylko przy rest_on = true - pominięty."; }
	}

	// profiles_results.csv: wiersz = profil wieku (przy rest_on) albo tryb ruchu (przy przechodzących)
	reflex export_profiles when: profile_export and cycle = end_cycle {
		list<list> groups <- [];
		if rest_active {
			groups <+ ["profile", "regular", player where (!each.frail and !each.aided)];
			groups <+ ["profile", "frail", player where each.frail];
			groups <+ ["profile", "aided", player where each.aided];
		}
		if through_active {
			groups <+ ["mode", "visitor", player where !each.through];
			groups <+ ["mode", "walk", player where (each.through and each.travel_mode = "walk")];
			groups <+ ["mode", "run", player where (each.through and each.travel_mode = "run")];
			groups <+ ["mode", "bike", player where (each.through and each.travel_mode = "bike")];
		}
		loop gr over: groups {
			list<player> ps <- list<player>(gr[2]);
			int n <- length(ps);
			if n > 0 {
				int games <- sum(ps collect sum(each.met_count.values));
				int rep <- sum(ps collect (sum(each.met_count.values) - length(each.met_count)));
				int pc <- max(1, sum(ps collect each.park_cycles));
				int arr <- sum(ps collect each.arrivals);
				int trips <- sum(ps collect each.trips);
				save [variant_name, seed, string(gr[0]), string(gr[1]), n, games / n,
					games > 0 ? string(rep / games) : "n/a",
					sum(ps collect each.rest_bouts_n) / n,
					sum(ps collect each.rest_cycles) / pc,
					sum(ps collect each.low_energy_cycles) / pc,
					sum(ps collect each.zero_energy_cycles) / pc,
					sum(ps collect each.low_energy_cycles) / n,
					sum(ps collect each.zero_energy_cycles) / n,
					arr > 0 ? string(sum(ps collect each.arrival_energy_sum) / arr) : "n/a",
					trips / n, trips > 0 ? string(sum(ps collect each.trip_cycles) / trips) : "n/a",
					sum(ps collect each.lost_games) / n,
					sum(ps collect each.move_speed) / n,
					frail_share, aided_share, speed_factor_frail, speed_factor_aided, arrival_energy,
					through_share, through_run_share, through_bike_share, fast_play, move_carry_over]
					to: "../results/profiles_results.csv" rewrite: false format: "csv" header: false;
			}
		}
	}

	// metryki modułu 4 (jak rest_metrics w porcie)
	list<string> rest_metrics {
		if !rest_active { return ["n/a", "n/a", "n/a", "n/a"]; }
		int n <- max(1, length(player));
		return [string(sum(player collect each.rest_cycles) / max(1, cycle * n)), string(rest_games / max(1, nb_game)),
			string(rest_bouts / n), string((player count each.frail) / n)];
	}

	action put_edge(point a, point z, list<point> pts, float len) {
		map<point, list<point>> m <- ((edge_geom contains_key a)) ? edge_geom[a] : map<point, list<point>>([]);
		if !((m contains_key z)) or polyline_length(m[z]) > len {
			m[z] <- pts;
		}
		edge_geom[a] <- m;
	}

	float polyline_length(list<point> pts) {
		float total <- 0.0;
		loop i from: 0 to: length(pts) - 2 {
			total <- total + sqrt((pts[i + 1].x - pts[i].x) ^ 2 + (pts[i + 1].y - pts[i].y) ^ 2);
		}
		return total;
	}

	// usuwa krawędzie w losowej kolejności, tylko takie, które nie zwiększają liczby składowych
	// i nie usuwają węzła (krawędzie w cyklach). U5: redukuje redundancję (mniej obejść), nie rozcina sieci;
	// w sieci bliskiej drzewu edge_removal_fraction może nie zostać osiągnięte -> net_edges_removed
	action fragment_network {
		int target <- round(length(path_segment) * edge_removal_fraction);
		int n_vertices <- length(path_network.vertices);
		list<path_segment> kept <- list(path_segment);
		list<path_segment> removed <- [];
		loop e over: shuffle(list(path_segment)) {
			if length(removed) >= target { break; }
			list<path_segment> trial <- kept - e;
			graph g <- as_edge_graph(trial);
			if length(connected_components_of(g)) <= net_components_baseline and length(g.vertices) = n_vertices {
				kept <- trial;
				removed <+ e;
			}
		}
		net_edges_removed <- length(removed);
		ask removed { do die; }
	}

	// skróty: proste odcinki między niepołączonymi węzłami bliższymi niż shortcut_max_length
	action add_shortcuts {
		list<point> vs <- list<point>(path_network.vertices);
		list<list<point>> cand <- [];
		if length(vs) > 1 {
			loop i from: 0 to: length(vs) - 2 {
				list<point> nb <- list<point>(path_network neighbors_of vs[i]);
				loop j from: i + 1 to: length(vs) - 1 {
					if (vs[i] distance_to vs[j]) < shortcut_max_length and !(vs[j] in nb) {
						cand <+ [vs[i], vs[j]];
					}
				}
			}
		}
		loop pr over: first(shortcut_count, shuffle(cand)) {
			create path_segment { shape <- line(pr); }
		}
	}

	action compute_network_stats {
		net_nodes <- length(path_network.vertices);
		net_edges <- length(path_network.edges);
		net_mean_degree <- net_nodes = 0 ? 0.0 : 2 * net_edges / net_nodes;
		net_density <- net_nodes < 2 ? 0.0 : 2 * net_edges / (net_nodes * (net_nodes - 1));
		list<point> vs <- list<point>(path_network.vertices);
		float total <- 0.0;
		int pairs <- 0;
		int n_src <- min(net_path_sources, length(vs));
		if n_src > 0 {
			loop k from: 0 to: n_src - 1 {
				map<point, int> dist <- [vs[k]::0];
				list<point> frontier <- [vs[k]];
				loop while: !empty(frontier) {
					list<point> nxt <- [];
					loop v over: frontier {
						loop u over: list<point>(path_network neighbors_of v) {
							if !((dist contains_key u)) {
								dist[u] <- dist[v] + 1;
								nxt <+ u;
							}
						}
					}
					frontier <- nxt;
				}
				loop d over: dist.values {
					if d > 0 { total <- total + d; pairs <- pairs + 1; }
				}
			}
		}
		net_avg_path <- pairs = 0 ? 0.0 : total / pairs;
		// betweenness: Brandes po krokach (jak port Pythona, PathNetwork.stats). Wbudowany
		// betweenness_centrality liczył ścieżki ważone długością i przy 2500 węzłach trwał ok. 15 min.
		list<float> bc <- brandes_betweenness(vs);
		float norm <- net_nodes > 2 ? (net_nodes - 1) * (net_nodes - 2) / 2.0 : 1.0;
		net_betw_max <- empty(bc) ? 0.0 : max(bc) / 2.0 / norm;     // nieskierowany: każda para 2x
		net_betw_mean <- empty(bc) ? 0.0 : mean(bc) / 2.0 / norm;
	}

	list<float> brandes_betweenness(list<point> vs) {
		int n <- length(vs);
		map<point, int> idx <- [];
		loop i from: 0 to: n - 1 { idx[vs[i]] <- i; }
		list<list<int>> adj <- [];
		loop i from: 0 to: n - 1 {
			adj <+ remove_duplicates(list<point>(path_network neighbors_of vs[i]) collect idx[each]);
		}
		list<float> bc <- list_with(n, 0.0);
		loop s0 from: 0 to: n - 1 {
			list<int> dist <- list_with(n, -1);
			list<float> sigma <- list_with(n, 0.0);
			list<float> delta <- list_with(n, 0.0);
			list<list<int>> pred <- list_with(n, []);
			list<int> order <- [s0];
			dist[s0] <- 0;
			sigma[s0] <- 1.0;
			int qi <- 0;
			loop while: qi < length(order) {
				int v <- order[qi];
				qi <- qi + 1;
				loop w over: adj[v] {
					if dist[w] < 0 {
						dist[w] <- dist[v] + 1;
						order <+ w;
					}
					if dist[w] = dist[v] + 1 {
						sigma[w] <- sigma[w] + sigma[v];
						pred[w] <- pred[w] + v;
					}
				}
			}
			loop k from: length(order) - 1 to: 0 step: -1 {
				int w <- order[k];
				loop v over: pred[w] {
					delta[v] <- delta[v] + sigma[v] / sigma[w] * (1 + delta[w]);
				}
				if w != s0 { bc[w] <- bc[w] + delta[w]; }
			}
		}
		return bc;
	}

	// --- Metryka stabilności sieci spotkań (opisowa) ---
	// "pamiętany" = partner w known_others (po zapominaniu z limitu Dunbara); "znany" = spotkany kiedykolwiek
	int encounter_window <- 1000;
	// Instrumentacja komórek (tylko odczyt stanu; dynamika bez zmian): na grę po cyklu cell_stats_from, na komórkę
	// gracza 1 i okno cell_stats_window cykli (najwyżej cell_stats_max_w + 1 okien): gry, suma wcześniejszych gier pary,
	// gry pary < 3 i >= 10, suma kandydatów w promieniu, obustronne C, ruchy D, wcześniejsze epizody pary (przerwa > 50
	// i > 300 cykli). Jak instrumentacja skryptów SIPD-A (realny_park) i SIPD-D (pilot_run, v4/epizody) na porcie.
	bool cell_stats_export <- false;
	int cell_stats_from <- 5000;
	int cell_stats_window <- 1000000000;
	int cell_stats_max_w <- 1000000;
	map<string, list<int>> cs_acc <- [];
	map<string, list<int>> cs_epi <- [];     // para -> [ostatnie spotkanie, epizody G=50, epizody G=300]
	list<int> cs_byp <- [0, 0, 0, 0];        // przechodzący: gry, na obejściu, na obejściu z nieprzechodzącym, wszystkie gry
	int last_pool <- 0;
	bool encounter_export <- false;          // macierz komórek do encounter_cells.csv na końcu przebiegu
	float enc_share_remembered <- 0.0;       // ostatnie okno: średni udział spotkań z partnerem pamiętanym
	float enc_share_ever <- 0.0;             // ostatnie okno: średni udział spotkań z partnerem spotkanym wcześniej
	float enc_distinct <- 0.0;               // ostatnie okno: średnio różnych partnerów na agenta

	reflex close_encounter_window when: cycle > 0 and every(encounter_window) {
		list<player> active <- player where (each.enc_games > 0);
		enc_share_remembered <- empty(active) ? 0.0 : mean(active collect (each.enc_rep_rem / each.enc_games));
		enc_share_ever <- empty(active) ? 0.0 : mean(active collect (each.enc_rep_ever / each.enc_games));
		enc_distinct <- empty(active) ? 0.0 : mean(active collect length(each.enc_partners));
		ask player {
			enc_games <- 0;
			enc_rep_rem <- 0;
			enc_rep_ever <- 0;
			enc_partners <- [];
		}
		ask environment_cell { do close_window(); }
	}

	// zdarzenie po każdej grze - punkt zaczepienia dla obserwatorów (Faza 7: świadkowie, image scoring)
	action on_game_played(game g) {
		if cell_stats_export { do cell_stats_game(g); }
		ask g.p1 { do record_encounter(g.p2, g.knew1_rem, g.knew1_ever, g.cell1); }
		ask g.p2 { do record_encounter(g.p1, g.knew2_rem, g.knew2_ever, g.cell2); }
		if bank_active {
			loop pr over: [[g.p1, g.p2], [g.p2, g.p1]] {
				player a <- player(pr[0]);
				player bb <- player(pr[1]);
				if !((a.first_met_visit contains_key bb)) { a.first_met_visit[bb] <- a.visit_no; }
				bank_games <- bank_games + 1;
				if a.first_met_visit[bb] < a.visit_no { bank_cross_visit <- bank_cross_visit + 1; }
			}
		}
	}

	action cell_stats_game(game g) {
		string key <- g.pair_key;
		list<int> st <- ((cs_epi contains_key key)) ? cs_epi[key] : [-1, 0, 0];
		bool new50 <- st[0] < 0 or cycle - st[0] > 50;
		bool new300 <- st[0] < 0 or cycle - st[0] > 300;
		if cycle > cell_stats_from and g.cell1 != nil {
			int w <- min(cell_stats_max_w, int((cycle - cell_stats_from - 1) / cell_stats_window));
			string ck <- string(g.cell1.grid_x) + "|" + string(g.cell1.grid_y) + "|" + string(w);
			list<int> acc <- ((cs_acc contains_key ck)) ? cs_acc[ck] : [0, 0, 0, 0, 0, 0, 0, 0, 0];
			int k <- ((g.p1.met_count contains_key g.p2)) ? g.p1.met_count[g.p2] : 0;
			acc[0] <- acc[0] + 1;
			acc[1] <- acc[1] + k;
			if k < 3 { acc[2] <- acc[2] + 1; }
			if k >= 10 { acc[3] <- acc[3] + 1; }
			acc[4] <- acc[4] + last_pool;
			if g.p1_move = "C" and g.p2_move = "C" { acc[5] <- acc[5] + 1; }
			acc[6] <- acc[6] + (g.p1_move = "D" ? 1 : 0) + (g.p2_move = "D" ? 1 : 0);
			acc[7] <- acc[7] + st[1] - (new50 ? 0 : 1);
			acc[8] <- acc[8] + st[2] - (new300 ? 0 : 1);
			cs_acc[ck] <- acc;
			loop pr over: [[g.p1, g.p2], [g.p2, g.p1]] {
				player a <- player(pr[0]);
				player bb <- player(pr[1]);
				if a.through {
					bool onb <- a.prev_node != nil and a.target_node != nil and
						((outside contains_key (string(node_idx[a.prev_node]) + "|" + string(node_idx[a.target_node]))));
					cs_byp[0] <- cs_byp[0] + 1;
					if onb { cs_byp[1] <- cs_byp[1] + 1; }
					if onb and !bb.through { cs_byp[2] <- cs_byp[2] + 1; }
				}
			}
			cs_byp[3] <- cs_byp[3] + 1;
		}
		cs_epi[key] <- [cycle, st[1] + (new50 ? 1 : 0), st[2] + (new300 ? 1 : 0)];
	}

	reflex export_cell_stats when: cell_stats_export and cycle = end_cycle {
		loop ck over: cs_acc.keys {
			list<string> f <- ck split_with "|";
			list<int> a <- cs_acc[ck];
			save [variant_name, seed, int(f[0]), int(f[1]), int(f[2]), a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8]]
				to: "../results/cell_stats.csv" rewrite: false format: "csv" header: false;
		}
		save [variant_name, seed, cs_byp[0], cs_byp[1], cs_byp[2], cs_byp[3]]
			to: "../results/through_bypass.csv" rewrite: false format: "csv" header: false;
		// komórki celów (moduł 6), jak cell_at(vertices[d]) w porcie: do podziału komórek z celem i bez
		if dest_active {
			loop d over: dests {
				environment_cell dc <- environment_cell(nodes[d]);
				if dc != nil {
					save [variant_name, seed, dc.grid_x, dc.grid_y] to: "../results/dest_cells.csv" rewrite: false format: "csv" header: false;
				}
			}
		}
	}

	reflex export_encounter_cells when: encounter_export and cycle = end_cycle {
		loop c over: environment_cell where (each.total_games > 0) {
			save [variant_name, seed, well_mixed ? "n/a" : network_variant, c.grid_x, c.grid_y, c.total_games,
				c.total_rep_rem / c.total_games, c.total_rep_ever / c.total_games,
				c.last_share_rem, c.last_share_ever]
				to: "../results/encounter_cells.csv" rewrite: false format: "csv" header: true;
		}
	}

	// --- Etap 1: eksperyment kompatybilności ---
	bool compat_core <- false;        // rdzeń: tylko strategie klasyczne; bez disorder, kotwicy, Q-learningu, ruchu środowiskowego/społecznego
	int compat_N <- 200;              // liczebność populacji w rdzeniu
	string compat_mix <- "equal";     // "equal": po równo 7 klasycznych; "tft_alld": 80% TFT + 20% ALLD (P3)
	string payoff_preset <- "custom"; // "PD_classic", "weak_PD", "snowdrift"; "custom" = wartości z parametrów
	string prediction <- "";          // etykieta wiersza w compat_results.csv
	bool compat_export <- false;
	int warmup <- 5000;               // cykle wygrzewania przed oceną stabilizacji
	int stab_window <- 1000;          // okno średniej kroczącej udziałów
	float stab_eps <- 0.02;           // maks. zmiana średnich (udział ALLD i udział D) między kolejnymi oknami
	float player_speed <- 2.0;        // prędkość ruchu graczy po sieci (m/cykl); mniejsza = więcej gier z tymi samymi sąsiadami
	string movement_mode <- "default";   // "default": ważony wybór węzła (feedback, relacje); "schelling": Faza 5
	int stab_k <- 5;                  // (okna: tylko do średnich końcowych; stabilizację ocenia trend poniżej)
	float stab_trend_eps <- 0.02;     // stabilizacja: |trend udziału ALLD| w 2. połowie przebiegu < 0,02 na 10 000 cykli
	int tr_n <- 0;                    // sumy do regresji liniowej udziału ALLD względem cyklu
	float tr_st <- 0.0;
	float tr_sy <- 0.0;
	float tr_stt <- 0.0;
	float tr_sty <- 0.0;
	list<string> classic_characters <- ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"];
	// stan wykrywania stabilizacji (wektor = udziały 7 klasycznych + udział D w próbce)
	list<float> stab_sum <- [];
	int stab_samples <- 0;
	list<float> stab_prev <- [];
	list<float> stab_last <- [];
	int stab_count <- 0;
	int stabilized_at <- -1;
	int stab_prev_C <- 0;
	int stab_prev_D <- 0;
	int win_games0 <- 0;
	int win_expl0 <- 0;
	float exploit_last_window <- 0.0;

	action apply_payoff_preset {
		if payoff_preset = "PD_classic" {
			game_type <- "PD"; payoff_T <- 9.0; payoff_R <- 5.0; payoff_P <- 1.0; payoff_S <- 0.0;
		} else if payoff_preset = "weak_PD" {
			game_type <- "weak_PD"; payoff_T <- 1.6; payoff_R <- 1.0; payoff_P <- 0.0; payoff_S <- 0.0;
		} else if payoff_preset = "snowdrift" {
			game_type <- "snowdrift"; payoff_T <- 4.0; payoff_R <- 3.0; payoff_S <- 2.0; payoff_P <- 0.0;
		}
	}

	// wyłącza wszystko spoza rdzenia i ustala skład populacji
	action apply_compat_core {
		nb_QLEARN <- 0;
		nb_AQLEARN <- 0;
		movement_sensitivity <- 0.0;          // losowy ruch po sieci
		env_influence_qlearn <- 0.0;
		social_sensitivity_aqlearn <- 0.0;
		social_learning_boost_aqlearn <- 0.0;
		broken_windows_sensitivity <- 0.0;
		character_strength_qlearn <- 0.0;
		unlimited_games <- true;
		classic_start_cooperate <- true;
		if compat_mix = "allc_alld" {           // Moduł 3 / P4: bez wzajemności
			nb_ALLD <- compat_N div 2;
			nb_ALLC <- compat_N - nb_ALLD;
			nb_TFT <- 0; nb_FTFT <- 0; nb_TF2T <- 0; nb_GRIM <- 0; nb_WSLS <- 0;
		} else if compat_mix = "tft_alld" {
			nb_ALLD <- round(compat_N * 0.2);
			nb_TFT <- compat_N - nb_ALLD;
			nb_ALLC <- 0; nb_FTFT <- 0; nb_TF2T <- 0; nb_GRIM <- 0; nb_WSLS <- 0;
		} else {
			int base <- compat_N div 7;
			int rest <- compat_N mod 7;
			nb_TFT <- base + (rest > 0 ? 1 : 0);
			nb_ALLC <- base + (rest > 1 ? 1 : 0);
			nb_ALLD <- base + (rest > 2 ? 1 : 0);
			nb_FTFT <- base + (rest > 3 ? 1 : 0);
			nb_TF2T <- base + (rest > 4 ? 1 : 0);
			nb_GRIM <- base + (rest > 5 ? 1 : 0);
			nb_WSLS <- base;
		}
	}

	// nazwy mechanizmów spoza rdzenia, które są aktywne (pusta lista = czysty rdzeń)
	list<string> core_violations {
		list<string> v <- [];
		if nb_QLEARN > 0 or nb_AQLEARN > 0 or !empty(player where (each.character in ["QLEARN", "AQLEARN"])) { v <+ "Q-learning"; }
		if movement_sensitivity != 0 or !empty(player where (each.sensitivity != 0)) { v <+ "ruch środowiskowy"; }
		if social_sensitivity_aqlearn != 0 or !empty(player where (each.social_sensitivity != 0)) { v <+ "ruch społeczny"; }
		if env_influence_qlearn != 0 or social_learning_boost_aqlearn != 0 { v <+ "uczenie środowiskowe/społeczne"; }
		if broken_windows_sensitivity != 0 { v <+ "rozbita szyba"; }
		if character_strength_qlearn != 0 or !empty(player where (each.character_strength != 0)) { v <+ "kotwica"; }
		if !unlimited_games { v <+ "limit gier"; }
		return v;
	}

	// średnia krocząca udziałów w oknach stab_window; stabilizacja = stab_k kolejnych okien ze zmianą < stab_eps
	reflex track_stability when: compat_export and cycle > 0 and every(sample_interval) {
		list<float> v <- classic_characters collect (world.share_of(each));
		int d_c <- nb_moves_C - stab_prev_C;
		int d_d <- nb_moves_D - stab_prev_D;
		stab_prev_C <- nb_moves_C;
		stab_prev_D <- nb_moves_D;
		v <+ ((d_c + d_d) = 0 ? 0.0 : d_d / (d_c + d_d));
		if cycle > end_cycle / 2 {
			float t <- float(cycle);   // float: cycle^2 przekracza zakres int przy 100 000 cykli
			tr_n <- tr_n + 1;
			tr_st <- tr_st + t;
			tr_sy <- tr_sy + v[2];
			tr_stt <- tr_stt + t * t;
			tr_sty <- tr_sty + t * v[2];
		}
		if cycle > warmup {
			if empty(stab_sum) { stab_sum <- list_with(length(v), 0.0); }
			loop i from: 0 to: length(v) - 1 { stab_sum[i] <- stab_sum[i] + v[i]; }
			stab_samples <- stab_samples + 1;
			if stab_samples * sample_interval >= stab_window {
				list<float> mean_v <- stab_sum collect (each / stab_samples);
				// U3: stab_count/stabilized_at nie trafiają do CSV - pozostałość po kryterium okien;
				// "stabilized" liczy kryterium trendu (alld_trend_10k). Okna służą do średnich końcowych.
				if !empty(stab_prev) {
					float change <- 0.0;
					// stabilizacja oceniana na udziale ALLD (indeks 2) i udziale D (indeks 7)
					loop i over: [2, 7] { change <- max(change, abs(mean_v[i] - stab_prev[i])); }
					stab_count <- change < stab_eps ? stab_count + 1 : 0;
					if stab_count >= stab_k and stabilized_at < 0 { stabilized_at <- cycle; }
				}
				stab_prev <- mean_v;
				stab_last <- mean_v;
				stab_sum <- [];
				stab_samples <- 0;
				exploit_last_window <- (nb_game - win_games0) = 0 ? 0.0 : (nb_exploitations - win_expl0) / (nb_game - win_games0);
				win_games0 <- nb_game;
				win_expl0 <- nb_exploitations;
			}
		}
	}

	// nachylenie udziału ALLD w 2. połowie przebiegu, w jednostkach "na 10 000 cykli"
	float alld_trend_10k {
		float den <- tr_n * tr_stt - tr_st * tr_st;
		return (tr_n < 2 or den = 0) ? 0.0 : 10000 * (tr_n * tr_sty - tr_st * tr_sy) / den;
	}

	// wiersz = przebieg; udziały i udział D to średnie z ostatniego pełnego okna
	reflex export_compat when: compat_export and cycle = end_cycle {
		list<float> fin <- empty(stab_last) ? ((classic_characters collect (world.share_of(each))) + [0.0]) : stab_last;
		float share_TFT <- fin[0];
		float share_ALLC <- fin[1];
		float share_ALLD <- fin[2];
		float share_FTFT <- fin[3];
		float share_TF2T <- fin[4];
		float share_GRIM <- fin[5];
		float share_WSLS <- fin[6];
		float d_share <- fin[7];
		float payoff_ALLD <- mean_for("ALLD") / 1000;
		float payoff_TFT <- mean_for("TFT") / 1000;
		float payoff_all <- mean_score_all() / 1000;
		float known_partners <- mean_known_partners();
		float distinct_partners <- mean_distinct_partners_window();
		float games_per_partner <- mean_games_per_partner();
		string net_variant <- well_mixed ? "n/a" : network_variant;
		float exceeding_dunbar <- share_exceeding_dunbar();
		bool fixated <- !empty(classic_characters where (world.share_of(each) >= 1.0));
		float alld_trend <- alld_trend_10k();
		bool stabilized <- abs(alld_trend) < stab_trend_eps;
		// moduły 4–6: kolumny 75–101 jak w porcie (dopisane na końcu)
		list<string> m456 <- [string(rest_on),
			rest_on ? (rest_zone_file != "" ? string(length(rest_zones)) : string(rest_zone_count)) : "n/a",
			rest_on ? (rest_zone_file != "" ? "file" : rest_zone_placement) : "n/a"] + rest_metrics()
			+ [string(bank_on), bank_on ? string(bank_present_share) : "n/a", bank_on ? string(bank_mean_stay) : "n/a"]
			+ bank_metrics() + [movement_mode, partner_distance]
			+ (dest_active ? [string(length(dests)), string(length(entrances)), string(dest_dwell), string(dest_per_visit),
				string(dest_share)] : ["n/a", "n/a", "n/a", "n/a", "n/a"])
			+ dest_metrics() + [string(bypass_on), string(through_share)] + through_metrics();
		save [variant_name, prediction, seed, compat_N, well_mixed, payoff_preset, payoff_T, payoff_R, payoff_P, payoff_S,
			evolution_on, mutation_rate, fermi_k, evolution_interval, dunbar_limit, vision_radius, player_speed, end_cycle,
			share_TFT, share_ALLC, share_ALLD, share_FTFT, share_TF2T, share_GRIM, share_WSLS, d_share,
			exploit_last_window, payoff_ALLD, payoff_TFT, payoff_all, known_partners, distinct_partners, games_per_partner,
			exceeding_dunbar, fixated, stabilized, alld_trend, nb_character_changes,
			net_variant, well_mixed ? "n/a" : string(net_nodes), well_mixed ? "n/a" : string(net_edges),
			well_mixed ? "n/a" : string(net_mean_degree), well_mixed ? "n/a" : string(net_avg_path),
			well_mixed ? "n/a" : string(net_density), well_mixed ? "n/a" : string(net_betw_max),
			well_mixed ? "n/a" : string(net_betw_mean),
			enc_share_remembered, enc_share_ever, enc_distinct,
			well_mixed ? "n/a" : string(net_edges_removed),
			payoff_mode, b, c, c / b, kin_on,
			kin_on ? string(family_size) : "n/a", kin_on ? string(family_r) : "n/a",
			kin_on ? string(kin_spatial_clustering) : "n/a", kin_on ? string(kin_strategy_correlation) : "n/a",
			kin_on ? string(kin_imitation_bias) : "n/a", kin_on ? string(kin_matching_prob) : "n/a",
			kin_on ? fitness_mode : "n/a", kin_on ? inclusive_variant : "n/a",
			kin_on and r_hat_within(blk_all, fe_all) != -999.0 ? string(r_hat_within(blk_all, fe_all)) : "n/a",
			kin_on and r_hat_within(blk_kin, fe_kin) != -999.0 ? string(r_hat_within(blk_kin, fe_kin)) : "n/a",
			kin_on and r_hat_first_window != -999.0 ? string(r_hat_first_window) : "n/a",
			kin_on and r_hat_last_window != -999.0 ? string(r_hat_last_window) : "n/a",
			kin_on and kin_games_total > 0 ? string(kin_games_kin / kin_games_total) : "n/a",
			kin_on and kin_moves_kin > 0 ? string(kin_coop_kin / kin_moves_kin) : "n/a",
			kin_on and kin_moves_str > 0 ? string(kin_coop_str / kin_moves_str) : "n/a",
			kin_on and r_hat(kin_all) != -999.0 ? string(r_hat(kin_all)) : "n/a",
			kin_on ? string(p4_intervals) : "n/a",
			kin_on and p4_intervals > 0 ? string(p4_agree / p4_intervals) : "n/a",
			kin_on ? kin_matching_mode : "n/a",
			m456[0], m456[1], m456[2], m456[3], m456[4], m456[5], m456[6], m456[7], m456[8], m456[9], m456[10], m456[11], m456[12], m456[13], m456[14], m456[15], m456[16], m456[17], m456[18], m456[19], m456[20], m456[21], m456[22], m456[23], m456[24], m456[25], m456[26]]
			to: "../results/compat_results.csv" rewrite: false format: "csv" header: true;
	}

	reflex export_timeseries when: timeseries_export and every(sample_interval) {
		int d_c <- nb_moves_C - ts_prev_C;
		int d_d <- nb_moves_D - ts_prev_D;
		ts_prev_C <- nb_moves_C;
		ts_prev_D <- nb_moves_D;
		float d_share <- (d_c + d_d) = 0 ? 0.0 : d_d / (d_c + d_d);
		save [variant_name, seed, payoff_preset, compat_N, well_mixed, mutation_rate, dunbar_limit, player_speed,
			cycle, share_of("TFT"), share_of("ALLC"), share_of("ALLD"), share_of("FTFT"),
			share_of("TF2T"), share_of("GRIM"), share_of("WSLS"), share_of("QLEARN"), share_of("AQLEARN"),
			d_share, nb_character_changes,
			payoff_mode, payoff_mode = "donation" ? string(c / b) : "n/a",
			kin_on ? kin_matching_mode : "n/a", kin_on ? string(kin_matching_prob) : "n/a",
			kin_on ? fitness_mode : "n/a"]
			to: "../results/character_timeseries.csv" rewrite: false format: "csv" header: true;
	}

	bool payoffs_valid {
		if game_type = "PD" { return payoff_T > payoff_R and payoff_R > payoff_P and payoff_P > payoff_S; }
		if game_type = "weak_PD" { return payoff_T > payoff_R and payoff_R > payoff_P and payoff_P = payoff_S; }
		if game_type = "snowdrift" { return payoff_T > payoff_R and payoff_R > payoff_S and payoff_S > payoff_P; }
		return false;
	}

	bool payoffs_integer {
		return payoff_T = round(payoff_T) and payoff_R = round(payoff_R)
			and payoff_P = round(payoff_P) and payoff_S = round(payoff_S);
	}

	int grid_cols <- 50;
	int grid_rows <- 50;
	float cell_learning_rate <- 0.1;

	int selected_index <- 0;

	player selected_player {
		list<player> all_players <- list(player);
		if empty(all_players) {
			return nil;
		}
		int idx <- min(selected_index, length(all_players) - 1);
		return all_players[idx];
	}

	// U6: wartości na sztywno, niezależne od macierzy wypłat. W snowdrift (T>R>S>P) wzajemna defekcja jest
	// najgorsza, a feedback ocenia C-D (-1.0) gorzej niż D-D (-0.8). Działa przez ruch/uczenie środowiskowe.
	float feedback_value(string my_move, string opp_move) {
		if my_move = "C" and opp_move = "C" {
			return 0.1;
		}
		if my_move = "D" and opp_move = "D" {
			return -0.8;
		}
		if my_move = "D" and opp_move = "C" {
			return 1.0;
		}
		if my_move = "C" and opp_move = "D" {
			return -1.0;
		}
		return 0.0;
	}

	float average_feedback(environment_cell cell) {
		list<float> values <- [];
		loop p over: player {
			if (p.personal_feedback contains_key cell) {
				values <+ p.personal_feedback[cell];
			}
		}
		return empty(values) ? 0.0 : mean(values);
	}

	float normalized_visual_height(player p) {
		list<float> values <- player collect each.for_chart;

		if empty(values) {
			return 0.0;
		}

		float v_min <- min(values);
		float v_max <- max(values);

		if v_max = v_min {
			return 0.0;
		}

		return 10 * (p.for_chart - v_min) / (v_max - v_min);
	}

	float mean_for(string ch) {
		list<player> group <- player where (each.character = ch and each.nb_games > 0);
		if empty(group) {
			return 0.0;
		}
		return mean(group collect (each.score / each.nb_games * 1000));
	}

	float mean_score_all {
		list<player> group <- player where (each.nb_games > 0);
		if empty(group) {
			return 0.0;
		}
		return mean(group collect (each.score / each.nb_games * 1000));
	}

	float mean_for_classic {
		list<string> classic <- ["TFT", "ALLC", "ALLD", "FTFT", "TF2T", "GRIM", "WSLS"];
		list<player> group <- player where (each.nb_games > 0 and (each.character in classic));
		if empty(group) {
			return 0.0;
		}
		return mean(group collect (each.score / each.nb_games * 1000));
	}

	float aqlearn_clique_fraction {
		list<player> aq <- player where (each.character = "AQLEARN");
		int total <- 0;
		int high <- 0;
		loop p over: aq {
			loop q over: aq {
				if p!= q {
					total <- total + 1;
					float v <- ((p.social_feedback contains_key q)) ? p.social_feedback[q] : 0.0;
					if v > 0.5 {
						high <- high + 1;
					}
				}
			}
		}
		return total = 0 ? 0.0 : (high / total);
	}

	float aqlearn_avg_distance {
		list<player> aq <- player where (each.character = "AQLEARN");
		if length(aq) < 2 {
			return 0.0;
		}
		list<float> dists <- [];
		// i do length - 2: w GAML pętla "from: 6 to: 5" idzie w dół, więc j = i + 1 > length - 1 wychodziło poza listę
		loop i from: 0 to: length(aq) - 2 {
			loop j from: i + 1 to: length(aq) - 1 {
				dists <+ (aq[i].location distance_to aq[j].location);
			}
		}
		return mean(dists);
	}

	reflex export_metrics when: cycle = end_cycle {
		save [
			variant_name,
			mean_score_all(),
			mean_for("QLEARN"),
			mean_for("AQLEARN"),
			mean_for_classic(),
			aqlearn_clique_fraction(),
			aqlearn_avg_distance()
		] to: "../results/ablation_results.csv" rewrite: false format: "csv" header: true;
	}

	// odcisk przebiegu: przy tym samym seedzie i wyłączonych modułach musi być identyczny przed i po zmianach
	reflex export_regression_fingerprint when: regression_export and cycle = regression_cycle {
		float score_sum <- 0.0;
		float score_weighted <- 0.0;   // ważona pozycją - wykrywa też zamianę wyników między agentami
		float loc_sum <- 0.0;          // wykrywa rozjazd trajektorii
		float q_sum <- 0.0;
		int i <- 1;
		loop p over: player sort_by each.name {
			score_sum <- score_sum + float(p.score);
			score_weighted <- score_weighted + i * float(p.score);
			loc_sum <- loc_sum + i * (p.location.x + p.location.y);
			loop m over: p.q_c_per_other.values { q_sum <- q_sum + sum(m.values); }
			loop m over: p.q_d_per_other.values { q_sum <- q_sum - sum(m.values); }
			i <- i + 1;
		}
		float disorder_sum <- sum(environment_cell collect each.disorder);
		save [variant_name, unlimited_games, seed, cycle, nb_game, nb_moves_C, nb_moves_D,
			score_sum, score_weighted, loc_sum, q_sum, disorder_sum]
			to: "../results/regression_fingerprint.csv" rewrite: false format: "csv" header: true;
	}

	// czas cyklu w ms, uśredniony po perf_interval cyklach
	reflex perf_measure when: perf_log and every(perf_interval) {
		float now <- gama.machine_time;
		if cycle > 0 {
			float ms_per_cycle <- (now - perf_last_time) / perf_interval;
			write "[perf] cykl " + cycle + " N=" + length(player) + ": " + ms_per_cycle + " ms/cykl";
			save [variant_name, length(player), cycle, ms_per_cycle]
				to: "../results/perf.csv" rewrite: false format: "csv" header: true;
		}
		perf_last_time <- now;
	}

	// wygaszanie nieładu przed grami i graczami, jak w porcie (GAMA uruchamia komórki siatki po graczach)
	reflex decay_cells when: decay_before_players and every(10) {
		ask environment_cell { do apply_decay(); }
	}

	// Moduł 5: ostatni refleks global, czyli po eksportach, a przed graczami (jak w porcie). Na gry i nieład nie wpływa,
	// więc jego miejsce względem gatunków environment_cell i game nie ma znaczenia
	reflex bank_rotate when: bank_active and bank_before_players {
		do visitor_bank_step();
	}

	string pair_key(player a, player b) {
		return (a.name < b.name) ? (a.name + "|" + b.name) : (b.name + "|" + a.name);
	}

	init {
		do apply_payoff_preset();
		if visit_pool != "" { do apply_visit_pool(); }
		if compat_core { do apply_compat_core(); }
		if kin_config_error() != "" { error kin_config_error(); }
		if payoff_mode = "donation" {
			game_type <- "PD";
			payoff_T <- b; payoff_R <- b - c; payoff_P <- 0.0; payoff_S <- -c;
			write "Gra dawcy: T=" + payoff_T + " R=" + payoff_R + " P=0 S=" + payoff_S + " (T, R, P, S z GUI zignorowane).";
		}
		if not payoffs_valid() {
			error "Macierz wypłat niezgodna z game_type=" + game_type
				+ " (PD: T>R>P>S, weak_PD: T>R>P=S, snowdrift: T>R>S>P).
Aktualnie : T=" + payoff_T + " R=" + payoff_R + " P=" + payoff_P + " S=" + payoff_S;
		}
		// height jest licznikiem cykli blokady - przy ograniczeniu gier wypłaty muszą być całkowite
		if not unlimited_games and not payoffs_integer() {
			error "Tryb z ograniczeniem gier (unlimited_games=false) wymaga całkowitych wypłat.";
		}
		if game_type = "snowdrift" and (movement_sensitivity > 0 or env_influence_qlearn > 0) {
			write "OSTRZEŻENIE: feedback miejsc (feedback_value) nie zależy od macierzy - w snowdrift ocenia C-D gorzej niż D-D, a ruch/uczenie środowiskowe z niego korzysta.";
		}
		if game_type = "PD" and not (2 * payoff_R > payoff_T + payoff_S) {
			write "OSTRZEŻENIE: 2R <= T+S (" + (2*payoff_R) + " <= " + (payoff_T + payoff_S) + ")
- naprzemienna eksploatacja nie jest gorsza niż stała kooperacja.";
		}

		create park_boundary from: park_boundary_shapefile;
		do setup_network();
		if compat_export { do compute_network_stats(); }

		map<string,int> counts <- [
			"QLEARN"::nb_QLEARN,
			"AQLEARN"::nb_AQLEARN,
			"TFT"::nb_TFT,
			"ALLC"::nb_ALLC,
			"ALLD"::nb_ALLD,
			"FTFT"::nb_FTFT,
			"TF2T"::nb_TF2T,
			"GRIM"::nb_GRIM,
			"WSLS"::nb_WSLS
		];

		loop k over: counts.keys {
			loop times: counts[k] {
				character_pool <+ k;
			}
		}
		if not empty(character_pool){
			loop i from: 0 to: length(character_pool) - 1 {
				create player {
					character <- character_pool[i];
					do apply_character_params();
					// mapy per przeciwnik zakładane leniwie przy pierwszej grze (ensure_partner) -
					// zamiast O(N^2) setup_lists; bez losowania, więc wyniki bez zmian
					if real_env {
						do init_on_network();
					}
				}
			}
		}
		do check_profile_params();
		if kin_on { do setup_families(); }
		if rest_on { do setup_rest_zones(); }
		if thermal_on { do setup_thermal(); }
		do check_shade_params();
		if noise_on or att_on or att_stop_on or air_on { do setup_env(); }
		if pr_on { do setup_pr(); }
		if bank_on {
			do setup_bank();
			create bank_keeper;
		}
		if (thermal_on or (bank_on and visit_profile_on)) and thermal_full_day {
			// jeden przebieg = jedno okno dnia (Moduły 4b i 5b)
			end_cycle <- int(ceil((clock_end_hour - clock_start_hour) * 3600.0 / cycle_seconds));
		}
		if movement_mode = "destinations" {
			do setup_destinations();
		} else if !(movement_mode in ["default", "schelling"]) {
			error "movement_mode: default / destinations / schelling, nie " + movement_mode;
		}
		if route_sun_on and thermal_active {   // T5: po celach (Moduł 6), żeby drogi do celów też liczyły słońce
			route_ready <- true;
			do route_rebuild();
		}
		if !(partner_distance in ["euclid", "network"]) { error "partner_distance: euclid / network, nie " + partner_distance; }
		if group_on { do setup_groups(); }
		if sex_on and !sex_active { do setup_sex(); }
		if bank_on and visit_mode = "agent" { do setup_visit_agents(); }
	}
}


species park_boundary {
	aspect default {
		draw shape color: #forestgreen border: #darkgreen ;
	}
}

grid environment_cell width: grid_cols height: grid_rows neighbors: 8 {

	float disorder <- 0.0;
	// stabilność spotkań w komórce: bieżące okno, ostatnie zamknięte okno (-1 = brak gier), cały przebieg
	int enc_games <- 0;
	int enc_rep_rem <- 0;
	int enc_rep_ever <- 0;
	float last_share_rem <- -1.0;
	float last_share_ever <- -1.0;
	int total_games <- 0;
	int total_rep_rem <- 0;
	int total_rep_ever <- 0;

	action record_encounter(bool rem, bool ever) {
		enc_games <- enc_games + 1;
		total_games <- total_games + 1;
		if rem { enc_rep_rem <- enc_rep_rem + 1; total_rep_rem <- total_rep_rem + 1; }
		if ever { enc_rep_ever <- enc_rep_ever + 1; total_rep_ever <- total_rep_ever + 1; }
	}

	action close_window {
		last_share_rem <- enc_games = 0 ? -1.0 : enc_rep_rem / enc_games;
		last_share_ever <- enc_games = 0 ? -1.0 : enc_rep_ever / enc_games;
		enc_games <- 0;
		enc_rep_rem <- 0;
		enc_rep_ever <- 0;
	}

	aspect encounters {
		float v <- last_share_rem;
		draw shape color: v < 0 ? #white : rgb(255 * (1 - v), 255 - 90 * v, 255 * (1 - v)) border: #lightgrey;
	}

	reflex decay_disorder when: !decay_before_players and every(10) {
	    do apply_decay();
	}

	action apply_decay {
		disorder <- disorder * disorder_decay;
	}

	rgb summary_color {
		float fb <- world.average_feedback(self);
		if fb > 0 {
			return rgb(255 * (1 - fb), 255, 255 * (1 - fb));
		} else if fb < 0 {
			return rgb(255, 255 * (1 + fb), 255 * (1 + fb));
		}
		return #white;
	}

	rgb personal_color(player p) {
		if p = nil {
			return #white;
		}
		float fb <- ((p.personal_feedback contains_key self)) ? p.personal_feedback[self] : 0.0;
		if fb > 0 {
			return rgb(255 * (1 - fb), 255, 255 * (1 - fb));
		} else if fb < 0 {
			return rgb(255, 255 * (1 + fb), 255 * (1 + fb));
		}
		return #white;
	}
	aspect summary {
		draw shape color: summary_color();
	}
	aspect personal {
		draw shape color: personal_color(world.selected_player());
	}
	aspect default {
		draw shape color: #white border: #lightgrey;
	}
}

species path_segment {
	float shade <- -1.0;                     // Moduł 4b: udział cienia odcinka z pliku sieci (-1 = brak pola)
	float shade_leafless <- -1.0;
	float shade_leaf <- -1.0;                // to samo z SHP (nazwa pola w DBF ma najwyżej 10 znaków)
	float noise_db <- -1.0;                  // Moduł 9: LDWN odcinka (-1 = brak pola)
	int att_stop_n <- 0;                     // Moduł 9 (R3): atraktory <= 10 m od odcinka
	aspect default {
		draw shape color: #sienna width: 2;
	}
}

species game{
	string pair_key;
	player p1;
	player p2;
	string p1_move;
	string p2_move;
	int lifespan <- pair_cooldown;          // dotąd stałe 10
	bool knew1_rem;          // przed grą: p1 pamięta p2 (known_others)
	bool knew1_ever;         // przed grą: p1 spotkał p2 kiedykolwiek
	bool knew2_rem;
	bool knew2_ever;
	environment_cell cell1;
	environment_cell cell2;


	init {
		nb_game <- nb_game + 1;
		player first_player <- p1;
		player second_player <- p2;
		knew1_rem <- second_player in p1.known_others;
		knew1_ever <- (p1.met_count contains_key second_player);
		knew2_rem <- first_player in p2.known_others;
		knew2_ever <- (p2.met_count contains_key first_player);
		ask p1 { do ensure_partner(second_player); }
		ask p2 { do ensure_partner(first_player); }
		p1_move <- p1.strategy(p2);
		p2_move <- p2.strategy(p1);
		// THS IS SETTELED p1.move;
		player opponent_of_p1 <- p2;
		player opponent_of_p2 <- p1;

		float fb_p1 <- world.feedback_value(p1_move, p2_move);
		float fb_p2 <- world.feedback_value(p2_move, p1_move);

		environment_cell cell_p1 <- world.cell_at(p1.location);
		environment_cell cell_p2 <- world.cell_at(p2.location);
		cell1 <- cell_p1;
		cell2 <- cell_p2;

		ask p1 {
			do update_personal_feedback(cell_p1, fb_p1);
			do update_social_feedback(opponent_of_p1, fb_p1);
			if myself.p2_move = "D" { do register_betrayal(cell_p1); }
		}

		ask p2 {
			do update_personal_feedback(cell_p2, fb_p2);
			do update_social_feedback(opponent_of_p2, fb_p2);
			if myself.p1_move = "D" { do register_betrayal(cell_p2); }
		}

		float p1_payoff <- 0.0;
		float p2_payoff <- 0.0;


		if p1_move = "D" and p2_move = "D" {
			p2_payoff <- payoff_P;
			p1_payoff <- payoff_P;

		} else if p1_move = "C" and p2_move = "C" {
			p2_payoff <- payoff_R;
			p1_payoff <- payoff_R;

		} else if p1_move = "D" and p2_move = "C" {
			p2_payoff <- payoff_S;
			p1_payoff <- payoff_T;

		} else if p1_move = "C" and p2_move = "D" {
			p2_payoff <- payoff_T;
			p1_payoff <- payoff_S;
		}

		// liczniki ruchów - odcisk regresyjny i udział defekcji
		nb_moves_D <- nb_moves_D + (p1_move = "D" ? 1 : 0) + (p2_move = "D" ? 1 : 0);
		if (p1_move = "D" and p2_move = "C") or (p1_move = "C" and p2_move = "D") {
			nb_exploitations <- nb_exploitations + 1;
		}
		nb_moves_C <- nb_moves_C + (p1_move = "C" ? 1 : 0) + (p2_move = "C" ? 1 : 0);
		if sex_active and p1_move in ["C", "D"] and p2_move in ["C", "D"] {   // Moduł 8: tylko pomiar (P-h)
			string k1 <- p1.sex + p2.sex;
			string k2 <- p2.sex + p1.sex;
			if !(sex_coop contains_key k1) { sex_coop[k1] <- [0, 0]; }
			sex_coop[k1] <- [sex_coop[k1][0] + (p1_move = "C" ? 1 : 0), sex_coop[k1][1] + 1];
			if !(sex_coop contains_key k2) { sex_coop[k2] <- [0, 0]; }
			sex_coop[k2] <- [sex_coop[k2][0] + (p2_move = "C" ? 1 : 0), sex_coop[k2][1] + 1];
		}

		float bump <- world.disorder_bump_for(p1_move, p2_move);
		if bump > 0 {
		    if cell_p1 != nil { ask cell_p1 { disorder <- disorder_clamp ? min(1.0, disorder + bump) : disorder + bump; } }
		    if cell_p2 != nil and cell_p2 != cell_p1 {
		        ask cell_p2 { disorder <- disorder_clamp ? min(1.0, disorder + bump) : disorder + bump; }
		    }
		}

		if unlimited_games {
			p2.score <- p2.score + p2_payoff;
			p1.score <- p1.score + p1_payoff;
		} else {
			p2.height <- p2.height + int(p2_payoff);
			p1.height <- p1.height + int(p1_payoff);
		}

		p2.lists_per_other[p1] <+ p1_move;
		p2.my_moves_per_other[p1] <+ p2_move;

		p1.lists_per_other[p2] <+ p2_move;
		p1.my_moves_per_other[p2] <+ p1_move;

		p1.nb_games <- p1.nb_games + 1;
		p2.nb_games <- p2.nb_games + 1;

		// Moduł 2: π = średnia wypłata na grę w bieżącym oknie ewolucji
		p1.window_payoff <- p1.window_payoff + p1_payoff;
		p1.window_games <- p1.window_games + 1;
		p2.window_payoff <- p2.window_payoff + p2_payoff;
		p2.window_games <- p2.window_games + 1;

		// Moduł 3: skutek mojego ruchu dla krewnego = jego wypłata minus jego wypłata, gdybym zagrał D
		bool kin <- kin_on and p1.family_id >= 0 and p1.family_id = p2.family_id;
		if kin_on and (p1_move in ["C", "D"]) and (p2_move in ["C", "D"]) {
			ask world { do record_kin(myself.p1_move, myself.p2_move, kin); }
			if kin {
				float d12 <- world.payoff_of(p2_move, p1_move) - world.payoff_of(p2_move, "D");
				float d21 <- world.payoff_of(p1_move, p2_move) - world.payoff_of(p1_move, "D");
				p1.window_kin_given <- p1.window_kin_given + d12;
				p2.window_kin_received <- p2.window_kin_received + d12;
				p2.window_kin_given <- p2.window_kin_given + d21;
				p1.window_kin_received <- p1.window_kin_received + d21;
			}
		}
		// preferencja, nie selekcja - nie w teście Hamiltona
		if kin and kin_reward_learners {
			float r1 <- p1_payoff + family_r * p2_payoff;
			float r2 <- p2_payoff + family_r * p1_payoff;
			p1_payoff <- r1;
			p2_payoff <- r2;
		}

		if p1.character = "QLEARN" or p1.character = "AQLEARN"{
			float payoff_of_p1 <- p1_payoff;
			ask p1 {
				do update_q(opponent_of_p1, payoff_of_p1);
			}
		}

		if p2.character = "QLEARN" or p2.character = "AQLEARN"{
			float payoff_of_p2 <- p2_payoff;
			ask p2 {
				do update_q(opponent_of_p2, payoff_of_p2);
			}
		}

//		write "cycle[" + cycle + "] Gra między " + p2 + " i " + p1 + ".
//		p2 move: " + p2_move + ". p1 move: " + p1_move + ".
//		p2 score: " + p2.score + ". p1 score: " + p1.score + ".";

		ask p1 { do touch_partner(second_player); }
		ask p2 { do touch_partner(first_player); }
		ask world { do on_game_played(myself); }

		if log_games {
			write "" + nb_game + "," + cycle + "," + p1 + "," + p2 + "," + p1_move + "," + p2_move + "," + p1.score + "," + p2.score;
			save [nb_game,cycle,p1,p2,p1_move,p2_move,p1.score,p2.score]
				rewrite: false to: "../results/PD.csv" format: "csv" header: true;
		}
    }


	reflex die{
		lifespan <- lifespan - 1;
		if lifespan <= 0{
			remove key: pair_key from: world.active_pairs;
			do die();
		}
	}

	aspect default{
		draw circle(5) color: #red;
	}
}

// Moduł 5: GAMA uruchamia ten gatunek po graczach mimo kolejności w pliku, więc rotację robi teraz refleks
// bank_rotate w global (przed graczami, jak Model.step w porcie); gatunek tylko dla bank_before_players = false
species bank_keeper {
	reflex rotate when: !bank_before_players {
		ask world { do visitor_bank_step(); }
	}
}

species player skills: [moving] {

	int height <- 0;
	float score <- 0.0;
	float wander_heading <- -999.0;          // kierunek ruchu bez sieci (port_wander)
	float for_chart -> nb_games > 0 ? (score / nb_games * 1000) : 0.0;
	list<player> known_others;               // LRU: najdawniej widziany na początku
	map<player, int> last_met_cycle;         // tylko metryka okna - nie jest pamięcią strategii
	int nb_forgotten <- 0;
	float window_payoff <- 0.0;              // Moduł 2: suma wypłat w bieżącym oknie
	int window_games <- 0;
	int family_id <- -1;                     // Moduł 3: stały przez cały przebieg
	float window_kin_given <- 0.0;           // Σ skutków moich ruchów dla krewnych w oknie
	float window_kin_received <- 0.0;        // Σ skutków ruchów krewnych dla mnie w oknie
	map<player, int> history_offset;         // Moduł 2: GRIM liczy historię od tego miejsca (przejęcie charakteru)
	// stabilność spotkań (metryka, nie pamięć strategii - zapominanie jej nie rusza)
	map<player, int> met_count;              // liczba gier z każdym partnerem od początku przebiegu
	int enc_games <- 0;                      // bieżące okno encounter_window
	int enc_rep_rem <- 0;
	int enc_rep_ever <- 0;
	list<player> enc_partners <- [];
	string character;
	player enemy;
	float forgiveness  <- 0.05;
	int nb_games;

	point current_node;
	point target_node;
	list<point> path_pts <- [];              // polilinia bieżącej krawędzi (od węzła startowego)
	float path_pos <- 0.0;                   // przebyta długość na tej krawędzi
	list<float> path_cum <- [];              // skumulowane długości polilinii (liczone raz na krawędź)
	int seg_i <- 0;                          // bieżący odcinek polilinii (pozycja tylko rośnie)
	// Moduł 4: energia i zmęczenie (bez wpływu na nic przy rest_on = false)
	float energy <- 1.0;
	float fatigue <- 0.0;                    // utrata energii na metr
	bool frail <- false;
	bool resting <- false;
	int rest_cycles <- 0;
	// profile wieku i tryb ruchu (bez wpływu na nic przy wartościach domyślnych)
	bool aided <- false;                     // starszy z laską lub kulą
	float speed_factor <- 1.0;               // mnożnik prędkości profilu i trybu
	string travel_mode <- "walk";            // przechodzący: "walk" | "run" | "bike"
	int rest_bouts_n <- 0;
	int low_energy_cycles <- 0;              // cykle marszu z energią < rest_threshold
	int zero_energy_cycles <- 0;             // cykle marszu z energią 0
	float exh_mult <- 1.0;                   // Moduł 4d: mnożnik prędkości z wyczerpania (1 = bez zmian)
	bool exh_out <- false;                   // Moduł 4d: wyczerpany, 5c kończy wizytę w następnym kroku
	int exh_leaves <- 0;                     // Moduł 4d: wizyty zakończone wyczerpaniem
	bool standing <- false;                  // Moduł 4d: odpoczynek na stojąco (poza ławką)
	int stand_cycles <- 0;                   // Moduł 4d: cykle na stojąco
	int stand_bouts <- 0;                    // Moduł 4d: liczba postojów
	int park_cycles <- 0;
	float arrival_energy_sum <- 0.0;
	// Moduł 4b
	float th_t50 <- 0.0;                     // T1: własny próg „chcę cienia” (°C)
	float rest_end <- -1.0;                  // T2: energia końca bieżącego odpoczynku (< 0 = rest_target)
	int th_rest_n <- 0;
	// Moduł 9: liczniki (bez wpływu na nic przy wyłączonym module)
	int m9_stop_left <- 0;                 // R3: cykle postoju przy atraktorze
	int m9_stops <- 0;
	int m9_rest_n <- 0;
	int pr_rest_n <- 0;                      // R4: odpoczynki, suma pr, z pr >= 0,75
	float pr_rest_sum <- 0.0;
	int pr_rest_hi <- 0;
	float m9_rest_L <- 0.0;
	int m9_rest_55 <- 0;
	int m9_rest_65 <- 0;
	float m9_rest_r <- 0.0;
	float m9_rest_A <- 0.0;
	int m9_rest_att <- 0;
	int m9_edge_n <- 0;
	float m9_edge_L <- 0.0;
	float th_rest_match_sum <- 0.0;
	int th_rest_mismatch_n <- 0;
	int th_walk_cycles <- 0;
	float th_heat_sum <- 0.0;
	bool th_seeking <- false;
	float th_detour_sum <- 0.0;
	int th_detour_n <- 0;
	float sh_len <- 0.0;                     // T5: przebyte metry i metry „w słońcu”
	float sh_sun <- 0.0;
	float sh_mult <- 1.0;                    // T6: mnożnik pobytu, cykle odpoczynku, dodatek (-1 = niepoliczony)
	int sh_bout <- 0;
	int sh_extra <- -1;
	float sh_mult_sum <- 0.0;
	int sh_rest_n <- 0;
	int sh_extra_sum <- 0;
	// Moduł 7: grupy i dzieci (bez wpływu na nic przy group_on = false)
	int group_id <- -1;                      // numer jednostki; -1 = sam
	player group_lead <- nil;                // członek: lider, z którym idzie
	list<player> grp_adults <- [];           // lider: dorośli członkowie (bez lidera)
	float group_factor <- 1.0;               // lider: mnożnik prędkości grupy względem własnej
	int rest_who_kind <- 0;                  // lider: kto zatrzymał grupę: 0 = ja, 1 = dorosły rest_who, 2 = dziecko
	player rest_who <- nil;
	int rest_who_child <- -1;
	string unit_type <- "";                  // "single" | "pair" | "group3" | "with_child"
	list<float> ch_energy <- [];             // lider: dzieci grupy (energia, zmęczenie na metr, liczniki)
	list<float> ch_fatigue <- [];
	list<int> ch_low <- [];
	list<int> ch_zero <- [];
	list<string> ch_sex <- [];               // Moduł 8: płeć dzieci (tylko raport)
	string sex <- "";                        // Moduł 8: "F" | "M" ("" = moduł wyłączony)
	int ch_rest_cycles <- 0;
	int ch_rest_bouts <- 0;
	int ch_park_cycles <- 0;
	list<int> bench_n <- [0, 0, 0, 0];       // Moduł 4c: odpoczynki na ławce pustej / z odstępem / tuż obok obcego / pełnej
	int arrivals <- 0;
	int trip_start <- 0;                     // przechodzący: cykl początku przejścia
	int trip_cycles <- 0;
	int trips <- 0;
	int lost_games <- 0;                     // pieszy wylosował szybkiego (fast_play = skip)
	bool in_park <- true;                    // Moduł 5
	int visit_no <- 0;
	float visit_a <- 1.0;                    // Moduł 5c: skłonność a_i
	float visit_m <- 1.0;                    // R5: mnożnik skłonności z oceny składu
	float mem_m <- 1.0;                      // Moduł 5d: mnożnik skłonności po wizytach z wyczerpaniem
	bool mem_exh <- false;                   // Moduł 5d: w tej wizycie energia spadła do progu
	int mem_hits <- 0;                       // Moduł 5d: wizyty z wyczerpaniem
	float visit_tol <- -1.0;                 // R5: tolerancja t_i (−1 = niewrażliwy)
	float soc_sum <- 0.0;                    // R5: suma udziału innych w bieżącej wizycie
	int soc_n <- 0;
	bool youth <- false;                     // Moduł 5c: dziecko przychodzące samo
	int day_park <- 0;                       // Moduł 5c: cykle w parku dziś
	int day_walk <- 0;                       // Moduł 5c: cykle marszu dziś
	bool done_today <- false;                // Moduł 5c: trafił w limit dnia
	int visit_entry <- -1;                   // W-t a: cykl wejścia w bieżącym dniu (−1 = dziś nie idzie)
	map<player, int> first_met_visit;        // partner -> numer mojej wizyty, w której go poznałem
	// Moduł 6 (stan potrzebny też bankowi)
	int goal <- -1;                          // węzeł celu albo wejścia (-1 = brak)
	string goal_kind <- "";                  // "dest" | "exit" | "through" | ""
	int dwell_left <- 0;
	int dests_left <- 0;
	bool wants_exit <- false;
	bool purposeful <- true;
	bool through <- false;
	bool used_bypass <- false;
	int exit_start <- 0;
	int dwell_cycles <- 0;
	point prev_node;

	// położenie na sieci [węzeł a, odl. od a, węzeł b, odl. od b] (jak _net_pos w porcie)
	list<float> net_pos {
		if !empty(path_pts) and prev_node != nil and target_node != nil and prev_node != target_node {
			float L <- last(path_cum);
			float d <- min(path_pos, L);
			return [float(node_idx[prev_node]), d, float(node_idx[target_node]), L - d];
		}
		return [float(node_idx[current_node]), 0.0, float(node_idx[current_node]), 0.0];
	}

	action bank_leave {
		in_park <- false;
		resting <- false;
		standing <- false;                        // Moduł 4d
		if mem_exh {                              // Moduł 5d: wizyta z wyczerpaniem obniża skłonność
			mem_exh <- false;
			mem_hits <- mem_hits + 1;
			mem_m <- mem_m * (1.0 - visit_memory_beta);
		}
		wants_exit <- false; dwell_left <- 0; goal <- -1; goal_kind <- "";
		target_node <- nil;
		path_pts <- [];
		path_pos <- 0.0;
		loop q over: grp_adults { ask q { do bank_leave(); } }   // Moduł 7: grupa wychodzi razem
	}

	action bank_enter {
		in_park <- true;
		exh_out <- false;                         // Moduł 4d
		standing <- false;
		visit_no <- visit_no + 1;
		bank_entries <- bank_entries + 1;
		if dest_active {
			do dest_enter();
		} else if !empty(bank_nodes) {
			point v <- one_of(bank_nodes);
			current_node <- v;
			location <- v;
		}
		if rest_active { energy <- draw_arrival_energy(); }   // po powrocie z domu (Z13: zmęczony drogą)
		if !empty(grp_adults) or !empty(ch_energy) {          // Moduł 7: grupa wchodzi razem
			loop q over: grp_adults { ask q { visit_no <- visit_no + 1; } bank_entries <- bank_entries + 1; }
			loop q over: grp_adults {
				ask q {
					in_park <- true;
					if rest_active { energy <- draw_arrival_energy(); }
				}
			}
			if rest_active and !empty(ch_energy) {
				loop j from: 0 to: length(ch_energy) - 1 { ch_energy[j] <- world.child_arrival_energy(ch_fatigue[j]); }
			}
			do group_push();
		}
	}

	// Moduł 7: członkowie w tym samym miejscu sieci co lider (jak _group_sync w porcie)
	action group_push {
		loop q over: grp_adults {
			ask q {
				in_park <- myself.in_park;
				current_node <- myself.current_node; prev_node <- myself.prev_node; target_node <- myself.target_node;
				path_pts <- myself.path_pts; path_pos <- myself.path_pos; path_cum <- myself.path_cum; seg_i <- myself.seg_i;
				resting <- myself.resting and myself.in_park;
				if location != myself.location { location <- myself.location; }
			}
		}
	}

	// Moduł 7: energia decydująca o odpoczynku – własna albo najniższa w grupie
	float need_energy {
		if empty(grp_adults) and empty(ch_energy) { return energy; }
		return min([energy] + (grp_adults collect each.energy) + ch_energy);
	}

	// Moduł 7: kto wybiera ławkę i ocenia ją cieplnie – zmęczony dorosły członek, przy dziecku lider
	player decider {
		if empty(grp_adults) and empty(ch_energy) { return self; }
		if resting { return rest_who_kind = 1 ? rest_who : self; }
		float emin <- energy;
		player w <- self;
		loop q over: grp_adults { if q.energy < emin { emin <- q.energy; w <- q; } }
		loop e over: ch_energy { if e < emin { emin <- e; w <- self; } }
		return w;
	}

	// Moduł 7: marsz grupy – każdy członek traci energię wg własnego zmęczenia (T3: i własnego k upału)
	action group_walk_energy {
		float ms <- move_speed * exh_mult;        // Moduł 4d
		loop q over: grp_adults {
			ask q {
				current_node <- myself.current_node; target_node <- myself.target_node;
				float hf <- thermal_active ? heat_factor() : 1.0;
				if thermal_active { th_walk_cycles <- th_walk_cycles + 1; th_heat_sum <- th_heat_sum + hf; }
				energy <- max(0.0, energy - fatigue * ms * hf);
				if energy < rest_threshold {
					low_energy_cycles <- low_energy_cycles + 1;
					if energy = 0.0 { zero_energy_cycles <- zero_energy_cycles + 1; }
				}
			}
		}
		if !empty(ch_energy) {
			float hfc <- thermal_active ? heat_k(k_heat_regular) : 1.0;
			loop j from: 0 to: length(ch_energy) - 1 {
				ch_energy[j] <- max(0.0, ch_energy[j] - ch_fatigue[j] * ms * hfc);
				if ch_energy[j] < rest_threshold {
					ch_low[j] <- ch_low[j] + 1;
					if ch_energy[j] = 0.0 { ch_zero[j] <- ch_zero[j] + 1; }
				}
			}
		}
	}

	// Z13: energia przy wejściu; "uniform" = rnd(rest_threshold, 1) jak dotąd (to samo losowanie);
	// "distance" = 1 - zmęczenie na metr × droga z domu (wykładnicza, średnia wg profilu) albo od przystanku
	float draw_arrival_energy {
		float e <- 0.0;
		if arrival_energy = "uniform" {
			e <- rnd(rest_threshold, 1.0);
		} else {
			float mean_d <- arrival_dist_mean;
			if aided and arrival_dist_mean_aided >= 0 { mean_d <- arrival_dist_mean_aided; }
			else if frail and arrival_dist_mean_frail >= 0 { mean_d <- arrival_dist_mean_frail; }
			if sex = "F" { mean_d <- mean_d * arrival_dist_factor_female; }   // Moduł 8
			float d <- 0.0;
			if rnd(1.0) < arrival_transit_share {
				d <- arrival_transit_dist;
			} else if mean_d > 0 {
				d <- -mean_d * ln(max(1.0e-12, 1.0 - rnd(1.0)));   // wykładniczy przez odwrotną dystrybuantę
			}
			e <- max(0.0, 1.0 - fatigue * d);
		}
		arrival_energy_sum <- arrival_energy_sum + e;
		arrivals <- arrivals + 1;
		return e;
	}

	action dest_enter {
		int v <- one_of(entrances);
		current_node <- nodes[v];
		prev_node <- nil;
		location <- nodes[v];
		target_node <- nil;
		path_pts <- [];
		path_pos <- 0.0;
		do dest_start_trip();
	}

	// nowa wizyta: liczba celów z rozkładu geometrycznego (średnia dest_per_visit, min. 1)
	action dest_start_trip {
		dwell_left <- 0;
		wants_exit <- false;
		int cur <- node_idx[current_node];
		if through { trip_start <- cycle; }
		if through and travel_mode = "run" and run_loop and length(dests) >= 2 {
			used_bypass <- false;                    // Z11: biegacz - pętla przez 2-4 cele bez postoju, potem wyjście
			dests_left <- rnd(2, 4);
			do dest_next_goal();
			return;
		}
		if through {
			dests_left <- 0;
			used_bypass <- false;
			goal_kind <- "through";
			goal <- ((opposite contains_key cur)) ? opposite[cur] : -1;
			if goal < 0 { goal <- one_of(entrances - cur); }   // start poza wejściem (pierwsza wizyta)
			return;
		}
		if !purposeful {
			goal <- -1; goal_kind <- "";
			dests_left <- 0;
			return;
		}
		int k <- 1;
		loop while: rnd(1.0) > 1.0 / dest_per_visit { k <- k + 1; }
		dests_left <- k;
		dwell_left <- 0;
		wants_exit <- false;
		do dest_next_goal();
	}

	// kolejny cel (losowy, osiągalny, inny niż bieżący węzeł) albo wyjście
	action dest_next_goal {
		int cur <- node_idx[current_node];
		list<int> cands <- dests where (each != cur and dest_hops[each][cur] >= 0);
		if wants_exit or dests_left <= 0 or empty(cands) {
			goal <- -1; goal_kind <- "exit";
		} else {
			goal <- one_of(cands); goal_kind <- "dest";
		}
	}

	bool dest_at_goal {
		int cur <- node_idx[current_node];
		if goal_kind = "exit" { return cur in entrances; }
		return cur = goal;
	}

	// w celu: pobyt z rozkładu wykładniczego; w wyjściu: z bankiem - wyjście z parku, bez banku - powrót
	// losowym wejściem z nową wizytą; przechodzący po dojściu wychodzi (jak dest_arrived)
	action dest_arrived {
		bool in_loop <- through and goal_kind != "through";   // biegacz w pętli (run_loop)
		if goal_kind = "through" or (in_loop and goal_kind = "exit") {
			through_trips <- through_trips + 1;
			if used_bypass { through_bypass_trips <- through_bypass_trips + 1; }
			trips <- trips + 1;
			trip_cycles <- trip_cycles + cycle - trip_start;
			if bank_active { do bank_leave(); } else { do dest_enter(); }
			return;
		}
		if in_loop {                                 // punkt pętli: bez postoju, od razu dalej
			dests_left <- dests_left - 1;
			do dest_next_goal();
			return;
		}
		if goal_kind = "dest" {
			dest_arrivals <- dest_arrivals + 1;
			dests_left <- dests_left - 1;
			// rozkład wykładniczy o średniej dest_dwell (× mnożnik profilu, Z2) przez odwrotną dystrybuantę
			// (jak expovariate w porcie); exp_rnd w GAMA 2025 dawało tu pobyty ~1 cykl
			if aided or frail {
				float f <- aided ? dest_dwell_factor_aided : dest_dwell_factor_frail;
				dwell_left <- max(1, round(-dest_dwell * f * ln(max(1.0e-12, 1.0 - rnd(1.0)))));
			} else {
				dwell_left <- max(1, round(-dest_dwell * ln(max(1.0e-12, 1.0 - rnd(1.0)))));
			}
			return;
		}
		dest_exits <- dest_exits + 1;
		if bank_active and wants_exit {
			exit_walk_sum <- exit_walk_sum + cycle - exit_start;
			exit_walk_n <- exit_walk_n + 1;
			do bank_leave();
			return;
		}
		do dest_enter();
	}

	// Moduł 6: true = agent stoi w celu w tym cyklu (gra z sąsiadami, nie idzie dalej)
	bool destination_step {
		if dwell_left > 0 {
			dwell_left <- dwell_left - 1;
			dwell_cycles <- dwell_cycles + 1;
			if dwell_left = 0 { do dest_next_goal(); }
			return true;
		}
		if goal_kind != "" and dest_at_goal() and (target_node = nil or at_target) {
			do dest_arrived();
			return dwell_left > 0;
		}
		return false;
	}
	float move_speed <- 2.0;
	float sensitivity <- 2.0;

	map<player, float> social_feedback;
	float social_learning_rate <- 0.1;
	float social_sensitivity <- 0.0;
	float social_learning_boost <- 0.0;
	float env_influence <- 0.0;
	float initial_cooperation_bias <- min(1.0, max(0.0, gauss(0.5, 0.15)));

	string base_character <- "TFT";
	float character_strength <- 0.0;
	map<environment_cell, int> betrayal_count_at_location;

	// parametry zależne od charakteru - wydzielone z global.init, żeby dało się je testować
	action apply_character_params {
		sensitivity <- movement_sensitivity;
		move_speed <- player_speed * speed_factor * group_factor;   // profil i grupa przeżywają zmianę charakteru
		if character = "AQLEARN" {
			social_sensitivity <- social_sensitivity_aqlearn;
			social_learning_boost <- social_learning_boost_aqlearn;
		}
		if character = "QLEARN" or character = "AQLEARN" {
			env_influence <- env_influence_qlearn;
			base_character <- base_character_qlearn;
			character_strength <- character_strength_qlearn;
		}
	}

	// Moduł 2: model do imitacji - losowy sąsiad w zasięgu widzenia (well_mixed: losowy agent populacji)
	list<player> relatives {
		return family_id < 0 ? [] : (families[family_id] - self);
	}

	player pick_model {
		if kin_on and kin_imitation_bias > 0 and flip(kin_imitation_bias) {
			list<player> rel <- relatives();     // krewni niezależnie od odległości
			if !empty(rel) { return one_of(rel); }
		}
		list<player> pool <- well_mixed ? (list(player) - self) : ((player at_distance(vision_radius)) - [self]);
		if bank_active { pool <- pool where each.in_park; }
		return empty(pool) ? nil : one_of(pool);
	}

	// G1 "imitate_best": najlepszy (max π) sąsiad w zasięgu (well_mixed: cała populacja; przy kin_imitation_bias
	// krewni); przejęcie tylko, gdy π_best > π_self; remisy losowo
	string best_model_choice {
		if flip(mutation_rate) { return one_of(evolvable_characters); }
		list<player> pool <- [];
		bool kin_pool <- false;
		if kin_on and kin_imitation_bias > 0 and flip(kin_imitation_bias) {
			pool <- relatives();
			kin_pool <- !empty(pool);
		}
		if !kin_pool {
			pool <- well_mixed ? (list(player) - self) : ((player at_distance(vision_radius)) - [self]);
			if bank_active or well_mixed { pool <- pool where each.in_park; }
		}
		if window_games = 0 { return character; }
		list<player> cand <- pool where (each.character in evolvable_characters and each.window_games > 0);
		if empty(cand) { return character; }
		float best <- max(cand collect each.compute_pi());
		if best <= compute_pi() { return character; }
		list<player> tops <- cand where (each.compute_pi() = best);
		return (length(tops) = 1 ? first(tops) : one_of(tops)).character;
	}

	// G1: jedna decyzja ewolucyjna wg update_rule (domyślnie dotychczasowy Fermi)
	string update_choice {
		if update_rule = "imitate_best" { return best_model_choice(); }
		return evolution_choice(pick_model());
	}

	// nowy charakter po kroku ewolucji (albo obecny); bez skutków ubocznych poza losowaniem
	string evolution_choice(player mdl) {
		if flip(mutation_rate) { return one_of(evolvable_characters); }
		if mdl = nil or mdl = self or not (mdl.character in evolvable_characters) { return character; }
		// π nieokreślone, gdy ktoś nie grał w oknie - brak imitacji
		if window_games = 0 or mdl.window_games = 0 { return character; }
		float pi_self <- compute_pi();
		float pi_model <- mdl.compute_pi();
		return flip(world.fermi_probability(pi_model, pi_self)) ? mdl.character : character;
	}

	// π do ewolucji - jedno miejsce. "own": średnia własna wypłata na grę.
	// "inclusive" (DO DECYZJI): "add" = π_own + r * Σ skutków moich ruchów dla krewnych / gry;
	// "strip" = π_own + r * (Σ skutków dla krewnych - Σ skutków ruchów krewnych dla mnie) / gry
	float compute_pi {
		if window_games = 0 { return 0.0; }
		float own <- window_payoff / window_games;
		if kin_on and fitness_mode = "inclusive" {
			float kin_term <- window_kin_given - (inclusive_variant = "strip" ? window_kin_received : 0.0);
			return own + family_r * kin_term / window_games;
		}
		return own;
	}

	// zmiana charakteru: pamięć partnerów zostaje, GRIM zaczyna liczyć zdrady od teraz
	action change_character(string new_char) {
		if new_char = character { return; }
		character <- new_char;
		do apply_character_params();
		loop o over: lists_per_other.keys {
			history_offset[o] <- length(lists_per_other[o]);
		}
		nb_character_changes <- nb_character_changes + 1;
	}

	action register_betrayal(environment_cell cell) {
	    if cell = nil { return; }
	    int old_val <- ((betrayal_count_at_location contains_key cell)) ? betrayal_count_at_location[cell] : 0;
	    betrayal_count_at_location[cell] <- old_val + 1;
	}

	string get_state(player p) {
	    string base_state;
	    if lists_per_other[p] = [] {
	        base_state <- "START";
	    } else {
	        base_state <- last(my_moves_per_other[p]) + "|" + last(lists_per_other[p]);
	    }
	    environment_cell here <- world.cell_at(location);
	    bool risky <- (here != nil)
	        and ((betrayal_count_at_location contains_key here))
	        and (betrayal_count_at_location[here] >= generalization_threshold);
	    return base_state + "|" + (risky ? "RISKY" : "SAFE");
	}

	string character_suggested_move(player p) {
		if base_character = "TFT" { return TFT(p); }
		else if base_character = "ALLC" { return ALLC(p); }
		else if base_character = "ALLD" { return ALLD(p); }
		else if base_character = "FTFT" { return FTFT(p); }
		else if base_character = "TF2T" { return TF2T(p); }
		else if base_character = "GRIM" { return GRIM(p); }
		else if base_character = "WSLS" { return WSLS(p); }
		else { return "C"; }
	}

	float effective_anchor_strength(player p) {
		int n <- length(lists_per_other[p]);
		float base <- character_strength * exp(-anchor_decay_rate * n);
		environment_cell here <- world.cell_at(location);
		float erosion <- (here != nil) ? (1 - broken_windows_sensitivity * here.disorder) : 1.0;
		erosion <- max(0.0, erosion);
		return max(0.0, min(1.0, base * erosion));
	}

	action init_on_network {
		current_node <- (network_cleanup ? placement_vertices : path_network.vertices) closest_to self;
		location <- current_node;
	}

	// wybór następnego węzła - jedno miejsce na tryby ruchu (Faza 5: "schelling")
	point choose_direction(list<point> candidates) {
		if movement_mode = "schelling" {
			error "movement_mode = schelling: do implementacji w Fazie 5.";
		}
		if dest_active and goal_kind != "" {
			int hop <- world.dest_next_hop(goal_kind, goal, node_idx[current_node]);
			if hop >= 0 and nodes[hop] in candidates { return nodes[hop]; }   // najkrótsza droga do celu albo wyjścia
		}
		if rest_active and need_energy() < rest_threshold {
			player dd <- decider();
			bool rold <- route_older_on and (dd.frail or dd.aided);   // T5: drogi starszych osobno
			list<list<float>> bdl <- rold ? bench_dist_old : bench_dist;
			if bench_active {                    // Moduł 4c: droga do wybranej ławki
				int t <- bench_target();
				if t >= 0 and thermal_active and !th_seeking {
					th_seeking <- true;              // Moduł 4b: nadłożona droga przy pierwszym wyborze
					int v0 <- node_idx[current_node];
					float dmin <- min(bdl collect each[v0] where (each >= 0));
					th_detour_sum <- th_detour_sum + bdl[t][v0] - dmin;
					th_detour_n <- th_detour_n + 1;
				}
				if t >= 0 {
					list<list<int>> bhl <- rold ? bench_hop_old : bench_hop;
					int bh <- bhl[t][node_idx[current_node]];
					if bh >= 0 and nodes[bh] in candidates { return nodes[bh]; }
				}
			}
			list<int> rhl <- rold ? rest_hop_old : rest_hop;
			int hop <- rhl[node_idx[current_node]];
			if hop >= 0 and nodes[hop] in candidates { return nodes[hop]; }   // najkrótsza droga do najbliższej strefy
		}
		return weighted_next_node(candidates);
	}

	point weighted_next_node(list<point> candidates) {
		map<point, float> weights <- map<point, float>([]);
		loop c over: candidates {
			environment_cell cell <- world.cell_at(c);
			float fb <- (cell != nil and (personal_feedback contains_key cell)) ? personal_feedback[cell] : 0.0;
			float social <- social_sensitivity > 0 ? social_score(c) : 0.0;
			float lg <- sensitivity * fb + social_sensitivity * social;
			if env_active and noise_on and noise_beta_path > 0 {   // Moduł 9 (N1): hałas odcinka
				lg <- lg - noise_beta_path * max(0.0, world.env_edge_noise(node_idx[current_node], node_idx[c]) - world.env_l0(frail or aided));
			}
			if thermal_active and route_sun_on {   // T5: słońce odcinka
				lg <- lg + th_walk_logit(node_idx[current_node], node_idx[c]);
			}
			weights[c] <- exp(lg);
		}
		return rnd_choice(weights);
	}

	bool at_target -> target_node != nil and location = target_node;

	// krok gracza w kolejności Player.step portu; przy wyłączonych modułach te same akcje i ta sama
	// kolejność co dawne osobne refleksy (choose_target, move_on_network, wander, height_decay, play)
	reflex step_player when: in_park {
		park_cycles <- park_cycles + 1;
		ch_park_cycles <- ch_park_cycles + (empty(ch_energy) ? 0 : 1);   // Moduł 7: dzieci w parku z liderem
		bool stop <- false;
		if group_lead != nil {                   // Moduł 7: członek grupy idzie z liderem, gra z obcymi
			ask group_lead { do group_push(); }
			stop <- true;
			if in_park {
				if !unlimited_games { do height_decay(); }
				if unlimited_games or height = 0 { do try_play(); }
			}
		}
		if !stop and dest_active and destination_step() {
			if unlimited_games or height = 0 { do try_play(); }
			stop <- true;
		}
		if !stop and !in_park { stop <- true; }      // wyszedł wyjściem w tym cyklu
		if !stop and rest_active and rest_step() {
			if unlimited_games or height = 0 { do try_play(); }
			stop <- true;
		}
		if !stop and standing and stand_step() {     // Moduł 4d: stoi i odpoczywa poza ławką
			if unlimited_games or height = 0 { do try_play(); }
			stop <- true;
		}
		if !stop {
			if exhaust_on and rest_active {              // Moduł 4d: tempo wg najsłabszego w grupie
				float ne <- need_energy();
				exh_mult <- ne >= rest_threshold ? 1.0 : exhaust_speed_min + (1.0 - exhaust_speed_min) * ne / rest_threshold;
			}
			if rest_active and target_node != nil and !at_target and m9_stop_left = 0 {   // Moduł 9 (R3): w postoju bez zmęczenia
				float ms <- move_speed * exh_mult;       // Moduł 4d: zmęczenie na metr, więc wg przebytego dystansu
				if thermal_active {                      // Moduł 4b (T3): upał i cień odcinka
					float hf <- heat_factor();
					th_walk_cycles <- th_walk_cycles + 1;
					th_heat_sum <- th_heat_sum + hf;
					energy <- max(0.0, energy - fatigue * ms * hf);
				} else {
					energy <- max(0.0, energy - fatigue * ms);
				}
				if energy < rest_threshold {             // niezaspokojona potrzeba odpoczynku
					low_energy_cycles <- low_energy_cycles + 1;
					if energy = 0.0 { zero_energy_cycles <- zero_energy_cycles + 1; }
				}
				if !empty(grp_adults) or !empty(ch_energy) { do group_walk_energy(); }   // Moduł 7
				if visit_memory_on and need_energy() <= exhaust_leave_energy {
					mem_exh <- true;                     // Moduł 5d: wizyta z wyczerpaniem (liczy się przy wyjściu)
				}
				if exhaust_on and exhaust_stand_on {
					if need_energy() <= exhaust_leave_energy {   // Moduł 4d: staje od następnego cyklu
						standing <- true;
						stand_bouts <- stand_bouts + 1;
					}
				} else if exhaust_on and exhaust_leave_on and visit_active and !wants_exit and !through
					and need_energy() <= exhaust_leave_energy {
					exh_out <- true;                     // Moduł 4d: koniec wizyty w kroku 5c
				}
			}
			if real_env and !well_mixed and (target_node = nil or location = target_node) { do choose_target(); }
			if real_env and !well_mixed and target_node != nil and location != target_node {
				if m9_stop_left > 0 { m9_stop_left <- m9_stop_left - 1; }   // Moduł 9 (R3): stoi przy atraktorze
				else { do move_on_network(); }
			}
			if !real_env and !well_mixed {
				if port_wander { do wander_step(); } else { do wander(amplitude: 90.0); }
			}
			if !unlimited_games { do height_decay(); }
			if unlimited_games or height = 0 { do try_play(); }
		}
		if !group_sync_cycle_end and !empty(grp_adults) { do group_push(); }   // Moduł 7: do 24.12.2026 zaraz po kroku lidera
	}

	// ruch w świecie bez sieci (real_env = false), jak reflex_wander w porcie: przy brzegu nowy losowy kierunek
	action wander_step {
		if wander_heading < -900.0 { wander_heading <- heading; }   // heading z GAMA zmienia się przy ustawianiu location
		wander_heading <- wander_heading + rnd(-45.0, 45.0);
		float wx <- location.x + cos(wander_heading);              // 1 m na cykl, jak speed w porcie
		float wy <- location.y + sin(wander_heading);
		if wx < 0 or wx > world.shape.width or wy < 0 or wy > world.shape.height {
			wander_heading <- rnd(0.0, 360.0);
			wx <- min(max(wx, 0.0), world.shape.width);
			wy <- min(max(wy, 0.0), world.shape.height);
		}
		location <- {wx, wy};
	}

	// Moduł 4: true = agent odpoczywa w tym cyklu (stoi i odzyskuje energię, ale gra z sąsiadami)
	// Moduł 4d: odpoczynek na stojąco (bez ławki): odzysk × exhaust_stand_recovery do rest_threshold;
	// w grupie odzyskują wszyscy, rusza, gdy najsłabszy dojdzie do progu; true = stoi w tym cyklu
	bool stand_step {
		if need_energy() >= rest_threshold {     // odpoczął wcześniej (np. na ławce): idzie dalej
			standing <- false;
			return false;
		}
		float rr <- aided ? rest_recovery_aided : (frail ? rest_recovery_frail : -1.0);
		energy <- min(rest_target, energy + exhaust_stand_recovery * (rr >= 0 ? rr : rest_recovery));
		stand_cycles <- stand_cycles + 1;
		loop q over: grp_adults {
			ask q {
				float rq <- aided ? rest_recovery_aided : (frail ? rest_recovery_frail : -1.0);
				energy <- min(rest_target, energy + exhaust_stand_recovery * (rq >= 0 ? rq : rest_recovery));
				stand_cycles <- stand_cycles + 1;
			}
		}
		if !empty(ch_energy) {
			loop j from: 0 to: length(ch_energy) - 1 { ch_energy[j] <- min(rest_target, ch_energy[j] + exhaust_stand_recovery * rest_recovery); }
		}
		if need_energy() >= rest_threshold { standing <- false; }
		return true;
	}

	bool rest_step {
		bool grp <- !empty(grp_adults) or !empty(ch_energy);
		if resting {
			float rr <- aided ? rest_recovery_aided : (frail ? rest_recovery_frail : -1.0);   // Z2
			float rend <- rest_end < 0 ? rest_target : rest_end;
			bool n2 <- env_active and noise_on and noise_recovery_on;   // Moduł 9 (N2): hałas spowalnia odzysk
			int vz <- node_idx[current_node];
			float rf <- n2 ? world.env_recovery(frail or aided, sex, vz) : 1.0;
			energy <- min(rest_target, energy + (rr >= 0 ? rr : rest_recovery) * rf);
			rest_cycles <- rest_cycles + 1;
			sh_bout <- sh_bout + 1;
			if grp {                             // Moduł 7: grupa rusza, gdy odpocznie ten, kto ją zatrzymał
				loop q over: grp_adults {
					ask q {
						float rq <- aided ? rest_recovery_aided : (frail ? rest_recovery_frail : -1.0);
						float rfq <- n2 ? world.env_recovery(frail or aided, sex, vz) : 1.0;
						energy <- min(rest_target, energy + (rq >= 0 ? rq : rest_recovery) * rfq);
						rest_cycles <- rest_cycles + 1;
					}
				}
				if !empty(ch_energy) {
					float rfc <- n2 ? world.env_recovery(false, "", vz) : 1.0;
					loop j from: 0 to: length(ch_energy) - 1 { ch_energy[j] <- min(rest_target, ch_energy[j] + rest_recovery * rfc); }
					ch_rest_cycles <- ch_rest_cycles + 1;
				}
				float we <- rest_who_kind = 0 ? energy : (rest_who_kind = 1 ? rest_who.energy : ch_energy[rest_who_child]);
				if we >= rend {
					if !shade_hold() {               // T6: w cieniu dłużej
						resting <- false;
						loop q over: grp_adults { ask q { resting <- false; } }
					}
				}
			} else if energy >= rend {
				if !shade_hold() { resting <- false; }
			}
			return resting;
		}
		if need_energy() < rest_threshold and (node_idx[current_node] in rest_zones) and (target_node = nil or at_target)
			and bench_can_sit() {
			if grp {                             // kto zatrzymał grupę: pierwszy z najniższą energią
				float emin <- energy;
				rest_who_kind <- 0; rest_who <- nil; rest_who_child <- -1;
				loop q over: grp_adults { if q.energy < emin { emin <- q.energy; rest_who_kind <- 1; rest_who <- q; } }
				if !empty(ch_energy) {
					loop j from: 0 to: length(ch_energy) - 1 {
						if ch_energy[j] < emin { emin <- ch_energy[j]; rest_who_kind <- 2; rest_who <- nil; rest_who_child <- j; }
					}
				}
			}
			if bench_active and bench_choice_on {
				int sk <- bench_seat_kind();
				bench_n[sk] <- bench_n[sk] + 1;
				loop q over: grp_adults { ask q { bench_n[sk] <- bench_n[sk] + 1; } }
			}
			if thermal_active {
				if rest_who_kind = 1 {
					int vz <- node_idx[current_node];
					float re <- 0.0;
					ask rest_who { re <- th_rest_end(vz); }
					rest_end <- re;
				} else {
					rest_end <- th_rest_end(node_idx[current_node]);
				}
				th_seeking <- false;
				if dwell_shade_on {                  // T6: cień wydłuża pobyt
					int vz <- node_idx[current_node];
					if rest_who_kind = 1 {
						float mm <- 1.0;
						ask rest_who { mm <- th_dwell_mult(vz); }
						sh_mult <- mm;
					} else {
						sh_mult <- th_dwell_mult(vz);
					}
					sh_mult_sum <- sh_mult_sum + sh_mult;
					sh_rest_n <- sh_rest_n + 1;
				}
			}
			sh_bout <- 1;
			sh_extra <- -1;
			if env_active { do m9_on_rest(node_idx[current_node]); }
			if pr_active {                       // R4: licznik pr ławki odpoczynku
				int zz <- node_idx[current_node];
				float x <- world.pr_zone contains_key zz ? world.pr_zone[zz] : pr_default;
				pr_rest_n <- pr_rest_n + 1;
				pr_rest_sum <- pr_rest_sum + x;
				if x >= 0.75 { pr_rest_hi <- pr_rest_hi + 1; }
			}
			resting <- true;
			rest_cycles <- rest_cycles + 1;
			rest_bouts_n <- rest_bouts_n + 1;
			rest_bouts <- rest_bouts + 1;
			if grp {
				loop q over: grp_adults {
					ask q { resting <- true; rest_cycles <- rest_cycles + 1; rest_bouts_n <- rest_bouts_n + 1; }
					rest_bouts <- rest_bouts + 1;
				}
				if !empty(ch_energy) { ch_rest_cycles <- ch_rest_cycles + 1; ch_rest_bouts <- ch_rest_bouts + 1; }
			}
			return true;
		}
		return false;
	}

	action choose_target {
		list<point> neighbors <- bypass_active ? (nadj[node_idx[current_node]] collect nodes[each])
			: list(path_network neighbors_of current_node);
		int cur <- bypass_active ? node_idx[current_node] : -1;
		if bypass_active and !through {
			list<point> inner <- neighbors where !((outside contains_key (string(cur) + "|" + string(node_idx[each]))));
			if !empty(inner) { neighbors <- inner; }
		}
		if empty(neighbors) {
			target_node <- current_node;
			path_pts <- [];
		} else {
			point new_target <- choose_direction(neighbors);
			if bypass_active and ((outside contains_key (string(cur) + "|" + string(node_idx[new_target])))) { used_bypass <- true; }
			if env_active { do m9_on_edge(node_idx[current_node], node_idx[new_target]); }   // Moduł 9: licznik, R3
			if shade_track { do sh_on_edge(node_idx[current_node], node_idx[new_target]); }   // T5: licznik
			prev_node <- current_node;
			path_pts <- ((edge_geom contains_key current_node) and (edge_geom[current_node] contains_key new_target))
				? edge_geom[current_node][new_target] : [current_node, new_target];
			path_pos <- 0.0;
			seg_i <- 0;
			path_cum <- [0.0];
			float acc <- 0.0;
			loop i from: 0 to: length(path_pts) - 2 {
				acc <- acc + sqrt((path_pts[i + 1].x - path_pts[i].x) ^ 2 + (path_pts[i + 1].y - path_pts[i].y) ^ 2);
				path_cum <+ acc;
			}
			target_node <- new_target;
			current_node <- target_node;
		}
	}

	// jak reflex_move_on_network w porcie: move_speed wzdłuż polilinii krawędzi; przy move_carry_over
	// reszta dystansu przechodzi przez węzeł na następną krawędź (stop w celu, wyjściu i strefie odpoczynku)
	action move_on_network {
		float left <- advance(move_speed * exh_mult);   // Moduł 4d: zwolnienie (1 = bez zmian)
		if move_carry_over {
			int hops <- 0;
			loop while: left > 1.0e-9 and at_target and !stop_at_node() and hops < 1000 {
				hops <- hops + 1;
				do choose_target();
				if empty(path_pts) or at_target or m9_stop_left > 0 { break; }
				left <- advance(left);
			}
		}
	}

	// przesuwa o d metrów po bieżącej krawędzi; zwraca dystans, który został po dojściu do węzła
	float advance(float d) {
		// to samo co pętla po odcinkach od początku krawędzi w porcie, ale od bieżącego odcinka (pozycja tylko rośnie);
		// 41 wierzchołków na krawędź w parkach OSM robiło z tej pętli główny koszt przebiegu
		float left <- 0.0;
		if empty(path_pts) {
			location <- target_node;
		} else {
			float pos <- path_pos + d;
			int last_i <- length(path_pts) - 2;
			int i <- seg_i;
			loop while: i <= last_i and path_cum[i + 1] < pos { i <- i + 1; }
			if i > last_i {
				location <- target_node;
				path_pos <- path_cum[last_i + 1];
				seg_i <- last_i;
				left <- pos - path_pos;
			} else {
				point p0 <- path_pts[i];
				point p1 <- path_pts[i + 1];
				float seg <- path_cum[i + 1] - path_cum[i];
				float tt <- seg > 0 ? (pos - path_cum[i]) / seg : 1.0;
				location <- {p0.x + tt * (p1.x - p0.x), p0.y + tt * (p1.y - p0.y)};
				path_pos <- pos;
				seg_i <- i;
				if i = last_i and tt >= 1.0 { location <- target_node; }
			}
		}
		return left;
	}

	// move_carry_over: węzeł, w którym agent kończy cykl (cel, wyjście, strefa przy niskiej energii)
	bool stop_at_node {
		if dest_active and goal_kind != "" and dest_at_goal() { return true; }
		return rest_active and need_energy() < rest_threshold and (node_idx[current_node] in rest_zones) and bench_can_sit();
	}

	// Moduł 4c: strefa -> liczba odpoczywających w parku (bez mnie)
	map<int, int> bench_occupancy {
		map<int, int> occ <- [];
		int gid <- group_id;
		loop q over: player where (each.resting and each.in_park and each != self and (gid < 0 or each.group_id != gid)) {
			int v <- node_idx[q.current_node];
			occ[v] <- (occ contains_key v ? occ[v] : 0) + 1 + (q.group_lead = nil ? length(q.ch_energy) : 0);   // Moduł 7: dzieci
		}
		return occ;
	}

	// L2–L3 (jak bench_target w porcie): pozycja strefy o najmniejszym koszcie = droga − nadłożenie do pustej
	// + kara za miejsce tuż obok obcego, tylko z wolnym miejscem; remis -> wcześniejsza; -1 = wszystkie pełne
	int bench_target {
		int v <- node_idx[current_node];
		map<int, int> occ <- bench_choice_on ? bench_occupancy() : map<int, int>([]);
		player dec <- decider();                 // Moduł 7: zmęczony członek grupy (bez grup: ja)
		int need <- 1 + length(grp_adults) + length(ch_energy);   // Moduł 7: miejsca potrzebne jednostce
		float dec_t50 <- dec.th_t50;
		float detour <- dec.aided ? bench_empty_detour_aided_m : bench_empty_detour_m;
		bool th <- thermal_active and bench_thermal_w > 0;           // Moduł 4b (T1): dopasowanie cieplne
		float th_det <- th ? (dec.aided ? bench_detour_m_aided : bench_detour_m) * bench_thermal_w : 0.0;
		list<list<float>> bdl <- (route_older_on and (dec.frail or dec.aided)) ? bench_dist_old : bench_dist;   // T5
		int best <- -1;
		float best_cost <- 0.0;
		loop i from: 0 to: length(rest_zones) - 1 {
			int z <- rest_zones[i];
			float d <- bdl[i][v];
			if d >= 0 {
				bool ok <- true;
				float cost <- d;
				if bench_choice_on {
					int o <- occ contains_key z ? occ[z] : 0;
					int c <- bench_cap[i];
					if o > 0 and o + need > c { ok <- false; }   // za mało miejsc (pusta zawsze; nadmiar grupy stoi)
					else {
						if o = 0 { cost <- cost - detour; }
						else if o + need > (c + 1) div 2 { cost <- cost + bench_adjacent_penalty_m; }   // miejsca z odstępem zajęte
					}
				}
				if ok {
					if th {
						float sun <- world.th_zone_sun_of(z);
						cost <- cost - th_det * (th_t_air > dec_t50 ? 1.0 - sun : sun);   // = th_match(z) decydującego
					}
					if env_active { cost <- cost + world.env_bench_cost(dec.frail or dec.aided, !empty(ch_energy), z); }   // Moduł 9: N1, R1, R2
					if pr_active { cost <- cost + world.pr_bench_cost(z); }   // R4: prospect-refuge
					if best < 0 or cost < best_cost { best <- i; best_cost <- cost; }
				}
			}
		}
		return best;
	}

	// Moduł 9: wybrany odcinek a -> b: licznik hałasu i R3 (postój z p = 1 − (1 − p_stop)^n)
	action m9_on_edge (int a, int b) {
		m9_edge_n <- m9_edge_n + 1;
		m9_edge_L <- m9_edge_L + world.env_edge_noise(a, b);
		if att_stop_on and att_stop_p > 0 {
			string k <- string(min(a, b)) + "_" + string(max(a, b));
			int n <- env_edge_stop contains_key k ? env_edge_stop[k] : 0;
			if n > 0 and rnd(1.0) < 1.0 - (1.0 - att_stop_p) ^ n {
				float sec <- rnd(att_stop_min_s, att_stop_max_s);
				m9_stop_left <- max(1, int(round(sec / cycle_seconds)));
				m9_stops <- m9_stops + 1;
			}
		}
	}

	// Moduł 9: liczniki odpoczynku (hałas ławki, r, wynik atraktorów)
	action m9_on_rest (int z) {
		float L <- world.env_zone_noise(z);
		m9_rest_n <- m9_rest_n + 1;
		m9_rest_L <- m9_rest_L + L;
		if L >= 55.0 { m9_rest_55 <- m9_rest_55 + 1; }
		if L >= 65.0 { m9_rest_65 <- m9_rest_65 + 1; }
		m9_rest_r <- m9_rest_r + world.env_recovery(frail or aided, sex, z);
		float A <- world.env_att_score(frail or aided, !empty(ch_energy), z);
		m9_rest_A <- m9_rest_A + A;
		if A > 0 { m9_rest_att <- m9_rest_att + 1; }
	}

	// T5: spacer bez celu: logit −(β − 1) · s · route_sun_walk_w (bez długości odcinka)
	float th_walk_logit (int a, int b) {
		float k <- ((route_sun_beta_older >= 0 and (frail or aided)) ? route_sun_beta_older : route_sun_beta) - 1.0;
		if k = 0.0 or route_sun_walk_w <= 0 or !world.th_sun_up() { return 0.0; }
		return -k * world.th_edge_sun(a, b) * route_sun_walk_w;
	}

	// T5: licznik metrów i metrów w słońcu
	action sh_on_edge (int a, int b) {
		float L <- nlen[a][nadj[a] index_of b];
		sh_len <- sh_len + L;
		if world.th_sun_up() { sh_sun <- sh_sun + L * world.th_edge_sun(a, b); }
	}

	// T6: mnożnik pobytu 1 + (max − 1) · h (chcę cienia: udział cienia, starsi optimum; chcę słońca: udział słońca)
	float th_dwell_mult (int v) {
		float h <- th_dwell_comfort(v);
		if dwell_reach_m > 0 {
			if !(world.th_reach contains_key v) {
				list<int> rz <- [v];
				loop u over: rest_zones {
					if u != v and (nodes[u] distance_to nodes[v]) <= dwell_reach_m { rz <+ u; }
				}
				world.th_reach[v] <- rz;
			}
			loop u over: world.th_reach[v] { h <- max(h, th_dwell_comfort(u)); }
		}
		return 1.0 + (dwell_shade_max - 1.0) * h;
	}

	// T6 komfort strefy (G3: wydzielone dla NS4)
	float th_dwell_comfort (int v) {
		float sun <- world.th_zone_sun_of(v);
		float h <- sun;
		if th_t_air > th_t50 {
			float sh <- 1.0 - sun;
			if frail or aided {
				h <- max(0.0, 1.0 - abs(sh - dwell_shade_opt_older) / max(dwell_shade_opt_older, 1.0 - dwell_shade_opt_older));
			} else {
				h <- sh;
			}
		}
		return h;
	}

	// T6: true = zostaję na ławce po odzysku: dodatek = round((m − 1) × cykle odpoczynku)
	bool shade_hold {
		if !dwell_shade_on { return false; }
		if sh_extra < 0 {
			sh_extra <- int(round((sh_mult - 1.0) * sh_bout));
			sh_extra_sum <- sh_extra_sum + sh_extra;
		}
		if sh_extra > 0 {
			sh_extra <- sh_extra - 1;
			return true;
		}
		return false;
	}

	// Moduł 4b (T1): dopasowanie cieplne strefy v: udział słońca, gdy chcę słońca, udział cienia, gdy chcę cienia
	float th_match(int v) {
		float sun <- world.th_zone_sun_of(v);
		return th_t_air > th_t50 ? 1.0 - sun : sun;
	}

	// T2: energia końca odpoczynku (niedopasowana strefa: wcześniej)
	float th_rest_end(int v) {
		float m <- th_match(v);
		th_rest_n <- th_rest_n + 1;
		th_rest_match_sum <- th_rest_match_sum + m;
		if m < 0.5 {
			th_rest_mismatch_n <- th_rest_mismatch_n + 1;
			return rest_threshold + (rest_target - rest_threshold) * dwell_mismatch_factor;
		}
		return rest_target;
	}

	// T3: mnożnik zmęczenia na bieżącym odcinku
	float heat_factor {
		return heat_k(aided ? k_heat_aided : (frail ? k_heat_frail : k_heat_regular));
	}

	// T3 dla danego k (Moduł 7: dziecko = k_heat_regular na odcinku lidera)
	float heat_k(float k) {
		if k = 0 { return 1.0; }
		float sh <- path_shade_default;
		if current_node != nil and target_node != nil {
			int a <- node_idx[current_node];
			int b <- node_idx[target_node];
			string key <- string(min(a, b)) + "_" + string(max(a, b));
			if th_edge_shade contains_key key { sh <- th_leaf_on ? th_edge_shade[key][0] : th_edge_shade[key][1]; }
		}
		float utci <- th_utci_sun - (th_utci_sun - th_utci_shade) * sh;
		return 1.0 + k * max(0.0, utci - utci_heat_threshold);
	}

	// czy agent siada w strefie, w której stoi: bez modułu zawsze; z modułem, gdy to wybrana ławka albo wszystkie pełne
	bool bench_can_sit {
		if !bench_active { return true; }
		int t <- bench_target();
		return t < 0 or rest_zones[t] = node_idx[current_node];
	}

	// 0 = pusta ławka, 1 = miejsce z odstępem, 2 = tuż obok obcego, 3 = ławka pełna
	int bench_seat_kind {
		int z <- node_idx[current_node];
		map<int, int> occ <- bench_occupancy();
		int o <- occ contains_key z ? occ[z] : 0;
		int c <- bench_cap[rest_zones index_of z];
		int n <- 1 + length(grp_adults) + length(ch_energy);
		return o = 0 ? 0 : (o + n <= (c + 1) div 2 ? 1 : (o + n <= c ? 2 : 3));
	}


	// U7: wypłata przechodzi z height do score po 1 na cykl; resztka height z końca przebiegu nie trafia
	// do score (mean_for lekko zaniżone). Eksperymenty zgodności używają unlimited_games = true.
	action height_decay {
		if height > 0 {
			height <- height - 1;
			score <- score + 1;
		}
	}

	map<environment_cell, float> personal_feedback;

	action update_personal_feedback(environment_cell cell, float value) {
		if cell = nil {
			return;
		}
		float old_val <- ((personal_feedback contains_key cell)) ? personal_feedback[cell] : 0.0;
		personal_feedback[cell] <- old_val + cell_learning_rate * (value - old_val);
	}

	action update_social_feedback(player opponent, float value) {
		float old_val <- ((social_feedback contains_key opponent)) ? social_feedback[opponent] : 0.0;
		social_feedback[opponent] <- old_val + social_learning_rate * (value - old_val);
	}

	float social_score(point candidate) {
		float s_s <- 0.0;
		loop p over: social_feedback.keys {
			float pref <- social_feedback[p];
			float dist_now <- current_node distance_to p.location;
			float dist_candidate <- candidate distance_to p.location;
			float normalized_delta <- (dist_now - dist_candidate) / max(1.0, move_speed);
			s_s <- s_s + pref * normalized_delta;
		}
		return s_s / max(1, length(social_feedback));
	}

	map<player, list<string>> lists_per_other;
	map<player, list<string>> my_moves_per_other;

	map<player, map<string, float>> q_d_per_other;
	map<player, map<string, float>> q_c_per_other;
	map<player, string> pending_state;
	map<player, string> pending_action;

	float learning_rate <- 0.1;
	float discount <- 0.9;
	float epsilon <- 0.15;

	// świeży wpis dla partnera - jak dla nowo poznanego (także po zapomnieniu)
	action ensure_partner(player other) {
		if not ((lists_per_other contains_key other)) {
			do init_beliefs_for(other);
		}
	}

	// inicjalizacja przekonań o nowym lub zapomnianym partnerze - jedno miejsce
	// (Faza 6: tu można wstrzyknąć stereotyp miejsca)
	action init_beliefs_for(player other) {
		lists_per_other[other] <- [];
		my_moves_per_other[other] <- [];
		q_d_per_other[other] <- map<string, float>([]);
		q_c_per_other[other] <- map<string, float>([]);
	}

	action record_encounter(player other, bool rem, bool ever, environment_cell cell) {
		enc_games <- enc_games + 1;
		if rem { enc_rep_rem <- enc_rep_rem + 1; }
		if ever { enc_rep_ever <- enc_rep_ever + 1; }
		if !(other in enc_partners) { enc_partners <+ other; }
		met_count[other] <- (((met_count contains_key other)) ? met_count[other] : 0) + 1;
		if cell != nil { ask cell { do record_encounter(rem, ever); } }
	}

	// używane w testach: zakłada wpisy dla wszystkich par z udziałem self
	action setup_lists {
		loop other over: player where (each != self) {
			do ensure_partner(other);
			ask other { do ensure_partner(myself); }
		}
	}

	// Moduł 1: odśwież partnera na końcu LRU; przy przekroczeniu limitu zapomnij najdawniej widzianego.
	// Zapominanie jednostronne: other nadal pamięta self.
	action touch_partner(player other) {
		remove other from: known_others;
		known_others <+ other;
		last_met_cycle[other] <- cycle;
		if dunbar_limit > 0 {
			loop while: length(known_others) > dunbar_limit {
				do forget_partner(first(known_others));
			}
		}
	}

	// usuwa partnera ze WSZYSTKICH map indeksowanych przeciwnikiem;
	// pamięć miejsc (personal_feedback, betrayal_count_at_location) zostaje
	action forget_partner(player other) {
		remove other from: known_others;
		remove key: other from: lists_per_other;
		remove key: other from: my_moves_per_other;
		remove key: other from: q_c_per_other;
		remove key: other from: q_d_per_other;
		remove key: other from: pending_state;
		remove key: other from: pending_action;
		remove key: other from: social_feedback;
		remove key: other from: history_offset;
		nb_forgotten <- nb_forgotten + 1;
		nb_forgets_total <- nb_forgets_total + 1;
	}

	int distinct_partners_in_window {
		int since <- cycle - partner_window;
		// przycinanie starych wpisów trzyma mapę małą
		loop k over: copy(last_met_cycle.keys) {
			if last_met_cycle[k] < since { remove key: k from: last_met_cycle; }
		}
		return length(last_met_cycle);
	}

	// nowy stan zawsze startuje z priorem initial_cooperation_bias - niezależnie od tego,
	// czy pierwszy raz pojawia się w QLEARN, czy jako next_s w update_q
	action ensure_q_state(player opponent, string s) {
		if not ((q_d_per_other[opponent] contains_key s)) {
			q_d_per_other[opponent][s] <- (1 - initial_cooperation_bias);
			q_c_per_other[opponent][s] <- initial_cooperation_bias;
		}
	}

	action update_q(player opponent, float reward) {
		string s <- pending_state[opponent];
		string a <- pending_action[opponent];

		float old_q <- (a = "D") ? q_d_per_other[opponent][s] : q_c_per_other[opponent][s];

		string next_s <- get_state(opponent);
		do ensure_q_state(opponent, next_s);

		float max_next_q <- max(q_d_per_other[opponent][next_s], q_c_per_other[opponent][next_s]);

		float social_pref <- ((social_feedback contains_key opponent)) ? social_feedback[opponent] : 0.0;
		float effective_lr <- learning_rate * (1 + social_learning_boost * social_pref);
		effective_lr <- max(0.01, min(0.99, effective_lr));

		float new_q <- old_q + effective_lr * (reward + discount * max_next_q - old_q);

		if a = "D" {
			q_d_per_other[opponent][s] <- new_q;
		} else {
			q_c_per_other[opponent][s] <- new_q;
		}
	}

//	reflex debug_qtable when: character = "QLEARN" and every(50) {
//		write name + " Q-table snapshot:";
//		loop p over: q_c_per_other.keys {
//			loop s over: q_c_per_other[p].keys {
//				write "  vs " + p.name + " state=" + s + " D=" + q_c_per_other[p][s] + " C=" + q_d_per_other[p][s];
//			}
//		}
//	}

//	string get_state(player p) {
//		if lists_per_other[p] = [] {
//			return "START";
//		}
//		string my_last <- last(my_moves_per_other[p]);
//		string opp_last <- last(lists_per_other[p]);
//		return my_last + "|" + opp_last;
//	}

	string strategy(player p) {
		if not unlimited_games and height != 0 { return nil; }
		string base_move;
		if character = "TFT" { base_move <- TFT(p); }
		else if character = "ALLC" { base_move <- ALLC(p); }
		else if character = "ALLD" { base_move <- ALLD(p); }
		else if character = "FTFT" { base_move <- FTFT(p); }
		else if character = "TF2T" { base_move <- TF2T(p); }
		else if character = "GRIM" { base_move <- GRIM(p); }
		else if character = "WSLS" { base_move <- WSLS(p); }
		else if character = "QLEARN" or character = "AQLEARN" { base_move <- QLEARN(p); }
		else { error "Nieznany charakter: " + character; }

		if base_move = "C" and broken_windows_sensitivity > 0 {
		    environment_cell here <- world.cell_at(location);
		    float local_disorder <- (here != nil) ? here.disorder : 0.0;
		    if flip(min(0.9, broken_windows_sensitivity * local_disorder)) {
		        base_move <- "D";
		    }
		}

		if (character = "QLEARN" or character = "AQLEARN") and ((pending_action contains_key p)) {
		    pending_action[p] <- base_move;   // domknięcie: pending_action = to, co naprawdę zagrano
		}

		return base_move;
	}



//	string strategy(player p) {
//		if not unlimited_games and height != 0 {
//			return nil;
//		}
//		if character = "TFT" {
//			return TFT(p);
//		} else if character = "ALLC" {
//			return ALLC(p);
//		} else if character = "ALLD" {
//			return ALLD(p);
//		} else if character = "FTFT" {
//			return FTFT(p);
//		} else if character = "TF2T" {
//			return TF2T(p);
//		} else if character = "GRIM" {
//			return GRIM(p);
//		} else if character = "WSLS" {
//			return WSLS(p);
//		} else if character = "QLEARN" or character = "AQLEARN"{
//			return QLEARN(p);
//		} else {
//			error "Nieznany charakter: " + character;
//		}
//	}

	string TFT(player p) {
		if lists_per_other[p] = [] {
			if classic_start_cooperate { return "C"; }
			return flip(0.5) ? "C" : "D";
		}
		if last(lists_per_other[p]) = "C" {
			return "C";
		}
		return "D";
	}

	string ALLD(player p) {
		return "D";
	}

	string ALLC(player p) {
		return "C";
	}

	string FTFT(player p) {
		if lists_per_other[p] = [] {
			return "C";
		}
		if last(lists_per_other[p]) = "C" {
			return "C";
		}
		if last(lists_per_other[p]) = "D" and flip(forgiveness){
			return "C";
		}
		return "D";
	}

	string TF2T(player p) {
		if lists_per_other[p] = [] {
			if classic_start_cooperate { return "C"; }
			return flip(0.5) ? "C" : "D";
		}
		if last(2, lists_per_other[p]) != ["D","D"] {
			return "C";
		}
		return "D";
	}

	string GRIM(player p) {
		int since <- ((history_offset contains_key p)) ? history_offset[p] : 0;
		if since = 0 {
			return (lists_per_other[p] contains "D") ? "D" : "C";
		}
		// po przejęciu charakteru: tylko ruchy od przejęcia
		list<string> h <- lists_per_other[p];
		return (copy_between(h, since, length(h)) contains "D") ? "D" : "C";
	}

	string WSLS(player p) {
		if lists_per_other[p] = [] {
			if classic_start_cooperate { return "C"; }
			return flip(0.5) ? "C" : "D";
		}
		string my_last <- last(my_moves_per_other[p]);
		string enemy_last <- last(lists_per_other[p]);

		if enemy_last = "C" {
			return my_last;
		}
		return (my_last = "C") ? "D" : "C";
	}

	// Uwaga: przy obecnej częstości spotkań (kilkanaście-kilkadziesiąt gier na parę) tablice Q per przeciwnik
	// prawie nie odchodzą od prioru - zob. docs/gamadays.md, sekcja "Diagnostyka"
	string QLEARN(player p) {
		string s <- get_state(p);
		do ensure_q_state(p, s);

		environment_cell here <- world.cell_at(location);
		float env_fb <- (here != nil and (personal_feedback contains_key here)) ? personal_feedback[here] : 0.0;

		float adjusted_q_d <- q_d_per_other[p][s] - env_influence * env_fb;
		float adjusted_q_c <- q_c_per_other[p][s] + env_influence * env_fb;

		string action_chosen;
		if flip(epsilon) {
			action_chosen <- flip(0.5) ? "D" : "C";
		} else if adjusted_q_d = adjusted_q_c {
			action_chosen <- flip(0.5) ? "D" : "C";   // remis rozstrzygany losowo, nie na korzyść D
		} else {
			action_chosen <- (adjusted_q_d > adjusted_q_c) ? "D" : "C";
		}

		if character_strength > 0 {
			float pull <- effective_anchor_strength(p);
			if flip(pull) {
				action_chosen <- character_suggested_move(p);
			}
		}

		pending_state[p] <- s;
		pending_action[p] <- action_chosen;

		return action_chosen;
	}


	action try_play {
		if fast_play != "play" and travel_mode != "walk" and !well_mixed { return; }   // Z11: szybcy nie zaczynają gry
		// sąsiedzi liczeni raz na krok (wcześniej dwukrotnie przez atrybut funkcyjny) - te same wartości
		list<player> nearby <- well_mixed ? (list(player) - self) : ((player at_distance(vision_radius)) - [self]);
		if bank_active { nearby <- nearby where each.in_park; }
		if fast_play = "exclude" and !well_mixed { nearby <- nearby where (each.travel_mode = "walk"); }
		if group_id >= 0 { int gid <- group_id; nearby <- nearby where (each.group_id != gid); }   // Moduł 7: towarzysze to nie spotkanie
		if partner_distance = "network" and real_env and !well_mixed {
			list<float> pm <- net_pos();
			nearby <- nearby where (world.network_distance(pm, each.net_pos(), vision_radius) <= vision_radius);
		}
		if cell_stats_export { last_pool <- length(nearby); }
		// Moduł 3: w well_mixed z prawdopodobieństwem α partner spośród krewnych
		if well_mixed and kin_on and kin_matching_prob > 0 and flip(kin_matching_prob) {
			string my_char <- character;
			list<player> rel <- kin_matching_mode = "strategy"
				? (player where (each != self and each.character = my_char)) : relatives();
			if !empty(rel) { nearby <- rel; }
		}
		if !empty(nearby) {
			enemy <- one_of(nearby);
			if fast_play = "skip" and enemy.travel_mode != "walk" {
				lost_games <- lost_games + 1;            // wylosował przejeżdżającego: w tym cyklu bez gry
				return;
			}

			if enemy != nil and (unlimited_games or enemy.height = 0) {

				player a <- self;
				player b <- enemy;

				string key <- world.pair_key(a,b);

				if !((world.active_pairs contains_key key)) {
					point pn1 <- self.location;
					point pn2 <- enemy.location;

					create game with: [p1::a, p2::b, location::(pn1 + pn2) / 2, pair_key::key] returns: new_games;
					if rest_active and (resting or enemy.resting) { rest_games <- rest_games + 1; }

					if pair_cooldown > 0 { world.active_pairs[key] <- first(new_games); }
				}
			}
		}
	}

	rgb social_link_color(float v) {
		if v > 0 {
			return rgb(0, 255 * min(1.0, v), 0);
		} else {
			return rgb(255 * min(1.0, -v), 0, 0);
		}
	}

	action draw_own_social_links {
		list<player> candidates <- social_feedback.keys where (abs(social_feedback[each]) > social_link_threshold);
		list<player> sorted_candidates <- candidates sort_by (-abs(social_feedback[each]));
		list<player> top <- first(3, sorted_candidates);

		loop p over: top {
			float v <- social_feedback[p];
			draw line([location, p.location]) color: social_link_color(v) width: 1 + 3 * abs(v);
		}
	}

	aspect social_links_all {
		if show_social_links {
			do draw_own_social_links();
		}
	}

	aspect social_links_selected {
		if show_social_links and self = world.selected_player() {
			do draw_own_social_links();
		}
	}

	aspect cone{
		draw cylinder(10, world.normalized_visual_height(self)) color: (self = world.selected_player() ? #blue : #black);
	}
}

experiment PD type: gui {
	/** Insert here the definition of the input and output of the model */
	parameter "Wybrany agent (indeks)" var: selected_index min: 0 category: "Podgląd pamięci";
	parameter "Pokaż linie relacji społecznych" var: show_social_links category: "Podgląd pamięci";
	parameter "Próg rysowania linii" var: social_link_threshold category: "Podgląd pamięci";

	parameter "Ilość agentów QLEARN" var: nb_QLEARN min: 0 category: "Ilości agentów";
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN min: 0 category: "Ilości agentów";
	parameter "Ilość agentów TFT" var: nb_TFT min: 0 category: "Ilości agentów";
	parameter "Ilość agentów FTFT" var: nb_FTFT min: 0 category: "Ilości agentów";
	parameter "Ilość agentów TF2T" var: nb_TF2T min: 0 category: "Ilości agentów";
	parameter "Ilość agentów GRIM" var: nb_GRIM min: 0 category: "Ilości agentów";
	parameter "Ilość agentów ALLC" var: nb_ALLC min: 0 category: "Ilości agentów";
	parameter "Ilość agentów ALLD" var: nb_ALLD min: 0 category: "Ilości agentów";
	parameter "Ilość agentów WSLS" var: nb_WSLS min: 0 category: "Ilości agentów";

	parameter "Prawdziwe środowisko" var: real_env category: "Środowisko";
	parameter "Gry bez ograniczeń (bez blokady height)" var: unlimited_games category: "Środowisko";
	parameter "Rozmiar świata (działa przy sztucznym środowisku)" var: world_size min: 0 category: "Środowisko";
	parameter "Kolumny siatki" var: grid_cols min: 0 category: "Środowisko";
	parameter "Wiersze siatki" var: grid_rows min: 0 category: "Środowisko";
	parameter "Zasięg widzenia" var: vision_radius category: "Środowisko";
	parameter "Czułość ruchu (środowisko)" var: movement_sensitivity category: "Środowisko";
	parameter "Wpływ środowiska na decyzję QLEARN" var: env_influence_qlearn category: "Środowisko";
	parameter "Czułość społeczna AQLEARN" var: social_sensitivity_aqlearn category: "Środowisko";
	parameter "Wzmocnienie uczenia społecznego AQLEARN" var: social_learning_boost_aqlearn category: "Środowisko";
	parameter "Czułość na rozbitą szybę" var: broken_windows_sensitivity min: 0.0 category: "Środowisko";
	parameter "Disorder ograniczony do [0, 1]" var: disorder_clamp category: "Środowisko";

	parameter "Typ gry" var: game_type among: ["PD", "weak_PD", "snowdrift"] category: "Gra";
	parameter "T (pokusa)" var: payoff_T category: "Gra";
	parameter "R (nagroda)" var: payoff_R category: "Gra";
	parameter "P (kara)" var: payoff_P category: "Gra";
	parameter "S (frajer)" var: payoff_S category: "Gra";
	parameter "TFT/TF2T/WSLS zaczynają od C" var: classic_start_cooperate category: "Gra";

	parameter "Limit Dunbara (0 = brak)" var: dunbar_limit min: 0 category: "Moduł 1 – Dunbar";
	parameter "Okno metryki partnerów (cykle)" var: partner_window min: 1 category: "Moduł 1 – Dunbar";

	parameter "Ewolucja strategii" var: evolution_on category: "Moduł 2 – ewolucja";
	parameter "Co ile cykli" var: evolution_interval min: 1 category: "Moduł 2 – ewolucja";
	parameter "Szum selekcji K (Fermi)" var: fermi_k min: 0.001 category: "Moduł 2 – ewolucja";
	parameter "Prawdopodobieństwo mutacji" var: mutation_rate min: 0.0 max: 1.0 category: "Moduł 2 – ewolucja";
	parameter "Reguła aktualizacji (G1)" var: update_rule among: ["fermi", "imitate_best"] category: "Moduł 2 – ewolucja";
	parameter "Tryb aktualizacji (G1)" var: update_timing among: ["sync", "async"] category: "Moduł 2 – ewolucja";
	parameter "Populacja dobrze wymieszana (bez przestrzeni)" var: well_mixed category: "Moduł 2 – ewolucja";
	parameter "Rdzeń zgodności (compat_core)" var: compat_core category: "Etap 1 – zgodność";
	parameter "Liczebność rdzenia N" var: compat_N min: 2 category: "Etap 1 – zgodność";
	parameter "Skład rdzenia" var: compat_mix among: ["equal", "tft_alld"] category: "Etap 1 – zgodność";
	parameter "Macierz wypłat" var: payoff_preset among: ["custom", "PD_classic", "weak_PD", "snowdrift"] category: "Etap 1 – zgodność";
	parameter "Eksport compat_results.csv" var: compat_export category: "Etap 1 – zgodność";
	parameter "Prędkość graczy (m/cykl)" var: player_speed min: 0.0 category: "Etap 1 – zgodność";
	parameter "Wariant sieci" var: network_variant among: ["baseline", "fragmented", "connected"] category: "Warstwa projektowa";
	parameter "Plik sieci ścieżek" var: network_file category: "Warstwa projektowa";
	parameter "Czyszczenie sieci (pętle, największa składowa)" var: network_cleanup category: "Warstwa projektowa";
	parameter "Udział usuwanych krawędzi (fragmented)" var: edge_removal_fraction min: 0.0 max: 0.9 category: "Warstwa projektowa";
	parameter "Liczba skrótów (connected)" var: shortcut_count min: 0 category: "Warstwa projektowa";
	parameter "Maks. długość skrótu (m)" var: shortcut_max_length min: 0.0 category: "Warstwa projektowa";
	parameter "Okno metryki spotkań (cykle)" var: encounter_window min: 1 category: "Stabilność spotkań";
	parameter "Rodziny (wymaga ewolucji)" var: kin_on category: "Moduł 3 – pokrewieństwo";
	parameter "Tryb wypłat" var: payoff_mode among: ["classic", "donation"] category: "Moduł 3 – pokrewieństwo";
	parameter "b (korzyść)" var: b category: "Moduł 3 – pokrewieństwo";
	parameter "c (koszt)" var: c category: "Moduł 3 – pokrewieństwo";
	parameter "Wielkość rodziny" var: family_size min: 1 category: "Moduł 3 – pokrewieństwo";
	parameter "r w rodzinie" var: family_r min: 0.0 max: 1.0 category: "Moduł 3 – pokrewieństwo";
	parameter "Skupienie przestrzenne rodzin" var: kin_spatial_clustering min: 0.0 max: 1.0 category: "Moduł 3 – pokrewieństwo";
	parameter "Korelacja strategii w rodzinie" var: kin_strategy_correlation min: 0.0 max: 1.0 category: "Moduł 3 – pokrewieństwo";
	parameter "Imitacja krewnych" var: kin_imitation_bias min: 0.0 max: 1.0 category: "Moduł 3 – pokrewieństwo";
	parameter "α: dobór krewnych (well_mixed)" var: kin_matching_prob min: 0.0 max: 1.0 category: "Moduł 3 – pokrewieństwo";
	parameter "Dobór α: rodzina / strategia" var: kin_matching_mode among: ["family", "strategy"] category: "Moduł 3 – pokrewieństwo";
	parameter "Dopasowanie" var: fitness_mode among: ["own", "inclusive"] category: "Moduł 3 – pokrewieństwo";
	parameter "Wariant inclusive" var: inclusive_variant among: ["add", "strip"] category: "Moduł 3 – pokrewieństwo";
	parameter "Blokada rewanżu (cykle)" var: pair_cooldown min: 0 category: "Moduł 3 – pokrewieństwo";
	parameter "Eksport szeregów czasowych" var: timeseries_export category: "Diagnostyka";
	parameter "Co ile cykli próbka" var: sample_interval min: 1 category: "Diagnostyka";

	parameter "Pomiar czasu cyklu" var: perf_log category: "Diagnostyka";
	parameter "Okno pomiaru (cykle)" var: perf_interval min: 1 category: "Diagnostyka";
	parameter "Eksport odcisku regresyjnego" var: regression_export category: "Diagnostyka";
	parameter "Cykl odcisku" var: regression_cycle min: 1 category: "Diagnostyka";
	parameter "Skutki wyczerpania" var: exhaust_on category: "Moduł 4d – wyczerpanie";
	parameter "Prędkość przy energii 0 (×)" var: exhaust_speed_min category: "Moduł 4d – wyczerpanie";
	parameter "Wyczerpany kończy wizytę (5c)" var: exhaust_leave_on category: "Moduł 4d – wyczerpanie";
	parameter "Próg energii końca wizyty" var: exhaust_leave_energy category: "Moduł 4d – wyczerpanie";
	parameter "Odpoczynek na stojąco zamiast końca wizyty" var: exhaust_stand_on category: "Moduł 4d – wyczerpanie";
	parameter "Odzysk na stojąco (× odzysk na ławce)" var: exhaust_stand_recovery category: "Moduł 4d – wyczerpanie";
	parameter "Temperatura, słońce i cień" var: thermal_on category: "Moduł 4b – temperatura i ławki";
	parameter "Plik godzinowy (CSV)" var: thermal_file category: "Moduł 4b – temperatura i ławki";
	parameter "Scenariusz pogody" var: thermal_scenario among: ["typowy", "pogodny", "upal"] category: "Moduł 4b – temperatura i ławki";
	parameter "Miesiąc" var: thermal_month min: 1 max: 12 category: "Moduł 4b – temperatura i ławki";
	parameter "Zegar: początek okna (h)" var: clock_start_hour category: "Moduł 4b – temperatura i ławki";
	parameter "Zegar: koniec okna (h)" var: clock_end_hour category: "Moduł 4b – temperatura i ławki";
	parameter "Przebieg = cały dzień (end_cycle z okna)" var: thermal_full_day category: "Moduł 4b – temperatura i ławki";
	parameter "Liczba odwiedzających zależna od godziny i miesiąca" var: visit_profile_on category: "Moduł 5b – odwiedzający w ciągu dnia i roku";
	parameter "Tryb odwiedzin (pool / agent)" var: visit_mode among: ["pool", "agent"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Kalibracja λ₀ (share / rate)" var: visit_calib among: ["share", "rate"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Wejścia na dzień – dorośli (rate)" var: visit_rate_per_day category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Wejścia na dzień – starsi (rate)" var: visit_rate_per_day_older category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Udział starszych wśród obecnych (−1 = wg parku albo jak w puli)" var: visit_older_share category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Park (udział starszych, W-r)" var: visit_park among: ["", "staszica", "poludniowy", "grabiszynski", "szczytnicki", "zachodni"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Cel udziału (5b / share)" var: visit_share_ref among: ["5b", "share"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Rozrzut skłonności a_i (σ)" var: visit_propensity_sigma category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Typ dnia (workday / free)" var: visit_day_type among: ["workday", "free"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Udział dzieci przychodzących same" var: visit_child_alone_share min: 0.0 max: 1.0 category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Upał skraca pobyt" var: visit_heat_stay_on category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Ciemność zmniejsza wejścia" var: dark_visit_on category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Mnożnik wejść po zmroku" var: dark_d min: 0.0 max: 1.0 category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Dzienne limity marszu i pobytu" var: visit_cap_on category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Limit pobytu (min/dzień)" var: visit_cap_stay_min category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Eksport visit_results.csv" var: visit_export category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Pula (W-t)" var: visit_pool among: ["", "isochrone"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Udział mieszkańców chodzących do parku (−1 = Huff)" var: visit_catchment_share category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Mieszkańcy < 65 w 1200 m (0 = wg parku)" var: visit_pool_population category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Mieszkańcy 65+ w 900 m (0 = wg parku)" var: visit_pool_population_older category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "Zapas puli (pogoda)" var: visit_pool_headroom category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "R5: tolerancja składu odwiedzających" var: visit_social_on category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "R5: atrybut (age / sex)" var: visit_social_attr among: ["age", "sex"] category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "R5: średnia tolerancja t" var: visit_social_tol_mu category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "R5: spadek skłonności po przekroczeniu" var: visit_social_a_down category: "Moduł 5c – decyzja o wyjściu do parku";
	parameter "5d: zniechęcenie po wyczerpaniu (wielodniowe)" var: visit_memory_on category: "Moduł 5d – pamięć wizyt (scenariusz)";
	parameter "5d: spadek skłonności po wyczerpaniu (β)" var: visit_memory_beta category: "Moduł 5d – pamięć wizyt (scenariusz)";
	parameter "5d: czas połowicznego powrotu (dni)" var: visit_memory_halflife category: "Moduł 5d – pamięć wizyt (scenariusz)";
	parameter "Długość cyklu (s)" var: cycle_seconds category: "Moduł 4b – temperatura i ławki";
	parameter "T50: połowa chce cienia (°C)" var: shade_t50 category: "Moduł 4b – temperatura i ławki";
	parameter "Waga dopasowania cieplnego ławki" var: bench_thermal_w category: "Moduł 4b – temperatura i ławki";
	parameter "Nadłożenie drogi do dopasowanej ławki (m)" var: bench_detour_m category: "Moduł 4b – temperatura i ławki";
	parameter "Odpoczynek przy niedopasowanej ławce" var: dwell_mismatch_factor min: 0.0 max: 1.0 category: "Moduł 4b – temperatura i ławki";
	parameter "k upału – starsi" var: k_heat_frail category: "Moduł 4b – temperatura i ławki";
	parameter "Eksport thermal_results.csv" var: thermal_export category: "Moduł 4b – temperatura i ławki";
	parameter "T5: koszt trasy w słońcu" var: route_sun_on category: "Moduł 4b – temperatura i ławki";
	parameter "T5: β słońca" var: route_sun_beta min: 0.1 max: 3.0 category: "Moduł 4b – temperatura i ławki";
	parameter "T5: β starszych (< 0 = jak wszyscy)" var: route_sun_beta_older category: "Moduł 4b – temperatura i ławki";
	parameter "T5: ρ cienia drzewa" var: route_sun_tree_rho min: 0.0 max: 1.0 category: "Moduł 4b – temperatura i ławki";
	parameter "T5: waga słońca w spacerze" var: route_sun_walk_w category: "Moduł 4b – temperatura i ławki";
	parameter "T5: próg słońca (UTCI, °C)" var: route_sun_min_dutci category: "Moduł 4b – temperatura i ławki";
	parameter "T6: cień wydłuża pobyt" var: dwell_shade_on category: "Moduł 4b – temperatura i ławki";
	parameter "T6: mnożnik pobytu max" var: dwell_shade_max min: 1.0 max: 3.5 category: "Moduł 4b – temperatura i ławki";
	parameter "T6: optimum cienia – starsi" var: dwell_shade_opt_older min: 0.05 max: 1.0 category: "Moduł 4b – temperatura i ławki";
	parameter "NS4: zasięg wyboru cienia przy ławce (m, 0 = wył.)" var: dwell_reach_m min: 0.0 category: "Moduł 4b – temperatura i ławki";
	parameter "Eksport shade_results.csv" var: shade_export category: "Moduł 4b – temperatura i ławki";
	parameter "Hałas (mapa akustyczna 2022)" var: noise_on category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Próg hałasu L0 (dB)" var: noise_l0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "β hałasu – ławka" var: noise_beta_bench min: 0.0 max: 1.0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "β hałasu – ścieżka" var: noise_beta_path min: 0.0 max: 1.0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Hałas spowalnia odpoczynek r(L)" var: noise_recovery_on category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "r przy 80 dB" var: noise_r_min min: 0.0 max: 1.0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Przesunięcie L0 – starsi (dB)" var: noise_l0_shift_older category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Mnożnik (1 − r) – starsze kobiety" var: noise_r_older_female_mult category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "β hałasu parku w wejściach (wrażliwość)" var: noise_visit_beta category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Metry drogi za log-wagę ławki" var: env_bench_m category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Powietrze w wejściach (wrażliwość)" var: air_on category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Plik powietrza (air_hourly.csv)" var: air_file category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Powietrze: table / class" var: air_mode among: ["table", "class"] category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Klasa PIJP dnia (class)" var: air_class min: 0 max: 5 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Atraktory w wyborze ławki" var: att_on category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Waga atraktorów" var: att_w min: 0.0 max: 2.0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Starsi: woda i widok ×" var: att_older_mult category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Krótki postój przy atraktorze" var: att_stop_on category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "p postoju" var: att_stop_p min: 0.0 max: 1.0 category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Eksport env_results.csv" var: env_export category: "Moduł 9 – hałas, powietrze, atraktory";
	parameter "Prospect-refuge w wyborze ławki" var: pr_on category: "R4 – prospect-refuge ławki";
	parameter "Waga PR" var: pr_w min: 0.0 category: "R4 – prospect-refuge ławki";
	parameter "PR ławki bez danych" var: pr_default min: 0.0 max: 1.0 category: "R4 – prospect-refuge ławki";
	parameter "Metry drogi za log-wagę PR" var: pr_bench_m min: 0.0 category: "R4 – prospect-refuge ławki";
	parameter "Eksport pr_results.csv" var: pr_export category: "R4 – prospect-refuge ławki";
	parameter "Grupy i dzieci" var: group_on category: "Moduł 7 – grupy i dzieci";
	parameter "Udział jednostek 1–5 osób" var: group_size_shares category: "Moduł 7 – grupy i dzieci";
	parameter "Spadek prędkości na osobę w grupie" var: group_speed_penalty min: 0.0 category: "Moduł 7 – grupy i dzieci";
	parameter "Udział grup z dzieckiem (wśród 2+)" var: child_share min: 0.0 max: 1.0 category: "Moduł 7 – grupy i dzieci";
	parameter "Mnożnik prędkości – dziecko" var: speed_factor_child category: "Moduł 7 – grupy i dzieci";
	parameter "Mnożnik zmęczenia – dziecko" var: fatigue_factor_child category: "Moduł 7 – grupy i dzieci";
	parameter "Eksport groups_results.csv" var: group_export category: "Moduł 7 – grupy i dzieci";
	parameter "Płeć agentów" var: sex_on category: "Moduł 8 – płeć";
	parameter "Udział kobiet" var: female_share min: 0.0 max: 1.0 category: "Moduł 8 – płeć";
	parameter "Udział kobiet – starsi" var: female_share_older min: 0.0 max: 1.0 category: "Moduł 8 – płeć";
	parameter "Mnożnik prędkości – kobiety" var: speed_factor_female category: "Moduł 8 – płeć";
	parameter "Mnożnik prędkości – starsze kobiety" var: speed_factor_female_older category: "Moduł 8 – płeć";
	parameter "Mnożnik zmęczenia – kobiety" var: fatigue_factor_female category: "Moduł 8 – płeć";
	parameter "Mnożnik drogi do parku – kobiety" var: arrival_dist_factor_female category: "Moduł 8 – płeć";
	parameter "Udział kobiet wśród osób samych (grupy)" var: female_share_alone min: 0.0 max: 1.0 category: "Moduł 8 – płeć";
	parameter "Udział kobiet w grupach z dzieckiem" var: female_share_with_child min: 0.0 max: 1.0 category: "Moduł 8 – płeć";
	parameter "Eksport sex_results.csv" var: sex_export category: "Moduł 8 – płeć";

	parameter "Licznik osób w komórkach (person_cells.csv)" var: person_export category: "Eksport – liczba osób w komórkach";
	parameter "Zliczanie co ile cykli" var: person_every min: 1 category: "Eksport – liczba osób w komórkach";
	output {
		display abc {
			species environment_cell aspect: summary;
			species park_boundary aspect: default transparency: 0.3;
			species path_segment aspect: default;
			species player aspect: social_links_all;
			species player aspect: cone;

			//species game aspect: default;
		}
		display chart type: 2d{
			chart "Score" type: series{
				loop p_s over: player{
					data "" + p_s + p_s.character + " score" value: p_s.for_chart;
				}
			}
		}
		display ewolucja type: 2d refresh: every(10 #cycle) {
			chart "Udziały charakterów" type: series {
				loop ch over: characters {
					data ch value: world.share_of(ch);
				}
			}
		}
		display spotkania {
			species environment_cell aspect: encounters;
			species path_segment aspect: default;
			overlay position: {10, 10} size: {330 #px, 40 #px} background: #white transparency: 0.3 {
				draw "Udział spotkań z pamiętanym partnerem (ostatnie okno)" at: {10#px, 20#px} color: #black font: font("Arial", 11, #plain);
			}
		}
		display dunbar type: 2d refresh: every(10 #cycle) {
			chart "Pamięć partnerów" type: series {
				data "średnio znanych partnerów" value: world.mean_known_partners();
				data "różni partnerzy w oknie" value: world.mean_distinct_partners_window();
				data "zapomnienia / cykl" value: forgets_last_cycle;
			}
		}
		display agent_memory {
			species environment_cell aspect: personal;
			species park_boundary aspect: default transparency: 0.3;
			species path_segment aspect: default;
			species player aspect: social_links_selected;
			species player aspect: cone;


			overlay position: {10, 10} size: {250 #px, 40 #px} background: #white transparency: 0.3 {
				draw "Agent #" + string(selected_index) +
					(world.selected_player() != nil ? " (" + world.selected_player().character + ")" : "")
					at: {10#px, 20#px} color: #black font: font("Arial", 12, #bold);

			}
		}
	}
}

experiment A_baseline type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
	parameter "variant_name" var: variant_name init: "A_baseline";
	parameter "log_games" var: log_games init: false;
	parameter "Ilość agentów QLEARN" var: nb_QLEARN init: 20;
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN init: 0;
	parameter "movement_sensitivity" var: movement_sensitivity init: 0.0;
	parameter "env_influence_qlearn" var: env_influence_qlearn init: 0.0;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 0.0;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 0.0;
}

experiment B_env_movement type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
	parameter "variant_name" var: variant_name init: "B_env_movement";
	parameter "log_games" var: log_games init: false;
	parameter "Ilość agentów QLEARN" var: nb_QLEARN init: 20;
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN init: 0;
	parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
	parameter "env_influence_qlearn" var: env_influence_qlearn init: 0.0;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 0.0;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 0.0;
}

experiment C_social_movement type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
	parameter "variant_name" var: variant_name init: "C_social_movement";
	parameter "log_games" var: log_games init: false;
	parameter "Ilość agentów QLEARN" var: nb_QLEARN init: 0;
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN init: 20;
	parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
	parameter "env_influence_qlearn" var: env_influence_qlearn init: 0.0;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 1.5;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 0.0;
}

experiment D_social_learning type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
	parameter "variant_name" var: variant_name init: "D_social_learning";
	parameter "log_games" var: log_games init: false;
	parameter "Ilość agentów QLEARN" var: nb_QLEARN init: 0;
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN init: 20;
	parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
	parameter "env_influence_qlearn" var: env_influence_qlearn init: 0.0;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 1.5;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 2.0;
}

experiment E1_classic_TFT type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
    parameter "variant_name" var: variant_name init: "E1_classic_TFT";
    parameter "log_games" var: log_games init: false;
    parameter "Ilość agentów TFT" var: nb_TFT init: 20;
    parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
}

experiment E2_classic_WSLS type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
    parameter "variant_name" var: variant_name init: "E2_classic_WSLS";
    parameter "log_games" var: log_games init: false;
    parameter "Ilość agentów WSLS" var: nb_WSLS init: 20;
    parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
}

experiment E3_classic_GRIM type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
    parameter "variant_name" var: variant_name init: "E3_classic_GRIM";
    parameter "log_games" var: log_games init: false;
    parameter "Ilość agentów GRIM" var: nb_GRIM init: 20;
    parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
}

experiment F_broken_windows_anchor type: batch repeat: 30 until: cycle > end_cycle keep_seed: false {
	parameter "variant_name" var: variant_name init: "F_broken_windows_anchor";
	parameter "log_games" var: log_games init: false;
	parameter "Ilość agentów AQLEARN" var: nb_AQLEARN init: 20;
	parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 1.5;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 2.0;
	parameter "broken_windows_sensitivity" var: broken_windows_sensitivity init: 0.4;
	parameter "base_character_qlearn" var: base_character_qlearn init: "TFT";
	parameter "character_strength_qlearn" var: character_strength_qlearn init: 0.6;
}

// ===== Etap 1: walidacja pojedyncza (rdzeń + kontrola well_mixed) =====
// P1 i P2 oceniane na tych samych przebiegach (ewolucja, mutation_rate 0 vs 0,01), P3 bez ewolucji (80% TFT + 20% ALLD).
// Wiersz compat_results.csv = przebieg; werdykty liczy web/stage1.py --verdict.
experiment S1_P12_space type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S1_P12_space";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "compat_N" var: compat_N among: [200, 500];
}

experiment S1_P12_wellmixed type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S1_P12_wellmixed";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "compat_N" var: compat_N among: [200, 500];
}

// P1 przy mniejszej mobilności: więcej gier z tymi samymi sąsiadami (player_speed 2.0 = S1_P12_space)
experiment S1_P1_mobility type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S1_P1_mobility";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "player_speed" var: player_speed among: [0.5, 0.1];
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "compat_N" var: compat_N among: [200, 500];
}

experiment S1_P3_space type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S1_P3_space";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "compat_N" var: compat_N among: [200, 500];
}

experiment S1_P3_wellmixed type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S1_P3_wellmixed";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "compat_N" var: compat_N among: [200, 500];
}

// ===== Etap 2: zestawienia parami (P1+P3, P2+P3) w konfiguracji bazowej z etapu 1 =====
// prędkość 0,1 (jedyna, przy której P1 odtwarza się dla PD i słabego PD), ewolucja, limit Dunbara.
// P1+P2 wynika już z przebiegów S1_P1_mobility. Werdykty: web/stage1.py --verdict.
experiment S2_pairs type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "S2_pairs";
	parameter "prediction" var: prediction init: "S2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "compat_N" var: compat_N init: 200;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
}

// ===== Plan minimalny (CLAUDE.md): rdzeń z prędkością 0,1, N = 200, 10 powtórzeń =====
experiment PM2_P12_space type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM2_P12_space";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "network_variant" var: network_variant init: "baseline";
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "snowdrift"];
}

experiment PM2_P12_wellmixed type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM2_P12_wellmixed";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "snowdrift"];
}

experiment PM2_P3_space type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM2_P3_space";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "network_variant" var: network_variant init: "baseline";
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "snowdrift"];
}

experiment PM2_P3_wellmixed type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM2_P3_wellmixed";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "snowdrift"];
}

// warstwa projektowa: P1 i P3 w PD (tu P1 odtworzyła się przy prędkości 0,1) na trzech wariantach sieci
experiment PM3_P1_network type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM3_P1_network";
	parameter "prediction" var: prediction init: "P1P2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
}

experiment PM3_P3_network type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM3_P3_network";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
}

// heatmapa stabilności spotkań: jeden reprezentatywny przebieg na wariant sieci (konfiguracja P1)
experiment PM4_heatmap type: batch repeat: 1 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM4_heatmap";
	parameter "prediction" var: prediction init: "heatmap";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "encounter_export" var: encounter_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
}

// P3 i heatmapa przy prędkości 2: przy 0,1 agent ma ok. 5 różnych partnerów, więc limit Dunbara nie działa
experiment PM2_P3_space_speed2 type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM2_P3_space_speed2";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "network_variant" var: network_variant init: "baseline";
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 2.0;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "snowdrift"];
}

experiment PM3_P3_network_speed2 type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM3_P3_network_speed2";
	parameter "prediction" var: prediction init: "P3";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "tft_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: false;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 2.0;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
}

experiment PM4_heatmap_speed2 type: batch repeat: 1 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM4_heatmap_speed2";
	parameter "prediction" var: prediction init: "heatmap";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "encounter_export" var: encounter_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "end_cycle" var: end_cycle init: 20000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 2.0;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
}

// Para P1+P3 na wariantach sieci: ewolucja z mutacją + limit Dunbara, PD; prędkość 0,1 (P1) i 2 (P3)
experiment PM7_P1P3_network type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM7_P1P3_network";
	parameter "prediction" var: prediction init: "S2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15, 50, 150];
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
	parameter "player_speed" var: player_speed among: [0.1, 2.0];
}

// Pary z P2 na wariantach sieci: bez mutacji (część P2 "ALLC wymiera"), limit Dunbara, PD
experiment PM8_P2_network type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM8_P2_network";
	parameter "prediction" var: prediction init: "S2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 200;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "mutation_rate" var: mutation_rate init: 0.0;
	parameter "payoff_preset" var: payoff_preset init: "PD_classic";
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15];
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
	parameter "player_speed" var: player_speed among: [0.1, 2.0];
}

// Pełny przegląd: N = 500, trzy macierze, sieci x prędkość x limit x mutacja, 15 powtórzeń (1620 przebiegów)
experiment PM9_full_N500 type: batch repeat: 15 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM9_full_N500";
	parameter "prediction" var: prediction init: "S2";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "compat_mix" var: compat_mix init: "equal";
	parameter "compat_N" var: compat_N init: 500;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "well_mixed" var: well_mixed init: false;
	parameter "end_cycle" var: end_cycle init: 100000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "payoff_preset" var: payoff_preset among: ["PD_classic", "weak_PD", "snowdrift"];
	parameter "mutation_rate" var: mutation_rate among: [0.0, 0.01];
	parameter "dunbar_limit" var: dunbar_limit among: [0, 5, 15];
	parameter "network_variant" var: network_variant among: ["baseline", "fragmented", "connected"];
	parameter "player_speed" var: player_speed among: [0.1, 2.0];
}

// Moduł 3 / P4 (well_mixed, ALLC/ALLD, gra dawcy b = 1; ewoluują tylko ALLC i ALLD).
// Kalibracja: dobór wg strategii (r̂ = α z konstrukcji); właściwy test: dobór krewnych (r̂ zmierzone).
experiment PM5_P4_strategy type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM5_P4_strategy";
	parameter "prediction" var: prediction init: "P4";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "allc_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "evolvable_characters" var: evolvable_characters init: ["ALLC", "ALLD"];
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "end_cycle" var: end_cycle init: 10000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "kin_on" var: kin_on init: true;
	parameter "payoff_mode" var: payoff_mode init: "donation";
	parameter "b" var: b init: 1.0;
	parameter "c" var: c among: [0.3, 0.5];
	parameter "pair_cooldown" var: pair_cooldown init: 0;
	parameter "family_size" var: family_size init: 10;
	parameter "family_r" var: family_r init: 0.5;
	parameter "kin_strategy_correlation" var: kin_strategy_correlation init: 1.0;
	parameter "kin_matching_mode" var: kin_matching_mode init: "strategy";
	parameter "kin_matching_prob" var: kin_matching_prob among: [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9];
	parameter "fitness_mode" var: fitness_mode init: "own";
}

experiment PM5_P4_family type: batch repeat: 10 keep_seed: true until: cycle > end_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "PM5_P4_family";
	parameter "prediction" var: prediction init: "P4";
	parameter "log_games" var: log_games init: false;
	parameter "compat_core" var: compat_core init: true;
	parameter "network_cleanup" var: network_cleanup init: true;
	parameter "compat_export" var: compat_export init: true;
	parameter "timeseries_export" var: timeseries_export init: true;
	parameter "compat_mix" var: compat_mix init: "allc_alld";
	parameter "compat_N" var: compat_N init: 200;
	parameter "well_mixed" var: well_mixed init: true;
	parameter "evolution_on" var: evolution_on init: true;
	parameter "evolvable_characters" var: evolvable_characters init: ["ALLC", "ALLD"];
	parameter "mutation_rate" var: mutation_rate init: 0.01;
	parameter "end_cycle" var: end_cycle init: 10000;
	parameter "vision_radius" var: vision_radius init: 30;
	parameter "player_speed" var: player_speed init: 0.1;
	parameter "partner_window" var: partner_window init: 1000000000;
	parameter "kin_on" var: kin_on init: true;
	parameter "payoff_mode" var: payoff_mode init: "donation";
	parameter "b" var: b init: 1.0;
	parameter "c" var: c among: [0.3, 0.5];
	parameter "pair_cooldown" var: pair_cooldown init: 0;
	parameter "family_size" var: family_size init: 10;
	parameter "family_r" var: family_r init: 0.5;
	parameter "kin_strategy_correlation" var: kin_strategy_correlation init: 1.0;
	parameter "kin_matching_mode" var: kin_matching_mode init: "family";
	parameter "kin_matching_prob" var: kin_matching_prob among: [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9];
	parameter "fitness_mode" var: fitness_mode among: ["own", "inclusive"];
}

// Test regresyjny nr 1: uruchom na tym commicie (baza) i po każdej zmianie; wiersze
// regression_fingerprint.csv muszą być identyczne. Populacja celowo włącza wszystkie mechanizmy JASSS.
experiment R0_regression type: batch repeat: 3 keep_seed: true until: cycle > regression_cycle {
	float seed <- 20261123.0;
	parameter "variant_name" var: variant_name init: "R0_regression";
	parameter "log_games" var: log_games init: false;
	parameter "regression_export" var: regression_export init: true;
	parameter "regression_cycle" var: regression_cycle init: 2000;
	parameter "unlimited_games" var: unlimited_games among: [false, true];
	parameter "nb_QLEARN" var: nb_QLEARN init: 6;
	parameter "nb_AQLEARN" var: nb_AQLEARN init: 6;
	parameter "nb_TFT" var: nb_TFT init: 2;
	parameter "nb_ALLC" var: nb_ALLC init: 2;
	parameter "nb_ALLD" var: nb_ALLD init: 2;
	parameter "nb_FTFT" var: nb_FTFT init: 2;
	parameter "nb_TF2T" var: nb_TF2T init: 2;
	parameter "nb_GRIM" var: nb_GRIM init: 2;
	parameter "nb_WSLS" var: nb_WSLS init: 2;
	parameter "movement_sensitivity" var: movement_sensitivity init: 2.0;
	parameter "env_influence_qlearn" var: env_influence_qlearn init: 0.5;
	parameter "social_sensitivity_aqlearn" var: social_sensitivity_aqlearn init: 1.5;
	parameter "social_learning_boost_aqlearn" var: social_learning_boost_aqlearn init: 2.0;
	parameter "broken_windows_sensitivity" var: broken_windows_sensitivity init: 0.4;
	parameter "character_strength_qlearn" var: character_strength_qlearn init: 0.6;
}

experiment test_disorder_decay type: test {
    test "disorder zanika geometrycznie z disorder_decay" {
        environment_cell c <- first(environment_cell);
        ask c { disorder <- 1.0; }
        loop times: 10 {
            ask c { do apply_decay(); }
        }
        float expected <- 1.0 * (disorder_decay ^ 10);
        assert abs(c.disorder - expected) < 0.001;
    }
}

experiment test_disorder_bump_asymmetry type: test {
    test "D-D podbija disorder mocniej niż D-C, C-C nie podbija wcale" {
        // disorder_bump_for jest tą samą funkcją, której używa game.init
        assert world.disorder_bump_for("D", "D") = disorder_bump_dd;
        assert world.disorder_bump_for("D", "C") = disorder_bump_d;
        assert world.disorder_bump_for("C", "D") = disorder_bump_d;
        assert world.disorder_bump_for("C", "C") = 0.0;
        assert world.disorder_bump_for("D", "D") > world.disorder_bump_for("D", "C");
    }
}

experiment test_broken_windows_affects_classic type: test {
    test "ALLC defektuje częściej przy wysokim disorder niż przy zerowym" {
        broken_windows_sensitivity <- 0.5;
        create player with: [character::"ALLC"] number: 1;
        player p <- first(player);
        environment_cell here <- environment_cell(p.location);

        ask here { disorder <- 0.0; }
        int d_count_low <- 0;
        loop times: 1000 { if p.strategy(p) = "D" { d_count_low <- d_count_low + 1; } }

        ask here { disorder <- 1.0; }
        int d_count_high <- 0;
        loop times: 1000 { if p.strategy(p) = "D" { d_count_high <- d_count_high + 1; } }

        assert d_count_low = 0; // ALLC bez disorder nigdy nie defektuje
        assert d_count_high > 400; // przy disorder=1.0, sensitivity=0.5 -> ~50% D
    }
}

experiment test_reputation_state_dimension type: test {
    test "get_state zwraca RISKY dopiero po przekroczeniu progu" {
        generalization_threshold <- 3;
        create player number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }
        environment_cell here <- environment_cell(p.location);

        assert (p.get_state(opp) contains "SAFE");

        ask p { do register_betrayal(here); } // 1
        assert (p.get_state(opp) contains "SAFE");

        ask p { do register_betrayal(here); } // 2
        assert (p.get_state(opp) contains "SAFE");

        ask p { do register_betrayal(here); } // 3 = próg
        assert (p.get_state(opp) contains "RISKY");
    }
}

experiment test_anchor_decay type: test {
    test "effective_anchor_strength maleje wykładniczo z liczbą interakcji" {
        broken_windows_sensitivity <- 0.0; // wyłącz erozję środowiskową na czas testu
        anchor_decay_rate <- 0.15;
        create player with: [character::"QLEARN", character_strength::0.8] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }

        float s0 <- p.effective_anchor_strength(opp); // n=0
        assert abs(s0 - 0.8) < 0.001; // exp(0) = 1, brak erozji -> pełna siła

        loop times: 5 { p.lists_per_other[opp] <+ "C"; } // symuluj 5 interakcji
        float s5 <- p.effective_anchor_strength(opp);
        float expected <- 0.8 * exp(-0.15 * 5);
        assert abs(s5 - expected) < 0.001;
        assert s5 < s0; // musi maleć
    }
}

experiment test_anchor_erosion_by_disorder type: test {
    test "wysoki disorder obniża effective_anchor_strength do zera" {
        anchor_decay_rate <- 0.0;
        create player with: [character::"QLEARN", character_strength::0.8] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }
        environment_cell here <- environment_cell(p.location);

        broken_windows_sensitivity <- 2.0; // celowo mocne, by wymusić erozję do 0
        ask here { disorder <- 1.0; }

        float s <- p.effective_anchor_strength(opp);
        assert s = 0.0; // erosion = 1 - 2.0*1.0 = -1 -> max(0, ...) = 0 -> wynik 0
    }
}

experiment test_pending_action_sync type: test {
    test "pending_action zgadza się z faktycznie zagranym ruchem mimo override kotwicy" {
        anchor_decay_rate <- 0.0;
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"QLEARN", base_character::"ALLD", character_strength::1.0, epsilon::0.0] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }

        string played <- p.QLEARN(opp);
        assert played = "D";
        assert p.pending_action[opp] = played;
    }
}

experiment test_pending_action_sync_broken_windows type: test {
    test "pending_action zgadza się z ruchem po override rozbitej szyby" {
        create player with: [character::"QLEARN", character_strength::0.0, epsilon::0.0, initial_cooperation_bias::1.0] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }
        environment_cell here <- environment_cell(p.location);

        broken_windows_sensitivity <- 1.0;
        ask here { disorder <- 1.0; }

        bool found_mismatch <- false;
        loop times: 200 {
            string played <- p.strategy(opp);
            if p.pending_action[opp] != played {
                found_mismatch <- true;
                break;
            }
        }
        assert not found_mismatch;
    }
}

experiment test_anchor_not_applied_to_classic type: test {
    test "character_strength pozostaje 0.0 dla agentów klasycznych mimo globalnego parametru" {
        character_strength_qlearn <- 0.9;
        create player with: [character::"TFT"] number: 1 returns: classic;
        create player with: [character::"QLEARN"] number: 1 returns: learners;
        // ta sama akcja, którą wywołuje global.init
        ask classic { do apply_character_params(); }
        ask learners { do apply_character_params(); }
        assert first(classic).character_strength = 0.0;
        assert first(learners).character_strength = 0.9; // kontrola: parametr faktycznie trafia do QLEARN
    }
}

experiment test_disorder_persists_not_just_noise type: test {
    test "powtarzana defekcja w jednym miejscu utrzymuje disorder powyżej poziomu bazowego" {
        environment_cell hot <- environment_cell(0);
        environment_cell cold <- environment_cell(49); // odległa komórka, bez żadnej defekcji
        ask hot { disorder <- 0.0; }
        ask cold { disorder <- 0.0; }

        // symuluj 20 cykli: co 5 cykli nowa defekcja w "hot", nic w "cold"
        loop times: 20 {
            ask hot { disorder <- disorder + disorder_bump_dd; }
            ask hot { do apply_decay(); }
            ask cold { do apply_decay(); }
        }

        assert hot.disorder > cold.disorder;
        assert hot.disorder > 0.3; // nie zdążyło zaniknąć do szumu bliskiego zeru
    }
}

experiment test_reputation_creates_self_fulfilling_bias type: test {
    test "RISKY zmienia zachowanie mimo dobrej historii z akurat tym przeciwnikiem" {
        generalization_threshold <- 3;
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"QLEARN", epsilon::0.0, character_strength::0.0, env_influence::0.0] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }
        environment_cell here <- environment_cell(p.location);

        loop times: 10 {
            p.lists_per_other[opp] <+ "C";
            p.my_moves_per_other[opp] <+ "C";
        }

        // z tym przeciwnikiem w stanie C|C opłaca się kooperować,
        // ale w "ryzykownym" miejscu agent nauczył się (na innych) defektować
        ask p {
            q_c_per_other[opp]["C|C|SAFE"] <- 5.0;
            q_d_per_other[opp]["C|C|SAFE"] <- 1.0;
            q_c_per_other[opp]["C|C|RISKY"] <- 0.0;
            q_d_per_other[opp]["C|C|RISKY"] <- 3.0;
        }

        assert p.get_state(opp) = "C|C|SAFE";
        assert p.QLEARN(opp) = "C";

        ask p { do register_betrayal(here); }
        ask p { do register_betrayal(here); }
        ask p { do register_betrayal(here); }

        assert p.get_state(opp) = "C|C|RISKY";
        assert p.QLEARN(opp) = "D"; // ta sama historia z opp, inna decyzja - przez reputację miejsca
    }
}

experiment test_new_state_uses_cooperation_bias type: test {
    test "stan odkryty w update_q dostaje prior initial_cooperation_bias, a nie 0/0" {
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"QLEARN", epsilon::0.0, character_strength::0.0, initial_cooperation_bias::0.8] number: 2;
        player p <- player[0];
        player opp <- player[1];
        ask p { do setup_lists(); }

        string played <- p.QLEARN(opp); // stan START
        p.lists_per_other[opp] <+ "C";
        p.my_moves_per_other[opp] <+ played;
        ask p { do update_q(opp, payoff_R); }

        string next_s <- p.get_state(opp);
        assert abs(p.q_c_per_other[opp][next_s] - 0.8) < 0.001;
        assert abs(p.q_d_per_other[opp][next_s] - 0.2) < 0.001;
    }

    test "remis Q_D = Q_C rozstrzygany losowo, a nie zawsze na D" {
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"QLEARN", epsilon::0.0, character_strength::0.0, initial_cooperation_bias::0.5] number: 2 returns: pair;
        player p <- pair[0];
        player opp <- pair[1];
        ask p { do setup_lists(); }

        int c_count <- 0;
        loop times: 1000 { if p.QLEARN(opp) = "C" { c_count <- c_count + 1; } }
        assert c_count > 400 and c_count < 600;
    }
}

experiment test_anchor_shifts_early_behavior type: test {
    test "silna kotwica ALLC zwiększa kooperację względem braku kotwicy, przy identycznym Q-learningu w tle" {
        anchor_decay_rate <- 0.15;
        broken_windows_sensitivity <- 0.0;

        create player with: [character::"QLEARN", base_character::"ALLC", character_strength::0.9,
                       epsilon::0.0, initial_cooperation_bias::0.1] number: 1 returns: with_anchor;
        create player with: [character::"QLEARN", base_character::"ALLC", character_strength::0.0,
                       epsilon::0.0, initial_cooperation_bias::0.1] number: 1 returns: without_anchor;
        create player number: 1 returns: opps;

        player pa <- first(with_anchor);
        player pb <- first(without_anchor);
        player opp <- first(opps);
        ask pa { do setup_lists(); }
        ask pb { do setup_lists(); }

        int c_count_a <- 0;
        int c_count_b <- 0;
        loop times: 100 {
            if pa.QLEARN(opp) = "C" { c_count_a <- c_count_a + 1; }
            if pb.QLEARN(opp) = "C" { c_count_b <- c_count_b + 1; }
        }

        assert c_count_a > c_count_b;
    }
}

experiment test_payoff_validation type: test {
    test "walidacja macierzy zależy od game_type" {
        game_type <- "PD";
        payoff_T <- 9.0; payoff_R <- 5.0; payoff_P <- 1.0; payoff_S <- 0.0;
        assert world.payoffs_valid();
        assert world.payoffs_integer();

        game_type <- "weak_PD";
        assert not world.payoffs_valid();   // P > S - to nie jest słaby PD
        payoff_T <- 1.6; payoff_R <- 1.0; payoff_P <- 0.0; payoff_S <- 0.0;
        assert world.payoffs_valid();
        assert not world.payoffs_integer();

        game_type <- "snowdrift";
        assert not world.payoffs_valid();
        payoff_T <- 4.0; payoff_R <- 3.0; payoff_S <- 2.0; payoff_P <- 0.0;
        assert world.payoffs_valid();

        game_type <- "PD";
        assert not world.payoffs_valid();   // snowdrift nie przechodzi jako PD
    }
}

experiment test_classic_start_switch type: test {
    test "classic_start_cooperate: TFT/TF2T/WSLS zaczynają od C; wyłączony - losowo" {
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"TFT"] number: 1 returns: tft;
        create player with: [character::"TF2T"] number: 1 returns: tf2t;
        create player with: [character::"WSLS"] number: 1 returns: wsls;
        create player with: [character::"ALLC"] number: 1 returns: opps;
        player opp <- first(opps);
        ask player { do setup_lists(); }

        classic_start_cooperate <- true;
        int d_on <- 0;
        loop times: 100 {
            if first(tft).strategy(opp) = "D" { d_on <- d_on + 1; }
            if first(tf2t).strategy(opp) = "D" { d_on <- d_on + 1; }
            if first(wsls).strategy(opp) = "D" { d_on <- d_on + 1; }
        }
        assert d_on = 0;

        classic_start_cooperate <- false;
        int d_off <- 0;
        loop times: 100 {
            if first(tft).strategy(opp) = "D" { d_off <- d_off + 1; }
            if first(tf2t).strategy(opp) = "D" { d_off <- d_off + 1; }
            if first(wsls).strategy(opp) = "D" { d_off <- d_off + 1; }
        }
        assert d_off > 100 and d_off < 200;   // ~150 z 300
    }
}

experiment test_lazy_partner_init type: test {
    test "mapy per przeciwnik powstają przy pierwszej grze, bez setup_lists" {
        log_games <- false;
        unlimited_games <- true;
        create player with: [character::"TFT"] number: 2 returns: pair;
        player a <- pair[0];
        player b <- pair[1];
        assert not ((a.lists_per_other contains_key b));
        create game with: [p1::a, p2::b, pair_key::"t"] number: 1;
        assert length(a.lists_per_other[b]) = 1;
        assert length(b.lists_per_other[a]) = 1;
        assert a.known_others = [b];
    }
}

experiment test_forget_clears_all_maps type: test {
    test "zapomnienie usuwa partnera ze wszystkich map per przeciwnik (jednostronnie)" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        dunbar_limit <- 0;
        create player with: [character::"QLEARN"] number: 2 returns: pair;
        player a <- pair[0];
        player b <- pair[1];
        ask a { do setup_lists(); }
        create game with: [p1::a, p2::b, pair_key::"t"] number: 1;

        assert (a.lists_per_other contains_key b);
        assert (a.my_moves_per_other contains_key b);
        assert (a.q_c_per_other contains_key b);
        assert (a.q_d_per_other contains_key b);
        assert (a.pending_state contains_key b);
        assert (a.pending_action contains_key b);
        assert (a.social_feedback contains_key b);
        assert b in a.known_others;

        ask a { do forget_partner(pair[1]); }

        assert not ((a.lists_per_other contains_key b));
        assert not ((a.my_moves_per_other contains_key b));
        assert not ((a.q_c_per_other contains_key b));
        assert not ((a.q_d_per_other contains_key b));
        assert not ((a.pending_state contains_key b));
        assert not ((a.pending_action contains_key b));
        assert not ((a.social_feedback contains_key b));
        assert not (b in a.known_others);
        assert a.nb_forgotten = 1;

        assert (b.lists_per_other contains_key a);   // b nadal pamięta a
        assert a in b.known_others;
    }
}

experiment test_lru_keeps_most_recent type: test {
    test "LRU zapomina najdawniej widzianego, nigdy ostatniego" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        dunbar_limit <- 2;
        create player with: [character::"ALLC"] number: 4 returns: ps;
        player a <- ps[0];
        player b <- ps[1];
        player c <- ps[2];
        player d <- ps[3];

        create game with: [p1::a, p2::b, pair_key::"ab1"] number: 1;
        create game with: [p1::a, p2::c, pair_key::"ac1"] number: 1;
        assert a.known_others = [b, c];

        create game with: [p1::a, p2::b, pair_key::"ab2"] number: 1;   // b odświeżony
        assert a.known_others = [c, b];

        create game with: [p1::a, p2::d, pair_key::"ad1"] number: 1;   // wypada c, nie b
        assert a.known_others = [b, d];
        assert not ((a.lists_per_other contains_key c));
        assert (a.lists_per_other contains_key b);
        assert length(a.lists_per_other[b]) = 2;   // historia z b zachowana

        // partner bieżącej gry nigdy nie wypada, nawet przy limicie 1
        dunbar_limit <- 1;
        create game with: [p1::a, p2::c, pair_key::"ac2"] number: 1;
        assert a.known_others = [c];
    }
}

experiment test_anchor_full_after_forget type: test {
    test "po zapomnieniu kotwica wraca do pełnej siły" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        anchor_decay_rate <- 0.15;
        create player with: [character::"QLEARN", character_strength::0.8] number: 2 returns: pair;
        player a <- pair[0];
        player b <- pair[1];
        loop i from: 1 to: 5 {
            create game with: [p1::a, p2::b, pair_key::"ab" + i] number: 1;
        }
        assert a.effective_anchor_strength(b) < 0.8;

        ask a { do forget_partner(pair[1]); }
        ask a { do ensure_partner(pair[1]); }   // ponowne spotkanie
        assert abs(a.effective_anchor_strength(b) - 0.8) < 0.001;
    }
}

experiment test_pending_action_sync_with_dunbar type: test {
    test "pending_action zgodne z zagranym ruchem przy włączonym limicie i rozbitej szybie" {
        log_games <- false;
        unlimited_games <- true;
        dunbar_limit <- 1;
        broken_windows_sensitivity <- 1.0;
        create player with: [character::"QLEARN", epsilon::0.0, initial_cooperation_bias::1.0] number: 1 returns: learners;
        create player with: [character::"ALLC"] number: 2 returns: opps;
        player a <- first(learners);
        ask environment_cell { disorder <- 0.5; }

        bool mismatch <- false;
        loop i from: 1 to: 50 {
            player opp <- opps[i mod 2];
            create game with: [p1::a, p2::opp, pair_key::"g" + i] number: 1;
            if a.pending_action[opp] != last(a.my_moves_per_other[opp]) { mismatch <- true; }
            if length(a.known_others) != 1 { mismatch <- true; }
        }
        assert not mismatch;
        assert a.nb_forgotten = 49;   // zmiana partnera co grę przy limicie 1
    }
}

experiment test_disorder_clamp type: test {
    test "disorder_clamp trzyma disorder w [0, 1]; wyłączony - bez limitu" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"ALLD"] number: 2 returns: pair;
        player a <- pair[0];
        player b <- pair[1];
        environment_cell cell_a <- environment_cell(a.location);

        disorder_clamp <- true;
        loop i from: 1 to: 20 { create game with: [p1::a, p2::b, pair_key::"c" + i] number: 1; }
        assert cell_a.disorder <= 1.0;
        assert cell_a.disorder = 1.0;   // 20 x 0.15 przekracza 1, więc dochodzi do sufitu

        disorder_clamp <- false;
        loop i from: 1 to: 20 { create game with: [p1::a, p2::b, pair_key::"u" + i] number: 1; }
        assert cell_a.disorder > 1.0;
    }
}

experiment test_exploitation_counter type: test {
    test "nb_exploitations liczy tylko gry C-D" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"ALLC"] number: 1 returns: cs;
        create player with: [character::"ALLD"] number: 2 returns: ds;
        create game with: [p1::first(cs), p2::ds[0], pair_key::"cd"] number: 1;
        assert nb_exploitations = 1;
        create game with: [p1::ds[0], p2::ds[1], pair_key::"dd"] number: 1;
        assert nb_exploitations = 1;
        assert abs(world.exploitation_rate() - 0.5) < 0.001;
    }
}

experiment test_fermi_rule type: test {
    test "Fermi: π_model >> π_self prawie zawsze imitacja; równe π - ok. 50%" {
        fermi_k <- 0.5;
        mutation_rate <- 0.0;
        create player with: [character::"ALLC", window_payoff::0.0, window_games::10] number: 1 returns: me;
        create player with: [character::"ALLD", window_payoff::90.0, window_games::10] number: 1 returns: rich;
        create player with: [character::"TFT", window_payoff::0.0, window_games::10] number: 1 returns: equal;
        player p <- first(me);

        int adopt_rich <- 0;
        int adopt_equal <- 0;
        loop times: 1000 {
            if p.evolution_choice(first(rich)) = "ALLD" { adopt_rich <- adopt_rich + 1; }
            if p.evolution_choice(first(equal)) = "TFT" { adopt_equal <- adopt_equal + 1; }
        }
        assert adopt_rich > 990;
        assert adopt_equal > 430 and adopt_equal < 570;
        assert abs(world.fermi_probability(3.0, 3.0) - 0.5) < 0.001;
    }

    test "brak imitacji, gdy π nieokreślone albo model spoza evolvable_characters" {
        mutation_rate <- 0.0;
        create player with: [character::"ALLC", window_payoff::0.0, window_games::0] number: 1 returns: idle;
        create player with: [character::"ALLD", window_payoff::90.0, window_games::10] number: 1 returns: rich;
        create player with: [character::"QLEARN", window_payoff::90.0, window_games::10] number: 1 returns: learner;
        create player with: [character::"ALLC", window_payoff::0.0, window_games::10] number: 1 returns: me;
        int bad <- 0;   // GAMA 2025 nie raportuje assert wewnątrz pętli - liczymy i sprawdzamy raz
        loop times: 200 {
            if first(idle).evolution_choice(first(rich)) != "ALLC" { bad <- bad + 1; }
            if first(me).evolution_choice(first(learner)) != "ALLC" { bad <- bad + 1; }
        }
        assert bad = 0;
    }
}

experiment test_mutation_only_evolvable type: test {
    test "mutacja zwraca tylko charaktery z evolvable_characters" {
        mutation_rate <- 1.0;
        evolvable_characters <- ["ALLC", "ALLD"];
        create player with: [character::"ALLC"] number: 1 returns: me;
        bool outside <- false;
        loop times: 500 {
            if !(first(me).evolution_choice(nil) in ["ALLC", "ALLD"]) { outside <- true; }
        }
        assert not outside;
    }
}

experiment test_grim_since_takeover type: test {
    test "GRIM po przejęciu charakteru liczy zdrady tylko od przejęcia; pamięć partnera zostaje" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        create player with: [character::"TFT"] number: 1 returns: me;
        create player with: [character::"ALLD"] number: 1 returns: opps;
        player p <- first(me);
        player opp <- first(opps);
        create game with: [p1::p, p2::opp, pair_key::"g1"] number: 1;   // opp zdradził
        assert p.lists_per_other[opp] contains "D";

        ask p { do change_character("GRIM"); }
        assert p.character = "GRIM";
        assert length(p.lists_per_other[opp]) = 1;   // historia zachowana
        assert p.GRIM(opp) = "C";                     // stara zdrada nie liczy się

        create game with: [p1::p, p2::opp, pair_key::"g2"] number: 1;   // nowa zdrada po przejęciu
        assert p.GRIM(opp) = "D";
    }
}

experiment test_evolution_step type: test {
    test "krok ewolucji: synchroniczny, zeruje okna, nie rusza QLEARN" {
        evolution_on <- true;
        well_mixed <- true;
        fermi_k <- 0.01;
        mutation_rate <- 0.0;
        create player with: [character::"ALLC", window_payoff::0.0, window_games::10] number: 5;
        create player with: [character::"ALLD", window_payoff::90.0, window_games::10] number: 5;
        create player with: [character::"QLEARN", window_payoff::0.0, window_games::10] number: 1 returns: learners;

        ask world { do evolution_step(); }

        assert first(learners).character = "QLEARN";
        assert empty(player where (each.window_games != 0));
        assert length(player where (each.character = "ALLD")) >= 5;
    }
}

experiment test_update_rules type: test {
    test "G1 imitate_best: najlepszy sąsiad przejmowany; sync i async dają pełne przejęcie" {
        evolution_on <- true;
        well_mixed <- true;
        mutation_rate <- 0.0;
        update_rule <- "imitate_best";
        create player with: [character::"ALLC", window_payoff::30.0, window_games::10] number: 1 returns: me;
        create player with: [character::"TFT", window_payoff::40.0, window_games::10] number: 1;
        create player with: [character::"ALLD", window_payoff::50.0, window_games::10] number: 1;
        create player with: [character::"QLEARN", window_payoff::90.0, window_games::10] number: 1;
        int bad <- 0;
        loop i from: 1 to: 50 {
            if first(me).update_choice() != "ALLD" { bad <- bad + 1; }
        }
        assert bad = 0;
        update_timing <- "async";
        ask world { do evolution_step(); }
        assert length(player where (each.character = "ALLD")) = 3;
        assert empty(player where (each.window_games != 0));
    }
}

experiment test_well_mixed_pairing type: test {
    test "well_mixed: gra z agentem daleko poza zasięgiem widzenia" {
        well_mixed <- true;
        unlimited_games <- true;
        log_games <- false;
        vision_radius <- 1;
        create player with: [character::"ALLC", location::{0, 0}] number: 1 returns: a;
        create player with: [character::"ALLC", location::{world.shape.width, world.shape.height}] number: 1 returns: b;
        ask first(a) { do try_play(); }
        assert first(a).nb_games = 1;
    }
}

experiment test_pending_action_sync_all_modules type: test {
    test "pending_action zgodne z ruchem przy włączonych modułach 1-2 i rozbitej szybie" {
        log_games <- false;
        unlimited_games <- true;
        dunbar_limit <- 2;
        evolution_on <- true;
        mutation_rate <- 0.3;
        well_mixed <- true;
        broken_windows_sensitivity <- 1.0;
        create player with: [character::"QLEARN", epsilon::0.0, initial_cooperation_bias::1.0] number: 1 returns: learners;
        create player with: [character::"ALLC"] number: 3 returns: opps;
        player a <- first(learners);
        ask environment_cell { disorder <- 0.5; }

        bool mismatch <- false;
        loop i from: 1 to: 60 {
            player opp <- opps[i mod 3];
            create game with: [p1::a, p2::opp, pair_key::"g" + i] number: 1;
            if a.pending_action[opp] != last(a.my_moves_per_other[opp]) { mismatch <- true; }
            if i mod 10 = 0 { ask world { do evolution_step(); } }
        }
        assert not mismatch;
        assert a.character = "QLEARN";
    }
}

experiment test_compat_core_disables_noncore type: test {
    test "compat_core wyłącza wszystkie mechanizmy spoza rdzenia i tworzy tylko strategie klasyczne" {
        // najpierw włącz wszystko, co nie należy do rdzenia
        nb_QLEARN <- 5; nb_AQLEARN <- 5;
        movement_sensitivity <- 2.0; env_influence_qlearn <- 0.5;
        social_sensitivity_aqlearn <- 1.5; social_learning_boost_aqlearn <- 2.0;
        broken_windows_sensitivity <- 0.4; character_strength_qlearn <- 0.6;
        unlimited_games <- false;
        assert length(world.core_violations()) = 7;

        compat_N <- 200;
        compat_mix <- "equal";
        ask world { do apply_compat_core(); }
        assert empty(world.core_violations());
        assert nb_TFT + nb_ALLC + nb_ALLD + nb_FTFT + nb_TF2T + nb_GRIM + nb_WSLS = 200;
        assert classic_start_cooperate;

        compat_mix <- "tft_alld";
        ask world { do apply_compat_core(); }
        assert nb_ALLD = 40 and nb_TFT = 160;
        assert nb_ALLC + nb_FTFT + nb_TF2T + nb_GRIM + nb_WSLS = 0;
    }
}

experiment test_payoff_presets type: test {
    test "presety macierzy wypłat przechodzą walidację swojego typu gry" {
        int bad <- 0;   // GAMA 2025 nie raportuje assert wewnątrz pętli
        loop pr over: ["PD_classic", "weak_PD", "snowdrift"] {
            payoff_preset <- pr;
            ask world { do apply_payoff_preset(); }
            if !world.payoffs_valid() { bad <- bad + 1; }
        }
        assert bad = 0;
    }
}

experiment test_network_variants type: test {
    test "fragmented nie rozcina sieci i nie usuwa węzłów; connected dodaje skróty" {
        network_variant <- "baseline";
        ask world { do setup_network(); }
        int comps0 <- length(connected_components_of(path_network));
        int nodes0 <- length(path_network.vertices);
        int edges0 <- length(path_segment);

        network_variant <- "fragmented";
        edge_removal_fraction <- 0.2;
        ask world { do setup_network(); }
        assert length(connected_components_of(path_network)) <= comps0;
        assert length(path_network.vertices) = nodes0;
        assert length(path_segment) < edges0;

        network_variant <- "connected";
        shortcut_count <- 10;
        ask world { do setup_network(); }
        assert length(path_segment) > edges0;
        assert length(connected_components_of(path_network)) <= comps0;
    }

    test "ten sam seed daje tę samą sieć" {
        network_variant <- "fragmented";
        seed <- 7.0;
        ask world { do setup_network(); }
        float len1 <- sum(path_segment collect each.shape.perimeter);
        int n1 <- length(path_segment);
        seed <- 7.0;
        ask world { do setup_network(); }
        assert length(path_segment) = n1;
        assert abs(sum(path_segment collect each.shape.perimeter) - len1) < 0.001;
    }
}

experiment test_encounter_metric type: test {
    test "spotkania powtórne: pamiętany vs spotkany kiedykolwiek (po zapomnieniu)" {
        log_games <- false;
        unlimited_games <- true;
        broken_windows_sensitivity <- 0.0;
        dunbar_limit <- 1;
        create player with: [character::"ALLC"] number: 3 returns: ps;
        player a <- ps[0];
        create game with: [p1::a, p2::ps[1], pair_key::"g1"] number: 1;   // nowy
        create game with: [p1::a, p2::ps[1], pair_key::"g2"] number: 1;   // pamiętany i znany
        create game with: [p1::a, p2::ps[2], pair_key::"g3"] number: 1;   // nowy -> ps[1] zapomniany
        create game with: [p1::a, p2::ps[1], pair_key::"g4"] number: 1;   // niepamiętany, ale znany
        assert a.enc_games = 4;
        assert a.enc_rep_rem = 1;
        assert a.enc_rep_ever = 2;
        assert length(a.enc_partners) = 2;
        assert a.met_count[ps[1]] = 3;
    }
}

experiment test_hooks_preserve_behaviour type: test {
    test "compute_pi i init_beliefs_for działają jak poprzedni kod" {
        create player with: [character::"ALLC", window_payoff::12.0, window_games::4] number: 1 returns: me;
        create player with: [character::"ALLD"] number: 1 returns: other;
        assert first(me).compute_pi() = 3.0;
        assert first(other).compute_pi() = 0.0;
        ask first(me) { do init_beliefs_for(first(other)); }
        assert first(me).lists_per_other[first(other)] = [];
        assert empty(first(me).q_c_per_other[first(other)]);
    }
}

experiment test_module3_config type: test {
    test "gra dawcy: poprawna macierz i odrzucenie b <= c; kin_on bez ewolucji zablokowane" {
        unlimited_games <- true;
        evolution_on <- true;
        payoff_mode <- "donation";
        b <- 1.0; c <- 1.0;
        assert world.kin_config_error() != "";
        b <- 1.0; c <- 0.0;
        assert world.kin_config_error() != "";
        b <- 2.0; c <- 0.5;
        assert world.kin_config_error() = "";
        kin_on <- true;
        evolution_on <- false;
        assert world.kin_config_error() contains "evolution_on";
    }

    test "r̂ z sum: znane wartości" {
        list<float> s <- [0.0, 0.0, 0.0, 0.0, 0.0];
        ask world {
            do add_pair(s, 1.0, 1.0); do add_pair(s, 1.0, 0.0); do add_pair(s, 0.0, 0.0); do add_pair(s, 0.0, 0.0);
        }
        assert abs(world.r_hat(s) - 0.5) < 0.000001;
        assert world.r_hat([0.0, 0.0, 0.0, 0.0, 0.0]) = -999.0;
    }

    test "r̂ w blokach: zmiana składu nie zawyża r̂" {
        list<float> s <- [0.0, 0.0, 0.0, 0.0, 0.0];
        list<float> blk <- [0.0, 0.0, 0.0, 0.0, 0.0];
        list<float> fe <- [0.0, 0.0];
        ask world {
            // blok A: same C
            do add_pair(s, 1.0, 1.0); do add_pair(s, 1.0, 1.0);
            do add_pair(blk, 1.0, 1.0); do add_pair(blk, 1.0, 1.0);
            do close_block(blk, fe);
            // blok B: same D
            do add_pair(s, 0.0, 0.0); do add_pair(s, 0.0, 0.0);
            do add_pair(blk, 0.0, 0.0); do add_pair(blk, 0.0, 0.0);
            do close_block(blk, fe);
        }
        assert world.r_hat_within(blk, fe) = -999.0;
        ask world {
            // blok C: nachylenie 0,5
            do add_pair(s, 1.0, 1.0); do add_pair(s, 1.0, 0.0); do add_pair(s, 0.0, 0.0); do add_pair(s, 0.0, 0.0);
            do add_pair(blk, 1.0, 1.0); do add_pair(blk, 1.0, 0.0); do add_pair(blk, 0.0, 0.0); do add_pair(blk, 0.0, 0.0);
        }
        assert abs(world.r_hat(s) - 0.75) < 0.000001;
        assert abs(world.r_hat_within(blk, fe) - 0.5) < 0.000001;
    }
}

experiment test_module3_families type: test {
    test "family_id stałe przy zmianie charakteru; dobór krewnych alfa = 1 i 0; r̂ ≈ alfa" {
        log_games <- false;
        unlimited_games <- true;
        evolution_on <- true;
        well_mixed <- true;
        kin_on <- true;
        family_size <- 10;
        kin_strategy_correlation <- 1.0;
        pair_cooldown <- 0;
        payoff_mode <- "donation";
        b <- 1.0; c <- 0.3;
        payoff_T <- 1.0; payoff_R <- 0.7; payoff_P <- 0.0; payoff_S <- -0.3;
        create player with: [character::"ALLC"] number: 100;
        create player with: [character::"ALLD"] number: 100;
        ask world { do setup_families(); }
        player p <- first(player);
        int fid <- p.family_id;
        ask p { do change_character(p.character = "ALLC" ? "ALLD" : "ALLC"); }
        assert p.family_id = fid;

        kin_matching_prob <- 1.0;
        loop times: 100 { ask player { do try_play(); } }
        assert kin_games_kin / kin_games_total > 0.99;

        // α = 0.6: r̂ ≈ 0.6 (rodziny jednorodne, bez blokady rewanżu)
        kin_all <- [0.0, 0.0, 0.0, 0.0, 0.0];
        kin_games_total <- 0; kin_games_kin <- 0;
        ask p { do change_character(p.character = "ALLC" ? "ALLD" : "ALLC"); }   // przywróć strategię rodziny
        kin_matching_prob <- 0.6;
        loop times: 200 { ask player { do try_play(); } }
        assert abs(world.r_hat(kin_all) - 0.6) < 0.05;

        // kontrola P4: dobór wg strategii, α = 0.7 -> r̂ ≈ 0.7
        kin_matching_mode <- "strategy";
        kin_all <- [0.0, 0.0, 0.0, 0.0, 0.0];
        kin_matching_prob <- 0.7;
        loop times: 200 { ask player { do try_play(); } }
        assert abs(world.r_hat(kin_all) - 0.7) < 0.05;
        kin_matching_mode <- "family";

        kin_matching_prob <- 0.0;
        kin_games_total <- 0; kin_games_kin <- 0;
        loop times: 200 { ask player { do try_play(); } }
        assert abs(kin_games_kin / kin_games_total - 9 / 199) < 0.02;
    }

    test "inclusive przy family_r = 0 daje to samo co own" {
        family_r <- 0.0;
        int bad <- 0;   // GAMA 2025 nie raportuje assert wewnątrz pętli
        int checked <- 0;
        loop variant over: ["add", "strip"] {
            inclusive_variant <- variant;
            loop q over: player where (each.window_games > 0) {
                fitness_mode <- "own";
                float own <- q.compute_pi();
                fitness_mode <- "inclusive";
                if abs(q.compute_pi() - own) >= 0.000001 { bad <- bad + 1; }
                checked <- checked + 1;
            }
        }
        assert checked > 0;
        assert bad = 0;
    }
}
