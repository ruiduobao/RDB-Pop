# -*- coding: utf-8 -*-
"""
V7 Zonal特征提取脚本（修复版）
- 静态特征（DEM、坡度、河流距离、海岸距离、经纬度、外部权重）每年都会提取
- 输出parquet和csv两种格式
"""
from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd
import rasterio

# ============ 路径配置 ============
DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT_ROOT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
OUTPUT_DIR = Path(r"F:\v11_work\stage5")
STAGE5_DIR = OUTPUT_DIR

# 基础栅格
BASE_ID_RASTER = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据" / "stage0_baseline" / "base2020_county_id_100m.tif"
MASK_RASTER = DATA_ROOT / "1.3_人口居住掩膜产品数据" / "人口居住区掩膜.tif"
PANEL_PARQUET = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "结果数据" / "county_panel" / "fixed2020_county_population_panel.parquet"
SUPPORT_RASTER = DATA_ROOT / "4.4_全国人口密度100米_2026.07.08_第三版" / "中间数据" / "stage2_crosswalk" / "support" / "support_external_mix_2020_100m.tif"

# 协变量栅格目录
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

YEARS = list(range(2000, 2026))

# CLCD土地覆盖类别
CLCD_CLASSES = [1, 2, 3, 4, 5, 6, 7, 8, 9]
CLCD_NAMES = {
    1: "cropland", 2: "forest", 3: "shrub", 4: "grassland",
    5: "water", 6: "snow", 7: "barren", 8: "impervious", 9: "wetland"
}


@dataclass
class NumericSpec:
    prefix: str
    path: Path
    year_used: Optional[int] = None
    source: str = ""
    is_static: bool = False  # 标记是否为静态特征


@dataclass
class ClassSpec:
    prefix: str
    path: Path
    classes: List[int]
    year_used: Optional[int] = None
    source: str = ""


class NumericAccumulator:
    def __init__(self, max_id: int, prefix: str) -> None:
        self.prefix = prefix
        self.count = np.zeros(max_id + 1, dtype="int64")
        self.sum = np.zeros(max_id + 1, dtype="float64")
        self.sumsq = np.zeros(max_id + 1, dtype="float64")
        self.logsum = np.zeros(max_id + 1, dtype="float64")

    def update(self, ids: np.ndarray, values: np.ndarray) -> None:
        if len(ids) == 0:
            return
        self.count += np.bincount(ids, minlength=len(self.count))
        self.sum += np.bincount(ids, weights=values, minlength=len(self.count))
        self.sumsq += np.bincount(ids, weights=values * values, minlength=len(self.count))
        self.logsum += np.bincount(ids, weights=np.log1p(np.maximum(values, 0.0)), minlength=len(self.count))

    def frame(self, ids: np.ndarray) -> pd.DataFrame:
        cnt = self.count[ids].astype("float64")
        mean = np.divide(self.sum[ids], cnt, out=np.full(len(ids), np.nan), where=cnt > 0)
        var = np.divide(self.sumsq[ids], cnt, out=np.full(len(ids), np.nan), where=cnt > 0) - mean * mean
        var = np.where(np.isfinite(var), np.maximum(var, 0.0), np.nan)
        log_mean = np.divide(self.logsum[ids], cnt, out=np.full(len(ids), np.nan), where=cnt > 0)
        return pd.DataFrame({
            "base2020_raster_id": ids,
            f"{self.prefix}_valid_pix": self.count[ids],
            f"{self.prefix}_mean": mean,
            f"{self.prefix}_std": np.sqrt(var),
            f"{self.prefix}_log1p_mean": log_mean,
        })


class ClassAccumulator:
    def __init__(self, max_id: int, prefix: str, classes: List[int]) -> None:
        self.prefix = prefix
        self.classes = sorted(classes)
        self.count = np.zeros(max_id + 1, dtype="int64")
        self.class_counts = {c: np.zeros(max_id + 1, dtype="int64") for c in self.classes}

    def update(self, ids: np.ndarray, values: np.ndarray) -> None:
        if len(ids) == 0:
            return
        self.count += np.bincount(ids, minlength=len(self.count))
        for c in self.classes:
            mask = values == c
            if mask.any():
                self.class_counts[c] += np.bincount(ids[mask], minlength=len(self.count))

    def frame(self, ids: np.ndarray) -> pd.DataFrame:
        cnt = self.count[ids].astype("float64")
        data = {"base2020_raster_id": ids, f"{self.prefix}_valid_pix": self.count[ids]}
        for c in self.classes:
            class_name = CLCD_NAMES.get(c, f"class_{c}")
            col_name = f"{self.prefix}_{class_name}_pct"
            data[col_name] = np.divide(
                self.class_counts[c][ids], cnt,
                out=np.full(len(ids), np.nan), where=cnt > 0
            )
        return pd.DataFrame(data)


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def ensure_dirs() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    STAGE5_DIR.mkdir(exist_ok=True)


