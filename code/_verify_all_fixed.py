# -*- coding: utf-8 -*-
"""验证 5 修复县 (金门/简阳/孟津/旬阳/禄丰) 26 年 dens+count 对齐面板。"""
import os, json
import numpy as np
import rasterio
from rasterio.windows import Window
import pandas as pd

CID = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.4_全国人口密度100米_2026.07.08_第三版\中间数据\stage0_baseline\base2020_county_id_100m.tif'
PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
DEN = r'F:\v11_work\annual_density'
CNT = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_100m'
BBOX = json.load(open(r'F:\v11_work\reports\bbox_cache.json', encoding='utf-8'))
KNOWN = {'930': (32707, 32897, 39630, 39937), '865': (26799, 27422, 25526, 26197)}
NAMES = ['金门县', '简阳市', '孟津县', '旬阳县', '禄丰县']

panel = pd.read_parquet(PANEL)
rows = []
for nm in NAMES:
    tid = int(panel[panel.base2020_name == nm].base2020_raster_id.iloc[0])
    bbox = KNOWN.get(str(tid)) or tuple(BBOX[str(tid)])
    rmin, rmax, cmin, cmax = bbox
    w = cmax - cmin + 1; h = rmax - rmin + 1
    with rasterio.open(CID) as cds:
        m = cds.read(1, window=Window(cmin, rmin, w, h)) == tid
    for y in range(2000, 2026):
        pp = float(panel[(panel.base2020_name == nm) & (panel.year == y)].population_person.iloc[0])
        with rasterio.open(os.path.join(DEN, f'population_density_100m_v10_{y}.tif')) as ds:
            a = ds.read(1, window=Window(cmin, rmin, w, h)).astype('float64')
        dsum = float(a[m & (a > 0)].sum()) * 0.01
        with rasterio.open(os.path.join(CNT, f'population_count_100m_v11_{y}.tif')) as cs:
            c = cs.read(1, window=Window(cmin, rmin, w, h)).astype('float64')
        csum = float(c[m & (c > 0)].sum())
        ok = abs(dsum - pp) / pp < 1e-4 and abs(csum - pp) / pp < 1e-4
        rows.append({'county': nm, 'year': y, 'panel': pp, 'dens_pop': dsum, 'count_pop': csum,
                     'dens_err_pct': (dsum - pp) / pp * 100, 'count_err_pct': (csum - pp) / pp * 100, 'ok': ok})
df = pd.DataFrame(rows)
df.to_csv(r'F:\v11_work\reports\verify_all_fixed.csv', index=False, encoding='utf-8-sig')
bad = df[~df.ok]
print(f'检查 {len(df)} 条, 不一致 {len(bad)} 条')
print(df.groupby('county').agg(ok_all=('ok', 'all'), max_dens_err=('dens_err_pct', lambda s: s.abs().max()),
                               max_cnt_err=('count_err_pct', lambda s: s.abs().max())).to_string())
if len(bad):
    print(bad[['county', 'year', 'panel', 'dens_pop', 'count_pop']].to_string(index=False))
