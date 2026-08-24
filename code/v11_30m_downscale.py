# -*- coding: utf-8 -*-
"""V11 全国 30m 人口密度 — 降尺度细化引擎 (county-only, V10 引擎 + 水系/道路固态要素)

方法: V11 100m 守恒密度作先验 × 30m dasymetric 权重(CLCD逐年 + CNBH建筑高 + 哥白尼坡度
      + 水系距离 + 道路距离), 县级精确守恒分配到 30m 像素。逐县循环, 多年共享静态 30m 协变量。

相对 V10 引擎 (v10_30m_downscale.py) 的改动:
  1. 先验换为 V11 100m: F:/v11_work/annual_density/population_density_100m_v11_{y}.tif
  2. 新增水系/道路准静态因子 (§ spec 2026-08-09, 参数可调待定稿):
       road_factor  = 1 + 0.5 * exp(-d_road / 1000)   # 距道路 1km 内提权 ≤1.5 倍
       river_factor = 1 + 0.3 * exp(-d_river / 500)   # 距主要河流 500m 内提权 ≤1.3 倍
     base = base * road_factor * river_factor (在 ×slope_factor 之后, 受 (clcd>0) 约束)
  3. 距离栅格 = 全量道路/全量河流矢量分块生成的 30m Albers 欧氏距离 (v11_static_factors.py),
     存放 F:/v11_work/static30/ (road_dist_30m_albers.tif / river_dist_30m_albers.tif)
  4. 其余 (CAP_DENS、cap_alloc、块归一化 B=3、读-改-写、分块进程驱动) 与 V10 一致。

canonical 30m 网格 = CLCD30m 原生 Albers 30m 网格 (与 V9/V10 一致)。
静态坡度/CNBH 复用 F:/v9_30m_work/static30/ 预 warp 产物 (不重复 warp)。

用法:
  试点:     python v11_30m_downscale.py --mode pilot --counties 南山区 简阳市 改则县 --years 2020
  全国单年: python v11_30m_downscale.py --mode all --years 2020
  分块:     --create-only / --county-start / --county-stop / --diag-out / --diag-append (run_year 驱动)
"""
import os, sys, time, argparse, warnings, subprocess
# ---- 资源限制 (每进程, 须在 import rasterio 之前) ----
os.environ['GDAL_CACHEMAX'] = '1500'              # GDAL 块缓存 ≤1.5 GB
os.environ['GDAL_NUM_THREADS'] = '4'               # GDAL I/O 线程 ≤4 (配合 3 年并行 = 15 线程)
os.environ['GDAL_DISABLE_READDIR_ON_OPEN'] = 'EMPTY_DIR'
import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from rasterio.windows import from_bounds, Window, transform as win_transform, bounds as wbounds
from rasterio.features import geometry_mask
from rasterio.warp import reproject, transform_bounds, Resampling

warnings.filterwarnings('ignore')

DATA = r'Z:/Mywork/论文/中国人口密度2000-2026/1.数据'
CLCD_DIR = os.path.join(DATA, '2.1_CLCD土地覆盖数据/30米')
SLO30_4326 = os.path.join(DATA, '2.3_DEM坡度坡向/30米分辨率/全国坡度数据/全国哥白尼坡度数据.tif')
CNBH30_4326 = os.path.join(DATA, '2.2_CNBH_10m/CNBH30m中国区域并镶嵌/CNBH30m_China_EPSG4326.tif')
# ---- V11 先验 100m 密度 (annual_density) ----
DENS100 = r'F:/v11_work/annual_density'
# F盘 SSD 加速层: 复用 V9 已 staged 的静态/CLCD (V11 不重复 warp/拷贝)
F_CLCD = r'F:/v9_30m_work/clcd_30m'
_VEC_Z = os.path.join(DATA, '0_整理后的面板数据/3.县级三普完整_2000,2010,2020/矢量匹配/矢量/2020年全国常住人口县级矢量数据.gpkg')
_VEC_F = r'F:/v11_work/vec/2020年全国常住人口县级矢量数据.gpkg'
VEC2020 = _VEC_F if os.path.exists(_VEC_F) else _VEC_Z
WORK = r'F:/v11_work'
# §V11-fix2 (2026-08-10): 重跑产物直写 K 盘 (F 盘可用 <30GB, 无法容纳 336GB 全量;
# 上次全量同为 K 盘直跑 9 波 6.2h)。diag 仍写 F 盘。
# §V11-2000-2005重跑 (2026-08-11, 理塘条带=旧100m先验版本): 临时 F 盘输出,
# 每年完成后移动到 K 盘 results30 (用户指定"F盘跑, 跑完一年移一年")。
# 2026-08-11 21:02 重跑完成并定稿 (6 年全部移入 K 盘), 已恢复 K 盘直跑。
OUT_F = r'K:/人口密度论文/全国人口密度100米_30米_V11/results30'; STATIC_V9 = r'F:/v9_30m_work/static30'; STATIC_V11 = os.path.join(WORK, 'static30'); DIAG = os.path.join(WORK, 'diag30')
for d in (OUT_F, DIAG): os.makedirs(d, exist_ok=True)

