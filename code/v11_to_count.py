# -*- coding: utf-8 -*-
"""RDB-Pop V11 密度 -> 每像元人口数 换算（等面积投影, 常数乘法）。
- 100m: 人/像元 = 人/km² × 0.01   (100m×100m = 0.01 km²)
- 30m:  人/像元 = 人/km² × 0.0009 (30m×30m  = 0.0009 km²)
只做数值换算, 不重投影/重采样; 输出继承源文件全部规格 (CRS/transform/dtype/nodata/tiled/DEFLATE)。
用法: python v11_to_count.py [year] [scale]
- year: 缺省 = 全部; 也可给单个年份
- scale: '100m'(默认) 或 '30m'
"""
import os
import sys
import time
import numpy as np
import rasterio
from rasterio.profiles import DefaultGTiffProfile

SCALE = {
    '100m': 0.01,     # 0.01 km²/像元
    '30m': 0.0009,    # 0.0009 km²/像元
}

SRC_100 = r'F:\v11_work\annual_density'
SRC_30 = r'K:\人口密度论文\全国人口密度100米_30米_V11\results30'
DST_100 = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_100m'
DST_30 = r'K:\人口密度论文\全国人口密度100米_30米_V11\population_count_30m'


def convert(src_path, dst_path, factor, year):
    with rasterio.open(src_path) as src:
        profile = src.profile.copy()
        profile.update(compress='DEFLATE', predictor=3, bigtiff='IF_SAFER', tiled=True,
                       blockxsize=512, blockysize=512)
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with rasterio.open(dst_path, 'w', **profile) as dst:
            h, w = src.height, src.width
            bsz = 2048
            n = 0
            t0 = time.time()
            for r0 in range(0, h, bsz):
                for c0 in range(0, w, bsz):
                    r1 = min(r0 + bsz, h); c1 = min(c0 + bsz, w)
                    win = rasterio.windows.Window(c0, r0, c1 - c0, r1 - r0)
                    a = src.read(1, window=win)
                    a = a.astype('float32', copy=False) * np.float32(factor)
                    dst.write(a, 1, window=win)
                    n += 1
            el = time.time() - t0
    # 校验: 全图 sum 对比 (块级读, 省内存)
    with rasterio.open(src_path) as s1, rasterio.open(dst_path) as s2:
        su = 0.0; sd = 0.0
        for r0 in range(0, h, bsz):
            for c0 in range(0, w, bsz):
                r1 = min(r0 + bsz, h); c1 = min(c0 + bsz, w)
                win = rasterio.windows.Window(c0, r0, c1 - c0, r1 - r0)
                su += float(np.nansum(s1.read(1, window=win).astype('float64')))
                sd += float(np.nansum(s2.read(1, window=win).astype('float64')))
    ratio = sd / (su * factor) if su else 1.0
    print(f'[{time.strftime("%H:%M:%S")}] {year}: done {n} blocks, {el:.0f}s | '
          f'sum(src)={su:.6g} sum(dst)={sd:.6g} ratio_vs_{factor}={ratio:.8f}', flush=True)
    return ratio


def main():
    years_all = list(range(2000, 2026))
    year_arg = sys.argv[1] if len(sys.argv) > 1 else None
    scale = sys.argv[2] if len(sys.argv) > 2 else '100m'
    years = [int(year_arg)] if year_arg and year_arg.lower() != 'all' else years_all
    factor = SCALE[scale]
    src_dir = SRC_100 if scale == '100m' else SRC_30
    dst_dir = DST_100 if scale == '100m' else DST_30
    print(f'scale={scale} factor={factor} years={years}', flush=True)
    bad = []
    for y in years:
        # 100m 源文件名沿用 v10 命名
        if scale == '100m':
            name = f'population_density_100m_v10_{y}.tif'
            oname = f'population_count_100m_v11_{y}.tif'
        else:
            name = f'population_density_30m_v11_{y}.tif'
            oname = f'population_count_30m_v11_{y}.tif'
        src = os.path.join(src_dir, name)
        dst = os.path.join(dst_dir, oname)
        if not os.path.exists(src):
            print(f'[WARN] src missing: {src}', flush=True)
            continue
        # 完整性检查: 仅文件存在不算完成, 需大小达到预期阈值 (30m 完整 ~8.5GB, 100m ~1.04GB)
        MIN_BYTES = {'100m': int(0.9e9), '30m': int(8.0e9)}
        if os.path.exists(dst) and os.path.getsize(dst) > MIN_BYTES[scale]:
            print(f'[SKIP] exists(complete {os.path.getsize(dst)/1e9:.2f}GB): {dst}', flush=True)
            continue
        if os.path.exists(dst):
            print(f'[REWRITE] incomplete dst ({os.path.getsize(dst)/1e9:.2f}GB < min), overwriting: {dst}', flush=True)
        try:
            r = convert(src, dst, factor, y)
            if abs(r - 1.0) > 1e-4:
                bad.append((y, r))
        except Exception as e:
            print(f'[FAIL] {y}: {e}', flush=True)
            bad.append((y, str(e)))
    print(f'完成。异常: {bad if bad else "无"}', flush=True)


if __name__ == '__main__':
    main()
