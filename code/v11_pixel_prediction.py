# -*- coding: utf-8 -*-
"""V7.2 Stage 7: CLCD fraction pixel prediction + county ratio calibration.

两遍法：
  Pass 1: 预测每个像元密度 -> 写临时栅格 + 按县汇总预测人口
  Pass 2: 计算ratio -> 逐块读临时栅格, 乘以ratio -> 写最终栅格
"""
from __future__ import annotations
import argparse, gc, json, time, os, subprocess, tempfile
from pathlib import Path
import joblib, numpy as np, pandas as pd, rasterio
from rasterio.windows import Window

DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
STAGE5 = Path(r"F:\v11_work\stage5_clcd")
STAGE6 = PROJECT / "04_模型与评估" / "V7.2_CLCD比例模型"
WORK = Path(r"F:\v11_work\anchor_years")
OUT = WORK / "intermediate" / "v7_2_0_county_calibrated"
CLCD_ROOT = Path(r"F:\v11_work\stage5_clcd\validated_clcd_vrt")

BUNDLE_PATH = Path(r"F:\v11_work\models\models\production_main_complete_bundle.joblib")
ID_RASTER = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据" / "stage0_baseline" / "base2020_county_id_100m.tif"
MASK_RASTER = DATA_ROOT / "1.3_人口居住掩膜产品数据" / "人口居住区掩膜.tif"

STATIC_PATHS = {
    "coast": DATA_ROOT / "2.8_海岸距离" / "海陆距离_100m.tif",
    "lat":   DATA_ROOT / "2.9_经纬度栅格" / "lat_100m_Albers.tif",
    "lon":   DATA_ROOT / "2.9_经纬度栅格" / "lon_100m_Albers.tif",
    "river_all":  DATA_ROOT / "2.10_水系_HydroRIVERS" / "河流距离_100m_所有河流.tif",
    "river_main": DATA_ROOT / "2.10_水系_HydroRIVERS" / "河流距离_100m_主要河流.tif",
    "aspect": DATA_ROOT / "2.3_DEM坡度坡向" / "100米分辨率" / "全国哥白尼坡向数据.tif",
    "dem":    DATA_ROOT / "2.3_DEM坡度坡向" / "100米分辨率" / "全国哥白尼DEM数据.tif",
    "roughness": DATA_ROOT / "2.3_DEM坡度坡向" / "100米分辨率" / "全国哥白尼粗糙度数据.tif",
    "slope":  DATA_ROOT / "2.3_DEM坡度坡向" / "100米分辨率" / "全国哥白尼坡度数据.tif",
}
DYNAMIC_DIRS = {
    "ghs":     DATA_ROOT / "2.5_GHS不透水面数据" / "处理后的100米的数据集",
    "grus":    DATA_ROOT / "2.4_GRUS_乡村城市聚落" / "GRUS_100m中国区域并镶嵌",
    "hfp":     DATA_ROOT / "2.13_人物足迹数据集" / "处理后的100米的数据集",
    "ntl":     DATA_ROOT / "2.11_夜光数据" / "中国区裁剪_100米",
    "road":    DATA_ROOT / "2.7_道路数据逐年" / "2000-2025年的道路密度",
}

FEATURES = [
    "aspect_log1p_mean","aspect_mean","clcd_barren_pct","clcd_cropland_pct",
    "clcd_forest_pct","clcd_grassland_pct","clcd_impervious_pct","clcd_shrub_pct",
    "clcd_snow_pct","clcd_water_pct","clcd_wetland_pct","coast_log1p_mean",
    "coast_mean","dem_log1p_mean","dem_mean","ghs_log1p_mean","ghs_mean",
    "grus_rural_pct","grus_urban_pct","hfp_log1p_mean","hfp_mean","lat_log1p_mean",
    "lat_mean","lon_log1p_mean","lon_mean","ntl_log1p_mean","ntl_mean",
    "river_all_log1p_mean","river_all_mean","river_main_log1p_mean","river_main_mean",
    "road_log1p_mean","road_mean","roughness_log1p_mean","roughness_mean",
    "slope_log1p_mean","slope_mean","year"
]
CLCD_MAP = {1:"cropland",2:"forest",3:"shrub",4:"grassland",5:"water",6:"snow",7:"barren",8:"impervious",9:"wetland"}
CLCD_SOURCE_TO_MODEL = {
    "cropland": "cropland", "forest": "forest", "shrub": "shrub",
    "grass": "grassland", "water": "water", "snow": "snow",
    "barren": "barren", "impervious": "impervious", "wetland": "wetland",
}
PIXEL_KM2 = 0.01
GDALADDO = Path(r"F:\anaconda\envs\geopanadas_rasterio_env\Library\bin\gdaladdo.exe")
OVERVIEWS = [2, 4, 8, 16, 32, 64]

