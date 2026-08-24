# -*- coding: utf-8 -*-
"""V11 30m 静态要素：水系/道路**全量**矢量 → 分块 30m Albers 欧氏距离栅格。

用户口径（2026-08-09）：不筛选，全量矢量直接分块生成 30m 距离栅格。
- river: 中国所有河流_裁剪.gpkg（149 万条 LineString）
- road:  全国道路数据.shp（871 万条 LineString，全部 fclass）

方法：
1. 主进程流式读全量几何 → pyproj 转 Albers（CLCD 30m 网格 CRS）→ STRtree
2. 主进程对每块（12000×12000 + padding 3000m）用 sindex 查候选几何 → 分发
3. worker：rasterize 线（像元=1）→ scipy distance_transform_edt → ×30（米）
   → 只写本块窗口（不写 padding），各块窗口不重叠，安全
4. padding 3000m > 权重衰减尺度（道路 1km/河流 500m），边缘截断影响 ≤1.03 倍

资源：单进程 ≤40GB；WORKERS 默认 5（每 worker 峰值 ~2GB，主进程 ~12GB）
用法：python v11_static_factors.py --kind river [--workers 5]
      python v11_static_factors.py --kind road
"""
import os
import sys
import time
import argparse
from multiprocessing import Pool

import numpy as np
import rasterio
import fiona
from shapely.geometry import box, shape as shapely_shape
from shapely.strtree import STRtree
from shapely.ops import transform as shapely_transform
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt

# 矢量副本放 F 盘（用户要求：复制到 F 盘处理，避免反复读 Z 盘慢盘）
RIVER_SRC = r'F:\v11_work\vec\中国所有河流_裁剪.gpkg'
ROAD_SRC = r'F:\v11_work\vec\全国道路数据.shp'
CLCD_REF = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\2.1_CLCD土地覆盖数据\30米\CLCD_v01_2020_albert.tif'
OUT_DIR = r'F:\v11_work\static30'

PAD_M = 3000.0          # 块 padding（米）
BLOCK = 12000           # 块尺寸（像元）
NODATA = -9999.0


def log(msg):
    print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)


def read_geoms_albers(src_path, dst_crs):
    """流式读全量 LineString → Albers 几何列表。"""
    transformer = Transformer.from_crs('EPSG:4326', dst_crs, always_xy=True)
    geoms = []
    t0 = time.time()
    with fiona.open(src_path) as src:
        total = len(src)
        for i, feat in enumerate(src):
            g = shapely_shape(feat['geometry'])
            geoms.append(shapely_transform(transformer.transform, g))
            if (i + 1) % 1_000_000 == 0:
                log(f'  read {i+1}/{total} ({time.time()-t0:.0f}s)')
    log(f'{src_path.split(os.sep)[-1]}: {len(geoms)} geoms -> Albers {time.time()-t0:.0f}s')
    return geoms