def load_base_ids() -> Tuple[np.ndarray, int, dict]:
    log(f"加载基础ID栅格: {BASE_ID_RASTER}")
    with rasterio.open(BASE_ID_RASTER) as src:
        ids = src.read(1)
        profile = src.profile.copy()
    max_id = int(ids.max())
    log(f"  最大ID: {max_id}, 栅格尺寸: {profile['width']}x{profile['height']}")
    return ids, max_id, profile


def load_mask() -> np.ndarray:
    log(f"加载居住区掩膜: {MASK_RASTER}")
    with rasterio.open(MASK_RASTER) as src:
        mask = src.read(1)
    return mask


def get_static_covariates() -> Tuple[List[NumericSpec], List[NumericSpec]]:
    """获取静态协变量规格（不依赖于年份）"""
    static_numeric = []
    
    # DEM
    dem_files = sorted(DEM_DIR.glob("*DEM*.tif"))
    if dem_files:
        static_numeric.append(NumericSpec(prefix="dem", path=dem_files[0], source="Copernicus DEM", is_static=True))

    # 坡度
    slope_files = sorted(DEM_DIR.glob("*坡度*.tif"))
    if slope_files:
        static_numeric.append(NumericSpec(prefix="slope", path=slope_files[0], source="Copernicus Slope", is_static=True))

    # 河流距离
    if RIVER_MAIN.exists():
        static_numeric.append(NumericSpec(prefix="river_main", path=RIVER_MAIN, source="HydroRIVERS", is_static=True))
    if RIVER_ALL.exists():
        static_numeric.append(NumericSpec(prefix="river_all", path=RIVER_ALL, source="HydroRIVERS all", is_static=True))
    
    # 海岸距离
    if COAST_DISTANCE.exists():
        static_numeric.append(NumericSpec(prefix="coast", path=COAST_DISTANCE, source="海岸距离", is_static=True))
    
    # 经纬度
    if LON_RASTER.exists():
        static_numeric.append(NumericSpec(prefix="lon", path=LON_RASTER, source="经度", is_static=True))
    if LAT_RASTER.exists():
        static_numeric.append(NumericSpec(prefix="lat", path=LAT_RASTER, source="纬度", is_static=True))
    
    # 外部权重
    if SUPPORT_RASTER.exists():
        static_numeric.append(NumericSpec(prefix="support_external_mix", path=SUPPORT_RASTER, source="WorldPop+LandScan+PopSE", is_static=True))
    
    return static_numeric


def discover_covariates(year: int, static_specs: List[NumericSpec]) -> Tuple[List[NumericSpec], List[ClassSpec]]:
    """发现指定年份可用的协变量（包含静态特征）"""
    numeric_specs = []
    class_specs = []

    # 添加静态特征（每年都包含）
    numeric_specs.extend(static_specs)

    # 夜光数据
    ntl_files = sorted(NTL_DIR.glob(f"*{year}*.tif"))
    if ntl_files:
        numeric_specs.append(NumericSpec(prefix="ntl", path=ntl_files[0], year_used=year, source="VIIRS/DMSP"))
    else:
        all_ntl = sorted(NTL_DIR.glob("*.tif"))
        if all_ntl:
            numeric_specs.append(NumericSpec(prefix="ntl", path=all_ntl[-1], source="VIIRS/DMSP fallback"))

    # GHS不透水面
    ghs_files = sorted(GHS_DIR.glob(f"*{year}*.tif"))
    if ghs_files:
        numeric_specs.append(NumericSpec(prefix="ghs", path=ghs_files[0], year_used=year, source="GHS-BUILT-S"))

    # 道路密度
    road_files = sorted(ROAD_DIR.glob(f"*{year}*.tif"))
    if road_files:
        numeric_specs.append(NumericSpec(prefix="road", path=road_files[0], year_used=year, source="道路密度"))

    # 人物足迹
    hfp_files = sorted(HFP_DIR.glob(f"*{year}*.tif"))
    if hfp_files:
        numeric_specs.append(NumericSpec(prefix="hfp", path=hfp_files[0], year_used=year, source="HFP"))
    else:
        all_hfp = sorted(HFP_DIR.glob("*.tif"))
        if all_hfp:
            numeric_specs.append(NumericSpec(prefix="hfp", path=all_hfp[-1], source="HFP fallback"))

    # CLCD土地覆盖
    clcd_files = sorted(CLCD_DIR.glob(f"*{year}*.tif"))
    if clcd_files:
        class_specs.append(ClassSpec(prefix="clcd", path=clcd_files[0], classes=CLCD_CLASSES, year_used=year, source="CLCD"))

    return numeric_specs, class_specs


