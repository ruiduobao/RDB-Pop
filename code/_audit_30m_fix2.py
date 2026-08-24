# -*- coding: utf-8 -*-
"""30m 全量重跑（cap_alloc 修复后）逐县守恒审计：
- 读 26 个 diag_all_{y}.csv，逐县 (code, year) 计算 err_pct = |written-target|/target
- 统计 err_pct > 0.1% 的县（应为 0）
- 拉孜 540225 2000 专项（修复前丢 68%）
- 总体统计 + 异常列表输出
"""
import csv
import glob

DIAG = r'F:\v11_work\diag30\diag_all_*.csv'
files = sorted(glob.glob(DIAG))
assert len(files) == 26, f'diag csv 数量 {len(files)} != 26'

rows = []
for f in files:
    with open(f, encoding='utf-8-sig') as fh:
        for r in csv.DictReader(fh):
            rows.append(r)

print(f'总记录数: {len(rows)}')

# 1) 全量守恒统计
bad = []
ok = 0
skip = 0
for r in rows:
    code = r['code']
    target = float(r['target'])
    written = float(r['written'])
    if target <= 0:
        skip += 1
        continue
    err = abs(written - target) / target * 100
    if err > 0.1:
        bad.append((r['year'], code, r['name'], target, written, err))
    else:
        ok += 1

print(f'守恒 ≤0.1% 的县-年: {ok} | 跳过(target≤0): {skip} | 超标: {len(bad)}')
if bad:
    print('\n=== 超标县列表 (err>0.1%) ===')
    for b in sorted(bad, key=lambda x: -x[5])[:30]:
        print(f'  {b[0]} {b[1]} {b[2]}: target={b[3]:.2f} written={b[4]:.2f} err={b[5]:.4f}%')
else:
    print('无超标县 ✓')

# 2) 拉孜 540225 2000 专项
print('\n=== 拉孜 540225 专项 ===')
for r in rows:
    if r['code'] == '540225' and r['year'] == '2000':
        target = float(r['target']); written = float(r['written'])
        err = (written - target) / target * 100
        print(f'  拉孜 2000: target(panel)={target:.2f} written={written:.2f} '
              f'conserved={written/target*100:.4f}% err={err:+.4f}% '
              f'cov_px={r["cov_px"]} n_px={r["n_px"]} clamp_px={r["clamp_px"]}')
# 拉孜全年份
print('\n  拉孜全部年份守恒:')
for y in range(2000, 2026):
    hit = [r for r in rows if r['code'] == '540225' and r['year'] == str(y)]
    if hit:
        r = hit[0]
        target = float(r['target']); written = float(r['written'])
        err = (written - target) / target * 100 if target > 0 else 0
        print(f'    {y}: written={written:.2f} err={err:+.4f}%')

# 3) 每县最大误差 TOP10
print('\n=== 全量 err_pct TOP10（含 ≤0.1% 以内最大） ===')
errs = []
for r in rows:
    target = float(r['target'])
    if target <= 0:
        continue
    errs.append((abs(float(r['written']) - target) / target * 100, r['year'], r['code'], r['name']))
for e in sorted(errs, reverse=True)[:10]:
    print(f'  {e[1]} {e[2]} {e[3]}: {e[0]:.6f}%')
