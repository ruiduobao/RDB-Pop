# RDB-Pop

> **English** | [中文版](README_zh.md)

**RDB-Pop: Reconstructing annual population distributions at 30 m and 100 m resolutions for China, 2000–2025.**

RDB-Pop is a dataset of annual population-distribution grids covering mainland China, Hong Kong, Macao and Taiwan from 2000 to 2025 (26 years), at 100 m resolution together with a 30 m downscaled version. Population totals are separated from the within-county spatial allocation: a unified statistical population panel (75,140 administrative-unit–year records) determines each county's annual total, while a stacking machine-learning model and a set of allocation steps distribute the population among the county's cells, with strict county-level conservation.

**Paper:** Cheng R., Xiao C., Hu Y. *RDB-Pop: Reconstructing annual population distributions at 30 m and 100 m resolutions for China, 2000–2025* (under review). The dataset itself is available on Zenodo (DOI to be assigned upon publication; see the Data availability section of the paper).

---

## Repository contents

```
RDB-Pop/
├── README.md                        # This file (English)
├── README_zh.md                     # 中文版说明
├── LICENSE                          # MIT license
├── requirements.txt                 # pip dependencies
├── environment.yml                  # conda environment
├── code/                            # V11 production pipeline (Python)
│   ├── v11_common.py                #   grid & raster file contracts (Albers grids, GTiff profile)
│   ├── v11_prepare_clcd_vrt.py      #   Stage 1: CLCD class-fraction VRT construction
│   ├── v11_build_clcd_fraction_stage5.py
│   ├── v11_build_zonal_features.py  #   38-feature zonal covariates (county/township)
│   ├── v11_build_township_zonal_features.py
│   ├── v11_train_v7_2.py            #   Stage 2: stacking ML model training
│   ├── v11_pixel_prediction.py      #   Stage 3: anchor-year pixel prediction (two-pass)
│   ├── v11_run_anchor_all.py
│   ├── v11_check_anchors.py
│   ├── v11_fix_pre_low_density.py   #   Stage 4: anchor unit fix (person/km2 -> person/pixel)
│   ├── v11_fix_sansha_anchors.py
│   ├── v11_stage56.py               #   Stage 5: 100 m full-chain (interpolate/smooth/low-density/integrate)
│   ├── v11_static_factors.py        #   Stage 6: 30 m static factors (river/road distance)
│   ├── v11_30m_downscale.py         #   30 m conservation downscaling engine (cap_alloc, fix2 fallback)
│   ├── v11_run_year.py / v11_run_30m_all.py
│   ├── v11_to_count.py              #   Stage 7: density -> person-count conversion
│   ├── v11_apply_panel_fixes.py     #   Stage 8: post-release panel & product fixes
│   ├── _fix_*.py                    #   targeted fixes (Jianyang, Kinmen, dip counties, 30 m)
│   ├── v11_verify_conservation.py   #   Stage 9: conservation & national validation
│   ├── v11_validate_national.py
│   └── test_cap_alloc_fix2.py       #   unit test for the fix2 conservation logic
├── configs/
│   ├── run_config.example.json      #   template configuration (adapt paths)
│   └── covariate_year_map_explicit.csv
└── docs/
    ├── REPRODUCTION.md              # end-to-end reproduction guide (commands & environment)
    └── RDB-Pop_V11_technical_details.md  # full V11 technical detail document
```

## Pipeline overview

The production workflow follows the paper's three-stage design (Sect. 3 of the paper; see `docs/REPRODUCTION.md` for executable commands):

1. **Statistical population panel and boundary alignment** — a unified 2000–2025 annual panel (75,140 records) is aligned to the fixed-2020 county spatial support via a historical-boundary crosswalk.
2. **Covariate processing and machine-learning weighting** — 38 zonal features (settlement, night-light, building volume, DEM/slope, distances, CLCD class fractions, etc.) are aggregated to county/township level; a stacking model (Gradient-boosted / LightGBM / XGBoost base learners + random forest meta-learner) predicts per-cell log-share weights, with county-level 26-year total-weight normalisation.
3. **100 m and 30 m allocation pipeline** — anchor years (2000/2010/2020/2025) are predicted and county-calibrated; remaining years are filled by within-county log-share interpolation, temporal smoothing, and low-density capacity-constrained redistribution; the 100 m result is then downscaled to 30 m by a conservation engine (`cap_alloc`) with two-level fallback, so both products conserve every county's annual total (relative error ≤ 0.10 %).

## Reproduction

- Full command sequence and software environment: [`docs/REPRODUCTION.md`](docs/REPRODUCTION.md).
- Pipeline description, grid contracts, data inventories, and the documented fix cases: [`docs/RDB-Pop_V11_technical_details.md`](docs/RDB-Pop_V11_technical_details.md).
- Machine-specific absolute paths in the original production run are **not** redistributed; adapt [`configs/run_config.example.json`](configs/run_config.example.json) to your environment.

## Environment

- Python 3.9 (tested with conda env `geopanadas_rasterio_env`).
- Core dependencies: numpy, pandas, rasterio, geopandas, scikit-learn, XGBoost, LightGBM, scipy, matplotlib; GDAL command-line tools (`gdalwarp`, `gdaladdo`, `gdal_translate`) in the environment's `Library\bin`.
- Pinned versions in [`requirements.txt`](requirements.txt) / [`environment.yml`](environment.yml).

## Data access

The RDB-Pop dataset (annual 100 m and 30 m density/count grids, 2000–2025, GeoTIFF in the China Albers equal-area projection) will be published on Zenodo (DOI to be assigned upon publication). Grid values are counts (persons per cell); aggregate with **summation** — bilinear interpolation is not appropriate for count-valued grids.

## Citation

If you use RDB-Pop or this code, please cite:

> Cheng R., Xiao C., Hu Y. RDB-Pop: Reconstructing annual population distributions at 30 m and 100 m resolutions for China, 2000–2025. (paper and dataset DOI to be assigned)

## License

MIT License. See [LICENSE](LICENSE).
