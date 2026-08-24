# -*- coding: utf-8 -*-
"""Replace only the nine CLCD columns in independent V7.2 Stage 5 matrices."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window


DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
OLD_STAGE5 = Path(r"F:\v11_work\stage5")
NEW_STAGE5 = Path(r"F:\v11_work\stage5_clcd")
VRT_ROOT = NEW_STAGE5 / "validated_clcd_vrt"
REPORTS = NEW_STAGE5 / "reports"
LOG_PATH = NEW_STAGE5 / "stage5_clcd_fraction.log"
YEARLY = NEW_STAGE5 / "yearly_checkpoints"

COUNTY_MATRIX_OLD = OLD_STAGE5 / "model_training_matrix_fixed2020.parquet"
TOWN_MATRIX_OLD = OLD_STAGE5 / "township_training_matrix.parquet"
TOWN_MAPPING_OLD = OLD_STAGE5 / "township_id_mapping.csv"
COUNTY_MATRIX_NEW = NEW_STAGE5 / "model_training_matrix_fixed2020.parquet"
TOWN_MATRIX_NEW = NEW_STAGE5 / "township_training_matrix.parquet"
TOWN_MAPPING_NEW = NEW_STAGE5 / "township_id_mapping.csv"

COUNTY_ID = (
    DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据"
    / "stage0_baseline" / "base2020_county_id_100m.tif"
)
TOWN_ID = OLD_STAGE5 / "township_id_100m.tif"
MASK = DATA_ROOT / "1.3_人口居住掩膜产品数据" / "人口居住区掩膜.tif"

YEARS = list(range(2000, 2026))
TOWN_YEARS = {2000, 2010, 2020}
SOURCE_CLASSES = [
    "cropland", "forest", "shrub", "grass", "water", "snow",
    "barren", "impervious", "wetland",
]
MODEL_CLASS_NAMES = {
    "cropland": "cropland",
    "forest": "forest",
    "shrub": "shrub",
    "grass": "grassland",
    "water": "water",
    "snow": "snow",
    "barren": "barren",
    "impervious": "impervious",
    "wetland": "wetland",
}
CLCD_COLUMNS = [f"clcd_{MODEL_CLASS_NAMES[name]}_pct" for name in SOURCE_CLASSES]
ALL_CLCD_COLUMNS = ["clcd_valid_pix", *CLCD_COLUMNS]
TOLERANCE = 1e-5


class Logger:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, message: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")


def iter_windows(height: int, width: int, size: int):
    for row in range(0, height, size):
        for col in range(0, width, size):
            yield Window(col, row, min(size, width - col), min(size, height - row))


def vrt_path(year: int, class_name: str) -> Path:
    return VRT_ROOT / str(year) / f"CLCD_{year}_{class_name}_pct_100m.vrt"


def assert_same_grid(reference, path: Path) -> None:
    with rasterio.open(path) as other:
        if (
            other.width != reference.width
            or other.height != reference.height
            or other.crs != reference.crs
            or other.transform != reference.transform
        ):
            raise ValueError(f"Grid mismatch: {path}")


def aggregate_year(
    year: int,
    block_size: int,
    max_county_id: int,
    max_town_id: int,
    log: Logger,
) -> tuple[pd.DataFrame, pd.DataFrame | None, dict[str, object]]:
    paths = [vrt_path(year, name) for name in SOURCE_CLASSES]
    missing = [path for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError("; ".join(map(str, missing)))
    county_count = np.zeros(max_county_id + 1, dtype=np.int64)
    county_sums = np.zeros((len(SOURCE_CLASSES), max_county_id + 1), dtype=np.float64)
    town_count = (
        np.zeros(max_town_id + 1, dtype=np.int64) if year in TOWN_YEARS else None
    )
    town_sums = (
        np.zeros((len(SOURCE_CLASSES), max_town_id + 1), dtype=np.float64)
        if year in TOWN_YEARS else None
    )
    model_pixels = 0
    clcd_covered_pixels = 0
    zero_sum_model_pixels = 0
    partial_coverage_normalized_pixels = 0
    max_class_sum_error = 0.0
    raw_class_sum_min = np.inf
    raw_class_sum_max = -np.inf
    value_min = np.inf
    value_max = -np.inf
    started = time.time()

    with rasterio.open(COUNTY_ID) as county_ds, rasterio.open(MASK) as mask_ds:
        assert_same_grid(county_ds, MASK)
        assert_same_grid(county_ds, TOWN_ID)
        for path in paths:
            assert_same_grid(county_ds, path)
        class_ds = [rasterio.open(path) for path in paths]
        town_ds = rasterio.open(TOWN_ID) if year in TOWN_YEARS else None
        try:
            windows = list(iter_windows(county_ds.height, county_ds.width, block_size))
            for number, window in enumerate(windows, start=1):
                mask = mask_ds.read(1, window=window) == 1
                if not mask.any():
                    continue
                county = county_ds.read(1, window=window)
                county_valid = mask & (county > 0)
                town = town_ds.read(1, window=window) if town_ds is not None else None
                town_valid = mask & (town > 0) if town is not None else None
                if not county_valid.any() and (town_valid is None or not town_valid.any()):
                    continue
                fractions = np.stack(
                    [dataset.read(1, window=window) for dataset in class_ds]
                ).astype(np.float32, copy=False)
                if not np.isfinite(fractions).all():
                    raise ValueError(f"Non-finite CLCD values: year={year}, window={window}")
                check_mask = county_valid.copy()
                if town_valid is not None:
                    check_mask |= town_valid
                checked = fractions[:, check_mask]
                local_min = float(checked.min())
                local_max = float(checked.max())
                value_min = min(value_min, local_min)
                value_max = max(value_max, local_max)
                if local_min < -TOLERANCE or local_max > 1 + TOLERANCE:
                    raise ValueError(
                        f"CLCD value outside 0-1: year={year}, window={window}, "
                        f"min={local_min}, max={local_max}"
                    )
                raw_totals_grid = fractions.sum(axis=0)
                if float(raw_totals_grid.max()) > 1 + TOLERANCE:
                    raise ValueError(
                        f"Nine-class raw sum exceeds one: year={year}, "
                        f"window={window}, max={float(raw_totals_grid.max())}"
                    )
                covered_grid = raw_totals_grid > TOLERANCE
                partial_grid = covered_grid & (
                    np.abs(raw_totals_grid - 1) > TOLERANCE
                )
                if partial_grid.any():
                    fractions[:, partial_grid] /= raw_totals_grid[partial_grid]
                raw_checked_totals = raw_totals_grid[check_mask]
                raw_class_sum_min = min(
                    raw_class_sum_min, float(raw_checked_totals.min())
                )
                raw_class_sum_max = max(
                    raw_class_sum_max, float(raw_checked_totals.max())
                )
                partial_coverage_normalized_pixels += int(
                    np.count_nonzero(partial_grid & check_mask)
                )
                checked = fractions[:, check_mask]
                totals = checked.sum(axis=0)
                covered = totals > TOLERANCE
                if covered.any():
                    error = float(np.max(np.abs(totals[covered] - 1)))
                    max_class_sum_error = max(max_class_sum_error, error)
                    if error > TOLERANCE:
                        raise ValueError(
                            f"Nine-class sum failed: year={year}, window={window}, "
                            f"max_error={error}"
                        )
                model_pixels += int(totals.size)
                clcd_covered_pixels += int(covered.sum())
                zero_sum_model_pixels += int((~covered).sum())

                if county_valid.any():
                    ids = county[county_valid].astype(np.int64, copy=False)
                    county_count += np.bincount(ids, minlength=max_county_id + 1)
                    for index in range(len(SOURCE_CLASSES)):
                        county_sums[index] += np.bincount(
                            ids,
                            weights=fractions[index][county_valid],
                            minlength=max_county_id + 1,
                        )
                if town_valid is not None and town_valid.any():
                    ids = town[town_valid].astype(np.int64, copy=False)
                    town_count += np.bincount(ids, minlength=max_town_id + 1)
                    for index in range(len(SOURCE_CLASSES)):
                        town_sums[index] += np.bincount(
                            ids,
                            weights=fractions[index][town_valid],
                            minlength=max_town_id + 1,
                        )
                if number % 250 == 0:
                    log(
                        f"{year}: window {number}/{len(windows)}, "
                        f"model pixels={model_pixels:,}"
                    )
        finally:
            for dataset in class_ds:
                dataset.close()
            if town_ds is not None:
                town_ds.close()

    county_ids = np.flatnonzero(county_count > 0)
    county_data: dict[str, object] = {
        "base2020_raster_id": county_ids,
        "year": year,
        "clcd_valid_pix": county_count[county_ids],
    }
    denominator = county_count[county_ids].astype(np.float64)
    for index, source_name in enumerate(SOURCE_CLASSES):
        column = f"clcd_{MODEL_CLASS_NAMES[source_name]}_pct"
        county_data[column] = county_sums[index, county_ids] / denominator
    county_frame = pd.DataFrame(county_data)

    town_frame = None
    if town_count is not None and town_sums is not None:
        town_ids = np.flatnonzero(town_count > 0)
        town_data: dict[str, object] = {
            "township_raster_id": town_ids,
            "year": year,
            "clcd_valid_pix": town_count[town_ids],
        }
        denominator = town_count[town_ids].astype(np.float64)
        for index, source_name in enumerate(SOURCE_CLASSES):
            column = f"clcd_{MODEL_CLASS_NAMES[source_name]}_pct"
            town_data[column] = town_sums[index, town_ids] / denominator
        town_frame = pd.DataFrame(town_data)

    audit = {
        "year": year,
        "model_pixels_checked": model_pixels,
        "clcd_covered_model_pixels": clcd_covered_pixels,
        "zero_sum_model_pixels": zero_sum_model_pixels,
        "partial_coverage_normalized_pixels": partial_coverage_normalized_pixels,
        "raw_class_sum_min": raw_class_sum_min,
        "raw_class_sum_max": raw_class_sum_max,
        "class_value_min": value_min,
        "class_value_max": value_max,
        "class_sum_max_abs_error": max_class_sum_error,
        "county_feature_rows": len(county_frame),
        "township_feature_rows": 0 if town_frame is None else len(town_frame),
        "elapsed_seconds": time.time() - started,
        "passed": True,
    }
    return county_frame, town_frame, audit


def replace_features(
    original_path: Path,
    feature_table: pd.DataFrame,
    keys: list[str],
    output_path: Path,
    merge_validation: str,
) -> tuple[pd.DataFrame, dict[str, object]]:
    original = pd.read_parquet(original_path)
    missing_columns = [column for column in ALL_CLCD_COLUMNS if column not in original]
    if missing_columns:
        raise ValueError(f"Original matrix lacks CLCD columns: {missing_columns}")
    base = original.drop(columns=ALL_CLCD_COLUMNS)
    merged = base.merge(
        feature_table,
        on=keys,
        how="left",
        validate=merge_validation,
        sort=False,
    )
    if len(merged) != len(original):
        raise ValueError(f"Row count changed for {original_path}")
    if merged["clcd_valid_pix"].isna().any():
        missing = merged.loc[merged["clcd_valid_pix"].isna(), keys].head(20)
        raise ValueError(f"Missing replacement CLCD features:\n{missing}")
    ordered = [column for column in original.columns if column in merged.columns]
    merged = merged[ordered]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".part.parquet")
    merged.to_parquet(temporary, index=False)
    os.replace(temporary, output_path)

    old = original[CLCD_COLUMNS].to_numpy(dtype=np.float64)
    new = merged[CLCD_COLUMNS].to_numpy(dtype=np.float64)
    row_sums = new.sum(axis=1)
    audit = {
        "input": str(original_path),
        "output": str(output_path),
        "rows": len(merged),
        "columns": len(merged.columns),
        "maximum_absolute_clcd_change": float(np.nanmax(np.abs(new - old))),
        "mean_absolute_clcd_change": float(np.nanmean(np.abs(new - old))),
        "rows_sum_near_one": int(np.count_nonzero(np.isclose(row_sums, 1, atol=1e-5))),
        "rows_sum_near_zero": int(np.count_nonzero(np.isclose(row_sums, 0, atol=1e-5))),
        "clcd_sum_min": float(np.nanmin(row_sums)),
        "clcd_sum_max": float(np.nanmax(row_sums)),
    }
    return merged, audit


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--block-size", type=int, default=1024)
    parser.add_argument("--start-year", type=int, default=2000)
    parser.add_argument("--end-year", type=int, default=2025)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not 256 <= args.block_size <= 2048:
        parser.error("--block-size must be between 256 and 2048")
    if not 2000 <= args.start_year <= args.end_year <= 2025:
        parser.error("year range must be within 2000-2025")
    if COUNTY_MATRIX_NEW.exists() and TOWN_MATRIX_NEW.exists() and not args.force:
        raise FileExistsError(
            "V7.2 Stage 5 outputs already exist; use --force only after review"
        )
    REPORTS.mkdir(parents=True, exist_ok=True)
    YEARLY.mkdir(parents=True, exist_ok=True)
    log = Logger(LOG_PATH)
    log(f"Start Stage 5 CLCD fraction aggregation, block={args.block_size}")
    with rasterio.open(COUNTY_ID) as dataset:
        max_county_id = 0
        for _, window in dataset.block_windows(1):
            max_county_id = max(max_county_id, int(dataset.read(1, window=window).max()))
    with rasterio.open(TOWN_ID) as dataset:
        max_town_id = 0
        for _, window in dataset.block_windows(1):
            max_town_id = max(max_town_id, int(dataset.read(1, window=window).max()))
    log(f"Maximum IDs: county={max_county_id}, township={max_town_id}")

    for year in range(args.start_year, args.end_year + 1):
        county_checkpoint = YEARLY / f"county_clcd_fraction_{year}.parquet"
        town_checkpoint = YEARLY / f"township_clcd_fraction_{year}.parquet"
        audit_checkpoint = YEARLY / f"pixel_validation_{year}.json"
        complete = county_checkpoint.exists() and audit_checkpoint.exists()
        if year in TOWN_YEARS:
            complete = complete and town_checkpoint.exists()
        if complete and not args.force:
            log(f"Reuse completed checkpoint for {year}")
            continue
        log(f"Aggregate CLCD fractions for {year}")
        county, town, audit = aggregate_year(
            year, args.block_size, max_county_id, max_town_id, log
        )
        county.to_parquet(county_checkpoint.with_suffix(".part.parquet"), index=False)
        os.replace(county_checkpoint.with_suffix(".part.parquet"), county_checkpoint)
        if town is not None:
            town.to_parquet(town_checkpoint.with_suffix(".part.parquet"), index=False)
            os.replace(town_checkpoint.with_suffix(".part.parquet"), town_checkpoint)
        audit_checkpoint.write_text(
            json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log(
            f"{year} complete in {audit['elapsed_seconds'] / 60:.1f} min; "
            f"max class-sum error={audit['class_sum_max_abs_error']:.3g}"
        )

    expected_county = [YEARLY / f"county_clcd_fraction_{year}.parquet" for year in YEARS]
    expected_town = [
        YEARLY / f"township_clcd_fraction_{year}.parquet" for year in sorted(TOWN_YEARS)
    ]
    expected_audit = [YEARLY / f"pixel_validation_{year}.json" for year in YEARS]
    missing = [
        path for path in [*expected_county, *expected_town, *expected_audit]
        if not path.exists()
    ]
    if missing:
        log(
            f"Batch complete; {len(missing)} checkpoints still missing. "
            "Run the next year range to continue."
        )
        return

    county_frames = [pd.read_parquet(path) for path in expected_county]
    town_frames = [pd.read_parquet(path) for path in expected_town]
    audit_rows = [json.loads(path.read_text(encoding="utf-8")) for path in expected_audit]
    county_features = pd.concat(county_frames, ignore_index=True)
    town_features = pd.concat(town_frames, ignore_index=True)
    county_features.to_parquet(NEW_STAGE5 / "county_clcd_fraction_features.parquet", index=False)
    town_features.to_parquet(NEW_STAGE5 / "township_clcd_fraction_features.parquet", index=False)
    county_features.to_csv(
        NEW_STAGE5 / "county_clcd_fraction_features.csv",
        index=False,
        encoding="utf-8-sig",
    )
    town_features.to_csv(
        NEW_STAGE5 / "township_clcd_fraction_features.csv",
        index=False,
        encoding="utf-8-sig",
    )

    _, county_audit = replace_features(
        COUNTY_MATRIX_OLD,
        county_features,
        ["base2020_raster_id", "year"],
        COUNTY_MATRIX_NEW,
        "one_to_one",
    )
    _, town_audit = replace_features(
        TOWN_MATRIX_OLD,
        town_features,
        ["township_raster_id", "year"],
        TOWN_MATRIX_NEW,
        "many_to_one",
    )
    shutil.copy2(TOWN_MAPPING_OLD, TOWN_MAPPING_NEW)
    pd.DataFrame(audit_rows).to_csv(
        REPORTS / "stage5_clcd_pixel_validation_by_year.csv",
        index=False,
        encoding="utf-8-sig",
    )
    matrix_audit = {"county": county_audit, "township": town_audit}
    (REPORTS / "stage5_matrix_replacement_audit.json").write_text(
        json.dumps(matrix_audit, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "county_matrix": str(COUNTY_MATRIX_NEW),
        "township_matrix": str(TOWN_MATRIX_NEW),
        "old_stage5_preserved": True,
        "replaced_columns": ALL_CLCD_COLUMNS,
        "all_pixel_checks_passed": bool(pd.DataFrame(audit_rows)["passed"].all()),
        "maximum_model_pixel_class_sum_error": float(
            pd.DataFrame(audit_rows)["class_sum_max_abs_error"].max()
        ),
        "resource_policy": {"cpus": 1, "memory_limit_gb": 9.5},
    }
    (REPORTS / "stage5_clcd_fraction_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log("V7.2 Stage 5 matrices complete")


if __name__ == "__main__":
    main()
