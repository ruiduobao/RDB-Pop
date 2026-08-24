# -*- coding: utf-8 -*-
"""修复面板中 missing 源县的 temporal-repair dip (V 形凹坑)。
模式: county_log_linear_interpolation_or_log_jump_cap 把连续缺失年份压低。
修复: 用 dip 两端 repair_flag=0 的可信值 log 线性插值填 dip 区间。
县: 孟津(2007-2014) / 旬阳(2004-2014) / 禄丰(2011-2022)
备份: 同目录 .bak_20260812_dips
"""
import os, shutil
import pandas as pd

PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
BAK = PANEL + '.bak_20260812_dips'

# (县名, 起点年, 起点值, 终点年, 终点值)  —— 端点均为 repair_flag=0 的面板值
PLAN = [
    ('孟津县', 2006, 392974.431957, 2015, 422972.435835),   # 修 2007-2014
    ('旬阳县', 2003, 424452.113715, 2015, 379426.050984),   # 修 2004-2014
    ('禄丰县', 2010, 429934.851010, 2023, 352520.452286),   # 修 2011-2022
]

def interp_log(v0, v1, t0, t1, t):
    return v0 * (v1 / v0) ** ((t - t0) / (t1 - t0))

if not os.path.exists(BAK):
    shutil.copy2(PANEL, BAK)
    print(f'backup -> {BAK}')
df = pd.read_parquet(PANEL)

for nm, t0, v0, t1, v1 in PLAN:
    rows = df[df.base2020_name == nm]
    print(f'== {nm} (id={rows.base2020_raster_id.iloc[0]:.0f}) 修 {t0+1}-{t1-1}')
    for y in range(t0 + 1, t1):
        v = interp_log(v0, v1, t0, t1, y)
        idx = rows.index[rows.year == y]
        for i in idx:
            df.loc[i, 'population_person'] = v
            df.loc[i, 'pop_fixed2020_person'] = v
            df.loc[i, 'pop_fixed2020_wan'] = v / 10000.0
            df.loc[i, 'pop_fixed2020_person_v4'] = v
            df.loc[i, 'pop_fixed2020_wan_v4'] = v / 10000.0
            df.loc[i, 'pop_temporal_smoothed_person_pre_rake_v5'] = v
            df.loc[i, 'source_best_person'] = v
            df.loc[i, 'source_best_type'] = 'interpolated_neighbor_anchor'
            df.loc[i, 'direct_source_person'] = v
            df.loc[i, 'temporal_repair_flag'] = 0.0
            df.loc[i, 'temporal_repair_method'] = 'manual_dip_fix_neighbor_anchor'
            df.loc[i, 'temporal_repair_reason'] = 'missing源temporal-repair凹陷修复(端点log插值)'
        print(f'  填 {y}: {v:,.0f}')

df.to_parquet(PANEL, index=False)
# 校验
for nm, t0, v0, t1, v1 in PLAN:
    t = df[(df.base2020_name == nm) & df.year.between(t0, t1)][['year', 'population_person']]
    print(f'--- {nm} 修复后 ---')
    print(t.to_string(index=False))
print('DONE')
