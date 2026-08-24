# -*- coding: utf-8 -*-
"""V11 锚点预测驱动：串行跑 2000/2010/2020/2025 四年，断点续跑安全。"""
import os
import subprocess
import sys
import time

YEARS = [2000, 2010, 2020, 2025]
OUT = r"F:\v11_work\anchor_years\intermediate\v7_2_0_county_calibrated"
CODE = r"F:\v11_work\code"


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def main() -> None:
    for y in YEARS:
        marker = os.path.join(
            OUT, f"population_mainland_county_calibrated_{y}.tif.complete.json"
        )
        if os.path.exists(marker):
            log(f"{y}: marker 已存在，跳过")
            continue
        log(f"=== 启动 {y} ===")
        r = subprocess.run(
            [sys.executable, "v11_pixel_prediction.py", "--year", str(y)],
            cwd=CODE,
        )
        if r.returncode != 0:
            log(f"{y} 失败 rc={r.returncode}，停止后续年份")
            sys.exit(r.returncode)
        log(f"{y} 完成")
    log("ALL ANCHOR YEARS DONE")


if __name__ == "__main__":
    main()
