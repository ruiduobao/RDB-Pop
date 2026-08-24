# -*- coding: utf-8 -*-
"""Create validated 0-1 CLCD fraction VRTs without modifying source rasters.

The source files were produced by the v10 GDAL backend with value semantics
"equivalent_30m_pixel_sum". Their documented scale factor is 10000/900, so
the physical area fraction is source * 0.09. VRT scaling preserves the large
source rasters and provides corrected values to all downstream stages.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window


DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
SOURCE_ROOT = DATA_ROOT / "2.1_CLCD土地覆盖数据" / "100米各类别"
WORK = Path(r"F:\v11_work\stage5_clcd")
VRT_ROOT = WORK / "validated_clcd_vrt"
REPORTS = WORK / "reports"
REFERENCE = (
    DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据"
    / "stage0_baseline" / "base2020_county_id_100m.tif"
)
GDAL_TRANSLATE = Path(
    r"F:\anaconda\envs\geopanadas_rasterio_env\Library\bin\gdal_translate.exe"
)

YEARS = list(range(2000, 2026))
CLASSES = [
    "cropland", "forest", "shrub", "grass", "water", "snow",
    "barren", "impervious", "wetland",
]
EXPECTED_SOURCE_SCALE = 10000.0 / 900.0
FRACTION_SCALE = 1.0 / EXPECTED_SOURCE_SCALE
NODATA = -9999.0
VALUE_TOLERANCE = 1e-5


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def same_grid(left, right) -> bool:
    return (
        left.width == right.width
        and left.height == right.height
        and left.crs == right.crs
        and left.transform == right.transform
    )


def source_path(year: int, class_name: str) -> Path:
    return SOURCE_ROOT / str(year) / f"CLCD_{year}_{class_name}_pct_100m.tif"


def vrt_path(year: int, class_name: str) -> Path:
    return VRT_ROOT / str(year) / f"CLCD_{year}_{class_name}_pct_100m.vrt"


def audit_source(path: Path, reference) -> dict[str, object]:
    if not path.exists():
        raise FileNotFoundError(path)
    with rasterio.open(path) as dataset:
        if not same_grid(reference, dataset):
            raise ValueError(f"Grid mismatch: {path}")
        if dataset.count != 1 or dataset.dtypes[0] != "float32":
            raise ValueError(f"Unexpected source type: {path}")
        if dataset.nodata != NODATA:
            raise ValueError(f"Unexpected source NoData: {path}")
        tags = dataset.tags()
    if tags.get("VALUE_SEMANTICS") != "equivalent_30m_pixel_sum":
        raise ValueError(f"Unexpected VALUE_SEMANTICS in {path}: {tags}")
    if tags.get("RESAMPLING_BACKEND") != "gdal":
        raise ValueError(f"Unexpected backend in {path}: {tags}")
    source_scale = float(tags.get("SCALE_FACTOR", "nan"))
    if not np.isclose(source_scale, EXPECTED_SOURCE_SCALE, rtol=0, atol=1e-9):
        raise ValueError(f"Unexpected scale factor in {path}: {source_scale}")
    stat = path.stat()
    return {
        "source_path": str(path),
        "source_size_bytes": stat.st_size,
        "source_mtime": stat.st_mtime,
        "source_value_semantics": tags["VALUE_SEMANTICS"],
        "source_scale_factor": source_scale,
    }


def update_vrt_metadata(path: Path, source: Path) -> None:
    tree = ET.parse(path)
    root = tree.getroot()
    metadata = root.find("Metadata")
    if metadata is None:
        metadata = ET.SubElement(root, "Metadata")
    items = {item.attrib.get("key"): item for item in metadata.findall("MDI")}
    values = {
        "VALUE_SEMANTICS": "area_fraction_0_1",
        "SOURCE_VALUE_SEMANTICS": "equivalent_30m_pixel_sum",
        "VRT_SCALE_RATIO": f"{FRACTION_SCALE:.12f}",
        "SOURCE_PATH": str(source),
        "V7_2_CLCD_VALIDATED": "YES",
    }
    for key, value in values.items():
        item = items.get(key)
        if item is None:
            item = ET.SubElement(metadata, "MDI", {"key": key})
        item.text = value
    tree.write(path, encoding="UTF-8", xml_declaration=False)


def build_vrt(source: Path, destination: Path, force: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not force:
        try:
            with rasterio.open(destination) as dataset:
                tags = dataset.tags()
                if (
                    tags.get("VALUE_SEMANTICS") == "area_fraction_0_1"
                    and np.isclose(
                        float(tags.get("VRT_SCALE_RATIO", "nan")),
                        FRACTION_SCALE,
                        rtol=0,
                        atol=1e-12,
                    )
                ):
                    return
        except Exception:
            pass
    temporary = destination.with_suffix(".part.vrt")
    temporary.unlink(missing_ok=True)
    command = [
        str(GDAL_TRANSLATE), "-of", "VRT",
        "-scale", "0", f"{EXPECTED_SOURCE_SCALE:.12f}", "0", "1",
        "-a_nodata", str(NODATA), str(source), str(temporary),
    ]
    subprocess.run(command, check=True, capture_output=True, text=True)
    update_vrt_metadata(temporary, source)
    os.replace(temporary, destination)


def sample_windows(height: int, width: int, size: int = 512) -> list[Window]:
    locations = [
        (0, 0),
        (height // 5, width // 5),
        (height // 3, width // 3),
        (height // 2, width // 2),
        (2 * height // 3, 2 * width // 3),
        (4 * height // 5, 4 * width // 5),
        (height - size, width - size),
        (26000, 12000),
        (22000, 26000),
    ]
    result = []
    for row, col in locations:
        row = max(0, min(row, height - size))
        col = max(0, min(col, width - size))
        result.append(Window(col, row, size, size))
    return result


def validate_year(year: int, reference) -> dict[str, object]:
    datasets = [rasterio.open(vrt_path(year, name)) for name in CLASSES]
    try:
        for dataset in datasets:
            if not same_grid(reference, dataset):
                raise ValueError(f"VRT grid mismatch for {year}")
        value_min = np.inf
        value_max = -np.inf
        sum_min = np.inf
        sum_max = -np.inf
        sum_error_max = 0.0
        positive_sum_pixels = 0
        zero_sum_pixels = 0
        checked_pixels = 0
        for window in sample_windows(reference.height, reference.width):
            data = np.stack([dataset.read(1, window=window) for dataset in datasets])
            if not np.isfinite(data).all():
                raise ValueError(f"Non-finite VRT values in year {year}")
            if data.min() < -VALUE_TOLERANCE or data.max() > 1 + VALUE_TOLERANCE:
                raise ValueError(
                    f"VRT values outside 0-1 in year {year}: "
                    f"{float(data.min())}, {float(data.max())}"
                )
            total = data.sum(axis=0)
            positive = total > VALUE_TOLERANCE
            value_min = min(value_min, float(data.min()))
            value_max = max(value_max, float(data.max()))
            checked_pixels += int(total.size)
            zero_sum_pixels += int((~positive).sum())
            if positive.any():
                values = total[positive]
                sum_min = min(sum_min, float(values.min()))
                sum_max = max(sum_max, float(values.max()))
                sum_error_max = max(sum_error_max, float(np.max(np.abs(values - 1))))
                positive_sum_pixels += int(values.size)
        if positive_sum_pixels == 0:
            raise ValueError(f"No positive CLCD samples for year {year}")
        if sum_error_max > VALUE_TOLERANCE:
            raise ValueError(
                f"Nine-class sum validation failed for {year}: {sum_error_max}"
            )
        return {
            "year": year,
            "checked_pixels": checked_pixels,
            "positive_sum_pixels": positive_sum_pixels,
            "zero_sum_pixels": zero_sum_pixels,
            "class_value_min": value_min,
            "class_value_max": value_max,
            "positive_class_sum_min": sum_min,
            "positive_class_sum_max": sum_max,
            "class_sum_max_abs_error": sum_error_max,
            "passed": True,
        }
    finally:
        for dataset in datasets:
            dataset.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not GDAL_TRANSLATE.exists():
        raise FileNotFoundError(GDAL_TRANSLATE)
    REPORTS.mkdir(parents=True, exist_ok=True)
    source_rows = []
    year_rows = []
    with rasterio.open(REFERENCE) as reference:
        for year in YEARS:
            log(f"Audit and prepare CLCD fractions: {year}")
            for class_name in CLASSES:
                source = source_path(year, class_name)
                row = audit_source(source, reference)
                row.update({"year": year, "class_name": class_name})
                source_rows.append(row)
                build_vrt(source, vrt_path(year, class_name), args.force)
            year_rows.append(validate_year(year, reference))
    source_table = pd.DataFrame(source_rows)
    year_table = pd.DataFrame(year_rows)
    source_table.to_csv(
        REPORTS / "clcd_source_inventory.csv", index=False, encoding="utf-8-sig"
    )
    year_table.to_csv(
        REPORTS / "clcd_fraction_validation_by_year.csv",
        index=False,
        encoding="utf-8-sig",
    )
    summary = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_root": str(SOURCE_ROOT),
        "validated_vrt_root": str(VRT_ROOT),
        "years": YEARS,
        "classes": CLASSES,
        "source_value_semantics": "equivalent_30m_pixel_sum",
        "source_scale_factor": EXPECTED_SOURCE_SCALE,
        "vrt_scale_ratio": FRACTION_SCALE,
        "output_value_semantics": "area_fraction_0_1",
        "source_file_count": len(source_rows),
        "all_years_passed": bool(year_table["passed"].all()),
        "maximum_sample_class_sum_error": float(
            year_table["class_sum_max_abs_error"].max()
        ),
    }
    (REPORTS / "clcd_fraction_validation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"CLCD VRT preparation complete: {len(source_rows)} files")


if __name__ == "__main__":
    main()
