# -*- coding: utf-8 -*-
"""为 results30 的 26 个 30m tif 建立外置金字塔（.ovr，-ro 模式不动原文件）。
- gdaladdo -ro --config COMPRESS_OVERVIEW DEFLATE --config PREDICTOR_OVERVIEW 3 --config GDAL_NUM_THREADS 4
- levels: 2 4 8 16 32 64
- 并行 3 文件（每文件 4 线程 → 12 线程峰值，符合 CPU<=15 约束）
- 已完成（.ovr 存在且非空）自动跳过，可断点续跑
日志: F:/v11_work/logs/build_ovr_30m.log
"""
import glob
import os
import subprocess
import sys
import time

RESULTS = r'K:\人口密度论文\全国人口密度100米_30米_V11\results30'
LOG = r'F:\v11_work\logs\build_ovr_30m.log'
LEVELS = ['2', '4', '8', '16', '32', '64']
WORKERS = 3


def log(msg):
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def ovr_done(tif):
    ovr = tif + '.ovr'
    return os.path.exists(ovr) and os.path.getsize(ovr) > 1024


def main():
    files = sorted(glob.glob(os.path.join(RESULTS, '*.tif')))
    todo = [f for f in files if not ovr_done(f)]
    done = [f for f in files if ovr_done(f)]
    log(f'共 {len(files)} 个 tif：已完成 {len(done)}，待建 {len(todo)}')
    if not todo:
        log('全部完成'); return

    gdaladdo = r'F:\anaconda\envs\geopanadas_rasterio_env\Library\bin\gdaladdo.exe'
    if not os.path.exists(gdaladdo):
        # fallback: PATH 里找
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
            log(f'  开始 {base}')
        for f, p in procs:
            out, _ = p.communicate(timeout=7200)
            rc = p.returncode
            base = os.path.basename(f)
            if rc == 0 and ovr_done(f):
                sz = os.path.getsize(f + '.ovr') / 1e9
                log(f'  [OK] {base} ovr={sz:.2f}GB ({(time.time()-t_all)/60:.1f}min elapsed)')
            else:
                log(f'  [FAIL] {base} rc={rc}')
                log((out or '')[-1500:])
        idx += WORKERS

    log(f'全部完成! 总耗时 {(time.time()-t_all)/60:.1f} min')


if __name__ == '__main__':
    main()
