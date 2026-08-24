# -*- coding: utf-8 -*-
"""V10 30m 全国验证(Windows 多进程安全): (A) 逐县 diag 守恒汇总(免费); (B) 栅格审计(并行只读):
   逐县 R(30m->100m vs V10 100m 先验), max30, 建成率, 有效%, 读回守恒 cons_rb%。
   网格信息经 initargs 传入 worker; 主代码在 __main__ 保护内。
用法: python v10_validate_national.py [year]  默认 2020
"""
import os, sys, warnings, glob
# ---- 资源限制 (须在 import rasterio 之前) ----
os.environ['GDAL_CACHEMAX'] = '1500'
os.environ['GDAL_NUM_THREADS'] = '3'
os.environ['GDAL_DISABLE_READDIR_ON_OPEN'] = 'EMPTY_DIR'
import numpy as np, pandas as pd, geopandas as gpd, rasterio
from rasterio.windows import from_bounds, Window
from rasterio.warp import reproject, Resampling
from rasterio.features import geometry_mask
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import current_process as _cp
_cp()._inheriting = False  # fix Py3.9 spawn: worker runpy 跑本 module 时 _inheriting=True, 其内再 spawn 会报 freeze_support
warnings.filterwarnings('ignore')
DATA=r'Z:/Mywork/论文/中国人口密度2000-2026/1.数据'
_F30=r'K:/人口密度论文/全国人口密度100米_30米_V11/results30'; _F100=r'F:/v11_work/annual_density'
def F30(y):
    f=os.path.join(_F30,f'population_density_30m_v11_{y}.tif')
    return f if os.path.exists(f) else os.path.join(r'F:/v11_work/results30',f'population_density_30m_v11_{y}.tif')
def D100(y):
    return os.path.join(_F100,f'population_density_100m_v10_{y}.tif')
def CLCD(y):
    f=os.path.join(r'F:/v9_30m_work/clcd_30m',f'CLCD_v01_{y}_albert.tif')
    return f if os.path.exists(f) else os.path.join(DATA,f'2.1_CLCD土地覆盖数据/30米/CLCD_v01_{y}_albert.tif')
VEC=r'F:/v11_work/vec/2020年全国常住人口县级矢量数据.gpkg'
DIAG=r'F:/v11_work/diag30'; OUTK=r'F:/v11_work/reports/validation30'
PASTORAL={'西藏自治区','青海省','新疆维吾尔自治区','内蒙古自治区'}
_S30=_S100=_SC=_GT=_GC=None
def init(y, GT, GC):
    global _S30,_S100,_SC,_GT,_GC; _S30=rasterio.open(F30(y)); _S100=rasterio.open(D100(y)); _SC=rasterio.open(CLCD(y)); _GT=GT; _GC=GC
def work(t):
    code,name,prov,wkt_s,b=t
    from shapely import wkt as W
    geom=W.loads(wkt_s)
    try:
        w30=from_bounds(*b,_GT).round_offsets().round_lengths(); w30=w30.intersection(Window(0,0,_S30.width,_S30.height)).round_offsets().round_lengths()
    except Exception: return None
    if w30.width<1 or w30.height<1: return None
    d30=_S30.read(1,window=w30); tf30=_S30.window_transform(w30)
    m30=geometry_mask([geom],out_shape=d30.shape,transform=tf30,invert=True)
    if m30.sum()==0: return None
    w100=from_bounds(b[0]-200,b[1]-200,b[2]+200,b[3]+200,_S100.transform).round_offsets().round_lengths()
    w100=w100.intersection(from_bounds(*_S100.bounds,_S100.transform)).round_offsets().round_lengths()
    d100=_S100.read(1,window=w100); tf100=_S100.window_transform(w100)
    m100=geometry_mask([geom],out_shape=d100.shape,transform=tf100,invert=True)
    agg=np.zeros(d100.shape,dtype='float32')
    reproject(source=d30,destination=agg,src_transform=tf30,src_crs=_GC,dst_transform=tf100,dst_crs=_GC,src_nodata=0,dst_nodata=0,resampling=Resampling.average)
    v100=d100[m100&(d100>0)]; a=agg[m100&(d100>0)]
    R=float(np.corrcoef(v100,a)[0,1]) if (len(v100)>10 and v100.std()>0 and a.std()>0) else np.nan
    v30=d30[m30]; v30p=v30[v30>0]
    wc=from_bounds(*b,_SC.transform).round_offsets().round_lengths(); wc=wc.intersection(from_bounds(*_SC.bounds,_SC.transform)).round_offsets().round_lengths()
    clcd=_SC.read(1,window=wc); tfc=_SC.window_transform(wc)
    mc=geometry_mask([geom],out_shape=clcd.shape,transform=tfc,invert=True)
    cc=clcd[mc]; bf=float((cc==8).sum())/max(int(mc.sum()),1)
    mx=float(v30p.max()) if len(v30p) else 0.0
    rb=float(d30[m30 & (d30>0)].sum())*0.0009; t100=float(v100.sum())*0.01
    cons=(rb-t100)/t100*100 if t100>0 else np.nan
    return [code,name,prov,round(R,3),round(mx),round(bf,4),round(len(v30p)/max(int(m30.sum()),1)*100,1),round(rb),round(cons,3)]
