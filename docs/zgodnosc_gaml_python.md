# Zgodność kodu: models/SIPD.gaml i web/sipd.py (24.12.2026)

Wzorcem jest `web/sipd.py` (z niego pochodzą liczby w artykułach), plik się nie zmienił. Zmiany są w GAML i w eksporcie.

## Jak to sprawdzić
`python3 web/zgodnosc_gama.py GAMA_HOME KATALOG [przypadek ...]` (zmienne CYCLES, JVMS, LIMIT_S, PARK, TRACE).
Obie wersje dostają ten sam ciąg liczb losowych. Porównywane są: każda gra (cykl, kto z kim, ruchy, wyniki), położenia
i energia na końcu, liczba losowań i wszystkie kolumny compat_results.csv poza seedem.

## Znalezione różnice
| Różnica | Skutek | Poprawka (dawne zachowanie) |
|---|---|---|
| Moduł 5: GAMA uruchamiała `bank_keeper` po graczach, port przed nimi | wejścia i wyjścia przesunięte o ruch jednego cyklu | `bank_before_players` (false) |
| Wybite okna: GAMA wygaszała nieład w komórkach po graczach, port przed nimi | co dziesiąty cykl gracze widzieli nieład o jedno wygaszenie wyższy | `decay_before_players` (false) |
| Moduł 7: członkowie grupy dołączali do lidera zaraz po jego kroku, w porcie na końcu cyklu | inni gracze widzieli członka o krok wcześniej w nowym miejscu | `group_sync_cycle_end` (false) |
| Świat bez sieci: `wander` z GAMA zamiast reguły portu | inny ruch przy brzegu i inny rozkład skrętów | `port_wander` (false) |
| `vision_radius` typu int | promień ułamkowy był zaokrąglany (30 bez zmian; w CSV jest teraz „30.0”) | brak przełącznika |
| `bank_present_share` × N równe k + 0,5 | jedna osoba różnicy na starcie | zaokrąglanie do parzystej |
| Eksport: sieć syntetyczna jako odbicie lustrzane, świat przycięty do węzłów | inny rozkład węzłów startowych i podział na komórki | `boundary_file` (""), `web/gama_export.py` |
| Eksport: SHP bez pól słońca, cienia, hałasu, atraktorów i pr | moduły 4b i 9 w paczce ze strony liczyły na wartościach domyślnych | pola w DBF, `point_attr`, `shade_leaf` |

Rdzeń (dobrze wymieszana populacja, spacer po sieci, imitacja Fermiego, limit Dunbara, pokrewieństwo, warianty sieci)
był zgodny przed zmianami: stary i nowy GAML dają przy tym samym seedzie te same wyniki (4 ustawienia po 1500 cykli).

Wersje artykułu Cities (GAML d2d8576 = PD.gaml a7663d9, port v1.0-ceus 98a762f) sprawdzone tym samym testem: 6 ustawień
rdzenia, 1000 cykli, wszystkie gry identyczne. Kolejność gatunków w GAMA nie odpowiada kolejności w pliku: siatka i
`bank_keeper` działają po graczach. Nowy krok, który ma działać przed graczami, trzeba pisać jako refleks global.

## Czego test nie obejmuje
- Losowania są wspólne tylko w kopii testowej. Zwykłe przebiegi mają różne generatory, więc porównuje się je statystycznie.
- Remisy: agenci idący z jednego węzła są od siebie o wielokrotność kroku, więc odległość bywa równa promieniowi co do
  zaokrąglenia, a dwie strefy bywają równie daleko w sieci symetrycznej. Wtedy wynik zależy od ostatniej cyfry i kod może
  wybrać inaczej. Test używa promienia 10,37 m i sieci bez symetrii.
- Moduły 8 i R5 z niedomyślnymi mnożnikami, przebiegi wielodniowe (5d) nie były
  sprawdzane tym testem.
- Kilka symulacji naraz w jednej JVM (GAMA 2025.6.4) gubi argumenty akcji; uruchamiać z `-hpc 1`, kilka JVM obok siebie.
- Obejście parku (`bypass_on`) i wejścia z pliku nie są w tym skrypcie. Sprawdził je osobny test ustawień HW6 tą samą metodą
  (24.12.2026, parki Staszica, Południowy i Szczytnicki, do 9000 cykli): przebiegi identyczne.
