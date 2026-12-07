// Zrzut poligonów izowist z pliku .graph depthmapX (mapa danych "Isovists") do CSV:
// iso,x,y (kolejne wierzchołki; pierwszy wiersz każdej izowisty = środek z centroidu kształtu)
#include "salalib/mgraph.h"
#include <cstdio>
int main(int argc, char **argv) {
    if (argc < 3) { std::fprintf(stderr, "uzycie: isovist_dump IN.graph OUT.csv\n"); return 2; }
    MetaGraph g;
    if (g.readFromFile(argv[1]) != MetaGraph::OK) { std::fprintf(stderr, "blad odczytu\n"); return 1; }
    FILE *f = std::fopen(argv[2], "w");
    std::fprintf(f, "iso,kind,x,y\n");
    for (auto &m : g.getDataMaps()) {
        if (m.getName() != "Isovists") continue;
        int i = 0;
        for (auto &kv : m.getAllShapes()) {
            const SalaShape &s = kv.second;
            std::fprintf(f, "%d,c,%.4f,%.4f\n", i, s.getCentroid().x, s.getCentroid().y);
            for (auto &p : s.m_points) std::fprintf(f, "%d,v,%.4f,%.4f\n", i, p.x, p.y);
            ++i;
        }
    }
    std::fclose(f);
    return 0;
}