def process_numeric_raster(spec: NumericSpec, base_ids: np.ndarray, mask: np.ndarray, max_id: int) -> pd.DataFrame:
    log(f"  处理数值栅格: {spec.prefix} ({spec.path.name}){' [静态]' if spec.is_static else ''}")
    acc = NumericAccumulator(max_id, spec.prefix)

    with rasterio.open(spec.path) as src:
        for ji in src.block_windows(1):
            win = ji[1]
            data = src.read(1, window=win)
            ids_block = base_ids[win.row_off:win.row_off + win.height, win.col_off:win.col_off + win.width]
            mask_block = mask[win.row_off:win.row_off + win.height, win.col_off:win.col_off + win.width]

            valid = (mask_block == 1) & np.isfinite(data)
            if src.nodata is not None:
                valid = valid & (data != src.nodata)
            if valid.any():
                acc.update(ids_block[valid], data[valid])

    valid_ids = np.unique(base_ids[mask == 1])
    valid_ids = valid_ids[valid_ids > 0]
    return acc.frame(valid_ids)


def process_class_raster(spec: ClassSpec, base_ids: np.ndarray, mask: np.ndarray, max_id: int) -> pd.DataFrame:
    log(f"  处理分类栅格: {spec.prefix} ({spec.path.name})")
    acc = ClassAccumulator(max_id, spec.prefix, spec.classes)

    with rasterio.open(spec.path) as src:
        for ji in src.block_windows(1):
            win = ji[1]
            data = src.read(1, window=win)
            ids_block = base_ids[win.row_off:win.row_off + win.height, win.col_off:win.col_off + win.width]
            mask_block = mask[win.row_off:win.row_off + win.height, win.col_off:win.col_off + win.width]

            valid = (mask_block == 1) & np.isfinite(data)
            if valid.any():
                acc.update(ids_block[valid], data[valid])

    valid_ids = np.unique(base_ids[mask == 1])
    valid_ids = valid_ids[valid_ids > 0]
    return acc.frame(valid_ids)


def extract_year_features(year: int, base_ids: np.ndarray, mask: np.ndarray, max_id: int, 
                          static_specs: List[NumericSpec]) -> pd.DataFrame:
    log(f"\n===== 处理年份 {year} =====")
    start = time.time()

    numeric_specs, class_specs = discover_covariates(year, static_specs)
    log(f"  发现 {len(numeric_specs)} 个数值栅格, {len(class_specs)} 个分类栅格")

    dfs = []
    for spec in numeric_specs:
        try:
            df = process_numeric_raster(spec, base_ids, mask, max_id)
            dfs.append(df)
        except Exception as e:
            log(f"  [警告] 处理 {spec.prefix} 失败: {e}")

    for spec in class_specs:
        try:
            df = process_class_raster(spec, base_ids, mask, max_id)
            dfs.append(df)
        except Exception as e:
            log(f"  [警告] 处理 {spec.prefix} 失败: {e}")

    if not dfs:
        log(f"  [错误] 年份 {year} 无可用特征")
        return pd.DataFrame()

    result = dfs[0]
    for df in dfs[1:]:
        result = result.merge(df, on="base2020_raster_id", how="outer")

    result["year"] = year
    elapsed = time.time() - start
    log(f"  年份 {year} 完成, 耗时 {elapsed:.1f}秒, 特征列数 {len(result.columns)}")

    return result