def log(m): print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)

def build_overviews(path):
    subprocess.run(
        [str(GDALADDO), "-ro", "--config", "COMPRESS_OVERVIEW", "LZW",
         "-r", "average", str(path), *map(str, OVERVIEWS)],
        check=True,
    )

def find_raster(prefix, year):
    d = DYNAMIC_DIRS.get(prefix)
    if d is None: return None
    if d.is_file(): return d
    if not d.is_dir(): return None
    for pat in [f"*{year}*.tif", f"*{year}*.TIF"]:
        fs = sorted(d.glob(pat))
        if fs: return fs[0]
    all_f = sorted(d.glob("*.tif"))
    if all_f:
        pairs = []
        for f in all_f:
            try:
                fy = int(''.join(filter(str.isdigit, f.stem))[:4])
                pairs.append((abs(fy - year), f))
            except: pass
        if pairs:
            pairs.sort()
            return pairs[0][1]
    return None

def build_features(vdata, n, year):
    cols = {}
    for p in ["aspect","coast","dem","ghs","hfp","lat","lon","ntl","river_all","river_main","road","roughness","slope"]:
        if p in vdata:
            d = vdata[p].astype(np.float32)
            cols[f"{p}_mean"] = d
            cols[f"{p}_log1p_mean"] = np.log1p(np.clip(d, 0, None))
        else:
            cols[f"{p}_mean"] = np.zeros(n, dtype=np.float32)
            cols[f"{p}_log1p_mean"] = np.zeros(n, dtype=np.float32)
    clcd_names = list(CLCD_SOURCE_TO_MODEL)
    if all(f"clcd_{name}" in vdata for name in clcd_names):
        fractions = np.column_stack(
            [vdata[f"clcd_{name}"].astype(np.float32) for name in clcd_names]
        )
        totals = fractions.sum(axis=1)
        covered = totals > 1e-5
        if covered.any():
            fractions[covered] /= totals[covered, None]
        for index, source_name in enumerate(clcd_names):
            model_name = CLCD_SOURCE_TO_MODEL[source_name]
            cols[f"clcd_{model_name}_pct"] = fractions[:, index]
    else:
        for name in CLCD_MAP.values():
            cols[f"clcd_{name}_pct"] = np.zeros(n, dtype=np.float32)
    if "grus" in vdata:
        g = vdata["grus"]
        cols["grus_urban_pct"] = (g == 1).astype(np.float32)
        cols["grus_rural_pct"] = (g == 2).astype(np.float32)
    else:
        cols["grus_urban_pct"] = np.zeros(n, dtype=np.float32)
        cols["grus_rural_pct"] = np.zeros(n, dtype=np.float32)
    cols["year"] = np.full(n, year, dtype=np.float32)
    return pd.DataFrame({f: cols[f] for f in FEATURES})

