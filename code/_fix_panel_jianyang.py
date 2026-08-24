# -*- coding: utf-8 -*-
"""修复 unified_panel 简阳市 2000-2013 人口 (真实值校正)。
- 2000=1,412,523 (五普); 2010=1,071,214 (六普); 2013=1,046,800 (成都年鉴)
- 2000-2010 log 线性插值; 2011-2012 从 107.12 万 log 线性插到 104.68 万
- 备份到同目录 .bak_20260812_jianyang
"""
import shutil
import numpy as np
import pandas as pd

PANEL = r'Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_全国人口密度100米_V7_ML_乡镇县级台港补充\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet'
BAK = PANEL + '.bak_20260812_jianyang'

Y2000, Y2010, Y2013 = 1412523.0, 1071214.0, 1046800.0

def interp_log(v0, v1, t0, t1, t):
    return v0 * (v1 / v0) ** ((t - t0) / (t1 - t0))

new_vals = {}
for y in range(2000, 2014):
    if y == 2000:
        new_vals[y] = Y2000
    elif y <= 2010:
        new_vals[y] = interp_log(Y2000, Y2010, 2000, 2010, y)
    elif y == 2013:
        new_vals[y] = Y2013
    else:  # 2011, 2012
        new_vals[y] = interp_log(Y2010, Y2013, 2010, 2013, y)

print('简阳新序列:')
for y in range(2000, 2014):
    print(f'  {y}: {new_vals[y]:,.0f}')

if not __import__('os').path.exists(BAK):
    shutil.copy2(PANEL, BAK)
    print(f'backup -> {BAK}')
else:
    print('backup already exists')

df = pd.read_parquet(PANEL)
m = (df['base2020_name'] == '简阳市')
print(f'简阳行数: {int(m.sum())}')

# 校验现有值
old = df.loc[m & df.year.between(2000, 2013), ['year', 'population_person', 'source_best_person', 'source_best_type']].copy()
print('修改前:')
print(old.to_string(index=False))

for y, v in new_vals.items():
    idx = df.index[m & (df['year'] == y)]
    for i in idx:
        df.loc[i, 'population_person'] = v
        df.loc[i, 'pop_fixed2020_person'] = v
        df.loc[i, 'pop_fixed2020_wan'] = v / 10000.0
        df.loc[i, 'pop_fixed2020_person_v4'] = v
        df.loc[i, 'pop_fixed2020_wan_v4'] = v / 10000.0
        df.loc[i, 'pop_temporal_smoothed_person_pre_rake_v5'] = v
        df.loc[i, 'source_best_person'] = v
        if y in (2000, 2010):
            df.loc[i, 'source_best_type'] = 'census_resident'
            df.loc[i, 'direct_source_type'] = 'census_resident'
            df.loc[i, 'direct_source_person'] = v
        elif y == 2013:
            df.loc[i, 'source_best_type'] = 'yearbook_total'
            df.loc[i, 'direct_source_type'] = 'yearbook_total'
            df.loc[i, 'direct_source_person'] = v
        else:
            df.loc[i, 'source_best_type'] = 'interpolated_census_yearbook'
            df.loc[i, 'direct_source_type'] = 'interpolated_census_yearbook'
            df.loc[i, 'direct_source_person'] = v
        df.loc[i, 'temporal_repair_flag'] = 0.0
        df.loc[i, 'temporal_repair_method'] = 'manual_jianyang_real_population'
        df.loc[i, 'temporal_repair_reason'] = '简阳2000-2013真实人口校正(五普141.25万/六普107.12万/成都年鉴104.68万)'

df.to_parquet(PANEL, index=False)
print('saved.')

# 校验修改后
new = df.loc[m & df.year.between(2000, 2013), ['year', 'population_person', 'source_best_person', 'source_best_type']].copy()
print('修改后:')
print(new.to_string(index=False))
print('DONE')
