# -*- coding: utf-8 -*-
"""V10 锚点自检: 逐县读回人口 vs unified_panel 县级目标 (误差期望 <=0.005 人 / 0.1%)。
按 county_id_raster 分块 bincount 向量化累加, 单进程顺序读 (内存受限安全)。
用法: python v10_check_anchors.py
"""
import os, json
import numpy as np, pandas as pd, rasterio
from rasterio.windows import Window

CFG = r'F:\v10_work\configs\run_config.json'
with open(CFG, encoding='utf-8') as f:
    CONFIG = json.load(f)

PANEL = CONFIG['unified_panel']
CT_ID = CONFIG['county_id_raster']
ROOT = CONFIG['temp_root']
ANCHOR_YEARS = (2000, 2010, 2020, 2025)
SANSHA_GROUP = [int(x) for x in CONFIG.get('sansha_group_county_ids', [])]
SANSHA_REP = int(CONFIG.get('sansha_group_representative_id', min(SANSHA_GROUP)))

def build_targets(year):
    panel = pd.read_parquet(PANEL)
    fr = panel[(panel.year == year) & panel.region.eq('mainland')].copy()
    max_id = int(fr.base2020_raster_id.max())
    targets = np.zeros(max_id + 1, dtype=np.float64)
    targets[fr.base2020_raster_id.astype(int).to_numpy()] = fr.population_person.astype(float).to_numpy()
    vals = fr.loc[fr.base2020_raster_id.astype(int).isin(SANSHA_GROUP), 'population_person'].astype(float).to_numpy()
    positive = vals[vals > 0]
    total = float(positive[0]) if len(positive) else 0.0
    targets[SANSHA_GROUP] = 0.0
    targets[SANSHA_REP] = total
    return targets

def readback_counties(anchor_path, ct_path, size):
    acc = np.zeros(size + 1, dtype=np.float64)
    with rasterio.open(anchor_path) as a, rasterio.open(ct_path) as c:
        if a.shape != c.shape or a.transform != c.transform:
            raise RuntimeError(f'grid mismatch {anchor_path} vs county_id')
        bs = 2048
        for row in range(0, a.height, bs):
            for col in range(0, a.width, bs):
                w = Window(col, row, min(bs, a.width - col), min(bs, a.height - row))
                ids = c.read(1, window=w)
                vals = a.read(1, window=w).astype(np.float64)
                ok = ids > 0
                if ok.any():
                    acc += np.bincount(ids[ok].ravel(), weights=vals[ok].ravel(), minlength=size + 1)
    return acc

def main():
    for year in ANCHOR_YEARS:
        anchor = os.path.join(ROOT, 'anchor_years', f'population_mainland_pre_low_density_{year}.tif')
        if not os.path.exists(anchor):
            print(f'[{year}] 缺失锚点, 跳过'); continue
        tgt = build_targets(year)
        rb = readback_counties(anchor, CT_ID, len(tgt))
        extra = rb[len(tgt):]
        rb = rb[:len(tgt)]
        diff = np.abs(rb - tgt)
        rel = diff / np.maximum(tgt, 1e-9) * 100
        n_gt_0p1 = int((rel > 0.1).sum())
        n_gt_0p005 = int((diff > 0.005).sum())
        print(f'[{year}] 县数={len(tgt)} max_abs_err={diff.max():.6f} 人 mean_abs={diff.mean():.6f} '
              f'|err|>0.1%: {n_gt_0p1} 县, abs>0.005: {n_gt_0p005} 县')
        if extra.any():
            print(f'   面板外县 id={len(tgt)}..{len(tgt)+len(extra)-1} 读回人口: '
                  f'{dict(zip(range(len(tgt), len(tgt)+len(extra)), np.round(extra, 1)))}')
        if n_gt_0p1 or n_gt_0p005:
            idx = np.argsort(-diff)[:10]
            for i in idx:
                print(f'   id={i} target={tgt[i]:.0f} rb={rb[i]:.2f} abs={diff[i]:.4f} rel={rel[i]:.3f}%')
    print('锚点自检完成')

if __name__ == '__main__':
    main()
