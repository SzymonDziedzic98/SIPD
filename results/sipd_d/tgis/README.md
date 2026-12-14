# SIPD-D: data and scripts for the Transactions in GIS manuscript

Manuscript: "Network centrality and repeat encounters: Agent-based simulation on OpenStreetMap park networks" (Dziedzic, Szarejko, Kamiński; submitted to Transactions in GIS).

This folder adds to the earlier SIPD-D deposit (`../README.md`, `../SIPD-D_results_v4.tar.gz`, `../networks/`). The model code is unchanged: this release is the SIPD release v1.1-ufug plus this folder. Python runs use the port `web/sipd.py`, and GAMA runs use `SIPD.gaml` with GAMA 2025.6.4.

## Archives

| File | Content |
|---|---|
| `SIPD-D_TGIS_scripts_results.tar.gz` | Analysis scripts and their outputs (CSV, MD, figures) for all sections and supplement tables of the manuscript. See the list below. |
| `SIPD-D_python_v5_10.tar.gz` | Python runs with ten replicates in every scenario (`v5_10/`): per-run and per-cell outputs, unit-of-analysis runs (`g2/`), episode checks, thirty replicates of Staszic Park (`staszica_30/`). |
| `SIPD-D_gama_v5_10.tar.gz` | GAMA runs with the same seed values (`sipd_d_v5_10/`, raw outputs per run) and the SIPD-D files rebuilt from them (`sipd_d_v5_10_pliki/`), analysed with the same scripts as the Python runs. |
| `SIPD-D_gama_tgis_v17.part*` | GAMA runs added for the manuscript (2,520 runs: Staszic Park seeds 11 to 30, unit-of-analysis runs in four areas, Morris screening). Split into parts below 95 MB; join with `cat SIPD-D_gama_tgis_v17.part* > SIPD-D_gama_tgis_v17.tar.gz`. |

## Scripts and outputs (`SIPD-D_TGIS_scripts_results.tar.gz`)

- `skrypty/`: `g1_autokorelacja.py` (Moran's I, Moran spectral randomisation null, spatial error model, local Moran; Section 4.3, Table 3, Supplement S6), `g1_lisa_by.py` (local Moran with 999 and 99,999 permutations, Benjamini–Hochberg and Benjamini–Yekutieli corrections; Supplement Table S6a, Figure 4), `g1_figura_lisa_2x3.py` (Figure 4), `g1c_brzeg_bramy.py` (controls for distance to the boundary and to entrances), table and supplement scripts.
- `g1_v5/`, `g1_lisa_by/`, `g1c_brzeg/`, `g4_v5/`, `g2_v5/`: outputs for the Python runs.
- `gama_v17/`: the same analyses on the GAMA maps (`analiza_g1_g4_gama.sh`, `analiza_g2_gama.sh`, `porownaj_g1_g4.py`, `staszica30_gama.py`, `morris_gama.py`; Supplement Tables S13, S17, S18), and `buduj_liste_v17.py`, which builds the run list.
- `g2_gama/`: unit-of-analysis runs in GAMA (Supplement S8, Table S13).
- `t2/`: replicate checks and Morris screening of five parameters in Python (SALib; Supplement S10, Table S17).
- `metody_M1_M4/` and `statystyka_wspolna.py`: equivalence tests (TOST) and Holm adjustment (Supplement S5).
- `lista.py`, `sipd_d_v5_10.json`, `sipd_d_tgis_v17.json`: headless GAMA runner and run lists.
- `uml_s11/`: PlantUML sources and figures of the ODD description (Supplement S11, Figures S3 to S8).
- `zenodo_dodatki_v1_v6/`: earlier additions (G1, G2, G4, T2, v5, v6), with their own README.

## Reproduction

Scripts read environment variables: `SIPD_WEB` (the `web/` folder of this repository), `PARKI` (the `networks/` folder), `NET_SRC=podzial`, `THROUGH_SHARE=0.25`, and `SIPD_DANE` (the data folder, e.g. `v5_10/` from the Python archive or `sipd_d_v5_10_pliki/` from the GAMA archive). Each script takes the output folder as its argument and uses fixed seeds. Python packages: networkx, numpy, scipy, libpysal 4.x, esda 2.10, spreg 1.9, SALib 1.5, scikit-learn, matplotlib. With numba installed, esda draws local Moran permutations differently, so counts with 999 permutations can differ by one cell.

Some scripts contain absolute paths from the authors' environment (`/mnt/project-files/...`); replace them with your own folders.

Licence: as for the repository. Path networks © OpenStreetMap contributors, ODbL.
