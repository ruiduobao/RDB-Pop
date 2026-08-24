# -*- coding: utf-8 -*-
"""通用产物乘法修复: 对指定县 (按面板 base2020_name) 区域整体乘 factor 对齐面板。
- factor = 面板目标人口 / 产物当前人口 (dens: sum×0.01; count: sum 直接)
- 100m 定位用 county_id 栅格 bbox (find_bbox 缓存)
- 金门额外 cap 尖峰 (cap=min(p99*3,50000))
- 幂等: |factor-1|<1e-4 跳过
用法: python _fix_county_scale.py [--product dens|count] [--dry-run] [--counties 孟津县,旬阳县,禄丰县]
"""
import os, sys, shutil, json
import numpy as np
import rasterio
from rasterio.windows import Window
import pandas as pd

CID = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.4_全国人口密度100米_2026.07.08_第三版\中间数据\stage0_baseline\base2020_county_id_100m.tif'
PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
DEN = r'F:\v11_work\annual_density'
CNT = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_100m'
BBOX_CACHE = r'F:\v11_work\reports\bbox_cache.json'
YEARS = list(range(2000, 2026))
CAP_COUNTIES = {'金门县'}

def find_bbox(target_id):
    if os.path.exists(BBOX_CACHE):
        cache = json.load(open(BBOX_CACHE, encoding='utf-8'))
        if str(target_id) in cache:
            return tuple(cache[str(target_id)])
    rmin, rmax, cmin, cmax = 10**9, -1, 10**9, -1
    with rasterio.open(CID) as ds:
        h, w = ds.height, ds.width
        for r0 in range(0, h, 2048):
            for c0 in range(0, w, 2048):
                r1 = min(r0 + 2048, h); c1 = min(c0 + 2048, w)
                a = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0))
                if a is None: continue
                m = a == target_id
                if m.any():
                    rr, cc = np.where(m)
                    rmin = min(rmin, r0 + rr.min()); rmax = max(rmax, r0 + rr.max())
                    cmin = min(cmin, c0 + cc.min()); cmax = max(cmax, c0 + cc.max())
    bbox = (int(rmin), int(rmax), int(cmin), int(cmax))
    cache = json.load(open(BBOX_CACHE, encoding='utf-8')) if os.path.exists(BBOX_CACHE) else {}
    cache[str(target_id)] = list(bbox)
    json.dump(cache, open(BBOX_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    return bbox

def fix_one(path, d, m, win, target_pop, do_cap, is_count, dry):
    vals = d[m & (d > 0)]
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
    cur_pop = vals.sum() if is_count else vals.sum() * 0.01
    factor = target_pop / cur_pop if cur_pop > 0 else np.nan
    if not np.isfinite(factor):
        return None
    if abs(factor - 1.0) < 1e-4:
        return {'factor': 1.0, 'old_sum': old_sum, 'new_sum': vals.sum(), 'changed': False}
    new_vals = vals * factor
    d2 = d.copy()
    d2[m & (d2 > 0)] = new_vals
    d2[~m] = d[~m]
    if not dry:
        bak = path + '.bak_jy_km_fix'
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
        with rasterio.open(path, 'r+') as dst:
            dst.write(d2.astype('float32'), 1, window=Window(win[0], win[1], win[2], win[3]))
    return {'factor': factor, 'old_sum': old_sum, 'new_sum': new_vals.sum(), 'changed': True}

def main():
    dry = '--dry-run' in sys.argv
    product = 'dens'
    if '--product' in sys.argv:
        product = sys.argv[sys.argv.index('--product') + 1]
    counties = None
    if '--counties' in sys.argv:
        counties = sys.argv[sys.argv.index('--counties') + 1].split(',')
    panel = pd.read_parquet(PANEL)
    src_dir = DEN if product == 'dens' else CNT
    tpl = 'population_density_100m_v10_{y}.tif' if product == 'dens' else 'population_count_100m_v11_{y}.tif'
    is_count = (product == 'count')
    tag = '[DRY] ' if dry else ''
    rows = []
    meta = panel[['base2020_name', 'base2020_raster_id']].drop_duplicates()
    for _, mrow in meta.iterrows():
        nm = mrow['base2020_name']
        if counties and nm not in counties:
            continue
        if nm not in CAP_COUNTIES and counties is None:
            continue  # 默认只处理金门; 显式 --counties 才处理指定县
        tid = int(mrow['base2020_raster_id'])
        bbox = find_bbox(tid)
        rmin, rmax, cmin, cmax = bbox
        w = cmax - cmin + 1; h = rmax - rmin + 1
        with rasterio.open(CID) as cds:
            m = cds.read(1, window=Window(cmin, rmin, w, h)) == tid
        for y in YEARS:
            tgt = float(panel[(panel.base2020_name == nm) & (panel.year == y)].population_person.iloc[0])
            if tgt <= 0:
                continue
            path = os.path.join(src_dir, tpl.format(y=y))
            if not os.path.exists(path):
                continue
            with rasterio.open(path) as ds:
                d = ds.read(1, window=Window(cmin, rmin, w, h)).astype('float64')
            r = fix_one(path, d, m, (cmin, rmin, w, h), tgt, nm in CAP_COUNTIES, is_count, dry)
            if r is None:
                print(f'{tag}{nm} {y}: 无有效像素', flush=True); continue
            if r['changed']:
                print(f'{tag}{nm} {y}: factor={r["factor"]:.5f} sum {r["old_sum"]:,.0f}->{r["new_sum"]:,.0f} target={tgt:,.0f}', flush=True)
            rows.append({'county': nm, 'id': tid, 'year': y, **r})
    if rows:
        pd.DataFrame(rows).to_csv(rf'F:\v11_work\reports\fix_county_{product}_{"dry" if dry else "run"}.csv',
                                  index=False, encoding='utf-8-sig')
    print(f'{tag}DONE -> reports/fix_county_{product}_{"dry" if dry else "run"}.csv')

if __name__ == '__main__':
    main()
