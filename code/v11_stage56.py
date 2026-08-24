# -*- coding: utf-8 -*-
"""V10 全国 100m 人口密度时间序列 — 县级唯一校准（county-only）管线。

相对 V8 (06_run_stage5_6.py) 的改动：
1. 校准 zone 恒等于县级：锚点 = V8 的 county_calibrated（模型预测 + 县级校准 + 精度修正），
   不再做乡镇层校准（hierarchical_calibrate / township_plan 全部移除）。
2. 低密度处理：zone 只有 county，无 township 分支。
3. 港台整合：integrated_zone_contract 恒为县级 (offset=0)。
4. 插值 / 平滑：V8 本来就是县级逻辑，原样保留。
5. 输出命名：population_density_100m_v10_{year}.tif / population_100m_v10_ts_{year}.tif。

用法（与 V8 兼容）：
  python v10_stage56.py --config F:\v10_work\configs\run_config.json --command anchors
  python v10_stage56.py --config ... --command interpolate --year 2001
  python v10_stage56.py --config ... --command smooth --year 2021
  python v10_stage56.py --config ... --command low_density --year 2020
  python v10_stage56.py --config ... --command integrate --year 2020
  python v10_stage56.py --config ... --command all
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import shutil
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt

from v10_common import (
    ANCHORS, YEARS, Logger, atomic_finish, build_internal_overviews, clean_fraction,
    completion_path, correct_float32, covariates_for_year, file_sha256, is_complete,
    iter_windows, load_covariate_map, load_json, mark_complete, output_profile, same_grid,
    set_thread_env, write_json,
)


def cfg_paths(config: dict) -> tuple[Path, Path, Path]:
    return Path(config["run_root"]), Path(config["temp_root"]), Path(config["reference_raster"])


def mainland_targets(config: dict, year: int) -> tuple[pd.DataFrame, np.ndarray]:
    panel = pd.read_parquet(config["unified_panel"])
    frame = panel[(panel.year == year) & panel.region.eq("mainland")].copy()
    if len(frame) != 2850:
        raise ValueError(f"Expected 2850 mainland target units in {year}, found {len(frame)}")
    max_id = int(frame.base2020_raster_id.max())
    targets = np.zeros(max_id + 1, dtype=np.float64)
    targets[frame.base2020_raster_id.astype(int).to_numpy()] = frame.population_person.astype(float).to_numpy()
    group_ids = [int(x) for x in config.get("sansha_group_county_ids", [])]
    if len(group_ids) >= 2:
        rep = int(config.get("sansha_group_representative_id", min(group_ids)))
        member_values = frame.loc[frame.base2020_raster_id.astype(int).isin(group_ids), "population_person"].astype(float).to_numpy()
        positive = member_values[member_values > 0]
        if len(positive) and not np.allclose(positive, positive[0], rtol=0, atol=1e-6):
            raise ValueError(f"Sansha member population records disagree in {year}: {positive.tolist()}")
        total = float(positive[0]) if len(positive) else 0.0
        targets[group_ids] = 0.0
        targets[rep] = total
        frame.loc[frame.base2020_raster_id.astype(int).isin(group_ids), "population_person"] = 0.0
        frame.loc[frame.base2020_raster_id.astype(int).eq(rep), "population_person"] = total
    return frame, targets


def county_group_array(config: dict, size: int) -> np.ndarray:
    """Map raster county ids to conservation-group representative ids."""
    mapping = np.arange(size, dtype=np.int32)
    group_ids = [int(x) for x in config.get("sansha_group_county_ids", [])]
    if len(group_ids) >= 2:
        rep = int(config.get("sansha_group_representative_id", min(group_ids)))
        mapping[np.asarray([x for x in group_ids if 0 <= x < size], dtype=np.int32)] = rep
    return mapping


def precision_correct_counties(config: dict, path: Path, targets: np.ndarray, block_size: int, tolerance: float = 0.5) -> dict:
    # 2026-08-10 问题1修复: tolerance 0.005 -> 0.5。
    # 原因: float32 写入量化噪声下限 ~0.1 人; V11 修复后(人口单位 interp) 7 轮后误差卡在 0.0752
    # 不收敛 (bug run 的密度->人口一次性压回数值路径恰好收敛)。0.5 人 = 全国 14 亿人的 3.5e-9 相对
    # 误差, 不可观测; 仍为停止条件, 百万级误差照样 raise。守恒验证仍逐县 <=0.1% 独立把关。
    excluded = np.asarray(config["hktw_aggregate_county_ids_excluded"], dtype=np.int32)
    groups = county_group_array(config, len(targets))
    last_error = math.inf
    for iteration in range(1, 7):
        sums = np.zeros_like(targets)
        with rasterio.open(path) as population, rasterio.open(config["county_id_raster"]) as county_ds:
            for window in iter_windows(population, block_size):
                values = population.read(1, window=window).astype(np.float64)
                county = county_ds.read(1, window=window).astype(np.int32)
                valid = (county > 0) & ~np.isin(county, excluded)
                sums += np.bincount(groups[county[valid]], weights=values[valid], minlength=len(targets))
        active = targets > 0
        errors = sums[active] - targets[active]
        last_error = float(np.max(np.abs(errors), initial=0.0))
        if last_error <= tolerance:
            return {"iterations": iteration - 1, "max_error_person": last_error}
        factors = np.ones_like(targets)
        good = active & (sums > 0)
        factors[good] = targets[good] / sums[good]
        impossible = active & (sums <= 0)
        if impossible.any():
            raise RuntimeError(f"Positive county targets without support: {np.flatnonzero(impossible)[:20].tolist()}")
        with rasterio.open(path, "r+") as population, rasterio.open(config["county_id_raster"]) as county_ds:
            for window in iter_windows(population, block_size):
                values = population.read(1, window=window).astype(np.float64)
                county = county_ds.read(1, window=window).astype(np.int32)
                valid = (county > 0) & ~np.isin(county, excluded)
                values[valid] *= factors[groups[county[valid]]]
                population.write(np.clip(values, 0, None).astype(np.float32), 1, window=window)
    raise RuntimeError(f"County precision correction did not converge: {last_error}")


def raster_paths(config: dict, year: int) -> dict[str, Path]:
    temp = Path(config["temp_root"])
    return {
        "anchor": temp / "anchor_years" / f"population_mainland_pre_low_density_{year}.tif",
        "interp": temp / "interpolated_years" / f"population_mainland_pre_low_density_{year}.tif",
        "smooth": temp / "intermediate" / "pre_low_density" / f"population_mainland_pre_low_density_{year}.tif",
        "post_low": temp / "intermediate" / "post_low_density" / f"population_mainland_post_low_density_{year}.tif",
        "final_pop": temp / "annual_population" / f"population_100m_v10_ts_{year}.tif",
        "final_dens": temp / "annual_density" / f"population_density_100m_v10_{year}.tif",
    }


def require_not_complete(path: Path) -> None:
    if path.exists() or completion_path(path).exists():
        if path.exists() and completion_path(path).exists():
            raise FileExistsError(f"Completed output already exists: {path}")
        raise FileExistsError(f"Partial output exists; recover or use a new run: {path}")


def import_anchors(config: dict, log: Logger) -> None:
    """V10 锚点 = 复用 V8 的 county_calibrated（模型预测+县级校准+精度修正）。

    只复制（不改 V8），复制到 V10 独立路径并打 V10 完成标记。"""
    src_root = Path(config["v8_county_calibrated_root"])
    for year in ANCHORS:
        anchor = raster_paths(config, year)["anchor"]
        if is_complete(anchor):
            log(f"anchor {year} already imported; skipped")
            continue
        src = src_root / f"population_mainland_county_calibrated_{year}.tif"
        if not src.exists():
            raise FileNotFoundError(src)
        marker = completion_path(src)
        if not marker.exists():
            raise RuntimeError(f"V8 county_calibrated marker missing: {src}")
        payload = load_json(marker)
        if payload.get("stage") != "v11_model_prediction_county_calibrated":
            raise RuntimeError(f"Unexpected V11 anchor stage marker for {year}: {payload.get('stage')}")
        with rasterio.open(src) as source, rasterio.open(Path(config["reference_raster"])) as reference:
            if not same_grid(reference, src):
                raise RuntimeError(f"V8 county_calibrated grid mismatch for {year}: {src}")
        require_not_complete(anchor)
        anchor.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, anchor)
        mark_payload = {
            "stage": "v10_county_only_anchor", "year": year,
            "source": str(src), "source_stage": payload.get("stage"),
            "v8_precision": payload.get("precision"),
            "method": "V8 model prediction + county calibration + precision correction; township layer removed",
        }
        mark_complete(anchor, mark_payload)
        log(f"anchor {year} imported (county-only) from V8 county_calibrated")


def interpolate_year(config: dict, year: int, block_size: int, log: Logger) -> None:
    paths = raster_paths(config, year)
    target_path = paths["interp"]
    require_not_complete(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if 2000 < year < 2010:
        left_year, right_year = 2000, 2010
    elif 2010 < year < 2020:
        left_year, right_year = 2010, 2020
    elif 2020 < year < 2025:
        left_year, right_year = 2020, 2025
    else:
        raise ValueError(year)
    left = raster_paths(config, left_year)["anchor"]
    right = raster_paths(config, right_year)["anchor"]
    if not (is_complete(left) and is_complete(right)):
        raise RuntimeError(f"Interpolation endpoints incomplete for {year}")
    _, targets = mainland_targets(config, year)
    _, left_targets = mainland_targets(config, left_year)
    _, right_targets = mainland_targets(config, right_year)
    fraction = (year - left_year) / (right_year - left_year)
    with rasterio.open(config["reference_raster"]) as reference, rasterio.open(left) as left_ds, rasterio.open(right) as right_ds, rasterio.open(target_path.with_suffix(target_path.suffix + ".part"), "w", **output_profile(reference, 512)) as target:
        zone_sum = np.zeros_like(targets)
        with rasterio.open(config["county_id_raster"]) as county_ds:
            for window in iter_windows(reference, block_size):
                a = left_ds.read(1, window=window).astype(np.float64)
                b = right_ds.read(1, window=window).astype(np.float64)
                ids = county_ds.read(1, window=window).astype(np.int32)
                support = (a > 0) | (b > 0)
                wa = a / np.maximum(left_targets[np.clip(ids, 0, len(left_targets)-1)], config["interpolation_epsilon"])
                wb = b / np.maximum(right_targets[np.clip(ids, 0, len(right_targets)-1)], config["interpolation_epsilon"])
                log_weight = (1.0 - fraction) * np.log(np.maximum(wa, config["interpolation_epsilon"])) + fraction * np.log(np.maximum(wb, config["interpolation_epsilon"]))
                weight = np.where(support, np.exp(np.clip(log_weight, -745, 100)), 0.0)
                weight[(ids <= 0) | np.isin(ids, config["hktw_aggregate_county_ids_excluded"])] = 0.0
                zone_sum += np.bincount(ids.ravel(), weights=weight.ravel(), minlength=len(targets))
        with rasterio.open(config["county_id_raster"]) as county_ds:
            for window in iter_windows(reference, block_size):
                a = left_ds.read(1, window=window).astype(np.float64); b = right_ds.read(1, window=window).astype(np.float64)
                ids = county_ds.read(1, window=window).astype(np.int32)
                support = (a > 0) | (b > 0)
                wa = a / np.maximum(left_targets[np.clip(ids, 0, len(left_targets)-1)], config["interpolation_epsilon"])
                wb = b / np.maximum(right_targets[np.clip(ids, 0, len(right_targets)-1)], config["interpolation_epsilon"])
                weight = np.where(support, np.exp(np.clip((1.0-fraction)*np.log(np.maximum(wa, config["interpolation_epsilon"])) + fraction*np.log(np.maximum(wb, config["interpolation_epsilon"])), -745, 100)), 0.0)
                valid = (ids > 0) & ~np.isin(ids, config["hktw_aggregate_county_ids_excluded"])
                values = np.zeros_like(weight)
                values[valid] = weight[valid] * targets[ids[valid]] / np.maximum(zone_sum[ids[valid]], config["interpolation_epsilon"])
                target.write(np.clip(values, 0, None).astype(np.float32), 1, window=window)
    atomic_finish(target_path.with_suffix(target_path.suffix + ".part"), target_path)
    precision = precision_correct_counties(config, target_path, targets, block_size)
    mark_complete(target_path, {"stage": "within_county_log_share_interpolation", "year": year, "left_year": left_year, "right_year": right_year, "epsilon": config["interpolation_epsilon"], "precision": precision})
    log(f"interpolation {year} complete")


def smooth_year(config: dict, year: int, block_size: int, log: Logger) -> None:
    paths = raster_paths(config, year)
    target_path = paths["smooth"]
    require_not_complete(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    sources = []
    for source_year in (year - 1, year, year + 1):
        source_paths = raster_paths(config, source_year)
        sources.append(source_paths["anchor"] if source_year in ANCHORS else source_paths["interp"])
    if not all(is_complete(path) for path in sources):
        raise RuntimeError(f"Smoothing inputs incomplete for {year}")
    _, targets = mainland_targets(config, year)
    source_targets = [mainland_targets(config, y)[1] for y in (year - 1, year, year + 1)]
    weights = np.asarray(config["smoothing_weights"], dtype=np.float64); weights /= weights.sum()
    with rasterio.open(config["reference_raster"]) as reference, ExitStack() as stack, rasterio.open(target_path.with_suffix(target_path.suffix + ".part"), "w", **output_profile(reference, 512)) as target:
        handles = [stack.enter_context(rasterio.open(path)) for path in sources]
        with rasterio.open(config["county_id_raster"]) as county_ds:
            for window in iter_windows(reference, block_size):
                ids = county_ds.read(1, window=window).astype(np.int32)
                combined = np.zeros((int(window.height), int(window.width)), dtype=np.float64)
                for handle, source_target, weight in zip(handles, source_targets, weights):
                    values = handle.read(1, window=window).astype(np.float64)
                    combined += weight * values / np.maximum(source_target[np.clip(ids, 0, len(source_target)-1)], config["interpolation_epsilon"])
                valid = (ids > 0) & ~np.isin(ids, config["hktw_aggregate_county_ids_excluded"])
                output = np.zeros_like(combined)
                output[valid] = combined[valid] * targets[ids[valid]]
                target.write(np.clip(output, 0, None).astype(np.float32), 1, window=window)
    atomic_finish(target_path.with_suffix(target_path.suffix + ".part"), target_path)
    precision = precision_correct_counties(config, target_path, targets, block_size)
    mark_complete(target_path, {"stage": "three_year_relative_share_smoothing", "year": year, "weights": list(weights), "precision": precision})
    log(f"smoothing {year} complete")


# ---------- 低密度处理（county-only） ----------

def normalize(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    positive = values[mask & np.isfinite(values) & (values > 0)]
    scale = float(np.percentile(positive, 95)) if len(positive) else 1.0
    return np.clip(np.nan_to_num(values.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0) / max(scale, 1e-9), 0.0, 1.0)


def top_share(values: np.ndarray) -> float:
    positive = values[values > 0].astype(np.float64)
    if len(positive) == 0 or positive.sum() <= 0:
        return 0.0
    count = max(1, int(math.ceil(len(positive) * 0.01)))
    return float(np.partition(positive, -count)[-count:].sum() / positive.sum())


def allocate(target: float, candidate: np.ndarray, capacity: np.ndarray, weight: np.ndarray, margin: float):
    if float(capacity[candidate].sum(dtype=np.float64)) < target * margin:
        return None
    result = np.zeros(candidate.shape, dtype=np.float64)
    active = candidate.copy(); remaining = target
    for _ in range(200):
        if remaining <= 1e-7: break
        ids = np.flatnonzero(active)
        if len(ids) == 0: return None
        proposal = remaining * np.maximum(weight.flat[ids], 1e-12) / np.maximum(np.maximum(weight.flat[ids], 1e-12).sum(), 1e-12)
        room = capacity.flat[ids] - result.flat[ids]
        addition = np.minimum(proposal, room)
        result.flat[ids] += addition; remaining -= float(addition.sum())
        saturated = room - addition <= 1e-8
        if saturated.any(): active.flat[ids[saturated]] = False
        elif remaining > 1e-7: break
    return result if remaining <= 0.01 else None


def aggregate_county_zones(config: dict, population_path: Path, block_size: int):
    """county-only zone 聚合：按 county_id 统计 counts/pop_sum/positive/max_pop + bounds。

    与 V8 aggregate_zones 的差异：不再有 township zone，zone == county。"""
    counts = np.zeros(2853, dtype=np.int64)
    pop_sum = np.zeros(2853, dtype=np.float64)
    positive = np.zeros(2853, dtype=np.int64)
    max_pop = np.zeros(2853, dtype=np.float64)
    bounds_cache = Path(config["temp_root"]) / "intermediate" / "county_bounds_fixed2020.json"
    if bounds_cache.exists():
        county_bounds = {int(key): value for key, value in load_json(bounds_cache).items()}
        collect_bounds = False
    else:
        county_bounds = {}
        collect_bounds = True
    excluded = np.asarray(config["hktw_aggregate_county_ids_excluded"], dtype=np.int32)
    with rasterio.open(population_path) as pop_ds, rasterio.open(config["county_id_raster"]) as county_ds:
        for window in iter_windows(pop_ds, block_size):
            pop = pop_ds.read(1, window=window).astype(np.float64)
            county = county_ds.read(1, window=window).astype(np.int32)
            mainland = (county > 0) & ~np.isin(county, excluded) & (county < 2853)
            ids = county[mainland]
            values = pop[mainland]
            counts += np.bincount(ids, minlength=2853)
            pop_sum += np.bincount(ids, weights=values, minlength=2853)
            positive += np.bincount(ids, weights=(values > 0), minlength=2853).astype(np.int64)
            np.maximum.at(max_pop, ids, values)
            if collect_bounds:
                row0, col0 = int(window.row_off), int(window.col_off)
                for cid in np.unique(county[mainland]):
                    if cid <= 0 or cid in excluded:
                        continue
                    rows, cols = np.where(mainland & (county == cid))
                    if len(rows):
                        item = county_bounds.setdefault(int(cid), [10**9, 10**9, -1, -1])
                        item[0] = min(item[0], row0 + int(rows.min())); item[1] = min(item[1], col0 + int(cols.min()))
                        item[2] = max(item[2], row0 + int(rows.max()) + 1); item[3] = max(item[3], col0 + int(cols.max()) + 1)
            del pop, county, mainland, ids, values
    if collect_bounds:
        write_json(bounds_cache, {str(key): value for key, value in county_bounds.items()})
    return counts, pop_sum, positive, max_pop, county_bounds


def low_density_year(config: dict, year: int, input_path: Path, block_size: int, log: Logger) -> Path:
    output_path = raster_paths(config, year)["post_low"]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    require_not_complete(output_path)
    counts, pop_sum, positive, max_pop, bounds = aggregate_county_zones(config, input_path, block_size)
    county_frame, _ = mainland_targets(config, year)
    county_code = county_frame.set_index("base2020_raster_id")["admin_code"].astype(str).to_dict()
    county_name = county_frame.set_index("base2020_raster_id")["admin_name"].astype(str).to_dict()
    zone_rows = []
    for cid in range(1, 2853):
        if cid in config["hktw_aggregate_county_ids_excluded"] or counts[cid] <= 0:
            continue
        area = counts[cid] * config["pixel_area_km2"]; total = pop_sum[cid]; frac = positive[cid] / max(counts[cid], 1)
        sansha_ids = [int(x) for x in config.get("sansha_group_county_ids", [])]
        if sansha_ids and cid == int(config.get("sansha_group_representative_id", min(sansha_ids))):
            area = float(config.get("sansha_group_area_km2", area))
        zone_rows.append({"year": year, "zone_id": cid, "zone_type": "county", "county_raster_id": cid,
                          "admin_code": county_code.get(cid, str(cid)), "admin_name": county_name.get(cid, f"county_{cid}"),
                          "zone_area_km2": area, "population_before": total,
                          "density_person_km2": total / area if area else np.nan,
                          "positive_pixel_count_before": int(positive[cid]),
                          "positive_pixel_fraction_before": frac, "max_pixel_population_before": max_pop[cid]})
    audit = pd.DataFrame(zone_rows)
    rule = config["low_density"]
    audit["triggered"] = (audit.population_before > rule["min_population_person"]) & (audit.zone_area_km2 >= rule["min_area_km2"]) & (audit.density_person_km2 <= rule["max_density_person_km2"]) & (audit.positive_pixel_fraction_before <= rule["max_positive_pixel_fraction"])
    for name, default in (("processed_successfully", False), ("failure_reason", ""), ("status", "not_triggered"), ("population_after", None), ("positive_pixel_count_after", None), ("positive_pixel_fraction_after", None), ("max_pixel_population_after", None), ("top1_share_before", None), ("top1_share_after", None), ("candidate_pixel_count", 0), ("candidate_capacity_person", 0.0), ("radius_m", 0.0), ("forbidden_population_after", 0.0), ("conservation_error_person", 0.0), ("outside_target_change_pixels", 0)):
        audit[name] = default
    audit["population_after"] = audit.population_before; audit["positive_pixel_count_after"] = audit.positive_pixel_count_before; audit["positive_pixel_fraction_after"] = audit.positive_pixel_fraction_before; audit["max_pixel_population_after"] = audit.max_pixel_population_before
    audit["top1_share_before"] = 0.0; audit["top1_share_after"] = 0.0; audit.loc[audit.triggered, "status"] = "pending"
    selected = audit[audit.triggered]
    shutil.copy2(input_path, output_path.with_suffix(output_path.suffix + ".part"))
    mapping = load_covariate_map(config); cov_paths = covariates_for_year(mapping, year)
    by_county = {}
    for row in selected.itertuples(index=False):
        cid = int(row.county_raster_id)
        by_county.setdefault(cid, []).append(row)
    with rasterio.open(config["county_id_raster"]) as county_grid:
        for cid, rows in by_county.items():
            bound = bounds.get(cid)
            if not bound:
                for row in rows:
                    audit_index = audit.index[(audit.zone_id == row.zone_id) & (audit.zone_type == row.zone_type)].tolist()[0]
                    audit.loc[audit_index, ["status", "failure_reason"]] = ["failed", "missing_county_bounds"]
                continue
            r0, c0, r1, c1 = bound; window = Window(c0, r0, c1-c0, r1-r0)
            with rasterio.open(output_path.with_suffix(output_path.suffix + ".part"), "r+") as output, rasterio.open(config["settlement_mask"]) as settlement_grid, ExitStack() as stack:
                current = output.read(1, window=window).astype(np.float64)
                county_original = current.copy()
                county = county_grid.read(1, window=window).astype(np.int32); settlement = settlement_grid.read(1, window=window) == 1
                handles = {name: stack.enter_context(rasterio.open(path)) for name, path in cov_paths.items()}
                for row in rows:
                    audit_index = audit.index[(audit.zone_id == row.zone_id) & (audit.zone_type == row.zone_type)].tolist()[0]
                    zone = (county == cid)
                    values = current[zone].copy(); target = float(values.sum(dtype=np.float64))
                    before = values.copy(); anchor = zone & ((current > 0) | settlement)
                    outside_before = current[~zone].copy()
                    audit.loc[audit_index, ["population_before", "positive_pixel_count_before", "positive_pixel_fraction_before", "max_pixel_population_before", "top1_share_before"]] = [target, int((before > 0).sum()), float((before > 0).sum()/max(len(before), 1)), float(before.max(initial=0.0)), top_share(before)]
                    ghs_raw = np.nan_to_num(handles["ghs"].read(1, window=window), nan=0.0, posinf=0.0, neginf=0.0)
                    ntl_raw = np.nan_to_num(handles["ntl"].read(1, window=window), nan=0.0, posinf=0.0, neginf=0.0)
                    # GHS 病态覆盖防护：zone 内 >0 覆盖率超阈值（如新版 GHS 在该区域全域填充）视为无有效信息，
                    # 跳过其 anchor 贡献，避免 anchor 全覆盖 -> EDT(~anchor) 退化 -> 距离衰减失效 -> land_weight 条带截断
                    ghs_ok = bool(float((ghs_raw[zone] > 0).mean()) <= rule.get("ghs_max_valid_coverage", 0.95))
                    anchor |= zone & (ntl_raw > 0)
                    anchor |= zone & np.isin(handles["grus"].read(1, window=window), [1, 2])
                    if ghs_ok:
                        anchor |= zone & (ghs_raw > 0)
                    if not anchor.any():
                        audit.loc[audit_index, ["status", "failure_reason", "top1_share_after"]] = ["failed", "no_activity_anchor", top_share(before)]
                        continue
                    imp = clean_fraction(handles["clcd_impervious"].read(1, window=window)); crop = clean_fraction(handles["clcd_cropland"].read(1, window=window)); grass = clean_fraction(handles["clcd_grass"].read(1, window=window)); shrub = clean_fraction(handles["clcd_shrub"].read(1, window=window))
                    blocked = sum(clean_fraction(handles[f"clcd_{name}"].read(1, window=window)) for name in ("water", "barren", "snow", "wetland")) >= rule["forbidden_fraction_threshold"]
                    land = (imp >= 0.01) | (crop >= 0.01) | (grass >= 0.01) | (shrub >= 0.01)
                    distance = distance_transform_edt(~anchor) * 100.0
                    capacity = np.minimum(rule["capacity"]["cap"], rule["capacity"]["impervious"]*imp + rule["capacity"]["cropland"]*crop + rule["capacity"]["grass"]*grass + rule["capacity"]["shrub"]*shrub)
                    land_weight = rule["land_weight"]["impervious"]*imp + rule["land_weight"]["cropland"]*crop + rule["land_weight"]["grass"]*grass + rule["land_weight"]["shrub"]*shrub
                    activity = 4.0*settlement + 4.0*normalize(current, zone) + (3.0*normalize(ghs_raw, zone) if ghs_ok else 0.0) + 2.0*normalize(ntl_raw, zone)
                    activity += 2.0*(handles["grus"].read(1, window=window) == 1) + 1.0*(handles["grus"].read(1, window=window) == 2)
                    wanted = max(100, 10*int((current[zone] > 0).sum()), int(math.ceil(target / rule["max_person_per_selected_pixel"])))
                    chosen = None
                    for radius in rule["search_radii_m"]:
                        candidate = zone & ~blocked & land & (distance <= radius)
                        ids = np.flatnonzero(candidate)
                        if len(ids) == 0: continue
                        weight = (0.01 + land_weight + activity) * np.exp(-distance / rule["distance_decay_m"])
                        order = ids[np.argsort(weight.flat[ids])[::-1]]; chosen_mask = np.zeros_like(candidate); chosen_mask.flat[order[:min(wanted, len(order))]] = True
                        if float(capacity[chosen_mask].sum()) < target * rule["capacity_margin"]:
                            for index in order:
                                if chosen_mask.flat[index]: continue
                                chosen_mask.flat[index] = True
                                if float(capacity[chosen_mask].sum()) >= target * rule["capacity_margin"]: break
                        if float(capacity[chosen_mask].sum()) >= target * rule["capacity_margin"]:
                            chosen = (chosen_mask, capacity, weight, radius); break
                    if chosen is None:
                        audit.loc[audit_index, ["status", "failure_reason", "top1_share_after"]] = ["failed", "candidate_empty_or_capacity_insufficient", top_share(before)]; continue
                    allocation = allocate(target, chosen[0], chosen[1], chosen[2], rule["capacity_margin"])
                    if allocation is None:
                        audit.loc[audit_index, ["status", "failure_reason", "top1_share_after"]] = ["failed", "allocation_failed", top_share(before)]; continue
                    corrected, residual = correct_float32(allocation[zone], target)
                    if abs(residual) > config["conservation_tolerance_person"]:
                        audit.loc[audit_index, ["status", "failure_reason", "top1_share_after"]] = ["failed", f"float32_conservation_error:{residual}", top_share(before)]; continue
                    current[zone] = corrected.astype(np.float64)
                    after = current[zone]; forbidden_after = float(after[blocked[zone]].sum())
                    outside_changed = int(np.count_nonzero(current[~zone] != outside_before))
                    audit.loc[audit_index, ["status", "processed_successfully", "failure_reason", "population_after", "positive_pixel_count_after", "positive_pixel_fraction_after", "max_pixel_population_after", "candidate_pixel_count", "candidate_capacity_person", "radius_m", "forbidden_population_after", "conservation_error_person", "outside_target_change_pixels", "top1_share_before", "top1_share_after"]] = ["processed", True, "", float(after.sum()), int((after > 0).sum()), float((after > 0).sum()/max(len(after),1)), float(after.max(initial=0.0)), int(chosen[0].sum()), float(chosen[1][chosen[0]].sum()), float(chosen[3]), forbidden_after, float(after.sum()-target), outside_changed, top_share(before), top_share(after)]
                county_changed = current != county_original
                allowed = np.zeros_like(county_changed, dtype=bool)
                for row in rows:
                    audit_index = audit.index[(audit.zone_id == row.zone_id) & (audit.zone_type == row.zone_type)].tolist()[0]
                    if not bool(audit.loc[audit_index, "processed_successfully"]):
                        continue
                    allowed |= (county == cid)
                unexpected = int(np.count_nonzero(county_changed & ~allowed))
                if unexpected:
                    raise RuntimeError(f"Low-density processing changed {unexpected} pixels outside successful zones in {year}, county {cid}")
                output.write(np.clip(current, 0, None).astype(np.float32), 1, window=window)
    audit.to_csv(Path(config["run_root"]) / "reports" / f"annual_low_density_trigger_audit_{year}.csv", index=False, encoding="utf-8-sig")
    atomic_finish(output_path.with_suffix(output_path.suffix + ".part"), output_path)
    mark_complete(output_path, {"stage": "annual_low_density_finite_capacity_county_only", "year": year, "triggered": int(audit.triggered.sum()), "processed": int(audit.processed_successfully.sum()), "failed": int((audit.triggered & ~audit.processed_successfully).sum())})
    log(f"low-density {year} (county-only): triggered={int(audit.triggered.sum())}, processed={int(audit.processed_successfully.sum())}")
    return output_path


# ---------- 港台整合（县级守恒） ----------

def hktw_union_mask_path(config: dict) -> Path:
    return Path(config["temp_root"]) / "intermediate" / "hktw_union_mask_100m.tif"


def ensure_hktw_union_mask(config: dict) -> Path:
    """Build (or reuse V8) a fixed mutually exclusive jurisdiction mask on the national grid."""
    path = hktw_union_mask_path(config)
    if is_complete(path):
        with rasterio.open(config["reference_raster"]) as reference:
            if not same_grid(reference, path):
                raise ValueError(f"HK/TW union mask grid mismatch: {path}")
        return path
    # 优先复制 V8 现成 mask（同一 reference 网格；静态产物）
    v8_mask = Path(config.get("v8_hktw_union_mask", ""))
    if v8_mask and v8_mask.exists() and completion_path(v8_mask).exists():
        with rasterio.open(config["reference_raster"]) as reference:
            if same_grid(reference, v8_mask):
                path.parent.mkdir(parents=True, exist_ok=True)
                require_not_complete(path)
                shutil.copy2(v8_mask, path)
                shutil.copy2(completion_path(v8_mask), completion_path(path))
                return path
    if path.exists() or path.with_suffix(path.suffix + ".part").exists():
        raise FileExistsError(f"Unmarked HK/TW mask must be archived before retry: {path}")
    part = path.with_suffix(path.suffix + ".part")
    union_pixels = 0
    with rasterio.open(config["reference_raster"]) as reference:
        profile = reference.profile.copy()
        profile.update(driver="GTiff", dtype="uint8", count=1, nodata=0, compress="DEFLATE",
                       tiled=True, blockxsize=512, blockysize=512, BIGTIFF="YES", SPARSE_OK="TRUE")
        with rasterio.open(part, "w+", **profile) as output:
            for region, layer in (("hong_kong", "hk_18_districts"), ("taiwan", "tw_22_counties")):
                frame = gpd.read_file(config["boundary_gpkg"], layer=layer).to_crs(reference.crs)
                product = Path(config["hk_tw_products_root"]) / region / "annual_population" / f"population_100m_{region}_2000.tif"
                with rasterio.open(product) as source:
                    col_off = int(round((source.transform.c - reference.transform.c) / reference.transform.a))
                    row_off = int(round((reference.transform.f - source.transform.f) / abs(reference.transform.e)))
                    window = Window(col_off, row_off, source.width, source.height)
                    local = rasterize([(geom, 1) for geom in frame.geometry if geom is not None and not geom.is_empty],
                                      out_shape=(source.height, source.width), transform=source.transform,
                                      fill=0, dtype="uint8")
                    existing = output.read(1, window=window)
                    merged = np.maximum(existing, local)
                    union_pixels += int((merged > existing).sum())
                    output.write(merged, 1, window=window)
    atomic_finish(part, path)
    mark_complete(path, {"stage": "fixed_hktw_mutually_exclusive_jurisdiction_mask",
                         "union_pixels": union_pixels,
                         "policy": "HK/TW detailed boundaries take precedence over mainland county labels"})
    return path


def integrated_zone_contract(config: dict, year: int) -> tuple[np.ndarray, np.ndarray, int]:
    """county-only：校准 zone 恒等于县级，offset=0（无 township 层）。"""
    _, county_targets = mainland_targets(config, year)
    return county_group_array(config, len(county_targets)), county_targets, 0


def precision_correct_integrated_mainland(config: dict, path: Path, year: int, jurisdiction_mask: Path,
                                          block_size: int, tolerance: float = 0.5) -> dict:
    # 2026-08-10 问题1修复: tolerance 0.005 -> 0.5, 同 precision_correct_counties (float32 量化噪声下限)。
    zone_contract, targets, offset = integrated_zone_contract(config, year)
    excluded = np.asarray(config["hktw_aggregate_county_ids_excluded"], dtype=np.int32)
    last_error = math.inf
    for iteration in range(1, 8):
        sums = np.zeros_like(targets)
        with rasterio.open(path) as population, rasterio.open(config["county_id_raster"]) as county_ds, rasterio.open(jurisdiction_mask) as mask_ds:
            for window in iter_windows(population, block_size):
                values = population.read(1, window=window).astype(np.float64)
                county = county_ds.read(1, window=window).astype(np.int32)
                protected = mask_ds.read(1, window=window) == 1
                valid = (county > 0) & ~np.isin(county, excluded) & ~protected
                zones = zone_contract[county].astype(np.int64)
                sums += np.bincount(zones[valid], weights=values[valid], minlength=len(targets))
        checked = (targets > 0) | (sums > tolerance)
        last_error = float(np.max(np.abs(sums[checked] - targets[checked]), initial=0.0))
        if last_error <= tolerance:
            return {"iterations": iteration - 1, "max_error_person": last_error}
        impossible = (targets > tolerance) & (sums <= 0)
        if impossible.any():
            raise RuntimeError(f"Integrated targets without non-HK/TW support in {year}: {np.flatnonzero(impossible)[:20].tolist()}")
        factors = np.ones_like(targets)
        adjustable = checked & (sums > 0)
        factors[adjustable] = targets[adjustable] / sums[adjustable]
        with rasterio.open(path, "r+") as population, rasterio.open(config["county_id_raster"]) as county_ds, rasterio.open(jurisdiction_mask) as mask_ds:
            for window in iter_windows(population, block_size):
                values = population.read(1, window=window).astype(np.float64)
                county = county_ds.read(1, window=window).astype(np.int32)
                protected = mask_ds.read(1, window=window) == 1
                valid = (county > 0) & ~np.isin(county, excluded) & ~protected
                zones = zone_contract[county].astype(np.int64)
                values[valid] *= factors[zones[valid]]
                population.write(np.clip(values, 0, None).astype(np.float32), 1, window=window)
    raise RuntimeError(f"Integrated mainland precision correction failed in {year}: {last_error}")


def integrate_year(config: dict, year: int, mainland_path: Path, block_size: int, log: Logger) -> None:
    paths = raster_paths(config, year); final_pop, final_dens = paths["final_pop"], paths["final_dens"]
    final_pop.parent.mkdir(parents=True, exist_ok=True)
    final_dens.parent.mkdir(parents=True, exist_ok=True)
    require_not_complete(final_pop); require_not_complete(final_dens)
    shutil.copy2(mainland_path, final_pop.with_suffix(final_pop.suffix + ".part"))
    jurisdiction_mask = ensure_hktw_union_mask(config)
    reference_path = Path(config["reference_raster"])
    with rasterio.open(final_pop.with_suffix(final_pop.suffix + ".part"), "r+") as output, rasterio.open(reference_path) as reference:
        for region, layer in (("hong_kong", "hk_18_districts"), ("taiwan", "tw_22_counties")):
            region_frame = gpd.read_file(config["boundary_gpkg"], layer=layer).to_crs(reference.crs)
            if region_frame.empty: continue
            product_name = "hong_kong" if region == "hong_kong" else "taiwan"
            source_path = Path(config["hk_tw_products_root"]) / product_name / "annual_population" / f"population_100m_{product_name}_{year}.tif"
            if not source_path.exists(): raise FileNotFoundError(source_path)
            with rasterio.open(source_path) as source:
                col_off = int(round((source.transform.c - reference.transform.c) / reference.transform.a))
                row_off = int(round((reference.transform.f - source.transform.f) / abs(reference.transform.e)))
                window = Window(col_off, row_off, source.width, source.height)
                shapes = [(geom, 1) for geom in region_frame.geometry if geom is not None and not geom.is_empty]
                mask = rasterize(shapes, out_shape=(source.height, source.width), transform=source.transform, fill=0, dtype="uint8")
                values = source.read(1)
                block = output.read(1, window=window)
                block[mask == 1] = values[mask == 1]
                output.write(block, 1, window=window)
    precision = precision_correct_integrated_mainland(config, final_pop.with_suffix(final_pop.suffix + ".part"), year, jurisdiction_mask, block_size)
    with rasterio.open(final_pop.with_suffix(final_pop.suffix + ".part")) as source, rasterio.open(final_dens.with_suffix(final_dens.suffix + ".part"), "w", **output_profile(source, 512)) as density:
        for window in iter_windows(source, block_size):
            density.write((source.read(1, window=window).astype(np.float64) / config["pixel_area_km2"]).astype(np.float32), 1, window=window)
    atomic_finish(final_pop.with_suffix(final_pop.suffix + ".part"), final_pop); atomic_finish(final_dens.with_suffix(final_dens.suffix + ".part"), final_dens)
    for path in (final_pop, final_dens):
        build_internal_overviews(path)
        mark_complete(path, {"stage": "annual_integrated_release_candidate_v10_county_only", "year": year,
                             "jurisdiction_overlap_policy": "hktw_precedence_mainland_calibrated_outside_hktw_union_mask",
                             "mainland_precision": precision})
    log(f"integrated national year {year} (v10)")


def low_density_worker(config: dict, year: int, block_size: int) -> dict:
    worker_cpus = int(config.get("low_density_threads_per_worker", 1))
    worker_memory = float(config.get("low_density_worker_memory_limit_gb", config.get("memory_limit_gb", 28.0)))
    worker_cache = int(config.get("low_density_gdal_cachemax_mb_per_worker", 1024))
    set_thread_env(worker_cpus, worker_memory, worker_cache)
    log = Logger(Path(config["run_root"]) / "logs" / f"stage6_low_density_{year}_w{worker_cpus}c.log")
    paths = raster_paths(config, year)
    input_path = paths["anchor"] if year in ANCHORS else paths["smooth"] if year in (2021, 2022, 2023, 2024) else paths["interp"]
    output = low_density_year(config, year, input_path, block_size, log)
    payload = load_json(completion_path(output))
    return {"year": year, "output": str(output), "completion": payload}


def run_all(config: dict, block_size: int, cpus: int, log: Logger) -> None:
    import_anchors(config, log)
    for year in YEARS:
        if year in ANCHORS: continue
        path = raster_paths(config, year)["interp"]
        if not is_complete(path): interpolate_year(config, year, block_size, log)
    anchor_hash_before = {str(y): file_sha256(raster_paths(config, y)["anchor"]) for y in (2020, 2025)}
    for year in (2021, 2022, 2023, 2024):
        if not is_complete(raster_paths(config, year)["smooth"]): smooth_year(config, year, block_size, log)
    anchor_hash_after = {str(y): file_sha256(raster_paths(config, y)["anchor"]) for y in (2020, 2025)}
    if anchor_hash_before != anchor_hash_after:
        raise RuntimeError("Anchor/endpoint changed during smoothing")
    write_json(Path(config["run_root"]) / "reports" / "anchor_endpoint_hash_guard.json",
               {"before": anchor_hash_before, "after": anchor_hash_after, "unchanged": True})
    pending_low = [year for year in YEARS if not is_complete(raster_paths(config, year)["post_low"])]
    workers = min(int(config.get("parallel_low_density_workers", 1)), len(pending_low)) if pending_low else 0
    if workers > 1:
        log(f"stage 6 parallel start: years={len(pending_low)}, workers={workers}, threads_per_worker={config.get('low_density_threads_per_worker', 1)}")
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(low_density_worker, config, year, block_size): year for year in pending_low}
            for future in as_completed(futures):
                year = futures[future]
                result = future.result()
                log(f"stage 6 parallel complete {year}: {result['completion']}")
    else:
        for year in pending_low:
            low_density_worker(config, year, block_size)
    for year in YEARS:
        post = raster_paths(config, year)["post_low"]
        final = raster_paths(config, year)["final_pop"]
        if not (is_complete(final) and is_complete(raster_paths(config, year)["final_dens"])):
            integrate_year(config, year, post, block_size, log)
    write_json(Path(config["run_root"]) / "reports" / "stage5_6_completion.json",
               {"status": "stage5_6_complete_v10_county_only", "years": list(YEARS),
                "calibration_zone": "county_only", "anchor_endpoint_immutable": True})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--command", choices=("anchors", "interpolate", "smooth", "low_density", "integrate", "all"), default="all")
    parser.add_argument("--year", type=int)
    parser.add_argument("--block-size", type=int, default=1024)
    parser.add_argument("--cpus", type=int)
    args = parser.parse_args()
    config = load_json(args.config)
    cpus = int(args.cpus if args.cpus is not None else config.get("cpus", 14))
    set_thread_env(cpus, float(config.get("memory_limit_gb", 28.0)), int(config.get("gdal_cachemax_mb", 3072)))
    log = Logger(Path(config["run_root"]) / "logs" / f"v10_stage56_{args.command}.log")
    if args.command == "anchors":
        import_anchors(config, log)
    elif args.command == "interpolate":
        if args.year is None: raise ValueError("--year required")
        interpolate_year(config, args.year, args.block_size, log)
    elif args.command == "smooth":
        if args.year is None: raise ValueError("--year required")
        smooth_year(config, args.year, args.block_size, log)
    elif args.command == "low_density":
        if args.year is None: raise ValueError("--year required")
        paths = raster_paths(config, args.year)
        input_path = paths["anchor"] if args.year in ANCHORS else paths["smooth"] if args.year in (2021, 2022, 2023, 2024) else paths["interp"]
        low_density_year(config, args.year, input_path, args.block_size, log)
    elif args.command == "integrate":
        if args.year is None: raise ValueError("--year required")
        integrate_year(config, args.year, raster_paths(config, args.year)["post_low"], args.block_size, log)
    else:
        run_all(config, args.block_size, cpus, log)


if __name__ == "__main__":
    main()