def main():
    parser = argparse.ArgumentParser(description="V7 Zonal特征提取（修复版）")
    parser.add_argument("--years", nargs="+", type=int, default=YEARS, help="要处理的年份")
    parser.add_argument("--skip-existing", action="store_true", help="跳过已存在的年份文件")
    parser.add_argument("--csv-only", action="store_true", help="仅将现有parquet转换为csv")
    args = parser.parse_args()

    ensure_dirs()
    stage5_dir = STAGE5_DIR

    # 如果只需要转换CSV
    if args.csv_only:
        log("=== 仅转换模式：将parquet转为csv ===")
        for year in args.years:
            parquet_file = stage5_dir / f"fixed2020_county_features_{year}.parquet"
            csv_file = stage5_dir / f"fixed2020_county_features_{year}.csv"
            if parquet_file.exists():
                df = pd.read_parquet(parquet_file)
                df.to_csv(csv_file, index=False, encoding="utf-8-sig")
                log(f"  转换: {parquet_file.name} -> {csv_file.name} ({len(df)} 行)")
            else:
                log(f"  [跳过] {parquet_file.name} 不存在")
        
        # 转换训练矩阵
        matrix_parquet = stage5_dir / "model_training_matrix_fixed2020.parquet"
        matrix_csv = stage5_dir / "model_training_matrix_fixed2020.csv"
        if matrix_parquet.exists():
            df = pd.read_parquet(matrix_parquet)
            df.to_csv(matrix_csv, index=False, encoding="utf-8-sig")
            log(f"  转换: {matrix_parquet.name} -> {matrix_csv.name} ({len(df)} 行)")
        
        log("=== CSV转换完成 ===")
        return

    # 正常提取模式
    base_ids, max_id, profile = load_base_ids()
    mask = load_mask()
    
    # 获取静态协变量规格
    static_specs = get_static_covariates()
    log(f"静态协变量数量: {len(static_specs)}")
    for spec in static_specs:
        log(f"  - {spec.prefix}: {spec.path.name}")

    if PANEL_PARQUET.exists():
        panel = pd.read_parquet(PANEL_PARQUET)
        log(f"加载面板数据: {len(panel)} 行")
    else:
        log("[警告] 未找到面板数据")
        panel = None

    all_years_dfs = []

    for year in args.years:
        output_file = stage5_dir / f"fixed2020_county_features_{year}.parquet"

        if args.skip_existing and output_file.exists():
            log(f"跳过年份 {year} (已存在)")
            year_df = pd.read_parquet(output_file)
        else:
            year_df = extract_year_features(year, base_ids, mask, max_id, static_specs)
            if not year_df.empty:
                year_df.to_parquet(output_file, index=False)
                log(f"  保存parquet: {output_file}")
                # 同时保存csv
                csv_file = output_file.with_suffix('.csv')
                year_df.to_csv(csv_file, index=False, encoding="utf-8-sig")
                log(f"  保存csv: {csv_file}")

        if not year_df.empty:
            all_years_dfs.append(year_df)

    if all_years_dfs:
        all_features = pd.concat(all_years_dfs, ignore_index=True)

        if panel is not None and "base2020_raster_id" in panel.columns and "year" in panel.columns:
            merged = all_features.merge(panel, on=["base2020_raster_id", "year"], how="left", suffixes=("", "_panel"))
            log(f"合并后面板数据: {len(merged)} 行")
        else:
            merged = all_features

        # 保存训练矩阵（parquet和csv）
        matrix_parquet = stage5_dir / "model_training_matrix_fixed2020.parquet"
        matrix_csv = stage5_dir / "model_training_matrix_fixed2020.csv"
        merged.to_parquet(matrix_parquet, index=False)
        merged.to_csv(matrix_csv, index=False, encoding="utf-8-sig")
        log(f"\n保存训练矩阵:")
        log(f"  parquet: {matrix_parquet}")
        log(f"  csv: {matrix_csv}")
        log(f"  总行数: {len(merged)}")
        log(f"  总列数: {len(merged.columns)}")

        # 生成特征清单
        manifest = []
        for col in merged.columns:
            manifest.append({
                "feature": col,
                "dtype": str(merged[col].dtype),
                "non_null": int(merged[col].notna().sum()),
                "null_pct": float(merged[col].isna().mean() * 100)
            })
        manifest_df = pd.DataFrame(manifest)
        manifest_file = stage5_dir / "covariate_manifest_stage5.csv"
        manifest_df.to_csv(manifest_file, index=False, encoding="utf-8-sig")
        log(f"保存特征清单: {manifest_file}")

    log("\n===== 特征提取完成 =====")


if __name__ == "__main__":
    main()