PIX30 = 0.0009; PIX100 = 0.01
CAP_DENS = 250000.0   # 物理上限 人/km² (≈225人/30m像素); 与 V9 一致
CLS_W = {1:0.10, 8:1.0}   # 不透水=1, 耕地=0.10; 林/草/水/荒/雪=0 (牧区->回落先验)

# ---- §V11-30m 水系/道路因子默认参数 (spec 2026-08-09, 参数可调, 需用户确认定稿) ----
ROAD_A = 0.5; ROAD_D0 = 1000.0    # road_factor = 1 + 0.5*exp(-d_road/1000), 1km 内提权 ≤1.5×
RIVER_A = 0.3; RIVER_D0 = 500.0   # river_factor = 1 + 0.3*exp(-d_river/500), 500m 内提权 ≤1.3×

_clcd_ref = os.path.join(CLCD_DIR, 'CLCD_v01_2020_albert.tif')
with rasterio.open(_clcd_ref) as _s:
    GRID_T = _s.transform; GRID_H, GRID_W = _s.shape; GRID_CRS = _s.crs
GRID_WKT = GRID_CRS.to_wkt()
_l = GRID_T.c; _t = GRID_T.f; _r = GRID_T.c + GRID_W*GRID_T.a; _b = GRID_T.f + GRID_H*GRID_T.e
GRID_BOUNDS = (_l, _b, _r, _t)
print(f'GRID 30m {GRID_W}x{GRID_H} bounds=({_l:.0f},{_b:.0f},{_r:.0f},{_t:.0f})')

SLO30A = os.path.join(STATIC_V9, 'slope_30m_albers.tif')
CNBH30A = os.path.join(STATIC_V9, 'cnbh_30m_albers.tif')
ROAD30A = os.path.join(STATIC_V11, 'road_dist_30m_albers.tif')
RIVER30A = os.path.join(STATIC_V11, 'river_dist_30m_albers.tif')

def clcd_path(y):
    f = os.path.join(F_CLCD, f'CLCD_v01_{y}_albert.tif')
    return f if os.path.exists(f) else os.path.join(CLCD_DIR, f'CLCD_v01_{y}_albert.tif')
def dens_path(y):
    # V11 stage56 产物沿用 V10 命名 (population_density_100m_v10_{y}.tif)
    return os.path.join(DENS100, f'population_density_100m_v10_{y}.tif')

def gdalwarp(src, dst, resamp, src_nodata, dst_nodata, dtype):
    if os.path.exists(dst): return
    cmd = ['gdalwarp', '-overwrite', '-t_srs', GRID_WKT,
           '-te', str(_l), str(_b), str(_r), str(_t),
           '-tr', '30', '30', '-r', resamp,
           '-srcnodata', str(src_nodata), '-dstnodata', str(dst_nodata),
           '-ot', dtype, '-co', 'COMPRESS=DEFLATE', '-co', 'BIGTIFF=YES',
           '-co', 'TILED=YES', '-co', 'BLOCKXSIZE=512', '-co', 'BLOCKYSIZE=512',
           '-multi', '-wm', '4000', '--config', 'GDAL_CACHEMAX', '2000', src, dst]
    print('  warp:', os.path.basename(dst), '...')
    t0 = time.time(); subprocess.run(cmd, check=True, capture_output=True)
    print(f'    done {time.time()-t0:.0f}s')

