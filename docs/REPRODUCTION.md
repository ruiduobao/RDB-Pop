# RDB-Pop Reproduction Guide

This guide documents the software environment and the end-to-end commands used to produce the RDB-Pop V11 dataset (annual 100 m and 30 m population-distribution grids for China, 2000-2025). The commands reference absolute paths that must be adapted to your machine (see `configs/run_config.example.json`).

## Software environment

```text
14.1 软件环境
- Python：`F:\anaconda\envs\geopanadas_rasterio_env\python.exe`（conda 环境 geopanadas_rasterio_env）。
- 版本（V8 时代技术细节记录 §10，V11 沿用）：Python 3.9.21、NumPy 1.26.4、pandas 2.3.1、Rasterio 1.4.3、GeoPandas 1.0.1、scikit-learn 1.6.0、XGBoost 2.1.4、LightGBM 4.6.0、SciPy 1.13.1、Matplotlib 3.9.4；GDAL 工具链（gdalwarp/gdaladdo/gdal_translate）位于环境 Library\bin。
- 线程环境（set_thread_env）：OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS、GDAL_NUM_THREADS 统一设置；可选 GDAL_CACHEMAX 与内存上限（V7_MEMORY_LIMIT_GB，psutil 检查 RSS，超限抛 MemoryError）。

```

## End-to-end reproduction commands

> Extracted from the V11 technical detail document (section 17). See `RDB-Pop_V11_technical_details.md` for the full pipeline description.

