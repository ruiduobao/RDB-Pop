# -*- coding: utf-8 -*-
"""V10 30m 单年分块驱动: 把全部县切成 V10_CHUNK_SIZE 块, 每块起一个**全新**引擎子进程,
跑完即退出 -> 内存由 OS 彻底回收。规避长进程内存膨胀(Windows CRT 堆碎片; 进程重生是唯一可靠回收手段)。

县互不重叠, 各块顺序写同一个输出文件(读-改-写安全); diag 直接 append 到最终文件:
第0块 mode='w' 写表头(并 truncate 旧产物), 之后块 --diag-append 追加。
引擎逐县明细写到 logs/engine30_{YEAR}.log, 本脚本只在 stdout 打块级进度(进 orchestrator.log)。

用法: python v10_run_year.py 2001   (可加环境变量 V10_CHUNK_SIZE, 默认 80 县/块)
"""
import sys, os, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
YEAR = sys.argv[1]
CHUNK = int(os.environ.get('V10_CHUNK_SIZE', '80'))
WORK = r'F:/v11_work'
DIAG = os.path.join(WORK, 'diag30')
LOGS = os.path.join(WORK, 'logs')
ENGINE = os.path.join(HERE, 'v11_30m_downscale.py')
final = os.path.join(DIAG, f'diag_all_{YEAR}.csv')
os.makedirs(LOGS, exist_ok=True)

t0 = time.time()
eng_log = open(os.path.join(LOGS, f'engine30_{YEAR}.log'), 'a', buffering=1)

# 1) 创建空输出 + 取县数 (短命进程, 不加载栅格源)
r = subprocess.run([PY, ENGINE, '--mode', 'all', '--years', YEAR, '--create-only'],
                   capture_output=True, text=True)
eng_log.write('==== create-only ====\n' + r.stdout + r.stderr + '\n')
if r.returncode != 0:
    print(f'[{YEAR}] create-only FAILED rc={r.returncode}', flush=True); sys.exit(r.returncode)
N = None
for line in r.stdout.splitlines():
    if line.startswith('N_COUNTIES='):
        N = int(line.split('=')[1])
if N is None:
    print(f'[{YEAR}] 无法取得县数 stdout={r.stdout!r}', flush=True); sys.exit(2)
nchunk = (N + CHUNK - 1) // CHUNK
print(f'[{YEAR}] N_COUNTIES={N} CHUNK={CHUNK} -> {nchunk} 块', flush=True)

# 2) 顺序分块, 每块全新进程
idx = 0
for start in range(0, N, CHUNK):
    stop = min(start + CHUNK, N)
    args = ['--mode', 'all', '--years', YEAR,
            '--county-start', str(start), '--county-stop', str(stop),
            '--diag-out', final]
    if idx > 0:
        args.append('--diag-append')          # 第0块写表头并 truncate, 之后追加
    print(f'[{YEAR}] chunk {idx+1}/{nchunk} [{start}:{stop}] ...', flush=True)
    rr = subprocess.run([PY, ENGINE] + args, stdout=eng_log, stderr=subprocess.STDOUT)
    if rr.returncode != 0:
        print(f'[{YEAR}] chunk {idx+1} FAILED rc={rr.returncode} (详见 engine30_{YEAR}.log)', flush=True)
        eng_log.close(); sys.exit(rr.returncode)
    idx += 1
    print(f'[{YEAR}] chunk {idx}/{nchunk} done ({time.time()-t0:.0f}s)', flush=True)

eng_log.close()
print(f'[{YEAR}] 全部完成 {idx} 块 -> {final} ({time.time()-t0:.0f}s)', flush=True)
sys.exit(0)
