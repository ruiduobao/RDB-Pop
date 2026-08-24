# -*- coding: utf-8 -*-
"""30m 链 5 县修复: results30 密度 + population_count_30m, 乘法对齐面板。
- 定位: vec geometry (Albers) -> from_bounds 窗口 + geometry_mask
- factor = 面板目标 / (dens sum×0.0009) 或 (count sum)
- 金门 cap=min(p99*3,50000) + scale; 幂等 (|factor-1|<1e-4 skip)
用法: python _fix_30m_counties.py [--product dens|count] [--dry-run]
"""
import os, sys, shutil, warnings
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.windows import from_bounds
from rasterio.features import geometry_mask
import pandas as pd

warnings.filterwarnings('ignore')
VEC = r'F:\v11_work\vec\2020年全国常住人口县级矢量数据.gpkg'
PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
R30 = r'K:\人口密度论文\全国人口密度100米_30米_V11\results30'
C30 = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_30m'
ALBERS = '+proj=aea +lat_1=25 +lat_2=47 +lat_0=0 +lon_0=105 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs'
YEARS = list(range(2000, 2026))
NAMES = ['金门县', '简阳市', '孟津县', '旬阳县', '禄丰县']
PAD = 500


def fix_one(path, d, mask, win, target_pop, do_cap, is_count, dry):
    vals = d[mask & (d > 0)]
    if vals.size == 0:
        return None
    old_sum = vals.sum()
    if do_cap:
        p99 = np.percentile(vals, 99)
        cap = min(p99 * 3, 50000.0)
        over = vals > cap
        if over.any():
            excess = float((vals[over] - cap).sum())
            vals[over] = cap
            below = vals <= cap
            bv = vals[below]; bs = bv.sum()
            if bs > 0 and excess > 0:
                vals[below] = bv + bv / bs * excess
    cur_pop = vals.sum() if is_count else vals.sum() * 0.0009
    factor = target_pop / cur_pop if cur_pop > 0 else np.nan
    if not np.isfinite(factor):
        return None
    if abs(factor - 1.0) < 1e-4:
        return {'factor': 1.0, 'changed': False}
    d2 = d.copy()
    d2[mask & (d2 > 0)] = vals * factor
    d2[~mask] = d[~mask]
    if not dry:
        bak = path + '.bak_jy_km_fix'
        # 完整性校验: 半成品(<7GB)视为无效, 覆盖重备; 完整备份按 tif 去重(同一年只备一次)
        if not (os.path.exists(bak) and os.path.getsize(bak) > 7e9):
            shutil.copy2(path, bak)
        with rasterio.open(path, 'r+') as dst:
            dst.write(d2.astype('float32'), 1, window=win)
    return {'factor': factor, 'changed': True}


def main():
    dry = '--dry-run' in sys.argv
    product = 'dens'
    if '--product' in sys.argv:
        product = sys.argv[sys.argv.index('--product') + 1]
    is_count = product == 'count'
    src_dir = C30 if is_count else R30
    tpl = 'population_count_30m_v11_{y}.tif' if is_count else 'population_density_30m_v11_{y}.tif'
    tag = '[DRY] ' if dry else ''
    panel = pd.read_parquet(PANEL)
    g = gpd.read_file(VEC).to_crs(ALBERS)
    rows = []
    for nm in NAMES:
        geom = g[g['县级'] == nm].geometry.values[0]
        b = geom.bounds
        rows_by_year = []
        for y in YEARS:
            tgt = float(panel[(panel.base2020_name == nm) & (panel.year == y)].population_person.iloc[0])
            if tgt <= 0:
                continue
            path = os.path.join(src_dir, tpl.format(y=y))
            if not os.path.exists(path):
                continue
            with rasterio.open(path) as src:
                win = from_bounds(b[0]-PAD, b[1]-PAD, b[2]+PAD, b[3]+PAD, src.transform)
                win = win.intersection(from_bounds(*src.bounds, src.transform)).round_offsets().round_lengths()
                if win.width < 1 or win.height < 1:
                    continue
                d = src.read(1, window=win).astype('float64')
                tf = src.window_transform(win)
            mask = geometry_mask([geom], out_shape=d.shape, transform=tf, invert=True)
            r = fix_one(path, d, mask, win, tgt, nm == '金门县', is_count, dry)
            if r is None:
                continue
            if r['changed']:
                print(f'{tag}{nm} {y}: factor={r["factor"]:.5f} target={tgt:,.0f}', flush=True)
            rows.append({'county': nm, 'year': y, **r})
    if rows:
        pd.DataFrame(rows).to_csv(rf'F:\v11_work\reports\fix30m_{product}_{"dry" if dry else "run"}.csv',
                                  index=False, encoding='utf-8-sig')
    print(f'{tag}DONE -> reports/fix30m_{product}_{"dry" if dry else "run"}.csv')


if __name__ == '__main__':
    main()
