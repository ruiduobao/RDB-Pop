# -*- coding: utf-8 -*-
"""V10 30m 全量 26 年驱动: 每波 3 个年份并行 (每年份一个 v10_run_year.py 链,
每个引擎进程 GDAL_NUM_THREADS=4 -> 12 线程峰值, 符合 CPU<=15 硬约束), 波间顺序。

每波: 并发启动 3 个年份子进程 -> 轮询等待全部结束 -> 校验 diag_all_{y}.csv + 产物非空
     -> 进入下一波。任一年失败: 记录日志并中止 (exit 非 0), 可断点重跑 (已完成年份自动跳过)。

用法: python v10_run_30m_all.py [--start 2020] [--end 2025] [--wave 3]
日志: F:/v11_work/logs/run_30m_all.log  (stdout 同时进该日志)
"""
import os, sys, subprocess, time, argparse, glob

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
WORK = r'F:/v11_work'
DIAG = os.path.join(WORK, 'diag30')
RESULTS = r'K:/人口密度论文/全国人口密度100米_30米_V11/results30'   # §V11-fix2: K 盘直跑 (F 盘空间不足)
LOGS = os.path.join(WORK, 'logs')
RUN_YEAR = os.path.join(HERE, 'v11_run_year.py')
ALL_YEARS = list(range(2000, 2026))
WAVE = 3
log_path = os.path.join(LOGS, 'run_30m_all.log')

def log(msg):
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    with open(log_path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')

def year_done(y):
    diag = os.path.join(DIAG, f'diag_all_{y}.csv')
    prod = os.path.join(RESULTS, f'population_density_30m_v11_{y}.tif')
    if not os.path.exists(diag) or not os.path.exists(prod):
        return False
    if os.path.getsize(prod) < 1 << 28:          # <256MB 视为未完成/损坏 (正常 ~3-6GB)
        return False
    return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', type=int, default=2000)
    ap.add_argument('--end', type=int, default=2025)
    ap.add_argument('--wave', type=int, default=WAVE)
    a = ap.parse_args()
    os.makedirs(LOGS, exist_ok=True)
    years = [y for y in ALL_YEARS if a.start <= y <= a.end and not year_done(y)]
    log(f'剩余年份({len(years)}): {years}')
    if not years:
        log('全部完成, 无需处理'); return
    t_all = time.time()
    for wave_i in range(0, len(years), a.wave):
        wave = years[wave_i:wave_i + a.wave]
        log(f'===== 波 {wave_i // a.wave + 1}/{(len(years) + a.wave - 1) // a.wave} 年份 {wave} =====')
        procs = {}
        for y in wave:
            r = subprocess.Popen([PY, RUN_YEAR, str(y)],
                                 stdout=open(os.path.join(LOGS, f'run_year_{y}.log'), 'ab'),
                                 stderr=subprocess.STDOUT)
            procs[y] = r
            log(f'  [{y}] 已启动 pid={r.pid}')
        t_wave = time.time()
        while procs:
            for y in list(procs):
                rc = procs[y].poll()
                if rc is not None:
                    if rc != 0:
                        log(f'  [{y}] FAILED rc={rc} (详见 run_year_{y}.log)')
                        sys.exit(rc)
                    if not year_done(y):
                        log(f'  [{y}] 退出码 0 但产物未完成 (diag/栅格缺失或过小), 中止')
                        sys.exit(3)
                    log(f'  [{y}] 完成 耗时 {time.time()-t_wave:.0f}s')
                    del procs[y]
            time.sleep(20)
        log(f'===== 波完成 耗时 {time.time()-t_wave:.0f}s =====')
    log(f'全部 30m 完成! 总耗时 {(time.time()-t_all)/3600:.1f}h')

if __name__ == '__main__':
    main()
