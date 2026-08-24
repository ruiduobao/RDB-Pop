# -*- coding: utf-8 -*-
"""V10 100m 整体审查 + 逐县读回守恒(26年×2850县, 标准 |err|<=0.1%) + 极端值审计。

按县窗口读 V10 100m 密度, 逐县计算: 人口总量(读回), 均值/最大值/p99.9,
>100k 与 >250k 人/km² 像元数; 与 unified_panel 县级目标对比守恒误差;
标记: |err|>0.1% 的县, max>1e6 的县, 以及历史问题县(金门/简阳等按名匹配)。

用法: python v10_review_anomalies.py [year ...]   (无参=全部 2000-2025)
输出: F:/v10_work/reports/review100_{year}.csv  (+ 每项 print 汇总)
注意: 需先完成全部 100m 生产; 30m 极端审计由 v10_validate_national.py 的 suspect_*.csv 承担。
"""
import os, sys, argparse, warnings, gc
# ---- 资源限制 (须在 import rasterio 之前) ----
os.environ['GDAL_CACHEMAX'] = '1500'
os.environ['GDAL_NUM_THREADS'] = '3'
os.environ['GDAL_DISABLE_READDIR_ON_OPEN'] = 'EMPTY_DIR'
import numpy as np, pandas as pd, geopandas as gpd, rasterio
from rasterio.windows import from_bounds, Window
from rasterio.features import geometry_mask
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import current_process as _cp
_cp()._inheriting = False
warnings.filterwarnings('ignore')

DATA = r'Z:/Mywork/论文/中国人口密度2000-2026/1.数据'
PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
V10_DIR = r'F:/v10_work/annual_density'
VEC = r'F:/v10_work/vec/2020年全国常住人口县级矢量数据.gpkg'
HKTW_MASK = r'F:\china_pop_v7_ts\20260724_104800_stage5678_r01\intermediate\hktw_union_mask_100m.tif'
OUT = r'F:/v10_work/reports'
PIX100 = 0.01
SANSHA_GROUP = [1, 2]; SANSHA_REP = 1
WATCH_NAMES = ['金门', '简阳', '三沙', '西沙', '南沙']   # 历史问题县关键词

def build_targets(year):
    panel = pd.read_parquet(PANEL)
    fr = panel[(panel.year == year) & panel.region.eq('mainland')].copy()
    max_id = int(fr.base2020_raster_id.max())
    targets = np.zeros(max_id + 1, dtype=np.float64)
    targets[fr.base2020_raster_id.astype(int).to_numpy()] = fr.population_person.astype(float).to_numpy()
    grp = [int(x) for x in SANSHA_GROUP]
    rep = SANSHA_REP
    vals = fr.loc[fr.base2020_raster_id.astype(int).isin(grp), 'population_person'].astype(float).to_numpy()
    positive = vals[vals > 0]
    total = float(positive[0]) if len(positive) else 0.0
    targets[grp] = 0.0
    targets[rep] = total
    return targets

_S = None; _GT = None; _GW = None; _GH = None; _HM = None
CODE2RID = {}
def _build_code2rid():
    """面板 base2020_code_str -> base2020_raster_id 映射（用 2020 年行）。"""
    panel = pd.read_parquet(PANEL)
    fr = panel[(panel.year == 2020) & panel.region.eq('mainland')]
    for _, r in fr.iterrows():
        c = str(r['base2020_code_str']).strip()
        if c and c not in ('nan', 'None', '不统计', '0'):
            CODE2RID[c] = int(r['base2020_raster_id'])

def init(year, tf, W, H):
    global _S, _GT, _GW, _GH, _HM
    _S = rasterio.open(os.path.join(V10_DIR, f'population_density_100m_v10_{year}.tif'))
    _GT = tf; _GW = W; _GH = H
    _HM = rasterio.open(HKTW_MASK)