```text
## 17. 端到端复现命令手册（复现指南）★

> 本节给出从数据到最终产品的**完整命令序列**（按实际生产顺序），每个命令附参数、产物与耗时参考（来自运行日志/报告）。运行环境：`conda activate geopanadas_rasterio_env`（Python：`F:\anaconda\envs\geopanadas_rasterio_env\python.exe`）。路径以 `F:\v11_work` 为工作根。

### 17.1 阶段 0：环境与数据准备
```powershell
# 1) 确认 conda 环境与 GDAL 工具链（gdalwarp/gdaladdo/gdal_translate 在环境 Library\bin）
# 2) 输入数据在位检查：面板 parquet、CTAmap gpkg、协变量栅格（见 §5.2/§5.8）、掩膜、港台边界与产品
```

### 17.2 阶段 1：CLCD 比例特征升级（V11 重训前必做）
```powershell
# a) 构建验证过的 0–1 CLCD 面积比例 VRT（26 年 × 9 类 = 234 个）
python F:\v11_work\code\v11_prepare_clcd_vrt.py
#    产物：F:\v11_work\stage5_clcd\validated_clcd_vrt\{year}\CLCD_{year}_{class}_pct_100m.vrt
#    报告：reports\clcd_source_inventory.csv / clcd_fraction_validation_by_year.csv / summary.json
# b) 聚合 + 替换训练矩阵 CLCD 列（县级 26 年 + 乡镇 2000/2010/2020）
python F:\v11_work\code\v11_build_clcd_fraction_stage5.py
#    产物：stage5_clcd\model_training_matrix_fixed2020.parquet（+township 版）+ yearly_checkpoints\
```

### 17.3 阶段 2：模型训练（V11 重训）
```powershell
python F:\v11_work\code\v11_train_v7_2.py --phase all --n-jobs 16
#    输入：stage5_clcd 矩阵 + V5 县级面板 + township 矩阵/映射
#    产物：models\models\production_main_complete_bundle.joblib（+各子模型/评估 bundle）
#          tables\model_metrics.csv / feature_importance.csv / outlier_inventory.csv
#          reports\模型训练评估报告.md
#    耗时参考：训练+评估全流程（177,243 监督样本）数小时级（日志 2026-08-09）
```

### 17.4 阶段 3：锚点年预测与校准（4 个锚点年）
```powershell
python F:\v11_work\code\v11_run_anchor_all.py
#    等价于逐个运行：python v11_pixel_prediction.py --year 2000|2010|2020|2025
#    产物：anchor_years\intermediate\v7_2_0_county_calibrated\population_mainland_county_calibrated_{y}.tif
#          + population_mainland_pop_{y}.tif + stats_v11_anchor_{y}.json + *.complete.json
#    自检：python v11_check_anchors.py（期望逐县 |err| ≤ 0.005 人 / 0.1%）
```

### 17.5 阶段 4：锚点单位修复 + 三沙补丁（2026-08-10 修复链，顺序不可颠倒）
```powershell
# a) 密度(人/km²) → 人口/像元（低密度环节输入契约）
python F:\v11_work\code\v11_fix_pre_low_density.py
#    产物：anchor_years\population_mainland_pre_low_density_{y}.tif（marker unit=person_per_pixel）
# b) 三沙像元补丁（从 V8 county_calibrated 复制 county 1/2）
python F:\v11_work\code\v11_fix_sansha_anchors.py
```

### 17.6 阶段 5：100 m 全链（v11_stage56.py）
```powershell
# 全链（锚点导入→插值→平滑→低密度→整合），断点续跑安全：
python F:\v11_work\code\v11_stage56.py --config F:\v11_work\configs\run_config.json --command all
# 或分步：--command anchors | interpolate --year 2001 | smooth --year 2021 | low_density --year 2020 | integrate --year 2020
# 产物：annual_density\population_density_100m_v10_{y}.tif（26）＋ annual_population\population_100m_v10_ts_{y}.tif（26）
# 审计：reports\annual_low_density_trigger_audit_{y}.csv（26）、anchor_endpoint_hash_guard.json、stage5_6_completion.json
# 耗时参考：低密度 26 年并行（3 worker×5 线程）约数小时（2026-08-10 完成于 17:45）
```

### 17.7 阶段 6：30 m 静态要素与降尺度
```powershell
# a) 水系/道路距离栅格（全量矢量，不筛选）
python F:\v11_work\code\v11_static_factors.py --kind river   # 耗时 ~687s（168 块）
python F:\v11_work\code\v11_static_factors.py --kind road    # 耗时 ~1354s
#    产物：static30\{river,road}_dist_30m_albers.tif（对齐 CLCD 30m 网格）
# b) 静态坡度/CNBH（复用 V9 预 warp 产物；如需重建）：
python F:\v11_work\code\v11_30m_downscale.py --prepare
# c) 单年试点：
python F:\v11_work\code\v11_30m_downscale.py --mode pilot --counties 南山区 简阳市 改则县 --years 2020
# d) 全量 26 年（每波 3 年并行，断点续跑）：
python F:\v11_work\code\v11_run_30m_all.py
#    等价驱动：python v11_run_year.py（每块 80 县进程重生）
#    产物：K:\...\results30\population_density_30m_v11_{y}.tif（26）+ F:\v11_work\diag30\diag_all_{y}.csv
#    耗时参考：fix2 全量 26 年 7.2h（2026-08-11 05:37→12:46）
```

### 17.8 阶段 7：密度→人口换算
```powershell
python F:\v11_work\code\v11_to_count.py all 100m   # 26 年（已完成）
python F:\v11_work\code\v11_to_count.py all 30m    # 26 年（2007–2025 待完成）
#    产物：K:\...\population_count_100m\population_count_100m_v11_{y}.tif 等
# 金字塔：
python F:\v11_work\code\_build_ovr_30m.py          # results30 .ovr（级别 2..64）
python F:\v11_work\code\_build_ovr_count.py 100m   # count_100m .ovr
python F:\v11_work\code\_build_ovr_count.py 30m    # count_30m .ovr（按大小过滤半成品）
```

### 17.9 阶段 8：发布前修复（2026-08-12 顺序）
```powershell
# a) 面板锚点修复（127 县 × 1,776 县-年；先 dry-run 再 apply）
python F:\v11_work\code\v11_apply_panel_fixes.py --dry-run
python F:\v11_work\code\v11_apply_panel_fixes.py --apply
#    备份：fix\backups\{prod}\{code}_{yr}.npz；日志：fix\v11_panel_fix_log.json
# b) 面板真值修复（简阳 2000-2013；孟津/旬阳/禄丰 dip）——修改面板 parquet，执行前确认备份
python F:\v11_work\code\_fix_panel_jianyang.py
python F:\v11_work\code\_fix_panel_dips.py
# c) 100 m 产物修复（简阳 2000-2013 + 金门 26 年 cap+scale；孟津/旬阳/禄丰）
python F:\v11_work\code\_fix_100m_kmjy.py --product dens
python F:\v11_work\code\_fix_100m_kmjy.py --product count
python F:\v11_work\code\_fix_county_scale.py --counties 孟津县,旬阳县,禄丰县
# d) 30 m 产物修复（5 县；**截至 2026-08-12 未执行 dens 版**）
python F:\v11_work\code\_fix_30m_counties.py --product dens
python F:\v11_work\code\_fix_30m_counties.py --product count
# e) 修复后验证
python F:\v11_work\code\_verify_all_fixed.py        # 5 县 × 26 年读回（err < 2.4e-7%）
```

### 17.10 阶段 9：验证（发布门禁）
```powershell
# 30 m 逐县读回守恒（fix2 后应为 0 超标）
python F:\v11_work\code\_audit_30m_fix2.py           # diag_all 26 年汇总（74,107 条 ≤0.1%）
python F:\v11_work\code\v11_verify_conservation.py 2020   # 独立读回（|err|>1% 判失败，退出码 1）
# 30 m 全国验证 + suspect
python F:\v11_work\code\v11_validate_national.py 2020     # reports\validation30\audit_2020.csv 等
# 100 m 整体审查
python F:\v11_work\code\v11_review_anomalies.py           # 全部年份（输出 F:\v10_work\reports\review100_*.csv，见 §15-7）
# 26 年审计汇总 + 三县抽查
python F:\v11_work\code\_verify_26y_audit.py
# 低密度触发审计 CSV 人工核查：reports\annual_low_density_trigger_audit_{y}.csv
```

### 17.11 运行顺序与耗时总览
| 阶段 | 命令 | 耗时参考 |
|---|---|---|
| CLCD VRT + 矩阵升级 | v11_prepare_clcd_vrt.py → v11_build_clcd_fraction_stage5.py | 小时级（26 年 × 9 类 + 乡镇） |
| 训练 | v11_train_v7_2.py --phase all | 数小时（2026-08-09 实跑） |
| 锚点预测 ×4 | v11_run_anchor_all.py | 每年代分钟级（2048 块） |
| 100 m 全链 | v11_stage56.py --command all | 低密度并行后数小时（08-10 17:45 完成） |
| static30 | v11_static_factors.py ×2 | ~23 min（river 687s + road 1354s） |
| 30 m 全量 | v11_run_30m_all.py | **7.2 h**（fix2，08-11） |
| count 换算 ×2 | v11_to_count.py | 100m 每年代 2–3 min；30m 每年代 ~30 min |
| OVR | _build_ovr_*.py | 每文件 10–60 min（3 并行） |
| 修复链 | §17.9 各脚本 | 分钟级（县窗局部） |

### 17.12 运行标识（版本追溯）
| 标识 | 含义 |
|---|---|
| `20260724_093649_stage234_r01` | V7 面板构建（crosswalk/修复/平滑/统一港台面板）父运行 |
| `20260724_104800_stage5678_r01` | V8 全链（阶段 5–8）运行（V11 的 parent_run） |
| `20260724_104222/104500/104600_stage5678_r01` | 同批 V8 运行的其他实例 |
| `V11_retrain_reproduce` | V11 运行标识（run_config.run_id） |
| `2026-08-09 20:33:02` | V11 模型训练完成时间 |
| `2026-08-10 17:45:53` | V11 100 m 全链（问题 1 修复后）完成时间 |
| `2026-08-11 12:46:25` | V11 30 m 全量（fix2 后）完成时间（总耗时 7.2h） |
| `2026-08-12` | 简阳/金门/dip 修复与 count 换算日期 |

```