def predict_density(bundle, feat_df):
    X = feat_df[FEATURES].values
    imp = bundle.get("imputer")
    if imp is not None:
        X = imp.transform(X)
    preds = []
    for mn in bundle["model_order"]:
        preds.append(bundle["models"][mn].predict(X))
    stacked = np.column_stack(preds)
    return np.expm1(bundle["meta_model"].predict(stacked))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2020)
    ap.add_argument("--block-size", type=int, default=2048)
    ap.add_argument("--suffix", type=str, default="")
    args = ap.parse_args()
    year, bs = args.year, args.block_size
    OUT.mkdir(parents=True, exist_ok=True)

    bundle = joblib.load(BUNDLE_PATH)
    log(f"Model: {list(bundle['models'].keys())}")
    if list(bundle.get("features", [])) != FEATURES:
        raise ValueError("V7.2 model feature order does not match Stage 7 FEATURES")

    with rasterio.open(ID_RASTER) as s:
        profile = s.profile
        H, W = s.shape
    log(f"Raster {H}x{W}, block={bs}")

    cpop_df = pd.read_parquet(STAGE5 / "model_training_matrix_fixed2020.parquet")
    cpop_yr = cpop_df[cpop_df["year"] == year]
    county_true = dict(zip(cpop_yr["base2020_raster_id"].astype(int), cpop_yr["pop_fixed2020_person"]))
    log(f"County pop: {len(county_true)} records")

    # find covariates
    cov_paths = {}
    for p in list(STATIC_PATHS.keys()) + list(DYNAMIC_DIRS.keys()):
        path = STATIC_PATHS.get(p) or find_raster(p, year)
        if path and path.exists():
            cov_paths[p] = path
            log(f"  {p}: {path.name}")
        else:
            log(f"  {p}: MISSING")
    for source_name in CLCD_SOURCE_TO_MODEL:
        path = (
            CLCD_ROOT / str(year)
            / f"CLCD_{year}_{source_name}_pct_100m.vrt"
        )
        if not path.exists():
            raise FileNotFoundError(path)
        cov_paths[f"clcd_{source_name}"] = path
        log(f"  clcd_{source_name}: {path.name}")

    with rasterio.open(ID_RASTER) as reference:
        for name, path in cov_paths.items():
            with rasterio.open(path) as source:
                if (
                    source.width != reference.width
                    or source.height != reference.height
                    or source.crs != reference.crs
                    or source.transform != reference.transform
                ):
                    raise ValueError(f"Grid mismatch for {name}: {path}")

    cov_ds = {p: rasterio.open(v) for p, v in cov_paths.items()}
    id_ds = rasterio.open(ID_RASTER)
    mask_ds = rasterio.open(MASK_RASTER)

    # ==========================================
    # PASS 1: predict + accumulate county sums
    # ==========================================
    log("=== PASS 1: pixel prediction ===")
    tmp_path = OUT / f"_tmp_density_{year}.tif"
    out_prof = profile.copy()
    out_prof.update(
        dtype="float32", nodata=0, compress="lzw", tiled=True,
        blockxsize=512, blockysize=512, BIGTIFF="YES",
    )
    tmp_ds = rasterio.open(tmp_path, "w", **out_prof)

    county_pred = {}
    n_bh = (H + bs - 1) // bs
    n_bw = (W + bs - 1) // bs
    total_blocks = n_bh * n_bw
    t0 = time.time()
    cnt = 0
    total_valid = 0

    for ri in range(0, H, bs):
        for ci in range(0, W, bs):
            cnt += 1
            he, we = min(ri + bs, H), min(ci + bs, W)
            bh, bw = he - ri, we - ci
            win = Window(ci, ri, bw, bh)

            id_blk = id_ds.read(1, window=win)
            msk = mask_ds.read(1, window=win)

            vm = (msk == 1) & (id_blk > 0)
            nv = int(vm.sum())
            if nv == 0:
                tmp_ds.write(np.zeros((1, bh, bw), dtype=np.float32), window=win)
                continue
            total_valid += nv

            vdata = {}
            for p, ds in cov_ds.items():
                try:
                    vdata[p] = ds.read(1, window=win)[vm]
                except: pass

            feat = build_features(vdata, nv, year)
            dens = predict_density(bundle, feat)
            del feat, vdata; gc.collect()

            blk = np.zeros((bh, bw), dtype=np.float32)
            blk[vm] = dens
            tmp_ds.write(blk.reshape(1, bh, bw), window=win)

            ids_v = id_blk[vm]
            dens_v = blk[vm]
            for cid in np.unique(ids_v):
                if cid <= 0: continue
                county_pred[int(cid)] = county_pred.get(int(cid), 0.0) + float(np.sum(dens_v[ids_v == cid] * PIXEL_KM2))

            if cnt % 5 == 0 or cnt == total_blocks:
                el = time.time() - t0
                eta = el / cnt * (total_blocks - cnt)
                log(f"  {cnt}/{total_blocks} ({100*cnt/total_blocks:.1f}%) pix={nv:,} {el:.0f}s ETA={eta:.0f}s")

    tmp_ds.close()
    for ds in cov_ds.values(): ds.close()
    mask_ds.close()
    log(f"Pass 1 done: {total_valid:,} valid pixels")

    # ==========================================
    # PASS 2: ratio calibration
    # ==========================================
    log("=== PASS 2: ratio calibration ===")
    ratio_map = {}
    cal_cnt, skip_cnt = 0, 0
    for cid, true_pop in county_true.items():
        pred_pop = county_pred.get(cid, 0.0)
        if pred_pop > 0 and true_pop > 0:
            ratio_map[cid] = true_pop / pred_pop
            cal_cnt += 1
        else:
            skip_cnt += 1
    log(f"  Calibrate: {cal_cnt}, Skip: {skip_cnt}")

    max_id = max(ratio_map.keys()) if ratio_map else 0
    rm_arr = np.zeros(max_id + 1, dtype=np.float32)
    for cid, r in ratio_map.items():
        rm_arr[cid] = r

    final_path = OUT / f"population_mainland_county_calibrated_{year}.tif"
    if final_path.exists():
        raise FileExistsError(f"Refusing to overwrite: {final_path}")
    final_ds = rasterio.open(final_path, "w", **out_prof)

    tmp_ds = rasterio.open(tmp_path)
    for ri in range(0, H, bs):
        for ci in range(0, W, bs):
            he, we = min(ri + bs, H), min(ci + bs, W)
            bw, bh = we - ci, he - ri
            win = Window(ci, ri, bw, bh)

            blk = tmp_ds.read(1, window=win)
            id_blk = id_ds.read(1, window=win)
            idc = np.clip(id_blk, 0, len(rm_arr) - 1)
            ratios = rm_arr[idc]
            mask = ratios > 0
            if mask.any():
                blk *= np.where(mask, ratios, 1.0)
            final_ds.write(blk.reshape(1, bh, bw), window=win)
    final_ds.close()
    tmp_ds.close()
    id_ds.close()
    os.remove(tmp_path)
    log("Pass 2 done")

    # ==========================================
    # Statistics + population raster
    # ==========================================
    pop_path = OUT / f"population_mainland_pop_{year}.tif"
    if pop_path.exists():
        raise FileExistsError(f"Refusing to overwrite: {pop_path}")
    pop_ds = rasterio.open(pop_path, "w", **out_prof)
    dens_ds_r = rasterio.open(final_path)
    for ri in range(0, H, bs):
        for ci in range(0, W, bs):
            he, we = min(ri + bs, H), min(ci + bs, W)
            win = Window(ci, ri, we - ci, he - ri)
            blk = dens_ds_r.read(1, window=win) * PIXEL_KM2
            pop_ds.write(blk.reshape(1, he - ri, we - ci), window=win)
    pop_ds.close()
    dens_ds_r.close()
    log(f"Population raster: {pop_path}")

    # stats from county sums (already computed in pass1 with calibration)
    total_pop_cal = sum(county_true.get(cid, 0) for cid in county_true)
    total_pop_pred = sum(county_pred.get(cid, 0) for cid in county_true)
    log(f"=== {year} Results ===")
    log(f"  Valid pixels: {total_valid:,}")
    log(f"  True total pop: {total_pop_cal:,.0f}")
    log(f"  Pred total pop (pre-cal): {total_pop_pred:,.0f}")

    stats = {"year":year,"valid_pixels":total_valid,
             "true_total_pop":total_pop_cal,"pred_total_pop_pre_cal":total_pop_pred,
             "calibrated_counties":cal_cnt,"skipped_counties":skip_cnt}
    stats["product_version"] = "V7.2.0_CLCD_fraction_county_calibrated"
    stats["model"] = str(BUNDLE_PATH)
    stats["clcd_fraction_root"] = str(CLCD_ROOT)
    (OUT / f"stats_v11_anchor_{year}.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for path in (final_path, pop_path):
        with rasterio.open(path, "r+") as dataset:
            dataset.update_tags(
                product_version="V11_CLCD_fraction_county_calibrated",
                clcd_value_semantics="area_fraction_0_1",
                nodata_policy="zero",
            )
        build_overviews(path)
    # ---- V11 anchor marker (v11_stage56.import_anchors 契约) ----
    marker = final_path.with_suffix(final_path.suffix + ".complete.json")
    marker.write_text(json.dumps({
        "stage": "v11_model_prediction_county_calibrated",
        "year": year, "model": str(BUNDLE_PATH),
        "county_records": len(county_true),
        "calibrated_counties": cal_cnt, "skipped_counties": skip_cnt,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Stage 7 done: {OUT}")

if __name__ == "__main__":
    main()