def prepare_static():
    print('准备静态 30m Albers 协变量 (4326 -> Albers)...')
    gdalwarp(SLO30_4326, SLO30A, 'average', -9999, -9999, 'Float32')
    gdalwarp(CNBH30_4326, CNBH30A, 'average', 0, 0, 'Float32')
    print('静态准备完成。')

def slope_factor(s):
    s = np.where(s < -900, 0.0, s)
    return np.where(s > 35, np.clip(1.0-(s-35.0)/20.0, 0.05, 1.0), 1.0)

def build_weight(clcd, cnbh, slope, road_dist=None, river_dist=None):
    """§8.1.5 防复发版: CNBH>10m 高建筑提权 (hi 项), 从源头避免园区低值洼地。
    §V11: 新增水系/道路因子 (准静态, 默认参数 ROAD_A/ROAD_D0/RIVER_A/RIVER_D0, 可调)。
    距离栅格 nd=-9999 (无要素块), 先归 0 避免负值进 exp。"""
    base = np.zeros_like(clcd, dtype=np.float64)
    for c, w in CLS_W.items(): base += (clcd == c) * w
    cnbh_n = np.clip(cnbh/30.0, 0.0, 1.5)              # 建筑高增强封顶
    hi = (cnbh > 10.0).astype(np.float64)              # §8.1.5: 高建筑(+1 权重项)
    base = base * (1.0 + 0.3*cnbh_n + hi) * slope_factor(slope) * (clcd > 0)
    if road_dist is not None:
        d = np.where(road_dist < 0, 0.0, road_dist)
        base = base * (1.0 + ROAD_A * np.exp(-d / ROAD_D0))
    if river_dist is not None:
        d = np.where(river_dist < 0, 0.0, river_dist)
        base = base * (1.0 + RIVER_A * np.exp(-d / RIVER_D0))
    return base

def cap_alloc(basis, mask, target, cap, pix, dens0=None, fb_basis=None):
    """带 per-pixel 上限的迭代比例分配, 精确守恒 (capacity=n_land*cap*pix >> target)。
    dens0=None: 从 0 分配全部 target; dens0=clamped: 只回补 target 与 dens0 现量之差。
    §V11-fix2 (2026-08-10): 主权重(basis)不足以回补钳制差额时 (如拉孜县2000 CLCD 无耕地类,
    w>0 仅 6 像元, 钳制 58 超密像元后 rem=30857 无法回补 -> 丢 68%), 依次用
    fb_basis(100m 先验 pm) 与均匀兜底继续回补, 守恒成为硬保证。正常县主循环即完成, 产物不变。"""
    dens = dens0.copy() if dens0 is not None else np.zeros_like(basis, dtype=np.float64)
    have = float(dens[mask].sum()) * pix if dens0 is not None else 0.0
    rem = float(target) - have
    for _ in range(8):
        free = mask & (dens < cap-1e-6)
        b = basis[free]; sb = float(b.sum())
        if sb <= 0 or rem <= 1e-3: break
        inc = np.minimum(b*(rem/(pix*sb)), cap-dens[free])
        dens[free] += inc; rem -= float(inc.sum())*pix
    # fix2-a: 次级权重 (100m 先验) 回补 -> 钳制差额尽量回到聚落周边而非撒向牧区
    if rem > 1e-3 and fb_basis is not None:
        for _ in range(8):
            free = mask & (dens < cap-1e-6)
            b = fb_basis[free]; sb = float(b.sum())
            if sb <= 0 or rem <= 1e-3: break
            inc = np.minimum(b*(rem/(pix*sb)), cap-dens[free])
            dens[free] += inc; rem -= float(inc.sum())*pix
    # fix2-b: 均匀兜底 (极端情况次级权重亦不足) -> 守恒必达
    if rem > 1e-3:
        for _ in range(8):
            free = mask & (dens < cap-1e-6)
            n = int(free.sum())
            if n <= 0 or rem <= 1e-3: break
            add = np.minimum(rem/(pix*n), cap-dens[free])
            dens[free] += add; rem -= float(add.sum())*pix
    return dens, rem

