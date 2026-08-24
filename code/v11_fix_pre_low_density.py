# -*- coding: utf-8 -*-
"""问题 1 修复：生成人口单位的 pre_low_density（4 锚点年）。

根因（2026-08-10 诊断定稿）：
- V11 的 county_calibrated = 密度（人/km²）：曲麻莱 2020 sum=3,316,999 → ×0.01 = 33,170 人（全国 14.46 亿 ✓）
- V8/V10 全链假设低密度环节输入为 人口/像元；V10 import_anchors 直接把 V8 county_calibrated
  （人口单位）复制为 pre_low_density
- V11 import_anchors 同样只复制 → pre_low_density 变成密度单位 → low_density_year 的
  target = 密度和 × 100 → wanted = max(100, 10*positive, ceil(target/5)) 爆炸 52-54 倍
  → 曲麻莱 663,400 正像元横向条带（V10 仅 12,700）

修复：county_calibrated（密度）× pixel_area_km2(0.01) → pre_low_density（人口/像元），
marker 按 import_anchors 规范 stage="v10_county_only_anchor"（is_complete 判定通过）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import rasterio

ROOT = Path(r"F:\v11_work")
ANCHORS = (2000, 2010, 2020, 2025)
PIXEL_AREA_KM2 = 0.01
SRC_ROOT = ROOT / "anchor_years"
EXPECTED_SRC_STAGE = "v11_model_prediction_county_calibrated"
DST_STAGE = "v10_county_only_anchor"


def completion_path(p: Path) -> Path:
    return p.with_name(p.name + ".complete.json")


def load_json(p: Path) -> dict:
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write_json(p: Path, payload: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def main() -> int:
    for year in ANCHORS:
        src = SRC_ROOT / f"population_mainland_county_calibrated_{year}.tif"
        dst = SRC_ROOT / f"population_mainland_pre_low_density_{year}.tif"
        src_marker = completion_path(src)
        dst_marker = completion_path(dst)
        if not src.exists():
            print(f"[{year}] FATAL: source missing {src}", flush=True)
            return 1
        if not src_marker.exists():
            print(f"[{year}] FATAL: source marker missing {src_marker}", flush=True)
            return 1
        payload = load_json(src_marker)
        if payload.get("stage") != EXPECTED_SRC_STAGE:
            print(f"[{year}] FATAL: unexpected src stage {payload.get('stage')}", flush=True)
            return 1
        if dst.exists() and dst_marker.exists():
            print(f"[{year}] already fixed; skip ({dst.name})", flush=True)
            continue
        if dst.exists() and not dst_marker.exists():
            print(f"[{year}] FATAL: partial dst without marker; recover manually", flush=True)
            return 1
        with rasterio.open(src) as ds:
            profile = ds.profile
            values = ds.read(1).astype(np.float64) * PIXEL_AREA_KM2
        values = np.clip(values, 0.0, None).astype(np.float32)
        with rasterio.open(dst, "w", **profile) as out:
            out.write(values, 1)
        write_json(dst_marker, {
            "stage": DST_STAGE, "year": year,
            "source": str(src), "source_stage": payload.get("stage"),
            "v8_precision": payload.get("precision"),
            "method": "V11 county_calibrated (density person/km2) x 0.01 -> person/pixel; "
                      "fix for low_density input unit bug (V8/V10 口径: 人口/像元)",
            "unit": "person_per_pixel",
            "conversion": f"density_person_per_km2 * {PIXEL_AREA_KM2}",
        })
        positive = int((values > 0).sum())
        total = float(values.sum())
        print(f"[{year}] written {dst.name}: positive={positive:,}  total_pop={total:,.0f}", flush=True)
    print("FIX_PRE_LOW_DENSITY_DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
