# -*- coding: utf-8 -*-
"""
乡镇级Zonal特征提取脚本（修复版 - 分块读取避免内存溢出）
"""
from __future__ import annotations
import time
from pathlib import Path
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window

DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT_ROOT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
OUTPUT_DIR = Path(r"F:\v11_work\stage5")
STAGE5_DIR = OUTPUT_DIR

REF_RASTER = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据" / "stage0_baseline" / "base2020_county_id_100m.tif"
MASK_RASTER = DATA_ROOT / "1.3_人口居住掩膜产品数据" / "人口居住区掩膜.tif"
TOWN_ID_RASTER = STAGE5_DIR / "township_id_100m.tif"
TOWNSHIP_PARQUET = DATA_ROOT / "0_整理后的面板数据" / "5.三个普查年的乡镇人口数据统计" / "异常处理结果" / "township_population_cleaned_long.parquet"

CLCD_DIR = DATA_ROOT / "2.1_CLCD土地覆盖数据" / "100米"
NTL_DIR = DATA_ROOT / "2.11_夜光数据" / "中国区裁剪_100米"
ROAD_DIR = DATA_ROOT / "2.7_道路数据逐年" / "2000-2025年的道路密度"
HFP_DIR = DATA_ROOT / "2.13_人物足迹数据集" / "处理后的100米的数据集"
GHS_DIR = DATA_ROOT / "2.5_GHS不透水面数据" / "处理后的100米的数据集"
DEM_DIR = DATA_ROOT / "2.3_DEM坡度坡向" / "100米分辨率"
RIVER_MAIN = DATA_ROOT / "2.10_水系_HydroRIVERS" / "河流距离_100m_主要河流.tif"
RIVER_ALL = DATA_ROOT / "2.10_水系_HydroRIVERS" / "河流距离_100m_所有河流.tif"
COAST_DISTANCE = DATA_ROOT / "2.8_海岸距离" / "海陆距离_100m.tif"
LON_RASTER = DATA_ROOT / "2.9_经纬度栅格" / "lon_100m_Albers.tif"
LAT_RASTER = DATA_ROOT / "2.9_经纬度栅格" / "lat_100m_Albers.tif"
SUPPORT_RASTER = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据" / "stage2_crosswalk" / "support" / "support_external_mix_2020_100m.tif"

CLCD_CLASSES = [1, 2, 3, 4, 5, 6, 7, 8, 9]
CLCD_NAMES = {1:"cropland",2:"forest",3:"shrub",4:"grassland",5:"water",6:"snow",7:"barren",8:"impervious",9:"wetland"}
CENSUS_YEARS = [2000, 2010, 2020]
BLOCK = 4096

def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

class Accumulator:
    def __init__(self, max_id, prefix, is_class=False, classes=None):
        self.prefix = prefix
        self.is_class = is_class
        self.classes = sorted(classes) if classes else []
        self.count = np.zeros(max_id+1, dtype="int64")
        if not is_class:
            self.sum = np.zeros(max_id+1, dtype="float64")
            self.sumsq = np.zeros(max_id+1, dtype="float64")
            self.logsum = np.zeros(max_id+1, dtype="float64")
        else:
            self.class_counts = {c: np.zeros(max_id+1, dtype="int64") for c in self.classes}

    def update(self, ids, values):
        if len(ids)==0: return
        self.count += np.bincount(ids, minlength=len(self.count))
        if not self.is_class:
            self.sum += np.bincount(ids, weights=values, minlength=len(self.count))
            self.sumsq += np.bincount(ids, weights=values*values, minlength=len(self.count))
            self.logsum += np.bincount(ids, weights=np.log1p(np.maximum(values,0)), minlength=len(self.count))
        else:
            for c in self.classes:
                m = values==c
                if m.any():
                    self.class_counts[c] += np.bincount(ids[m], minlength=len(self.count))

    def frame(self, ids):
        cnt = self.count[ids].astype("float64")
        data = {"township_raster_id": ids, f"{self.prefix}_valid_pix": self.count[ids]}
        if not self.is_class:
            mean = np.divide(self.sum[ids], cnt, out=np.full(len(ids),np.nan), where=cnt>0)
            var = np.divide(self.sumsq[ids], cnt, out=np.full(len(ids),np.nan), where=cnt>0) - mean*mean
            var = np.where(np.isfinite(var), np.maximum(var,0), np.nan)
            log_mean = np.divide(self.logsum[ids], cnt, out=np.full(len(ids),np.nan), where=cnt>0)
            data[f"{self.prefix}_mean"] = mean
            data[f"{self.prefix}_std"] = np.sqrt(var)
            data[f"{self.prefix}_log1p_mean"] = log_mean
        else:
            for c in self.classes:
                cn = CLCD_NAMES.get(c, f"class_{c}")
                data[f"{self.prefix}_{cn}_pct"] = np.divide(self.class_counts[c][ids], cnt, out=np.full(len(ids),np.nan), where=cnt>0)
        return pd.DataFrame(data)