def read_reproject_nearest(ds, ab, tf30, shape, pad_m=200):
    l, b, r, t = ab
    try: is_geo = ds.crs is not None and ds.crs.is_geographic
    except Exception: is_geo = '4326' in str(ds.crs)
    el, eb, er, et = (transform_bounds(GRID_CRS, ds.crs, l-pad_m, b-pad_m, r+pad_m, t+pad_m)
                      if is_geo else (l-pad_m, b-pad_m, r+pad_m, t+pad_m))
    try:
        win = from_bounds(el, eb, er, et, ds.transform).round_offsets().round_lengths()
        win = win.intersection(from_bounds(*ds.bounds, ds.transform)).round_offsets().round_lengths()
    except Exception: return np.zeros(shape, dtype='float32')
    if win.width < 1 or win.height < 1: return np.zeros(shape, dtype='float32')
    arr = ds.read(1, window=win); src_tf = ds.window_transform(win)
    dst = np.zeros(shape, dtype='float32')
    reproject(source=arr, destination=dst, src_transform=src_tf, src_crs=ds.crs,
              dst_transform=tf30, dst_crs=GRID_CRS, src_nodata=ds.nodata,
              dst_nodata=0, resampling=Resampling.nearest)
    return dst

def open_sources(years):
    return {'clcd': {y: rasterio.open(clcd_path(y)) for y in years},
            'dens': {y: rasterio.open(dens_path(y)) for y in years},
            'slope30': rasterio.open(SLO30A), 'cnbh30': rasterio.open(CNBH30A),
            'road30': rasterio.open(ROAD30A), 'river30': rasterio.open(RIVER30A)}

def create_outputs(years):
    prof = {'driver':'GTiff','height':GRID_H,'width':GRID_W,'count':1,'dtype':'float32',
            'crs':GRID_CRS,'transform':GRID_T,'nodata':0.0,'compress':'deflate',
            'tiled':True,'blockxsize':512,'blockysize':512,'BIGTIFF':'YES'}
    paths = {}
    for y in years:
        p = os.path.join(OUT_F, f'population_density_30m_v11_{y}.tif')
        with rasterio.open(p, 'w', **prof): pass   # 建空(nodata)文件后关闭
        paths[y] = p
    return paths

