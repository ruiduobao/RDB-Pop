# -*- coding: utf-8 -*-
"""V10 30m 轻量读回守恒校验(Windows 多进程安全): 对盘上 30m 逐县读回求和, 对照 diag_all_{year} 的 target。
仅读 30m, 并行。退出码: 存在|err|>1% 县 -> 1, 否则 0。
注意: Windows spawn 下 worker 重新 import 本模块, 故网格信息经 initargs 传入, 主代码在 __main__ 保护内。
用法: python v10_verify_conservation.py <year>
"""
import os, sys, warnings
# ---- 资源限制 (须在 import rasterio 之前) ----
os.environ['GDAL_CACHEMAX'] = '1500'
os.environ['GDAL_NUM_THREADS'] = '3'
os.environ['GDAL_DISABLE_READDIR_ON_OPEN'] = 'EMPTY_DIR'
import numpy as np, pandas as pd, geopandas as gpd, rasterio
from rasterio.windows import from_bounds, Window
from rasterio.features import geometry_mask
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import current_process as _cp
_cp()._inheriting = False  # fix Py3.9 spawn: worker runpy 跑本 module 时 _inheriting=True, 其内再 spawn 会报 freeze_support
warnings.filterwarnings('ignore')
DATA=r'Z:/Mywork/论文/中国人口密度2000-2026/1.数据'
F30=lambda y: os.path.join(r'K:/人口密度论文/全国人口密度100米_30米_V11/results30',f'population_density_30m_v11_{y}.tif')
VEC=r'F:/v11_work/vec/2020年全国常住人口县级矢量数据.gpkg'
DIAG=r'F:/v11_work/diag30'; OUTK=r'F:/v11_work/reports'
_S=None; _GT=None; _GW=None; _GH=None
def init(y, tf, W, H):
    global _S,_GT,_GW,_GH; _S=rasterio.open(F30(y)); _GT=tf; _GW=W; _GH=H
def work(t):
    code,wkt_s,b=t
    from shapely import wkt as W
    geom=W.loads(wkt_s)
    try:
        w=from_bounds(*b,_GT).round_offsets().round_lengths(); w=w.intersection(Window(0,0,_GW,_GH)).round_offsets().round_lengths()
    except Exception: return (code,np.nan)
    if w.width<1 or w.height<1: return (code,np.nan)
    d=_S.read(1,window=w); tf=_S.window_transform(w)
    m=geometry_mask([geom],out_shape=d.shape,transform=tf,invert=True)
    rb=float(d[m & (d>0)].sum())*0.0009
    return (code,rb)
def main():
    os.makedirs(OUTK,exist_ok=True)
    year=int(sys.argv[1])
    tgt=pd.read_csv(os.path.join(DIAG,f'diag_all_{year}.csv')); tgt=dict(zip(tgt['code'].astype(str),tgt['target']))
    with rasterio.open(F30(year)) as s: GC=s.crs; GT=s.transform; GW,GH=s.width,s.height
    g=gpd.read_file(VEC).to_crs(GC.to_wkt())
    # 过滤"不统计"县(县级码=0 或 '不统计': 西沙/南沙/港澳等, 矢量与 diag 互不对应, 必报 |err|>1%)
    g=g[g['县级码'].astype(str).isin(['0','不统计'])==False]
    tasks=[(str(r['县级码']),r.geometry.wkt,r.geometry.bounds) for _,r in g.iterrows()]
    rows=[]
    with ProcessPoolExecutor(max_workers=4,initializer=init,initargs=(year,GT,GW,GH)) as ex:
        for r in as_completed([ex.submit(work,t) for t in tasks]): rows.append(r.result())
    rb=pd.DataFrame(rows,columns=['code','rb'])
    m=rb.merge(pd.DataFrame(list(tgt.items()),columns=['code','target']),on='code')
    m['err_pct']=(m['rb']-m['target']).abs()/m['target'].replace(0,np.nan)*100
    bad=m[m['err_pct']>1.0].sort_values('err_pct',ascending=False)
    print(f'[{year}] 校验县 {len(m)}; 读回守恒 |err|>1%: {len(bad)}; max={m["err_pct"].max():.3f}% mean={m["err_pct"].mean():.3f}%')
    if len(bad): print(bad.head(15).to_string(index=False))
    m.to_csv(os.path.join(OUTK,f'verify30_conservation_{year}.csv'),index=False,encoding='utf-8-sig')
    sys.exit(1 if len(bad) else 0)
if __name__=='__main__':
    main()
