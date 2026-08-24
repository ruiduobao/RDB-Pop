# -*- coding: utf-8 -*-
"""V11 100m 产物修复: 简阳(865) 2000-2013 区域乘法对齐新面板; 金门(930) 26 年 cap 尖峰 + 总量对齐面板。
- 只改对应县区域 (county_id mask), 其他区域不变
- factor = 面板目标总人口 / (prod_sum * 0.01)  [密度单位 人/km², 100m 像元=0.01km²]
- 金门: 先 cap=min(p99*3, 50000) 截顶重分配(守恒), 再乘 factor
- 支持 --scale 100m(count) | 30m(dens) 与 --product dens|count
用法: python _fix_100m_kmjy.py [--product dens|count] [--dry-run]
"""
import os, sys, shutil
import numpy as np
import rasterio
from rasterio.windows import Window
import pandas as pd

CID = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.4_全国人口密度100米_2026.07.08_第三版\中间数据\stage0_baseline\base2020_county_id_100m.tif'
PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
DEN100 = r'F:\v11_work\annual_density'
CNT100 = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_100m'
YEARS = list(range(2000, 2026))
BBOX = {930: (32707, 32897, 39630, 39937), 865: (26799, 27422, 25526, 26197)}
CAP_MAX = 50000.0
PIX_AREA = 0.01  # 100m 像元面积 km²

def get_targets():
    panel = pd.read_parquet(PANEL)
    t = {}
    for tid, nm in [(930, '金门县'), (865, '简阳市')]:
        t[tid] = {}
        sub = panel[(panel.base2020_raster_id == float(tid))]
        for _, r in sub.iterrows():
            t[tid][int(r.year)] = float(r.population_person)
    return t

def read_county(src_dir, year, tid, name_tpl):
    p = os.path.join(src_dir, name_tpl.format(y=year))
    rmin, rmax, cmin, cmax = BBOX[tid]
    with rasterio.open(p) as ds, rasterio.open(CID) as cds:
        w = cmax - cmin + 1; h = rmax - rmin + 1
        d = ds.read(1, window=Window(cmin, rmin, w, h)).astype('float64')
        m = cds.read(1, window=Window(cmin, rmin, w, h)) == tid
    return p, d, m, (cmin, rmin, w, h)

def fix_year(path, d, m, win, tid, target_pop, do_cap, dry, is_count=False):
    vals = d[m & (d > 0)]
    if vals.size == 0:
        return None
    old_sum = vals.sum()
    if do_cap:
        p99 = np.percentile(vals, 99)
        cap = min(p99 * 3, CAP_MAX)
        over = vals > cap
        if over.any():
            excess = float((vals[over] - cap).sum())
            vals[over] = cap
            below = vals <= cap
            bv = vals[below]
            bs = bv.sum()
            if bs > 0 and excess > 0:
                vals[below] = bv + bv / bs * excess
    # 总量对齐: count 产品 sum 即总人口; dens 产品总人口 = sum × 像元面积
    cur_pop = vals.sum() if is_count else vals.sum() * PIX_AREA
    factor = target_pop / cur_pop
    if abs(factor - 1.0) < 1e-4:
        return {'factor': 1.0, 'old_sum': old_sum, 'new_sum': vals.sum(),
                'target_pop': target_pop, 'cap': None}
    new_vals = vals * factor
    new_sum = new_vals.sum()
    # 写回
    d2 = d.copy()
    d2[m & (d2 > 0)] = new_vals
    d2[~m] = d[~m]  # 其他区域保持原样
    if not dry:
        bak = path + '.bak_jy_km_fix'
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
        with rasterio.open(path, 'r+') as dst:
            dst.write(d2.astype('float32'), 1, window=Window(win[0], win[1], win[2], win[3]))
    return {'factor': factor, 'old_sum': old_sum, 'new_sum': new_sum,
            'target_pop': target_pop, 'cap': cap if do_cap else None}

def main():
    dry = '--dry-run' in sys.argv
    product = 'dens'
    if '--product' in sys.argv:
        product = sys.argv[sys.argv.index('--product') + 1]
    tgt = get_targets()
    tag = '[DRY] ' if dry else ''
    rows = []
    for tid, nm in [(930, '金门县'), (865, '简阳市')]:
        for y in YEARS:
            # 简阳 2014+ 不动 (面板/产物已正常)
            if tid == 865 and y >= 2014:
                continue
            target = tgt[tid].get(y)
            if target is None or target <= 0:
                continue
            if product == 'dens':
                src_dir = DEN100; tpl = 'population_density_100m_v10_{y}.tif'
            else:
                src_dir = CNT100; tpl = 'population_count_100m_v11_{y}.tif'
            path, d, m, win = read_county(src_dir, y, tid, tpl)
            do_cap = (tid == 930)
            r = fix_year(path, d, m, win, tid, target, do_cap, dry, is_count=(product == 'count'))
            if r is None:
                print(f'{tag}{nm} {y}: 无有效像素', flush=True); continue
            print(f'{tag}{nm} {y}: factor={r["factor"]:.5f} sum {r["old_sum"]:,.0f}->{r["new_sum"]:,.0f} '
                  f'target={r["target_pop"]:,.0f} cap={r["cap"] if r["cap"] else "-"}', flush=True)
            rows.append({'county': nm, 'id': tid, 'year': y, **r})
    if rows:
        pd.DataFrame(rows).to_csv(rf'F:\v11_work\reports\fix100m_{product}_{"dry" if dry else "run"}.csv',
                                  index=False, encoding='utf-8-sig')
    print(f'{tag}DONE -> reports/fix100m_{product}_{"dry" if dry else "run"}.csv')

if __name__ == '__main__':
    main()
