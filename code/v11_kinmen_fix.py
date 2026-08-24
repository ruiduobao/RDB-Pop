# -*- coding: utf-8 -*-
"""V10 100m 金门县极端尖峰修复 (继承 V8 fix_p0_p1_batch.py P0 逻辑)

背景:
  V8 曾对金门县做 cap=min(p99*3, 50000) 截顶重分配 (.bak_kinmen_fix)。
  V10 直接继承 V8 锚点但未带该数据级修复, 金门 max 可达 181 万/km²。
  本脚本对 V10 26 年做同款修复: 超过 cap 的像素截顶, 差额按比例重分配
  到未截顶的有效像素, 保持县内总量守恒 (验证 |err|<=0.01%)。

用法: python v10_kinmen_fix.py [--dry-run] [years ...]  (无年份=全部 2000-2025)
输出: 每县每年一行 + reports/kinmen_fix_result.csv
"""
import os, sys, argparse, warnings, shutil
import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from rasterio.windows import from_bounds
from rasterio.features import geometry_mask

warnings.filterwarnings('ignore')
os.environ['GDAL_CACHEMAX'] = '1500'
os.environ['GDAL_NUM_THREADS'] = '3'
os.environ['GDAL_DISABLE_READDIR_ON_OPEN'] = 'EMPTY_DIR'

VEC = r'F:/v11_work/vec/2020年全国常住人口县级矢量数据.gpkg'
ANNUAL = r'F:/v11_work/annual_density'
REPORTS = r'F:/v11_work/reports'
ALBERS = '+proj=aea +lat_1=25 +lat_2=47 +lat_0=0 +lon_0=105 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs'
NODATA = 0.0
FIX_COUNTIES = ['金门县']          # 港台口径县, 港台面板总量守恒由修复自身保持

def read_window(path, bounds, pad=500):
    with rasterio.open(path) as src:
        win = from_bounds(bounds[0]-pad, bounds[1]-pad,
                          bounds[2]+pad, bounds[3]+pad, src.transform)
        win = win.round_offsets().round_lengths()
        full = from_bounds(*src.bounds, src.transform)
        try:
            win = win.intersection(full).round_offsets().round_lengths()
        except Exception:
            return None, None, None
        if win.width < 1 or win.height < 1:
            return None, None, None
        data = src.read(1, window=win)
        tf = src.window_transform(win)
    return data, win, tf

def get_mask(geom, shape, tf):
    return geometry_mask([geom], out_shape=shape, transform=tf, invert=True)

def fix_county_year(rpath, geom, bounds, dry_run):
    d, w, tf = read_window(rpath, bounds, pad=500)
    if d is None:
        return None
    mask = get_mask(geom, d.shape, tf)
    vals = d.copy().astype(np.float64)
    in_poly = vals[mask]
    valid = in_poly[in_poly > NODATA]
    if len(valid) == 0:
        return None
    old_sum = valid.sum(); old_max = valid.max(); old_median = np.median(valid)
    old_p99 = np.percentile(valid, 99)
    cap = min(old_p99 * 3, 50000.0)
    if old_max <= cap:
        return {'capped': 0, 'old_max': old_max, 'new_max': old_max,
                'old_median': old_median, 'new_median': old_median,
                'err_pct': 0.0, 'skipped': True}
    capped = vals.copy()
    over_mask = mask & (capped > cap)
    n_over = int(over_mask.sum())
    excess_total = float((capped[over_mask] - cap).sum())
    capped[over_mask] = cap
    below_mask = mask & (capped > NODATA) & (capped <= cap)
    n_below = int(below_mask.sum())
    if n_below > 0 and excess_total > 0:
        below_vals = capped[below_mask]
        below_sum = below_vals.sum()
        if below_sum > 0:
            capped[below_mask] += below_vals / below_sum * excess_total
    new_valid = capped[mask]
    new_valid = new_valid[new_valid > NODATA]
    new_sum = new_valid.sum()
    pop_err = abs(new_sum - old_sum) / old_sum * 100 if old_sum > 0 else 0.0
    new_max = new_valid.max() if len(new_valid) else 0.0
    if not dry_run:
        bak = rpath + '.bak_kinmen_fix'
        if not os.path.exists(bak):
            shutil.copy2(rpath, bak)
        d_fixed = capped.astype(np.float32)
        d_fixed[~mask] = d[~mask]
        with rasterio.open(rpath, 'r+') as dst:
            dst.write(d_fixed, 1, window=w)
    return {'capped': n_over, 'old_max': float(old_max), 'new_max': float(new_max),
            'old_median': float(old_median), 'new_median': float(np.median(new_valid)),
            'err_pct': float(pop_err), 'skipped': False}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('years', nargs='*', type=int)
    a = ap.parse_args()
    years = a.years or list(range(2000, 2026))
    os.makedirs(REPORTS, exist_ok=True)
    gdf = gpd.read_file(VEC).to_crs(ALBERS)
    logs = []
    for nm in FIX_COUNTIES:
        m = gdf[gdf['县级'] == nm]
        if len(m) == 0:
            print(f'  [WARN] {nm} 不在矢量中', flush=True)
            continue
        geom = m.geometry.values[0]; bounds = geom.bounds
        print(f'=== {nm} ===', flush=True)
        for yr in years:
            rpath = os.path.join(ANNUAL, f'population_density_100m_v10_{yr}.tif')
            if not os.path.exists(rpath):
                print(f'  {yr}: [SKIP] 缺失', flush=True)
                continue
            r = fix_county_year(rpath, geom, bounds, a.dry_run)
            if r is None:
                print(f'  {yr}: [SKIP] 无有效像素', flush=True)
                continue
            tag = '[dry-run]' if a.dry_run else ''
            if r['skipped']:
                print(f'  {yr}: 无需修复 (max={r["old_max"]:.0f} <= cap)', flush=True)
            else:
                print(f'  {yr}{tag}: max {r["old_max"]:.0f} -> {r["new_max"]:.0f}, '
                      f'capped {r["capped"]}px, med {r["old_median"]:.0f} -> {r["new_median"]:.0f}, '
                      f'err={r["err_pct"]:.6f}%', flush=True)
            logs.append({'county': nm, 'year': yr, 'dry_run': a.dry_run, **{k: v for k, v in r.items() if k != 'skipped'}})
    if logs:
        pd.DataFrame(logs).to_csv(os.path.join(REPORTS, 'kinmen_fix_result.csv'),
                                  index=False, encoding='utf-8-sig')
    print('完成 -> reports/kinmen_fix_result.csv')

if __name__ == '__main__':
    main()
