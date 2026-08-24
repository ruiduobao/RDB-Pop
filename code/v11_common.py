# -*- coding: utf-8 -*-
"""Shared contracts and block utilities for the V7 national time series."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import warnings
from contextlib import ExitStack, nullcontext
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import Window

try:
    import psutil
except ImportError:  # pragma: no cover - optional resource guard
    psutil = None

try:
    from threadpoolctl import threadpool_limits
except ImportError:  # pragma: no cover - optional runtime helper
    threadpool_limits = None


FEATURES = [
    "aspect_log1p_mean", "aspect_mean", "clcd_barren_pct", "clcd_cropland_pct",
    "clcd_forest_pct", "clcd_grassland_pct", "clcd_impervious_pct", "clcd_shrub_pct",
    "clcd_snow_pct", "clcd_water_pct", "clcd_wetland_pct", "coast_log1p_mean",
    "coast_mean", "dem_log1p_mean", "dem_mean", "ghs_log1p_mean", "ghs_mean",
    "grus_rural_pct", "grus_urban_pct", "hfp_log1p_mean", "hfp_mean",
    "lat_log1p_mean", "lat_mean", "lon_log1p_mean", "lon_mean", "ntl_log1p_mean",
    "ntl_mean", "river_all_log1p_mean", "river_all_mean", "river_main_log1p_mean",
    "river_main_mean", "road_log1p_mean", "road_mean", "roughness_log1p_mean",
    "roughness_mean", "slope_log1p_mean", "slope_mean", "year",
]
CONTINUOUS = (
    "aspect", "coast", "dem", "ghs", "hfp", "lat", "lon", "ntl",
    "river_all", "river_main", "road", "roughness", "slope",
)
CLCD_SOURCE_TO_MODEL = {
    "cropland": "cropland", "forest": "forest", "shrub": "shrub",
    "grass": "grassland", "water": "water", "snow": "snow",
    "barren": "barren", "impervious": "impervious", "wetland": "wetland",
}
ANCHORS = (2000, 2010, 2020, 2025)
YEARS = tuple(range(2000, 2026))
SMOOTH_YEARS = (2021, 2022, 2023, 2024)
_MEMORY_LIMIT_BYTES: int | None = None
_MEMORY_CHECK_COUNTER = 0


class Logger:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, message: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def file_sha256(path: Path, block_size: int = 16 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def iter_windows(dataset, block_size: int):
    global _MEMORY_CHECK_COUNTER
    for row in range(0, dataset.height, block_size):
        for col in range(0, dataset.width, block_size):
            _MEMORY_CHECK_COUNTER += 1
            if _MEMORY_LIMIT_BYTES and psutil is not None and _MEMORY_CHECK_COUNTER % 32 == 0:
                rss = int(psutil.Process().memory_info().rss)
                if rss > _MEMORY_LIMIT_BYTES:
                    raise MemoryError(
                        f"Process RSS {rss / 2**30:.2f} GiB exceeds configured "
                        f"limit {_MEMORY_LIMIT_BYTES / 2**30:.2f} GiB"
                    )
            yield Window(
                col, row, min(block_size, dataset.width - col),
                min(block_size, dataset.height - row),
            )


def same_grid(reference, path: Path) -> bool:
    with rasterio.open(path) as other:
        return (
            reference.width == other.width
            and reference.height == other.height
            and reference.crs == other.crs
            and reference.transform == other.transform
        )


def raster_signature(path: Path, include_hash: bool = False) -> dict:
    with rasterio.open(path) as source:
        result = {
            "path": str(path), "size_bytes": path.stat().st_size,
            "mtime_ns": path.stat().st_mtime_ns, "width": source.width,
            "height": source.height, "count": source.count,
            "dtype": source.dtypes[0], "nodata": source.nodata,
            "crs": source.crs.to_wkt(), "transform": tuple(source.transform),
            "block_shapes": source.block_shapes,
            "compression": source.compression.value if source.compression else None,
        }
    if include_hash:
        result["sha256"] = file_sha256(path)
    return result


def output_profile(reference, block_size: int = 512) -> dict:
    profile = reference.profile.copy()
    profile.update(
        driver="GTiff", count=1, dtype="float32", nodata=0.0,
        tiled=True, blockxsize=block_size, blockysize=block_size,
        compress="DEFLATE", predictor=3, zlevel=6, BIGTIFF="YES",
    )
    return profile


def build_internal_overviews(path: Path) -> None:
    with rasterio.open(path, "r+") as target:
        levels = [level for level in (2, 4, 8, 16, 32, 64) if min(target.shape) // level >= 32]
        if levels:
            target.build_overviews(levels, Resampling.average)
            target.update_tags(ns="rio_overview", resampling="average")


def atomic_finish(temp_path: Path, final_path: Path) -> None:
    if final_path.exists():
        raise FileExistsError(f"Refusing to overwrite completed output: {final_path}")
    temp_path.replace(final_path)


def completion_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".complete.json")


def mark_complete(path: Path, payload: dict) -> None:
    payload = dict(payload)
    payload.update({"path": str(path), "size_bytes": path.stat().st_size, "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    write_json(completion_path(path), payload)


def is_complete(path: Path) -> bool:
    return path.exists() and completion_path(path).exists()


def load_covariate_map(config: dict) -> dict[tuple[int, str], Path]:
    frame = pd.read_csv(config["covariate_map_csv"])
    expected = {"target_year", "logical_covariate", "actual_path"}
    if not expected.issubset(frame.columns):
        raise ValueError(f"Covariate map missing columns: {sorted(expected - set(frame.columns))}")
    mapping = {}
    for row in frame.itertuples(index=False):
        key = (int(row.target_year), str(row.logical_covariate))
        if key in mapping and mapping[key] != Path(row.actual_path):
            raise ValueError(f"Duplicate covariate mapping with conflicting paths: {key}")
        mapping[key] = Path(row.actual_path)
    return mapping


def covariates_for_year(mapping: dict[tuple[int, str], Path], year: int) -> dict[str, Path]:
    names = set(CONTINUOUS) | {"grus"} | {f"clcd_{name}" for name in CLCD_SOURCE_TO_MODEL}
    missing = sorted(name for name in names if (year, name) not in mapping)
    if missing:
        raise KeyError(f"Missing explicit covariates for {year}: {missing}")
    paths = {name: mapping[(year, name)] for name in names}
    absent = [str(path) for path in paths.values() if not path.exists()]
    if absent:
        raise FileNotFoundError("Missing covariate files:\n" + "\n".join(absent))
    return paths


def read_numeric(source, window: Window, selected: np.ndarray) -> tuple[np.ndarray, int]:
    values = source.read(1, window=window)[selected].astype(np.float32)
    invalid = ~np.isfinite(values)
    if source.nodata is not None and np.isfinite(source.nodata):
        invalid |= values == source.nodata
    values[invalid] = np.nan
    return values, int(invalid.sum())


def clean_fraction(values: np.ndarray) -> np.ndarray:
    return np.clip(np.nan_to_num(values.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0), 0.0, 1.0)


def make_feature_matrix(handles: dict, window: Window, selected: np.ndarray, year: int) -> tuple[np.ndarray, dict]:
    columns = {}
    missing = {}
    for name in CONTINUOUS:
        values, invalid_count = read_numeric(handles[name], window, selected)
        columns[f"{name}_mean"] = values
        columns[f"{name}_log1p_mean"] = np.log1p(np.clip(values, 0, None))
        missing[name] = invalid_count
    fraction_sum = np.zeros(int(selected.sum()), dtype=np.float64)
    for source_name, model_name in CLCD_SOURCE_TO_MODEL.items():
        values = clean_fraction(handles[f"clcd_{source_name}"].read(1, window=window))
        values = values[selected].astype(np.float32)
        columns[f"clcd_{model_name}_pct"] = values
        fraction_sum += values
    bad_fraction_sum = (fraction_sum < 0.5) | (fraction_sum > 1.5)
    for model_name in CLCD_SOURCE_TO_MODEL.values():
        columns[f"clcd_{model_name}_pct"][bad_fraction_sum] = np.nan
    grus = handles["grus"].read(1, window=window)[selected]
    columns["grus_urban_pct"] = (grus == 1).astype(np.float32)
    columns["grus_rural_pct"] = (grus == 2).astype(np.float32)
    columns["year"] = np.full(int(selected.sum()), year, dtype=np.float32)
    matrix = np.column_stack([columns[feature] for feature in FEATURES]).astype(np.float32, copy=False)
    return matrix, {
        "selected_pixels": int(selected.sum()), "clcd_bad_sum_pixels": int(bad_fraction_sum.sum()),
        **{f"missing_{name}": count for name, count in missing.items()},
    }


def configure_model_threads(bundle: dict, cpus: int) -> None:
    for model in bundle.get("models", {}).values():
        for attr in ("n_jobs", "nthread", "num_threads"):
            if hasattr(model, attr):
                try:
                    setattr(model, attr, cpus)
                except Exception:
                    pass


def load_model(config: dict, cpus: int):
    bundle = joblib.load(config["model_path"])
    if list(bundle.get("features", [])) != FEATURES:
        raise ValueError("Frozen V7.2 feature order mismatch")
    configure_model_threads(bundle, cpus)
    return bundle


def predict_matrix(bundle: dict, matrix: np.ndarray, cpus: int) -> np.ndarray:
    values = matrix
    if bundle.get("imputer") is not None:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="X does not have valid feature names")
            values = bundle["imputer"].transform(values)
    context = threadpool_limits(limits=cpus) if threadpool_limits else nullcontext()
    with context:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="X does not have valid feature names")
            base = np.column_stack([
                bundle["models"][name].predict(values) for name in bundle["model_order"]
            ])
        prediction = np.expm1(bundle["meta_model"].predict(base))
    return np.clip(np.nan_to_num(prediction, nan=0.0, posinf=0.0, neginf=0.0), 0.0, None)


def correct_float32(values: np.ndarray, target: float, tolerance: float = 0.005) -> tuple[np.ndarray, float]:
    result = np.clip(values, 0.0, None).astype(np.float32)
    if len(result) == 0:
        return result, target
    for _ in range(20):
        delta = target - float(result.sum(dtype=np.float64))
        if abs(delta) <= tolerance:
            return result, delta
        positive = np.flatnonzero(result > 0)
        index = int(positive[np.argmax(result[positive])]) if len(positive) else 0
        result[index] = np.float32(max(0.0, float(result[index]) + delta))
    return result, target - float(result.sum(dtype=np.float64))


def bincount_sum(ids: np.ndarray, values: np.ndarray, size: int) -> np.ndarray:
    valid = (ids > 0) & (ids < size)
    return np.bincount(ids[valid], weights=values[valid], minlength=size).astype(np.float64)


def copy_file_verified(source: Path, destination: Path) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite release file: {destination}")
    shutil.copy2(source, destination)
    source_hash = file_sha256(source)
    destination_hash = file_sha256(destination)
    if source_hash != destination_hash:
        raise RuntimeError(f"Transfer hash mismatch: {source} -> {destination}")
    return {
        "source": str(source), "destination": str(destination),
        "size_bytes": source.stat().st_size, "sha256": source_hash,
    }


def resolve_single(root: Path, name: str, contains: str | None = None) -> Path:
    matches = [path for path in root.rglob(name) if contains is None or contains in str(path)]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one {name!r} under {root}, found {len(matches)}")
    return matches[0]


def available_bytes(root: Path) -> int:
    return shutil.disk_usage(root).free


def set_thread_env(cpus: int, memory_limit_gb: float | None = None, gdal_cachemax_mb: int | None = None) -> None:
    global _MEMORY_LIMIT_BYTES
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = str(cpus)
    os.environ["GDAL_NUM_THREADS"] = str(cpus)
    if gdal_cachemax_mb is not None:
        os.environ["GDAL_CACHEMAX"] = str(int(gdal_cachemax_mb))
    if memory_limit_gb is not None:
        _MEMORY_LIMIT_BYTES = int(float(memory_limit_gb) * (2**30))
        os.environ["V7_MEMORY_LIMIT_GB"] = str(float(memory_limit_gb))
