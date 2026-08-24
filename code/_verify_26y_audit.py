# -*- coding: utf-8 -*-
"""100m 26 年重跑验证：
1) 26 年 audit csv 汇总（triggered/processed/failed，列出任何失败）
2) 三县守恒抽查：曲麻莱 632726 2020 / 波密 540424 2012 / 拉孜 540225 2000
   - audit 记录（population_before/after/conservation_error）
   - 新 annual_density tif 按 county_id_raster 分块求和 ×0.01 vs panel population_before
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

sys.path.insert(0, r'F:\v11_work\code')

CONFIG = json.load(open(r'F:\v11_work\configs\run_config.json', encoding='utf-8'))
CNTY = CONFIG['county_id_raster']
REPORTS = Path(r'F:\v11_work\reports')
AUDITS = sorted(REPORTS.glob('annual_low_density_trigger_audit_*.csv'))
DENS = Path(r'F:\v11_work\annual_density')

CHECKS = [(2020, '632726', '曲麻莱'), (2012, '540424', '波密'), (2000, '540225', '拉孜')]


def load_audit(path):
    rows = []
    with open(path, encoding='utf-8') as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def summarize():
    print('=== 26 年 audit 汇总 ===')
    tot = {'triggered': 0, 'processed': 0, 'failed': 0, 'not_triggered': 0}
    bad = []
    for p in AUDITS:
        year = int(p.stem.split('_')[-1])
        rows = load_audit(p)
        trig = sum(1 for r in rows if r['triggered'] == 'True')
        proc = sum(1 for r in rows if r['processed_successfully'] == 'True')
        fail = sum(1 for r in rows if r['status'] == 'failed')
        nt = sum(1 for r in rows if r['status'] == 'not_triggered')
        tot['triggered'] += trig; tot['processed'] += proc; tot['failed'] += fail; tot['not_triggered'] += nt
        flag = '' if (trig == proc and fail == 0) else '  <<< 异常'
        if fail:
            for r in rows:
                if r['status'] == 'failed':
                    bad.append((year, r['admin_code'], r['admin_name'], r['failure_reason'][:60]))
        print(f'{year}: triggered={trig} processed={proc} failed={fail} not_triggered={nt}{flag}')
    print(f'TOTAL: triggered={tot["triggered"]} processed={tot["processed"]} failed={tot["failed"]} not_triggered={tot["not_triggered"]}')
    if bad:
        print('FAILED 列表:'); [print(' ', b) for b in bad]
    else:
        print('无失败记录 ✓')


def find_bbox(cid, bs=2000):
    r0, c0, r1, c1 = 10**9, 10**9, -1, -1
    with rasterio.open(CNTY) as ds:
        h, w = ds.height, ds.width
        for rr in range(0, h, bs):
            for cc in range(0, w, bs):
                blk = ds.read(1, window=Window(cc, rr, min(bs, w - cc), min(bs, h - rr)))
                rows, cols = np.where(blk == cid)
                if len(rows):
                    r0 = min(r0, rr + int(rows.min())); c0 = min(c0, cc + int(cols.min()))
                    r1 = max(r1, rr + int(rows.max()) + 1); c1 = max(c1, cc + int(cols.max()) + 1)
    return r0, c0, r1, c1


def county_sum_from_tif(dens_path, cid, bs=500):
    """按 county_id_raster 求县内密度和（人/km²）→ ×0.01 得人口"""
    r0, c0, r1, c1 = find_bbox(cid)
    total = 0.0
    with rasterio.open(dens_path) as dds, rasterio.open(CNTY) as cds:
        for rr in range(r0, r1, bs):
            for cc in range(c0, c1, bs):
                rr2, cc2 = min(rr + bs, r1), min(cc + bs, c1)
                win = Window(cc, rr, cc2 - cc, rr2 - rr)
                dens = dds.read(1, window=win).astype(np.float64)
                cnty = cds.read(1, window=win)
                total += float(dens[cnty == cid].sum())
    return total * 0.01  # 人/km² × 0.01 km²/像元 = 人口


def conservation_check():
    print('\n=== 三县守恒抽查（audit 记录 + 新 annual_density tif 实测） ===')
    for year, acode, name in CHECKS:
        audit = next((p for p in AUDITS if p.stem.endswith(str(year))), None)
        rec = None
        if audit:
            for r in load_audit(audit):
                if r['admin_code'] == acode:
                    rec = r; break
        if rec:
            print(f'\n[{name} {year} ({acode})] audit: '
                  f'triggered={rec["triggered"]} status={rec["status"]} '
                  f'before={float(rec["population_before"]):.2f} after={float(rec["population_after"]):.2f} '
                  f'err={float(rec["conservation_error_person"]):.2e} '
                  f'radius={rec["radius_m"]}')
        else:
            print(f'\n[{name} {year} ({acode})] audit 记录未找到!')
        cid = int(rec['county_raster_id']) if rec else None
        if cid is None:
            continue
        dens_path = DENS / f'population_density_100m_v10_{year}.tif'
        s = county_sum_from_tif(dens_path, cid)
        panel = float(rec['population_before'])
        rel = (s - panel) / panel * 100
        print(f'  annual_density tif 实测县内人口 = {s:.2f} | panel = {panel:.2f} | rel_err = {rel:+.4f}% '
              f'{"✓" if abs(rel) < 0.5 else "<<< 超阈值"}')


if __name__ == '__main__':
    summarize()
    conservation_check()