def rasterize_block(args):
    # geoms: padded 窗口内候选几何；binary 覆盖 padded 窗口，EDT 后取块窗口子集。
    # 只计算不写文件：多进程并发 r+ 写同一 GTiff 会竞争 tile offset 表（Write failed），
    # 写入统一由主进程串行完成。
    block_idx, row0, col0, bw, bh, off_row, off_col, geoms, tf_pad, out_path = args
    try:
        pbh = off_row + bh
        pbw = off_col + bw
        binary = np.zeros((pbh, pbw), dtype=np.uint8)
        if geoms:
            rasterize([(g, 1) for g in geoms], out_shape=(pbh, pbw),
                      transform=tf_pad, fill=0, out=binary, all_touched=False)
        if binary.max() == 0:
            arr = np.full((bh, bw), NODATA, dtype=np.float32)
        else:
            dist_px = distance_transform_edt(binary == 0)   # 0=背景 → 到最近 1 的距离(像元)
            dist_m = (dist_px * 30.0).astype(np.float32)
            dist_m[binary == 1] = 0.0
            arr = dist_m[off_row:off_row + bh, off_col:off_col + bw]
        return (block_idx, row0, col0, bh, bw, arr)
    except Exception as e:
        return (block_idx, None, None, None, None, repr(e))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=('river', 'road'), required=True)
    ap.add_argument('--workers', type=int, default=5)
    a = ap.parse_args()

    src = RIVER_SRC if a.kind == 'river' else ROAD_SRC
    out_path = os.path.join(OUT_DIR, f'{a.kind}_dist_30m_albers.tif')
    os.makedirs(OUT_DIR, exist_ok=True)

    with rasterio.open(CLCD_REF) as ds:
        tf, (H, W), crs = ds.transform, ds.shape, ds.crs

    t0 = time.time()
    geoms = read_geoms_albers(src, crs)
    log(f'STRtree build ...')
    tree = STRtree(geoms)
    log(f'STRtree done ({time.time()-t0:.0f}s)')

    # 输出文件
    prof = {'driver': 'GTiff', 'height': H, 'width': W, 'count': 1, 'dtype': 'float32',
            'crs': crs, 'transform': tf, 'nodata': NODATA, 'compress': 'deflate',
            'tiled': True, 'blockxsize': 512, 'blockysize': 512, 'BIGTIFF': 'YES'}
    if os.path.exists(out_path):
        os.remove(out_path)                 # 残片/旧版一律删除重建（续写并发不安全）
        log(f'{out_path} 旧文件已删除, 重建')
    with rasterio.open(out_path, 'w', **prof):
        pass

    pad = int(PAD_M / 30.0)   # 100 像元
    jobs = []
    idx = 0
    for row0 in range(0, H, BLOCK):
        for col0 in range(0, W, BLOCK):
            bh = min(BLOCK, H - row0)
            bw = min(BLOCK, W - col0)
            # 带 padding 的窗口（与全图求交）
            pr0, pc0 = max(0, row0 - pad), max(0, col0 - pad)
            pr1 = min(H, row0 + bh + pad)
            pc1 = min(W, col0 + bw + pad)
            pbh, pbw = pr1 - pr0, pc1 - pc0
            bounds = rasterio.windows.bounds(Window(pc0, pr0, pbw, pbh), tf)
            # shapely 2.x STRtree.query 只接受几何对象（不接受 bbox 元组），异常必须外抛，禁止吞掉
            hits = tree.query(box(*bounds))
            if hasattr(hits, 'tolist'):            # shapely 2.x: ndarray of indices
                cand = [geoms[i] for i in hits]
            else:                                   # shapely 1.x: list of geometries
                cand = list(hits)
            pwin = Window(pc0, pr0, pbw, pbh)
            tf_block = rasterio.windows.transform(pwin, tf)
            # 块数据在 (pr0,row0) 偏移内：本块窗口相对 padded 窗口的偏移
            off_row, off_col = row0 - pr0, col0 - pc0
            jobs.append((idx, row0, col0, bw, bh, off_row, off_col, cand, tf_block, out_path))
            idx += 1
    log(f'{a.kind}: {idx} blocks, workers={a.workers}')

    ok = 0
    with Pool(a.workers) as pool:
        for res in pool.imap_unordered(rasterize_block, jobs):
            if isinstance(res[5], str):
                log(f'  [ERR] block {res[0]}: {res[5]}')
                continue
            _, row0, col0, bh, bw, arr = res
            with rasterio.open(out_path, 'r+') as ds:
                ds.write(arr, 1, window=Window(col0, row0, bw, bh))
            ok += 1
            if ok % 20 == 0:
                log(f'  {ok}/{idx} blocks written ({time.time()-t0:.0f}s)')
    log(f'{a.kind} DONE: {ok}/{idx} blocks -> {out_path} ({time.time()-t0:.0f}s)')


if __name__ == '__main__':
    main()