def extract_one(prefix, path, town_ids_src, mask_src, max_id, is_class=False, classes=None):
    log(f"    {prefix}: {path.name}")
    acc = Accumulator(max_id, prefix, is_class, classes)
    with rasterio.open(path) as src:
        for ji in src.block_windows(1):
            win = ji[1]
            data = src.read(1, window=win)
            ids_block = town_ids_src.read(1, window=win)
            mask_block = mask_src.read(1, window=win)
            valid = (mask_block==1) & (ids_block>0) & np.isfinite(data)
            if src.nodata is not None:
                valid = valid & (data!=src.nodata)
            if valid.any():
                acc.update(ids_block[valid], data[valid])
    # 用mask块收集有效ID
    valid_ids = set()
    with rasterio.open(TOWN_ID_RASTER) as ts, rasterio.open(MASK_RASTER) as ms:
        for ji in ts.block_windows(1):
            win = ji[1]
            t = ts.read(1, window=win)
            m = ms.read(1, window=win)
            v = t[(m==1)&(t>0)]
            valid_ids.update(v.tolist())
    valid_ids = np.array(sorted(valid_ids), dtype="int32")
    return acc.frame(valid_ids)

def extract_year(year, max_id):
    log(f"\n===== 提取乡镇特征: {year} =====")
    start = time.time()
    dfs = []

    with rasterio.open(TOWN_ID_RASTER) as town_src, rasterio.open(MASK_RASTER) as mask_src:
        # 静态
        static = [
            ("dem", sorted(DEM_DIR.glob("*DEM*.tif"))),
            ("slope", sorted(DEM_DIR.glob("*坡度*.tif"))),
            ("river_main", [RIVER_MAIN] if RIVER_MAIN.exists() else []),
            ("river_all", [RIVER_ALL] if RIVER_ALL.exists() else []),
            ("coast", [COAST_DISTANCE] if COAST_DISTANCE.exists() else []),
            ("lon", [LON_RASTER] if LON_RASTER.exists() else []),
            ("lat", [LAT_RASTER] if LAT_RASTER.exists() else []),
            ("support_external_mix", [SUPPORT_RASTER] if SUPPORT_RASTER.exists() else []),
        ]
        for pf, paths in static:
            if paths:
                try: dfs.append(extract_one(pf, paths[0], town_src, mask_src, max_id))
                except Exception as e: log(f"    [警告] {pf}: {e}")

        # 动态
        ntl_f = sorted(NTL_DIR.glob(f"*{year}*.tif"))
        if not ntl_f: ntl_f = [sorted(NTL_DIR.glob("*.tif"))[-1]] if list(NTL_DIR.glob("*.tif")) else []
        if ntl_f:
            try: dfs.append(extract_one("ntl", ntl_f[0], town_src, mask_src, max_id))
            except Exception as e: log(f"    [警告] ntl: {e}")

        ghs_f = sorted(GHS_DIR.glob(f"*{year}*.tif"))
        if ghs_f:
            try: dfs.append(extract_one("ghs", ghs_f[0], town_src, mask_src, max_id))
            except Exception as e: log(f"    [警告] ghs: {e}")

        road_f = sorted(ROAD_DIR.glob(f"*{year}*.tif"))
        if road_f:
            try: dfs.append(extract_one("road", road_f[0], town_src, mask_src, max_id))
            except Exception as e: log(f"    [警告] road: {e}")

        hfp_f = sorted(HFP_DIR.glob(f"*{year}*.tif"))
        if not hfp_f: hfp_f = [sorted(HFP_DIR.glob("*.tif"))[-1]] if list(HFP_DIR.glob("*.tif")) else []
        if hfp_f:
            try: dfs.append(extract_one("hfp", hfp_f[0], town_src, mask_src, max_id))
            except Exception as e: log(f"    [警告] hfp: {e}")

        clcd_f = sorted(CLCD_DIR.glob(f"*{year}*.tif"))
        if clcd_f:
            try: dfs.append(extract_one("clcd", clcd_f[0], town_src, mask_src, max_id, True, CLCD_CLASSES))
            except Exception as e: log(f"    [警告] clcd: {e}")

    if not dfs: return pd.DataFrame()
    result = dfs[0]
    for d in dfs[1:]: result = result.merge(d, on="township_raster_id", how="outer")
    result["year"] = year
    log(f"  完成, {time.time()-start:.0f}秒, {len(result.columns)} 列")
    return result

