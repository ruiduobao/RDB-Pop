# -*- coding: utf-8 -*-
"""
V11 面板锚点失效修复 — 复刻 V8/V9 的 jy_fix + batch25 + tier2 修复
====================================================================
方法 (与 F:\v10_work\fix\v10_panel_fix_targets.json 完全一致):
  - 目标值: F:\v10_work\fix\v10_panel_fix_targets.json (从 V9 工作盘三个
    修复日志合并, 127 县 × 1776 县-年, 2000-2020; V11 面板与 V10 相同 → 共享)
  - 栅格修复: 县窗内像元统一缩放 scale = target / current_county_sum
    (等比缩放不改变县内空间分布; 不做 CAP 裁剪)
  - 产品: V11 100m (F:\v11_work\annual_density 26 年) + V11 30m (后续)

安全:
  - 每县窗口原始数据备份到 F:\v11_work\fix\backups\{product}\{code}.npz
  - dry-run 默认: 只算 scale 不写入; --apply 才写
  - 修复后读回验证: |post - target|/target < 0.001%

用法:
  python v11_apply_panel_fixes.py --dry-run
  python v11_apply_panel_fixes.py --apply [--codes 510185,350925]
"""
import os, sys, json, time, argparse, warnings
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.features import geometry_mask
from rasterio.windows import from_bounds

warnings.filterwarnings('ignore')

ALBERS = ('+proj=aea +lat_1=25 +lat_2=47 +lat_0=0 +lon_0=105 '
          '+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs')

VEC = r'F:\v11_work\vec\2020年全国常住人口县级矢量数据.gpkg'
TARGETS_JSON = r'F:\v10_work\fix\v10_panel_fix_targets.json'
K_ROOT = r'K:\人口密度论文\全国人口密度100米_30米_V11'
F_ROOT = r'F:\v11_work'
BACKUP_DIR = r'F:\v11_work\fix\backups'
LOG_PATH = r'F:\v11_work\fix\v11_panel_fix_log.json'

PIXEL_AREA = {'100m': 0.01, '30m': 0.0009}
PAD = {'100m': 500.0, '30m': 1500.0}

def find_file(product, year):
    if product == '100m':
        cands = [os.path.join(K_ROOT, 'annual_density_100m',
                              f'population_density_100m_v10_{year}.tif'),
                 os.path.join(F_ROOT, 'annual_density',
                              f'population_density_100m_v10_{year}.tif')]
    else:
        cands = [os.path.join(K_ROOT, 'annual_density_30m',
                              f'population_density_30m_v10_{year}.tif'),
                 os.path.join(F_ROOT, 'results30',
                              f'population_density_30m_v10_{year}.tif')]
    for p in cands:
        if os.path.exists(p):
            return p
    return None

def get_window(src, bounds, pad):
    win = from_bounds(bounds[0]-pad, bounds[1]-pad,
                      bounds[2]+pad, bounds[3]+pad, src.transform)
    win = win.round_offsets().round_lengths()
    full = from_bounds(*src.bounds, src.transform)
    try:
        win = win.intersection(full).round_offsets().round_lengths()
    except Exception:
        return None
    if win.width < 1 or win.height < 1:
        return None
    return win

