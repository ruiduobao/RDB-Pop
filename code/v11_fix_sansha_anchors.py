# -*- coding: utf-8 -*-
"""把 V8 county_calibrated 中三沙(county 1/2)区域像元值复制到 V11 锚点。

背景：V11 新模型对三沙(county_id 1/2，纯海域+岛礁)输出全 0，
而面板 2012+ 西沙人口为正 → interpolate_year → precision_correct_counties
抛 "Positive county targets without support: [1]"（2011 三沙面板=0 侥幸通过）。
V8 锚点(也是 V10 生产锚点)三沙区域有精确配平值（2010 sum=400.65=面板值），
V11 面板与 V8 时期一致 → 直接复制 = 数学恒等（同 27 列复制先例）。

只处理三沙 bbox（rows 38400-39936 × cols 34816-36864，3 个含 1/2 的窗口）。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import numpy.ma as ma
import rasterio

CNTY = r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.4_全国人口密度100米_2026.07.08_第三版\中间数据\stage0_baseline\base2020_county_id_100m.tif"
V8_ROOT = Path(r"F:\china_pop_v7_ts\20260724_104800_stage5678_r01\intermediate\county_calibrated")
V11_ROOT = Path(r"F:\v11_work\anchor_years")
YEARS = [2000, 2010, 2020, 2025]
R0, R1 = 38400, 39936
C0, C1 = 34816, 36864
BLOCK = 512
LOG_PATH = Path(r"F:\v11_work\logs\fix_sansha_anchors.log")


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def main() -> int:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log("=== sansha anchor patch start ===")
    for y in YEARS:
        src = V8_ROOT / f"population_mainland_county_calibrated_{y}.tif"
        dst = V11_ROOT / f"population_mainland_pre_low_density_{y}.tif"
        if not src.exists():
            log(f"[{y}] V8 source missing: {src}")
            return 1
        if not dst.exists():
            log(f"[{y}] V11 anchor missing: {dst}")
            return 1
        with rasterio.open(CNTY) as cds, rasterio.open(src) as sds, rasterio.open(dst, "r+") as dds:
            if (cds.height, cds.width) != (sds.height, sds.width) or cds.transform != sds.transform:
                log(f"[{y}] grid mismatch county/src"); return 1
            if (cds.height, cds.width) != (dds.height, dds.width) or cds.transform != dds.transform:
                log(f"[{y}] grid mismatch county/dst"); return 1
            before = 0.0
            copied = 0
            n_win = 0
            for i in range(R0, R1, BLOCK):
                for j in range(C0, C1, BLOCK):
                    win = rasterio.windows.Window(j, i, BLOCK, BLOCK)
                    c = cds.read(1, window=win)
                    is_ss = np.isin(c, [1, 2])
                    if not is_ss.any():
                        continue
                    n_win += 1
                    v8v = sds.read(1, window=win).astype(np.float32)
                    before += float(v8v[is_ss].sum())
                    masked = ma.masked_where(~is_ss, v8v)
                    dds.write(masked, 1, window=win)
                    copied += int(is_ss.sum())
            log(f"[{y}] windows={n_win} copied_pixels={copied} v8_sansha_sum={before:.4f}")
    log("=== sansha anchor patch done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
