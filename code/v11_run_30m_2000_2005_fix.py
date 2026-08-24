# -*- coding: utf-8 -*-
"""2000-2005 六年第30m重跑驱动 (2026-08-11, 理塘条带 = 旧100m先验版本错位):
F盘输出 -> 每年完成校验 -> 移动到 K 盘 results30 (覆盖旧版)。串行一年一年跑。
用法: python v11_run_30m_2000_2005_fix.py
"""
import os, sys, subprocess, time, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
WORK = r'F:/v11_work'
RESULTS_F = os.path.join(WORK, 'results30_fix')
RESULTS_K = r'K:/人口密度论文/全国人口密度100米_30米_V11/results30'
DIAG = os.path.join(WORK, 'diag30')
DIAG_BAK = os.path.join(WORK, 'diag30_bak_old')
LOGS = os.path.join(WORK, 'logs')
RUN_YEAR = os.path.join(HERE, 'v11_run_year.py')
YEARS = [2000, 2001, 2002, 2003, 2004, 2005]
log_path = os.path.join(LOGS, 'run_30m_2000_2005_fix.log')
START_TS = time.time()
MIN_SIZE = 1 << 28   # 256MB

os.makedirs(RESULTS_F, exist_ok=True)
os.makedirs(DIAG_BAK, exist_ok=True)

def log(msg):
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    with open(log_path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')

def year_done_new(y):
    """K 盘产物 mtime 晚于本次启动(重跑后)即视为已完成"""
    p = os.path.join(RESULTS_K, f'population_density_30m_v11_{y}.tif')
    return os.path.exists(p) and os.path.getmtime(p) > START_TS

# 0) 移走旧 diag (防止 append 重复县行)
for y in YEARS:
    d = os.path.join(DIAG, f'diag_all_{y}.csv')
    if os.path.exists(d):
        shutil.move(d, os.path.join(DIAG_BAK, f'diag_all_{y}.csv'))
        log(f'旧 diag 移走备份: diag_all_{y}.csv')

t_all = time.time()
for y in YEARS:
    if year_done_new(y):
        log(f'[{y}] K 盘产物已更新(本次重跑), 跳过')
        continue
    log(f'===== 开始 {y} =====')
    t0 = time.time()
    with open(os.path.join(LOGS, f'run_year_{y}_fix.log'), 'ab') as f:
        r = subprocess.run([PY, RUN_YEAR, str(y)], stdout=f, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        log(f'[{y}] FAILED rc={r.returncode} (详见 run_year_{y}_fix.log)')
        sys.exit(r.returncode)
    prod = os.path.join(RESULTS_F, f'population_density_30m_v11_{y}.tif')
    diag = os.path.join(DIAG, f'diag_all_{y}.csv')
    if not os.path.exists(prod) or os.path.getsize(prod) < MIN_SIZE:
        log(f'[{y}] 产物缺失或过小, 中止')
        sys.exit(3)
    # 校验 diag 行数
    try:
        n = sum(1 for _ in open(diag, encoding='utf-8-sig')) - 1
    except Exception as e:
        log(f'[{y}] diag 读取失败: {e}'); sys.exit(4)
    log(f'[{y}] 引擎完成 {time.time()-t0:.0f}s, diag {n} 行, 产物 {os.path.getsize(prod)>>30}.{int(os.path.getsize(prod)%(1<<30)/1e8)}GB')
    # 移动到 K 盘 (覆盖旧版; 若 QGIS 等占用则重试等待)
    dst = os.path.join(RESULTS_K, f'population_density_30m_v11_{y}.tif')
    for attempt in range(12):
        try:
            if os.path.exists(dst):
                os.remove(dst)
            break
        except PermissionError:
            log(f'[{y}] K 盘目标被占用(可能 QGIS 打开中), 等待 30s 重试 ({attempt+1}/12)')
            time.sleep(30)
    else:
        log(f'[{y}] 目标文件持续被占用, 中止')
        sys.exit(5)
    t1 = time.time()
    try:
        shutil.move(prod, dst)
    except PermissionError:
        log(f'[{y}] 移动被占用(可能 QGIS 打开中), 30s 后重试')
        time.sleep(30)
        shutil.move(prod, dst)
    log(f'[{y}] 已移动到 K 盘 ({time.time()-t1:.0f}s) -> {dst}')
log(f'===== 2000-2005 全部完成! 总耗时 {(time.time()-t_all)/3600:.1f}h =====')
