# -*- coding: utf-8 -*-
"""为 population_count_* 目录的换算 tif 建立外置金字塔（.ovr，-ro 模式不动原文件）。
规格与 results30 金字塔完全一致:
- gdaladdo -ro --config COMPRESS_OVERVIEW DEFLATE --config PREDICTOR_OVERVIEW 3 --config GDAL_NUM_THREADS 4
- levels: 2 4 8 16 32 64
- 并行 3 文件（每文件 4 线程 → 12 线程峰值）
- 已完成（.ovr 存在且非空）自动跳过，可断点续跑
用法: python _build_ovr_count.py [100m|30m]   （缺省 = 100m）
日志: F:/v11_work/logs/build_ovr_count_{scale}.log
"""
import glob
import os
import subprocess
import sys
import time

BASE = r'K:\人口密度论文\全国人口密度100米_30米_V11'
DIRS = {
    '100m': os.path.join(BASE, 'population_count_100m'),
    '30m':  os.path.join(BASE, 'population_count_30m'),
}
LOG_ROOT = r'F:\v11_work\logs'
LEVELS = ['2', '4', '8', '16', '32', '64']
WORKERS = 3


def log(scale, msg):
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    with open(os.path.join(LOG_ROOT, f'build_ovr_count_{scale}.log'), 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def ovr_done(tif):
    ovr = tif + '.ovr'
    return os.path.exists(ovr) and os.path.getsize(ovr) > 1024


def main():
    scale = sys.argv[1] if len(sys.argv) > 1 else '100m'
    if scale not in DIRS:
        print(f'未知 scale: {scale}，可用: 100m / 30m'); return
    workdir = DIRS[scale]
    # 完整性过滤: 只对换算完成(大小达阈值)的 tif 建金字塔, 避免 gdaladdo 读到半成品
    MIN_BYTES = {'100m': int(0.9e9), '30m': int(8.0e9)}
    files = [f for f in sorted(glob.glob(os.path.join(workdir, '*.tif')))
             if os.path.getsize(f) > MIN_BYTES[scale]]
    todo = [f for f in files if not ovr_done(f)]
    done = [f for f in files if ovr_done(f)]
    log(scale, f'[{scale}] 完整 tif {len(files)} 个（已建 {len(done)}，待建 {len(todo)}；半成品自动跳过）')
    if not todo:
        log(scale, '全部完成'); return

    gdaladdo = r'F:\anaconda\envs\geopanadas_rasterio_env\Library\bin\gdaladdo.exe'
    if not os.path.exists(gdaladdo):
        gdaladdo = 'gdaladdo'

    t_all = time.time()
    idx = 0
    while idx < len(todo):
        batch = todo[idx:idx + WORKERS]
        procs = []
        for f in batch:
            base = os.path.basename(f)
            cmd = [gdaladdo, '-ro',
                   '--config', 'GDAL_NUM_THREADS', '4',
                   '--config', 'COMPRESS_OVERVIEW', 'DEFLATE',
                   '--config', 'PREDICTOR_OVERVIEW', '3',
                   '--config', 'BIGTIFF_OVERVIEW', 'IF_SAFER',
                   f] + LEVELS
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding='utf-8', errors='replace')
            procs.append((f, p))
            log(scale, f'  开始 {base}')
        for f, p in procs:
            out, _ = p.communicate(timeout=7200)
            rc = p.returncode
            base = os.path.basename(f)
            if rc == 0 and ovr_done(f):
                sz = os.path.getsize(f + '.ovr') / 1e9
                log(scale, f'  [OK] {base} ovr={sz:.2f}GB ({(time.time()-t_all)/60:.1f}min elapsed)')
            else:
                log(scale, f'  [FAIL] {base} rc={rc}')
                log(scale, (out or '')[-1500:])
        idx += WORKERS

    log(scale, f'全部完成! 总耗时 {(time.time()-t_all)/60:.1f} min')


if __name__ == '__main__':
    main()