def main():
    os.makedirs(OUTK,exist_ok=True)
    year=int(sys.argv[1]) if len(sys.argv)>1 else 2020
    # (A) diag 守恒汇总
    print('(A) 守恒(来自 diag)...')
    dfs=[]
    for f in glob.glob(os.path.join(DIAG,'diag_all_*.csv')):
        d=pd.read_csv(f); d['year']=int(os.path.basename(f).split('_')[-1].split('.')[0]); dfs.append(d)
    if dfs:
        da=pd.concat(dfs); da['err_pct']=(da['written']-da['target']).abs()/da['target'].replace(0,np.nan)*100
        summ=da.groupby('year')['err_pct'].agg(['max','mean']).round(4); print(summ)
        summ.to_csv(os.path.join(OUTK,'conservation_per_year.csv'))
        worst=da.sort_values('err_pct',ascending=False).head(10)[['code','name','year','target','written','err_pct']]
        print('worst 10:'); print(worst.to_string(index=False)); worst.to_csv(os.path.join(OUTK,'conservation_worst10.csv'),index=False,encoding='utf-8-sig')
    # (B) 栅格审计
    print(f'(B) 栅格审计 year={year} (并行只读)...')
    with rasterio.open(F30(year)) as s: GC=s.crs; GT=s.transform
    g=gpd.read_file(VEC).to_crs(GC.to_wkt())
    # 过滤"不统计"县(县级码=0 或 '不统计': 西沙/南沙/港澳等, 与 diag 不对应)
    g=g[g['县级码'].astype(str).isin(['0','不统计'])==False]
    tasks=[(str(r['县级码']),str(r['县级']),str(r['省级']),r.geometry.wkt,r.geometry.bounds) for _,r in g.iterrows()]
    rows=[]
    with ProcessPoolExecutor(max_workers=4,initializer=init,initargs=(year,GT,GC)) as ex:
        futs=[ex.submit(work,t) for t in tasks]
        for i,f in enumerate(as_completed(futs)):
            r=f.result()
            if r: rows.append(r)
            if (i+1)%500==0: print(f'   {i+1}/{len(tasks)}')
    df=pd.DataFrame(rows,columns=['code','name','prov','R','max30','built_frac','valid_pct','rb_pop','cons_rb%'])
    df.to_csv(os.path.join(OUTK,f'audit_{year}.csv'),index=False,encoding='utf-8-sig')
    print(f'审计县 {len(df)}; R 中位={df["R"].median():.3f} 均值={df["R"].mean():.3f} (R<0.5 占 {(df["R"]<0.5).mean()*100:.1f}%)')
    badc=df[df['cons_rb%'].abs()>1.0].sort_values('cons_rb%',key=abs,ascending=False)
    print(f'读回守恒|err|>1% 的县: {len(badc)}')
    if len(badc): print(badc.head(15)[['code','name','cons_rb%','rb_pop']].to_string(index=False))
    sus=df[(df['max30']>300000)&(df['built_frac']<0.01)&(~df['prov'].isin(PASTORAL))]
    print(f'疑似异常(高尖峰+低建成+非牧区): {len(sus)}')
    if len(sus): print(sus.sort_values('max30',ascending=False).head(20).to_string(index=False))
    sus.to_csv(os.path.join(OUTK,f'suspect_{year}.csv'),index=False,encoding='utf-8-sig')
    print('-> validation30/', f'audit_{year}.csv suspect_{year}.csv')
if __name__=='__main__':
    main()