def process_county(geom, code, name, years, ds, outs, diag):
    b = geom.bounds
    try:
        win30 = from_bounds(*b, GRID_T).round_offsets().round_lengths()
        win30 = win30.intersection(Window(0,0,GRID_W,GRID_H)).round_offsets().round_lengths()
    except Exception: return
    if win30.width < 1 or win30.height < 1: return
    tf30 = win_transform(win30, GRID_T); sh30 = (win30.height, win30.width)
    ab = wbounds(win30, GRID_T)
    mask30 = geometry_mask([geom], out_shape=sh30, transform=tf30, invert=True)
    npx = int(mask30.sum())
    if npx == 0: return
    # static 30m (same grid) window read
    slope = ds['slope30'].read(1, window=win30).astype(np.float32)
    cnbh = ds['cnbh30'].read(1, window=win30).astype(np.float32)
    road_dist = ds['road30'].read(1, window=win30).astype(np.float32)
    river_dist = ds['river30'].read(1, window=win30).astype(np.float32)
    # 100m window + mask (for target)
    d0 = ds['dens'][years[0]]
    win100 = from_bounds(*b, d0.transform).round_offsets().round_lengths()
    win100 = win100.intersection(from_bounds(*d0.bounds, d0.transform)).round_offsets().round_lengths()
    tf100 = d0.window_transform(win100)
    mask100 = geometry_mask([geom], out_shape=(win100.height, win100.width), transform=tf100, invert=True)
    for y in years:
        d100 = ds['dens'][y].read(1, window=win100).astype(np.float64)
        target = float(d100[mask100 & (d100 > 0)].sum()) * PIX100     # persons
        if target <= 0:
            outs[y].write(np.zeros(sh30, dtype='float32'), 1, window=win30)
            diag.append([code, name, y, 0.0, 0, npx, 0.0, 0]); continue
        prior = read_reproject_nearest(ds['dens'][y], ab, tf30, sh30, pad_m=200)
        prior = np.where(prior > 0, prior, 0.0)
        clcd = ds['clcd'][y].read(1, window=win30).astype(np.int16)
        w = build_weight(clcd, cnbh, slope, road_dist, river_dist)
        cov = int(((w > 0) & mask30).sum())
        # 局地块(B=3≈90m)归一化: 块内守恒 V10 先验人口, 按权重分配 -> 聚合回100m≈V10, 无跨块饥饿/吸干
        pm = prior*mask30; wm = w*mask30; pot = pm*wm
        B = 3; h, wd = sh30; ph = (B-h % B) % B; pw = (B-wd % B) % B
        pm_p = np.pad(pm, ((0, ph), (0, pw))); pot_p = np.pad(pot, ((0, ph), (0, pw)))
        ny, nx = pm_p.shape[0]//B, pm_p.shape[1]//B
        sump = pm_p.reshape(ny, B, nx, B).sum(axis=(1, 3))
        sumpot = pot_p.reshape(ny, B, nx, B).sum(axis=(1, 3))
        factor = np.zeros_like(sump); nz = sumpot > 1e-9; factor[nz] = sump[nz]/sumpot[nz]
        fb = (sumpot <= 1e-9) & (sump > 1e-9)            # 块内无权重但有先验 -> 回落到先验
        fexp = np.repeat(np.repeat(factor, B, axis=0), B, axis=1)[:h, :wd]
        fbexp = np.repeat(np.repeat(fb, B, axis=0), B, axis=1)[:h, :wd]
        dens30 = pot*fexp + np.where(fbexp, pm, 0.0)     # 块外(mask外)因 pm,pot=0 而为0
        sm = float(dens30[mask30].sum())*PIX30            # 全局比例修正 -> 县总量精确守恒
        if sm > 0: dens30 = dens30*(target/sm)
        # §8.1.5: per-pixel 钳制 + 守恒回补 (防园区极端低/高值; 精确守恒由 cap_alloc 保证)
        # 注意: dens30 单位为 人/km², cap 必须同为 人/km² (=CAP_DENS); cap_alloc 内部按 pix 换算守恒
        clamp_px = int((dens30[mask30] > CAP_DENS - 1e-9).sum())
        dens30 = np.minimum(dens30, CAP_DENS)          # 先钳制 (count 与 clamp 一致)
        dens30, _ = cap_alloc(w*mask30, mask30, target, CAP_DENS, PIX30, dens0=dens30, fb_basis=pm*mask30)
        # 读-改-写: 仅写本县 polygon 像素, 重叠区保留先写邻县的值 (修 bbox 重叠覆盖 bug)
        cur = outs[y].read(1, window=win30).astype(np.float32)
        cur[mask30] = dens30[mask30].astype(np.float32)
        outs[y].write(cur, 1, window=win30)
        diag.append([code, name, y, target, cov, npx, float(dens30[mask30].sum()*PIX30), clamp_px])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prepare', action='store_true')
    ap.add_argument('--mode', choices=['pilot','all'], default='pilot')
    ap.add_argument('--counties', nargs='*', default=['南山区','简阳市','改则县'])
    ap.add_argument('--years', nargs='*', type=int, default=[2020])
    # ---- 分块支持 (v11_run_year.py 用; 每块一个全新进程, 内存被 OS 回收) ----
    ap.add_argument('--create-only', action='store_true', help='仅创建空输出文件并打印 N_COUNTIES, 不处理县')
    ap.add_argument('--county-start', type=int, default=0, help='本块处理的县 iloc 起点')
    ap.add_argument('--county-stop', type=int, default=-1, help='本块处理的县 iloc 终点(-1=末尾)')
    ap.add_argument('--diag-out', default='', help='diag 输出路径(默认 diag_{mode}_{years}.csv)')
    ap.add_argument('--diag-append', action='store_true', help='追加写 diag(不写表头), 用于第2+块')
    a = ap.parse_args()
    if a.prepare:
        prepare_static(); return
    if not (os.path.exists(SLO30A) and os.path.exists(CNBH30A)):
        print('静态未准备, 先 --prepare'); prepare_static()
    missing30 = [p for p in (ROAD30A, RIVER30A) if not os.path.exists(p)]
    if missing30:
        raise SystemExit(f'V11 水系/道路距离栅格缺失, 先跑 v11_static_factors.py: {missing30}')
    years = a.years
    g = gpd.read_file(VEC2020)
    g = g[g.geometry.notna() & ~g.geometry.is_empty].copy().to_crs(GRID_WKT)
    sel = g[g['县级'].isin(a.counties)] if a.mode=='pilot' else g
    # create-only: 建空文件 + 报县数, 快速退出(不加载栅格源)
    if a.create_only:
        create_outputs(years)
        print(f"N_COUNTIES={len(sel)}", flush=True)
        return
    # 切块
    stop = len(sel) if a.county_stop < 0 else a.county_stop
    sel = sel.iloc[a.county_start:stop]
    print(f'mode={a.mode} years={years} counties=[{a.county_start}:{stop}] n={len(sel)}', flush=True)
    if a.mode=='pilot':
        print('匹配:', [(r['县级'], r['县级码']) for _, r in sel.iterrows()])
    ds = open_sources(years)
    paths = {y: os.path.join(OUT_F, f'population_density_30m_v11_{y}.tif') for y in years}
    for y in years:                       # 文件不存在才建(pilot 单跑兼容; 分块时已由 create-only 建好)
        if not os.path.exists(paths[y]): create_outputs([y])
    outs = {y: rasterio.open(paths[y], 'r+') for y in years}; diag = []   # 读-改-写, 防邻县 bbox 重叠覆盖
    t0 = time.time(); n = len(sel)
    step = 50 if a.mode=='all' else 1
    for i, (_, row) in enumerate(sel.iterrows()):
        try: process_county(row.geometry, str(row['县级码']), str(row['县级']), years, ds, outs, diag)
        except Exception as e: print(f'  [ERR] {row["县级"]}: {e}')
        if (i+1) % step == 0 or a.mode=='pilot':
            print(f'  [{i+1}/{n}] {row["县级"]} ({time.time()-t0:.0f}s)', flush=True)
    for o in outs.values(): o.close()
    for v in list(ds['clcd'].values())+list(ds['dens'].values()): v.close()
    ds['slope30'].close(); ds['cnbh30'].close(); ds['road30'].close(); ds['river30'].close()
    dfd = pd.DataFrame(diag, columns=['code','name','year','target','cov_px','n_px','written','clamp_px'])
    diag_out = a.diag_out or os.path.join(DIAG, f'diag_{a.mode}_{"_".join(map(str,years))}.csv')
    if a.diag_append and os.path.exists(diag_out):
        dfd.to_csv(diag_out, mode='a', header=False, index=False, encoding='utf-8-sig')
    else:
        dfd.to_csv(diag_out, mode='w', header=True, index=False, encoding='utf-8-sig')
    if len(dfd):
        e = (dfd['written']-dfd['target']).abs()/dfd['target'].replace(0,np.nan)*100
        print(f'\n守恒误差 max={e.max():.4f}% mean={e.mean():.4f}%', flush=True)
    print(f'完成 {n} 县 耗时 {time.time()-t0:.0f}s', flush=True)

if __name__ == '__main__':
    main()