def main():
    STAGE5_DIR.mkdir(parents=True, exist_ok=True)

    # 获取max_id
    with rasterio.open(TOWN_ID_RASTER) as src:
        # 分块读取找最大值
        max_id = 0
        for ji in src.block_windows(1):
            win = ji[1]
            block = src.read(1, window=win)
            m = block.max()
            if m > max_id: max_id = int(m)
    log(f"乡镇ID最大值: {max_id}")

    # 提取特征
    for year in CENSUS_YEARS:
        out = STAGE5_DIR / f"township_features_{year}.parquet"
        if out.exists():
            log(f"跳过 {year} (已存在)")
            continue
        df = extract_year(year, max_id)
        if not df.empty:
            df.to_parquet(out, index=False)
            df.to_csv(out.with_suffix(".csv"), index=False, encoding="utf-8-sig")
            log(f"  保存: {out.name} ({len(df)} 行)")

    # 构建面板
    log("\n===== 构建乡镇人口面板 =====")
    panel = pd.read_parquet(TOWNSHIP_PARQUET)
    mapping = pd.read_csv(STAGE5_DIR / "township_id_mapping.csv")
    mapping["area_code"] = mapping["area_code"].astype(str)
    panel["area_code"] = panel["area_code"].astype(str)

    pv = panel[panel["population_valid"]==1][["area_code","统计年","current_population","乡镇边界名称","县级编码","县级名","所属省级名称"]].copy()
    pv = pv.rename(columns={"统计年":"year","current_population":"population_person"})
    merged = pv.merge(mapping[["township_raster_id","area_code"]], on="area_code", how="inner")

    panel_out = STAGE5_DIR / "township_population_panel.parquet"
    merged.to_parquet(panel_out, index=False)
    merged.to_csv(panel_out.with_suffix(".csv"), index=False, encoding="utf-8-sig")
    log(f"乡镇面板: {len(merged)} 行")
    for y in CENSUS_YEARS:
        sub = merged[merged["year"]==y]
        log(f"  {y}: {len(sub)} 乡镇, {sub['population_person'].sum()/1e4:.0f}万人")

    # 合并训练矩阵
    log("\n===== 合并训练矩阵 =====")
    all_f = []
    for y in CENSUS_YEARS:
        f = STAGE5_DIR / f"township_features_{y}.parquet"
        if f.exists(): all_f.append(pd.read_parquet(f))
    if all_f:
        feat = pd.concat(all_f, ignore_index=True)
        tm = feat.merge(merged[["township_raster_id","year","population_person","area_code","乡镇边界名称","县级名","所属省级名称"]], on=["township_raster_id","year"], how="left")
        tm.to_parquet(STAGE5_DIR / "township_training_matrix.parquet", index=False)
        tm.to_csv(STAGE5_DIR / "township_training_matrix.csv", index=False, encoding="utf-8-sig")
        log(f"训练矩阵: {len(tm)} 行 x {len(tm.columns)} 列")

    log("\n===== 完成 =====")

if __name__ == "__main__":
    main()