def work(t):
    code, name, wkt_s, b = t
    from shapely import wkt as W
    geom = W.loads(wkt_s)
    try:
        w = from_bounds(*b, _GT).round_offsets().round_lengths()
        w = w.intersection(Window(0, 0, _GW, _GH)).round_offsets().round_lengths()
    except Exception:
        return None
    if w.width < 1 or w.height < 1:
        return None
    d = _S.read(1, window=w).astype(np.float64)
    tf = _S.window_transform(w)
    m = geometry_mask([geom], out_shape=d.shape, transform=tf, invert=True)
    hm = _HM.read(1, window=w)
    prot = (hm == 1) & m
    hktw_frac = float(prot.sum()) / float(max(int(m.sum()), 1))
    v = d[m & ~prot & (d > 0)]
    if len(v) == 0:
        return [code, name, 0.0, 0.0, 0.0, 0.0, 0, 0, hktw_frac]
    return [code, name,
            float(v.sum()) * PIX100,          # 读回人口(排除港台保护区)
            float(v.mean()), float(v.max()),
            float(np.percentile(v, 99.9)),
            int((v > 100000).sum()), int((v > 250000).sum()), hktw_frac]

def review_year(year):
    print(f'[{year}] 开始审查...', flush=True)
    with rasterio.open(os.path.join(V10_DIR, f'population_density_100m_v10_{year}.tif')) as s:
        GC = s.crs; GT = s.transform; GW, GH = s.width, s.height
    g = gpd.read_file(VEC).to_crs(GC.to_wkt())
    g = g[g['县级码'].astype(str).isin(['0', '不统计']) == False]
    tasks = [(str(r['县级码']), str(r['县级']), r.geometry.wkt, r.geometry.bounds) for _, r in g.iterrows()]
    rows = []
    with ProcessPoolExecutor(max_workers=4, initializer=init, initargs=(year, GT, GW, GH)) as ex:
        for i, f in enumerate(as_completed([ex.submit(work, t) for t in tasks])):
            r = f.result()
            if r:
                rows.append(r)
            if (i + 1) % 500 == 0:
                print(f'  [{year}] {i+1}/{len(tasks)}', flush=True)
    df = pd.DataFrame(rows, columns=['code', 'name', 'rb_pop', 'mean_dens', 'max_dens', 'p999', 'n_gt100k', 'n_gt250k', 'hktw_frac'])
    tgt = build_targets(year)
    rid = df['code'].map(lambda c: CODE2RID.get(str(c), np.nan))
    df['target'] = rid.map(lambda r: tgt[int(r)] if pd.notna(r) and int(r) < len(tgt) else np.nan)
    # 港台保护区占比 >= 50% 的县按港台口径处理, 不参与 mainland 守恒判定
    df.loc[df['hktw_frac'] >= 0.5, 'target'] = np.nan
    df['err_pct'] = (df['rb_pop'] - df['target']).abs() / df['target'].replace(0, np.nan) * 100
    df['watch'] = df['name'].apply(lambda n: any(k in str(n) for k in WATCH_NAMES))
    df.to_csv(os.path.join(OUT, f'review100_{year}.csv'), index=False, encoding='utf-8-sig')
    # ---- 汇总 ----
    err_bad = df[df['err_pct'] > 0.1]
    max_bad = df[df['max_dens'] > 1e6]
    print(f'[{year}] 县数={len(df)} 港台口径(跳过守恒)={int((df["hktw_frac"]>=0.5).sum())} '
          f'读回守恒|err|>0.1%: {len(err_bad)} '
          f'(max_err={df["err_pct"].max():.4f}%, mean={df["err_pct"].mean():.4f}%)', flush=True)
    if len(err_bad):
        print(err_bad.sort_values('err_pct', ascending=False).head(10)[['code', 'name', 'rb_pop', 'target', 'err_pct']].to_string(index=False), flush=True)
    print(f'[{year}] 全图 max_dens={df["max_dens"].max():.0f}; max>1e6 的县: {len(max_bad)}', flush=True)
    if len(max_bad):
        print(max_bad.sort_values('max_dens', ascending=False)[['name', 'max_dens']].head(10).to_string(index=False), flush=True)
    watch = df[df['watch']]
    if len(watch):
        print(f'[{year}] 历史问题县:')
        print(watch[['code', 'name', 'rb_pop', 'target', 'err_pct', 'max_dens']].to_string(index=False), flush=True)
    return df

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('years', nargs='*', type=int)
    a = ap.parse_args()
    years = a.years or list(range(2000, 2026))
    os.makedirs(OUT, exist_ok=True)
    _build_code2rid()
    for y in years:
        p = os.path.join(V10_DIR, f'population_density_100m_v10_{y}.tif')
        if not os.path.exists(p):
            print(f'[SKIP] {y} 缺失 {p}')
            continue
        review_year(y)
        gc.collect()
    print('全部审查完成 -> reports/review100_{year}.csv')

if __name__ == '__main__':
    main()