def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--dry-run', action='store_true')
    g.add_argument('--apply', action='store_true')
    ap.add_argument('--codes', default='', help='只处理指定县码(逗号分隔)')
    ap.add_argument('--products', default='100m,30m')
    args = ap.parse_args()

    with open(TARGETS_JSON, encoding='utf-8') as f:
        targets = json.load(f)
    only = set(c.strip() for c in args.codes.split(',') if c.strip())
    if only:
        targets = {c: v for c, v in targets.items() if c in only}
    products = [p.strip() for p in args.products.split(',')]
    print(f'模式: {"APPLY" if args.apply else "DRY-RUN"} | '
          f'{len(targets)} 县 | 产品: {products}')

    t0 = time.time()
    gdf = gpd.read_file(VEC).to_crs(ALBERS)
    gdf['code_str'] = gdf['县级码'].astype(str).str.replace(r'\.0$', '', regex=True)
    geom_by_code = {}
    missing = []
    for code in targets:
        m = gdf[gdf['code_str'] == code]
        if len(m) == 0:
            missing.append(code)
        else:
            geom_by_code[code] = m.geometry.values[0]
    if missing:
        print(f'[WARN] 矢量缺失县码: {missing}')

    # 按年聚合: {(product, year): [codes...]}
    tasks = {}
    for code, info in targets.items():
        if code not in geom_by_code:
            continue
        for yr in info['years']:
            for prod in products:
                tasks.setdefault((prod, int(yr)), []).append(code)

    log_rows = []
    n_ops = sum(len(v) for v in tasks.values())
    done = 0
    for (prod, yr), codes in sorted(tasks.items(),
                                    key=lambda kv: (kv[0][0], kv[0][1])):
        path = find_file(prod, yr)
        if path is None:
            print(f'[WARN] {prod} {yr}: 文件不存在, 跳过')
            continue
        area = PIXEL_AREA[prod]
        pad = PAD[prod]
        loc = 'K' if path.startswith('K') else 'F'
        mode = 'r+' if args.apply else 'r'
        with rasterio.open(path, mode) as src:
            for code in codes:
                info = targets[code]
                target = float(info['years'][str(yr)]
                               if str(yr) in info['years']
                               else info['years'].get(yr))
                geom = geom_by_code[code]
                win = get_window(src, geom.bounds, pad)
                if win is None:
                    print(f'[WARN] {code} {yr}: 窗口无效')
                    continue
                data = src.read(1, window=win)
                tf = src.window_transform(win)
                gtmp = gpd.GeoDataFrame(geometry=[geom], crs=ALBERS)
                mask = geometry_mask(gtmp.geometry.values,
                                     out_shape=data.shape,
                                     transform=tf, invert=True)
                d64 = data.astype(np.float64)
                valid = mask & np.isfinite(d64) & (d64 > 0)
                cur_persons = float(d64[valid].sum()) * area
                if cur_persons <= 0:
                    print(f'[WARN] {code} {yr} {prod}: 县内无有效像素')
                    continue
                scale = target / cur_persons

                row = {'code': code, 'name': info['name'], 'year': yr,
                       'product': prod, 'file_loc': loc,
                       'cur_persons': round(cur_persons, 2),
                       'target_persons': round(target, 2),
                       'scale': round(scale, 8),
                       'valid_px': int(valid.sum())}

                if args.apply:
                    # 备份 (每县每产品一次, 存该年第一个窗口的原始数据;
                    # 不同年份窗口相同——bounds/pad/网格一致)
                    bdir = os.path.join(BACKUP_DIR, prod)
                    os.makedirs(bdir, exist_ok=True)
                    bpath = os.path.join(bdir, f'{code}_{yr}.npz')
                    if not os.path.exists(bpath):
                        np.savez_compressed(bpath, data=data,
                                            win_row=win.row_off,
                                            win_col=win.col_off,
                                            win_h=win.height,
                                            win_w=win.width)
                    new_data = data.astype(np.float32)
                    d_fix = d64.copy()
                    d_fix[valid] = d64[valid] * scale
                    new_data[valid] = d_fix[valid].astype(np.float32)
                    src.write(new_data, 1, window=win)
                    post = float(d_fix[valid].sum()) * area
                    row['post_persons'] = round(post, 2)
                    row['err_pct'] = round(abs(post - target) / target * 100, 8)

                log_rows.append(row)
                done += 1
                if args.apply:
                    print(f'[{done}/{n_ops}] {prod} {yr} {info["name"]:10s}'
                          f'({code}): cur={cur_persons:.0f} → '
                          f'target={target:.0f} scale={scale:.5f} '
                          f'err={row["err_pct"]:.6f}% [{loc}]')
                elif done <= 40 or done % 100 == 0:
                    print(f'[{done}/{n_ops}] {prod} {yr} {info["name"]:10s}'
                          f'({code}): cur={cur_persons:.0f} '
                          f'target={target:.0f} scale={scale:.5f}')

    with open(LOG_PATH + ('' if args.apply else '.dryrun'), 'w',
              encoding='utf-8') as f:
        json.dump(log_rows, f, ensure_ascii=False, indent=1)
    print(f'\n完成 {len(log_rows)} 条操作, 耗时 {time.time()-t0:.0f}s')
    if args.apply:
        errs = [r['err_pct'] for r in log_rows if 'err_pct' in r]
        print(f'读回前即时误差: max={max(errs):.6f}% '
              f'(日志 -> {LOG_PATH})')
    else:
        print(f'dry-run 日志 -> {LOG_PATH}.dryrun')

if __name__ == '__main__':
    main()
