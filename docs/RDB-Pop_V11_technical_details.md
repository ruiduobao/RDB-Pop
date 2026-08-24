# RDB-Pop V11 技术细节全文档

> **版本**：V11（内部标识 `V11_100m_30m_2000_2025_RETRAIN_REDATA`，run_id `V11_retrain_reproduce`）
> **文档性质**：项目内部技术档案（论文方法部分的可回溯依据），覆盖 V11 全生产链与所复用的 V8/V7 时代组件。
> **生成日期**：2026-08-12（生产状态截至当日 21:00；30 m 人口换算仍在进行中）
> **适用范围**：查询掩膜生成、机器学习设置、自变量清单、时间重建、低密度分配、30 m 降尺度、修复链、验证体系等一切技术细节。
> **铁律**：本文件只记录事实与已知问题，**不修改任何代码与数据**；文档与代码不一致处，以代码为准并在此标注。
> **相关文档**：`RDB-Pop_技术路线.md`（V8 时代，待同步）、`RDB-Pop_技术细节记录.md`（V8 时代，待同步）、论文主稿 `RDB-Pop ..._V11.md`、`修改说明.md`、`F:\v11_work\reports\v11_plan.md`（生产规划）、`F:\v11_work\reports\*_fix_report.md`（各修复报告）。

---

## 目录（大纲）

0. **文档说明与阅读指南**（本文件定位、术语、路径约定、生产状态快照）
1. **总体架构与技术路线**
   - 1.1 数据流总览（面板 → 特征 → 模型 → 锚点 → 时间重建 → 低密度 → 港台整合 → 30 m 降尺度 → count 换算）
   - 1.2 V8 → V11 演进对照表（每步改了什么、为什么）
   - 1.3 目录与磁盘布局（Z 盘数据、F 盘中转、K 盘归档）
2. **网格与坐标系契约**
   - 2.1 100 m 公共网格（Albers 参数、尺寸、transform、像元面积）
   - 2.2 30 m canonical 网格（CLCD 原生 Albers、尺寸、transform、像元面积）
   - 2.3 栅格文件契约（dtype、nodata、压缩、金字塔、.complete.json 机制）
3. **统一人口面板（V7 面板，V11 使用）**
   - 3.1 面板组成（75,140 条、大陆 2,850 / 香港 18 / 台湾 22）
   - 3.2 字段字典（population_status / timing / boundary_match_method 等）
   - 3.3 港台面板（香港年中陆地人口 18 区；台湾年底户籍人口 22 县市；数据源与表号）
   - 3.4 面板文件与校验值（parquet/CSV 路径、SHA-256）
4. **历史边界与 crosswalk（V8 组件）**
   - 4.1 CTAmap v2.0（2000–2025 逐年边界；T(N+1) 对齐规则）
   - 4.2 固定 2020 县界与 ID 栅格（base2020_county_id_100m.tif；ID 编码）
   - 4.3 crosswalk 权重（WorldPop/LandScan/PopSE 2020 等权混合支撑；主权重公式；面积/矢量回退；identity/split/merge 判定）
   - 4.4 面板三层优化（空间统一 / 时序异常修复 / 残留平滑；阈值与 raking）
   - 4.5 来源审计四分类与计数
5. **协变量与特征工程（自变量清单）**
   - 5.1 38 项冻结特征完整清单（顺序、分组、时间处理）★
   - 5.2 协变量栅格清单与源路径（13 个连续变量 + GRUS + 9 类 CLCD）★
   - 5.3 逐年显式映射表 covariate_year_map_explicit.csv（每年用哪年数据；ghs 五期映射、ntl 2025→2024、hfp 2025→2022、road 可用年份）★
   - 5.4 zonal 特征聚合方法（掩膜内均值/对数均值/类别占比；NumericAccumulator/ClassAccumulator）
   - 5.5 CLCD 比例特征升级（validated_clcd_vrt；九类像元比例；合理性校验 0.5–1.5）
   - 5.6 像元级特征重建（make_feature_matrix；预测时 CLCD 比例归一化）
   - 5.7 排除规则（ref_ / support_external_mix_ 不进模型）
   - 5.8 **输入数据详解**（14 个数据档案：普查/年鉴/CTAmap/CLCD/Copernicus DEM/GHS/GRUS/CNBH/夜光/HFP/HydroRIVERS/OSM 道路/派生栅格/外部混合支撑）★
   - 5.9 **港台产品链细节**（18 区/22 县市生产规则、协变量缺失、并集掩膜）★
   - 5.8 **输入数据详解**（14 个数据档案：普查/年鉴/CTAmap/CLCD/Copernicus DEM/GHS/GRUS/CNBH/夜光/HFP/HydroRIVERS/OSM 道路/派生栅格/外部混合支撑）★
6. **人口居住区掩膜（生成规则）**
   - 6.1 掩膜用途（模型硬预测域；低密度活动锚点）
   - 6.2 输入与阈值（CLCD 不透水面；GHS 连续两时相>0；夜光连续两年>0.6；海拔>5000m 排除；坡度>25° 排除；持续不可居住地类；HFP<6 排除）★
   - 6.3 回退程序（无候选像元的正人口县）
   - 6.4 掩膜规格与值域（1/0/255；分辨率）
7. **机器学习模型（V7.2，V11 重训）**
   - 7.1 训练数据（县 74,100 + 乡镇 103,143 = 177,243 监督记录；25,695 无目标乡镇排除）
   - 7.2 响应变量与截尾（log1p(人口/掩膜面积)；99.5% 分位截断 58,854.77 人/km²；训练截尾/测试不截尾）
   - 7.3 样本加权（县 26 年总权重=1）
   - 7.4 模型结构与超参数（RF/XGB/LGBM 全部超参数；stacking 线性元模型；random_state=20260721）★
   - 7.5 数据划分（strict_spatial_holdout：417 县组、14,988 记录、0.15；popse_compatible_township_holdout；按年子集）
   - 7.6 评估指标与结果（model_metrics.csv 全表；V10 vs V11 对比）
   - 7.7 模型资产（bundle 内容、imputer、feature importance、outlier inventory）
8. **锚点年预测与县级校准**
   - 8.1 像素预测（两遍法；预测域=掩膜∩ID>0；CLCD 比例归一化）
   - 8.2 县级比例校准（ratio = 真值/预测；乘回；跳过规则）
   - 8.3 锚点产物（county_calibrated / pop / pre_low_density；marker 契约）
   - 8.4 零支撑回退（1+GHS+NTL 比例回退，技术细节记录 §6）
9. **100 m 全链生产（v11_stage56.py）**
   - 9.1 阶段与命令（anchors/interpolate/smooth/low_density/integrate/all）
   - 9.2 锚点导入（V11 自产 county_calibrated；单位修复 pre_low_density）★
   - 9.3 县内对数份额插值（公式、epsilon=1e-12、三个时段）
   - 9.4 2021–2024 平滑（1:2:1 相对份额；端点哈希保护）
   - 9.5 精度校正（precision_correct：tolerance 0.5 人；7 轮；float32 量化说明）★
   - 9.6 低密度有限承载再分配（触发条件、土地权重、容量、距离衰减、搜索半径、活动锚点、GHS 覆盖率自适应、allocate 算法）★
   - 9.7 港台整合与三沙联合组（优先级掩膜、守恒修正、sansha 规则）
   - 9.8 产物与命名（annual_population / annual_density；v10 命名沿用说明）
10. **30 m 降尺度引擎（v11_30m_downscale.py）**
    - 10.1 先验与网格（V11 100m 守恒密度；CLCD 30m Albers 网格）
    - 10.2 静态要素（slope/CNBH 复用 V9；road_dist/river_dist 生成）★
    - 10.3 权重公式（CLCD 类权重 {1:0.10, 8:1.0}、CNBH 归一化、高建筑提权、坡度因子、道路/河流因子）★
    - 10.4 cap_alloc 守恒分配（钳制、三级回补、fb_basis；拉孜案例）★
    - 10.5 块归一化 B=3 与全局比例修正（90m 窗口、先验守恒）
    - 10.6 分块驱动与资源限制（run_year/run_all；GDAL 环境；3 年一波）
    - 10.7 产物与 diag（diag_all_{y}.csv 列；守恒打印）
11. **密度→人口换算（v11_to_count.py）**
    - 11.1 换算因子（100 m=0.01、30 m=0.0009；常数乘法）
    - 11.2 输出规格与校验（ratio 0.99999998；BigTIFF/DEFLATE）
    - 11.3 进度状态（100m 26/26 完成；30m 26/26 完成）★
12. **发布前修复链（2026-08-12）**
    - 12.1 面板锚点修复（127 县 × 1,776 县-年；目标来源；等比缩放；备份 .npz；读回 0.001%）★
    - 12.2 简阳修复（2000–2013 真值序列；逐年份值）★
    - 12.3 金门修复（cap=min(p99×3,50000)；26 年；BBOX）★
    - 12.4 dip 县修复（孟津/旬阳/禄丰；窗口与端点）★
    - 12.5 邻县审计方法（几何邻接、密度中位数、ratio 0.5/2.0）
    - 12.6 100 m / 30 m 修复脚本差异与执行状态（results30 未修复 → 已知问题）★
13. **验证体系**
    - 13.1 30 m 逐县读回（diag_all / verify30_conservation；74,107 条 ≤0.1%；拉萨城关区已消除）★
    - 13.2 低密度触发审计（74,074 分区年；2,444 触发；100% 成功；最大残差 0.0015 人）
    - 13.3 national 验证与 suspect 审计
    - 13.4 年际差值/密度-人口等价检查
    - 13.5 外部比较（V11 已重跑；路径）
   - 13.6 检查阈值速查
   - 13.7 **对标产品详解**（WorldPop/LandScan/PopSE/GHS-POP/GPWv4/globalPOP/RESDC 七产品档案 + 对比口径表）★
   - 13.8 **数据质量评估与对比结果汇总**（模型指标/守恒/外部对比结果/面板一致性/30m 一致性/指标定义/适用性）★
0.5 **高频查询索引（FAQ）** 见文档开头
17. **端到端复现命令手册**（全部命令与耗时）★
18. **问题案例档案**（曲麻莱/波密/理塘/拉孜/简阳/金门/孟津-旬阳-禄丰 七案例）★
附录 F：论文关键数字溯源表 ★
附录 G：关键文件 SHA-256 校验值 ★
14. **计算环境与资源**
    - 14.1 软件环境（conda geopanadas_rasterio_env；版本清单）
    - 14.2 资源限制（20 CPU / 36 GiB；低密度 3×5 线程；GDAL 缓存）
    - 14.3 可恢复性（.complete.json；原子写；断点续跑；hash guard）
15. **已知问题与待办清单（文档内登记，不改代码）**
    - 15.1 30 m count 换算未完成（2007–2025）
    - 15.2 results30 5 县修复未执行（与 count_30m 不一致）
    - 15.3 金门面板 2015–2023 偏低待二次确认
    - 15.4 年际差值栅格未生成
    - 15.5 100 m 密度文件名沿用 v10 标识（命名契约）
    - 15.6 配套文档（技术路线/技术细节记录/README）滞后
    - 15.7 其他代码级疑点（记录位置，供复核）
16. **附录**
    - A. 38 特征与 Appendix A 对照表
    - B. 关键文件路径速查表（输入/中间/输出/报告）
    - C. 关键数值速查表（阈值/容差/常量）
    - D. 术语表
    - E. 与论文正文的对应关系

> 标注 ★ 的章节为必查重点（用户高频查询项：掩膜怎么生成、ML 怎么设置、有哪些自变量）。

# 正文
## 0. 文档说明与阅读指南

### 0.1 文档定位
- 本文件是 **RDB-Pop V11**（中国 2000–2025 年 100 m 年度人口密度栅格数据集 + 30 m 降尺度密度产品）的**全链技术档案**，覆盖：人口面板 → 边界 crosswalk → 协变量/特征 → 居住区掩膜 → 机器学习 → 锚点预测 → 时间重建 → 低密度再分配 → 港台整合 → 100 m 全链 → 30 m 降尺度 → 密度→人口换算 → 发布前修复 → 验证体系。
- 可作为论文方法部分、审稿回复、复现实验的**逐项参数查询手册**。
- 与论文主稿（`RDB-Pop ..._V11.md`）和《修改说明.md》配套：本文件记录**怎么做**，论文记录**做了什么**。

### 0.2 依据与来源
| 来源 | 位置 |
|---|---|
| V11 生产代码 | `F:\v11_work\code\`（约 1.1 万行，90+ 脚本） |
| V11 配置 | `F:\v11_work\configs\run_config.json`、`covariate_year_map_explicit.csv` |
| 模型资产与评估 | `F:\v11_work\models\`（bundle、training_config、model_metrics、评估报告） |
| 生产报告 | `F:\v11_work\reports\`（v11_plan、各 fix_report、审计 CSV、diag） |
| 最终产品 | `K:\人口密度论文\全国人口密度100米_30米_V11\`（results30 / population_count_100m / population_count_30m） |
| 100 m 密度产物 | `F:\v11_work\annual_density\`（26 年，文件名沿用内部 v10 标识） |
| V8/V7 时代组件 | `Z:\Mywork\论文\中国人口密度2000-2026\1.数据\4.5_..._V7_ML_乡镇县级台港补充\`、`4.6_..._V8_最终结果\`、`0_整理后的面板数据\`、`1.3_人口居住掩膜产品数据\` |
| 统一面板 | `Z:\...\4.5_...\05_最终成果\2000-2025_V7_统一港台面板\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet` |

### 0.3 阅读约定
- **代码为准原则**：本文件与任何文档（含论文、旧技术细节记录）冲突时，以 `F:\v11_work\code\` 实际代码与磁盘产物为准；冲突点在本文件"已知问题"中登记。
- 路径简写：`DATA` = `Z:\Mywork\论文\中国人口密度2000-2026`；`F:` = `F:\v11_work`（生产中转盘）；`K:` = `K:\人口密度论文\全国人口密度100米_30米_V11`（30 m/100 m count 归档盘）。
- **版本语境**：V7/V7.2/V8/V9/V10 均为内部迭代版本标识（均未对外发布）；V11 为对外发布版本。V11 复用了 V8 的部分产物与 V7.2 模型结构。

### 0.4 生产状态快照（更新至 2026-08-16）
| 项 | 状态 |
|---|---|
| 100 m 密度（26 年） | 完成（F:\v11_work\annual_density，v10 命名） |
| 100 m 人口（26 年） | 完成（K:\...\population_count_100m） |
| 30 m 密度（26 年） | 完成（K:\...\results30，fix2 后版本） |
| 30 m 人口 | **完成（26/26）**：K:\...\population_count_30m 2000–2025 齐全 |
| 年际差值（25 年） | **未生成**（按发布口径不发布，见 §13.4） |
| 简阳/金门/dip 5 县修复 | 100 m 完成；30 m count 完成；30 m 密度待确认（见 §15-2） |

---


### 0.5 高频查询索引（FAQ 速查）★
| 问题 | 直达章节 |
|---|---|
| 居住区掩膜是怎么生成的（阈值/公式）？ | §6（尤其 §6.2–6.4） |
| 38 个自变量（特征）完整清单？ | §5.1（表）+ 附录 A |
| 每年各协变量用哪一年的数据？ | §5.3（ghs/road/hfp/ntl 借用规则表） |
| 机器学习怎么设置的（超参数/划分/加权/截尾）？ | §7（7.2–7.5） |
| 模型效果如何（R²/误差）？ | §13.8.2（V11 实测）+ §7.6 全表 |
| 训练/预测的特征顺序契约？ | §5.1、§7.4、v11_common.FEATURES |
| 锚点年怎么预测和校准的？ | §8（两遍法 + ratio 公式） |
| 中间年份怎么插值的？ | §9.3（公式） |
| 低密度县怎么再分配（触发条件/权重/容量）？ | §9.6（全部参数） |
| 30 m 是怎么降尺度的（权重公式/守恒）？ | §10（10.3–10.5） |
| 道路/河流提权因子参数？ | §10.3 |
| 密度栅格怎么换算成人口栅格？ | §11（0.01 / 0.0009） |
| 简阳/金门/dip 为什么修复、怎么修的？ | §12（12.2–12.4） |
| 拉萨城关区问题解决了吗？ | §13.1、§13.8.3、§15 |
| 与 WorldPop/LandScan 等怎么对比的？ | §13.7（产品档案）、§13.8.4（结果表） |
| 数据质量怎么样（守恒/一致性）？ | §13.8（13.8.2–13.8.9） |
| 最终产品在哪个目录、什么命名？ | §1.3、§9.8、§11.3 |
| 统一面板怎么构建的？ | §3、§4 |
| 怎么从零复现整个流程？ | §17 复现命令手册 |
| 有哪些已知问题/未完成项？ | §15 |
## 1. 总体架构与技术路线

### 1.1 数据流总览
[统计输入] 省级/地级/县级逐年统计 + 普查年乡镇统计 + 香港18区 + 台湾22县市
    |  CTAmap 历年边界（2000–2025）
    v
[统一面板] 固定2020县界 crosswalk → 时序三层修复 → 省级 raking → unified_panel（75,140 条）
    |
    v
[特征/模型] 38 项冻结特征（掩膜内 zonal 聚合）→ V7.2 stacking（RF+XGB+LGBM → 线性元模型）
    |  训练响应 = log1p(人口/居住掩膜面积)；随机种子 20260721
    v
[锚点年] 2000/2010/2020 普查锚点 + 2025 非普查端点：像元预测 → 县级比例校准（仅县级）
    |
    v
[时间重建] 2001–2009 / 2011–2019 / 2021–2024：县内像元份额对数插值 + 2021–2024 1:2:1 份额平滑
    |
    v
[低密度再分配] county-only 分区审计：土地覆盖/容量/距离约束的有限承载再分配（26 年 × 2,849 分区）
    |
    v
[港台整合] 港台详细边界优先掩膜叠加 + 大陆在掩膜外做县级守恒修正 + 三沙联合守恒组
    |
    v
[100 m 产物] population_density_100m_v10_{y}.tif（密度）+ population_100m_v10_ts_{y}.tif（人口）
    |
    v
[30 m 降尺度] 先验 = V11 100m 守恒密度 → CLCD 30m 网格 dasymetric 权重
    （CLCD+CNBH+坡度+道路距离+河流距离）→ cap_alloc 守恒分配 → population_density_30m_v11_{y}.tif
    |
    v
[count 换算] 100m ×0.01、30m ×0.0009 → population_count_*_v11_{y}.tif

### 1.2 V8 → V11 演进对照表
| 环节 | V8（早期） | V10（中期） | V11（发布版） | 关键代码 |
|---|---|---|---|---|
| 校准层级 | 普查年先乡镇校准、县级剩余区兜底（双层） | 仅县级比例校准 | 同 V10（仅县级）；修复 slope/GHS/road 三类协变量数据后**全链重训重产** | v11_stage56.py |
| 锚点来源 | V8 自产 county_calibrated（含乡镇层） | 复用 V8 county_calibrated | **V11 自产** county_calibrated + 单位修复（密度×0.01 → 人口/像元） | v11_pixel_prediction.py、v11_fix_pre_low_density.py |
| 低密度输入单位 | 人口/像元 | 同 V8 | 修复单位 bug；GHS 覆盖率 >95% 自适应跳过 anchor/activity | v11_stage56.py L399-405 |
| 精度校正容差 | 0.005 人 | 0.005 人 | **0.5 人**（float32 量化噪声下限 ~0.1 人；0.5 人 ≈ 全国总量 3.5e-9） | v11_stage56.py L85-89 |
| 30 m 先验 | —（V9 试点） | V10 100m 密度 | **V11 自己的 100m 密度** | v11_30m_downscale.py |
| 30 m 权重 | V9：CLCD+CNBH+坡度 | 同 V9 | + **道路距离**（1km 内 ≤1.5 倍）+ **河流距离**（500m 内 ≤1.3 倍） | v11_30m_downscale.py L64-66, L111-126 |
| cap_alloc 回补 | — | 单级（拉孜县 2000 丢 68% 人口） | **三级回补**（主权重 → 100m 先验 → 均匀兜底），守恒硬保证 | v11_30m_downscale.py L128-159 |
| 面板修复 | 127 县 × 1,776 县-年（V8/V9 整理） | 同左 | 同左（V11 沿用 V10 目标）；**另加 2026-08-12 简阳/金门/dip 5 县修复** | v11_apply_panel_fixes.py、_fix_*.py |
| count 换算 | 无 | 无 | 新增（100m=0.01、30m=0.0009） | v11_to_count.py |

### 1.3 目录与磁盘布局
| 盘 | 角色 | 内容 |
|---|---|---|
| Z:\...\1.数据 | 数据资产 | 面板、CTAmap（1.1_CTAMAP）、掩膜（1.3）、协变量栅格（2.*）、对标产品（3.*）、实验版本（4.1–4.9） |
| F:\v11_work | V11 生产中转 | code、configs、models、annual_density（100m 密度终产物）、annual_population、anchor_years、interpolated_years、intermediate、static30、vec、diag30、reports、logs、fix、stage5、stage5_clcd |
| F:\v9_30m_work | V9 遗留静态层 | static30（slope_30m_albers、cnbh_30m_albers）、clcd_30m（预 warp CLCD） |
| K:\人口密度论文\全国人口密度100米_30米_V11 | 归档 | results30（30m 密度 26 年）、population_count_100m（26 年）、population_count_30m（7 年）、annual_density_100m_pre_bomi_fix（波密修复前快照）、results30_stale_before_fix2（fix2 前快照） |

---

## 2. 网格与坐标系契约

### 2.1 100 m 公共网格（全部 100 m 产品）
| 项 | 值 |
|---|---|
| 投影 | China Albers 等积（Albers_Conic_Equal_Area），WGS 84 基准 |
| 中央经线 / 标准纬线 | 105°E / 25°N、47°N |
| 分辨率 | 100 m × 100 m |
| 标称像元面积 | 0.01 km² |
| 尺寸（宽 × 高） | 48,413 × 40,524 |
| 仿射变换 | (100, 0, -2629600, 0, -100, 5924300) |
| 数据类型 / NoData | float32 / 0 |
| 网格契约基准（reference_raster） | `Z:\...\4.5_...\05_最终成果\2020\V7.2_CLCD比例县乡约束\outputs\population_100m_2020_v7_2_clcd_fraction_township_residual.tif` |

### 2.2 30 m canonical 网格（全部 30 m 产品）
| 项 | 值 |
|---|---|
| 网格来源 | **CLCD 原生 Albers 30 m 网格**（`CLCD_v01_2020_albert.tif` 的 CRS/transform/shape，v11_30m_downscale.py L68-74） |
| 分辨率 | 30 m × 30 m |
| 标称像元面积 | 0.0009 km² |
| 尺寸（宽 × 高） | 161,378 × 135,079 |
| 仿射变换 | (30, 0, -2629624.78, 0, -30, 5924251.56) |
| 数据类型 / NoData | float32 / 0 |

### 2.3 栅格文件契约（v11_common.py）
- 写产品一律：`GTiff / float32 / nodata=0.0 / tiled(512×512) / COMPRESS=DEFLATE / PREDICTOR=3 / zlevel=6 / BIGTIFF=YES`（output_profile）。
- 内部金字塔：`build_internal_overviews` 级别 [2,4,8,16,32,64]（min(shape)//level ≥ 32 才建），重采样 average；发布 count/30m 产品用外置 `.ovr`（gdaladdo -ro，见 §14.3）。
- **值 0 语义**：同时表示"有效零人口"与"域外背景"，域判定须用行政边界/掩膜。
- 完成标记机制：每个产物旁写 `{file}.complete.json`（stage、year、精度、路径、大小、完成时间）；`is_complete()` = 文件与 marker 同时存在；重跑拒绝覆盖已完成产物（atomic_finish 抛 FileExistsError）。
- 中间文件写 `.part.*` 后缀，完成后 `os.replace` 原子改名。

---

## 3. 统一人口面板（V7 面板，V11 使用）

### 3.1 面板组成（75,140 条 = 26 年 × 2,890 单元/年）
| 区域 | 每年活动单元数 | 单元年记录数 | 人口口径 | 状态构成 |
|---|---:|---:|---|---|
| 大陆（mainland） | 2,850 | 74,100 | 县级年度面板（普查/年鉴/户籍/推算混合） | official 26,067；official_adjusted 952；interpolated 47,081 |
| 香港（hong_kong） | 18 | 468 | 年中陆地人口 | official 436；estimated 32 |
| 台湾（taiwan） | 22 | 572 | 年底户籍人口 | official 518；official_adjusted 54 |

> 上述计数为 2026-08-12 面板 parquet 直接统计（与论文表 1 一致）。
> **特殊单元**：三沙市西沙区/南沙区在面板中为特殊行（raster_id 1/2，admin_code 为 V7RID000001/V7RID000002；南沙区每年 2 行），合并为联合守恒组处理（见 §9.7）；**金门县 region=mainland（admin_code 350527，福建），raster_id=930**，但其栅格区域在 100 m 审查中被按港台口径（hktw_frac≥0.5）跳过守恒判定——这正是金门总量脱节的根因（见 §12.3）。另有 6 个"不统计"特殊单元（澳门、儋州、东莞、嘉峪关、中山与海西州等）位于活动面板内参与 100 m 审计，但 30 m 读回不含它们。

### 3.2 字段字典（关键字段）
| 字段 | 含义 | 主要取值 |
|---|---|---|
| region | 区域 | mainland / hong_kong / taiwan |
| admin_code / base2020_code | 行政代码（6 位）/ 固定2020代码 | — |
| base2020_raster_id | 固定 2020 县级栅格 ID（三沙为 1/2 联合组） | 关键连接键 |
| year | 统计年（2000–2025） | — |
| population_person | 活动面板人口（人；发布口径） | 修复后值 |
| population_status | 记录状态 | official / official_adjusted / estimated / interpolated |
| population_timing | 人口参考时点 | 年中/年末等 |
| current_boundary | 是否为现行边界记录 | 布尔 |
| boundary_match_method | 边界匹配方法 | external_mix_2020_support / area_fallback / vector_geometry_fallback / no_overlap |
| source_best_type | 最佳来源类型 | census_resident / yearbook_total / hukou_fallback / missing / interpolated_neighbor_anchor / interpolated_census_yearbook |
| temporal_repair_flag / _method / _reason | 时序修复标记 | 0/1；manual_* 等 |
| temporal_smooth_flag_v5 / _method_v5 | V5 平滑标记 | — |
| census_anchor_protected | 普查锚点保护 | 0/1（7,556 条 = 1） |

### 3.3 港台面板
- **香港**：政府统计处表 110-02001（区议会分区年中陆地人口）；全港—18 区两级。
- **台湾**：内政部户政司县市人口统计（年底户籍人口）；台湾—22 县市两级。
- 港台旧整体汇总代码不进入活动面板（保留在历史归档）；港台与大陆人口概念**不作强制等同**。

### 3.4 面板文件与校验值
- Parquet：`...\runs\20260724_093649_stage234_r01\intermediate\unified_population_panel_2000_2025_v7_ts_hktw.parquet`（6,183,955 字节）
- CSV：同目录同名 `.csv`
- V8 时代校验值（技术细节记录 §3）：Parquet `b44df95a...686ca3`、CSV `813cfe81...82a992`（08-12 面板修复后哈希已变化，未重新登记）
- 修复前备份：`.bak_20260812_jianyang` / `.bak_20260812_dips`（同目录）

### 3.5 面板来源审计（论文 §4.1 数字依据）
初始固定县级面板（74,152 条 = 74,100 活动 + 52 条掩膜面积为零的港台占位单元）四分类：
| 类别 | 条数 | 占比 | source_best_type 对应 |
|---|---:|---:|---|
| 普查常住人口锚点 | 7,562 | 10.20% | census_resident |
| 年鉴统计记录 | 47,744 | 64.39% | yearbook_total |
| 户籍或年鉴兜底记录 | 8,791 | 11.86% | hukou_fallback |
| 推算或父级约束记录 | 10,055 | 13.56% | missing + interpolated_* |

> 注：2026-08-12 面板修复将 36 条 missing 重分类为 interpolated_*（仍属"推算"类）、3 条转为普查/年鉴类；四舍五入占比不变。空间转换（non-identity crosswalk）3,963 条、显式时序异常修正 2,296 条、显式时序平滑 1,968 条（修复后按 flag 直接计数为 2,276 / 46,695，差异源于审计定义口径，见 §15）。

---

## 4. 历史边界与 crosswalk（V8 组件，V11 沿用）★

### 4.1 CTAmap 与时序对齐
- 边界来源：CTAmap v2.0（Cheng 2025；Cheng 等 2025），覆盖 **2000–2025 年逐年**县级/地级/省级边界。2025 统计年沿用 2026 年初（T2026）边界集合近似 2025 年末行政状态。
- **时序对齐铁律：统计年 N 的人口连接到 T(N+1) 年初边界**（近似 N 年末行政状态），N↔N 直接 join 视为 bug（2000–2010 直接 join 丢约 700 县）。
- 大陆面板使用固定 2020 县级容器（base2020_county 2850 个），历史边界全部 crosswalk 到该容器。

### 4.2 crosswalk 权重构建（02_build_crosswalk_to_fixed2020_v3.py，位于 4.4\代码\）
- **网格**：base2020_county_id_100m.tif（100 m Albers）；像元面积 0.01 km²。
- **支撑**：WorldPop 2020（1 km）+ LandScan 2020 + PopSE 2020（100 m），各 1/3 权重；WarpedVRT 双线性重采样到 100 m 网格 → 各自归一化（除以全图总和）→ `support = Σ (arr/total_i) × (1/3)` → × 1e12（SUPPORT_SCALE 防浮点下溢）；输出 `stage2_crosswalk\support\support_external_mix_2020_100m.tif`。
- **源县栅格化**：逐年县级 gpkg（常住人口_万人）打 source_raster_id 栅格化为 int32。
- **主权重公式**：
  `support_share = support_sum(源∩base) / Σ_base support_sum`（按源县归一）；
  `final_share = support_share`（源县支撑总和 >0），否则 `area_share = 像元数占比`（面积回退，crosswalk_method=area_fallback）；
  `allocated_pop = 源人口 × final_share`。
- **矢量几何回退**：栅格化后完全无交叠的源县，按矢量相交面积分配（先按省+地级+县名/区划码匹配 base 县，再空间索引求交）；面积全 0 均分；标记 vector_geometry_fallback。
- **identity/split/merge 判定**：`identity` = 源县仅 1 个 base 县 且 base 县仅 1 个源县 且 final_share > 0.995；`split` = 源县 >1 个 base；`merge` = base 县 >1 个源。
- **输出**：crosswalk_v3_{year}_to_2020.csv（pair_id = source_id×stride + base_id）+ 质量表 + lookup。
- **大陆单元年方法分布**（unified_panel.boundary_match_method）：external_mix_2020_support 74,058 / no_overlap 20 / area_fallback 16 / vector_geometry_fallback 6。

### 4.3 固定 2020 县级面板（03_build_fixed2020_county_panel_v3.py）
- 按 base2020_raster_id 汇总：pop_fixed2020_wan、crosswalk_dominant_source_share、**crosswalk_entropy = −Σ p·ln p**、source_count、crosswalk_flag_major/method_major。
- admin_change_flag = 0（identity）或 1；无交叠县人口 0、flag=no_overlap。
- 输出 `结果数据\county_panel\fixed2020_county_population_panel.parquet`。

### 4.4 面板三层优化（论文 §3.2）
1. **时序异常修复（07_repair_fixed2020_panel_temporal_v4.py）**：
   - 候选阈值：MAJOR_PCT=0.30 且 MAJOR_ABS=50,000 人；SEVERE_PCT=1.00 且 SEVERE_ABS=100,000；LOG_JUMP_CAP=0.50。
   - 检测（log1p 空间，最多 4 轮）：isolated_spike_or_dip（反向跳变 |dev|>0.35 且边差>50,000）、large_reversal（较小反向跳变>0.55 且边差>50,000）、rolling_median_outlier（±2 年窗中位数偏离 > max(0.45, 5·MAD) 且差>100,000）、short_level_shift_segment（短段 ≤4 年且与段中位数差>0.80 且差>100,000 或与全局差>1.00 且差>150,000）、global_series_outlier（偏离全局中位数 >1.15 且差>200,000）、direct_source_disagreement（面板/直接源比值 >3 或 <1/3 且差>150,000）。
   - **普查锚点保护**：source_best_type == census_resident 的年份不标记不修正。
   - 修复：log1p 空间线性插值 + 相邻 log 差压到 ±0.50（12 轮双向往返）；每轮后省级 raking（目标 = 各省常住人口 1949-2025 补全表的总人口；factor = target/pre_sum）。
2. **残留平滑（10_smooth_fixed2020_panel_temporal_v5.py）**：
   - 参数：MAJOR_REL=0.30/MAJOR_ABS=50,000；LOCAL_REL=0.25/LOCAL_ABS=50,000；**CAP_LOG = ln(1.30) = 0.26236**（单次修正幅度上限）。
   - 三步：局部对数插值（≤6 轮，局部极值且差>50,000 且相对差>0.25 → 左右均值替换）→ 滚动对数中位数（≤4 轮，窗 5，仅邻接 major jump 且偏离>50,000 且相对>0.30）→ 邻接 log 跳变截断（≤10 轮，jump_score = absdiff/MAJOR_ABS + rel/MAJOR_REL；±ln1.30）。
   - raking 目标 = 每省每年 V4 原始省和。
3. 三个阶段均保留原值/调整标志/原因/比例因子（temporal_repair_*、temporal_smooth_*、temporal_rake_factor_v4/v5 等字段）。

---

## 5. 协变量与特征工程（自变量清单）★

### 5.1 38 项冻结特征完整清单
模型冻结顺序（`v11_common.py FEATURES` 与 `training_config.json main_features` 完全一致；顺序是模型契约，推理时不得重排）：
| 顺序 | 变量组 | 冻结变量名（组内顺序不变） | 数量 | 时间处理 |
|---:|---|---|---:|---|
| 1–2 | 坡向 | aspect_log1p_mean, aspect_mean | 2 | 静态 |
| 3–11 | CLCD 土地覆盖 | clcd_barren_pct, clcd_cropland_pct, clcd_forest_pct, clcd_grassland_pct, clcd_impervious_pct, clcd_shrub_pct, clcd_snow_pct, clcd_water_pct, clcd_wetland_pct | 9 | 逐年映射 |
| 12–13 | 海岸距离 | coast_log1p_mean, coast_mean | 2 | 静态 |
| 14–15 | 高程 | dem_log1p_mean, dem_mean | 2 | 静态 |
| 16–17 | GHS 建成环境 | ghs_log1p_mean, ghs_mean | 2 | 多时相显式映射 |
| 18–19 | GRUS 聚落类型 | grus_rural_pct, grus_urban_pct | 2 | 逐年 |
| 20–21 | Human Footprint | hfp_log1p_mean, hfp_mean | 2 | 可用年份映射 |
| 22–23 | 纬度 | lat_log1p_mean, lat_mean | 2 | 静态 |
| 24–25 | 经度 | lon_log1p_mean, lon_mean | 2 | 静态 |
| 26–27 | 夜光 | ntl_log1p_mean, ntl_mean | 2 | 逐年映射 |
| 28–31 | 河流距离 | river_all_log1p_mean, river_all_mean, river_main_log1p_mean, river_main_mean | 4 | 静态 |
| 32–33 | 道路密度 | road_log1p_mean, road_mean | 2 | 可用年份映射 |
| 34–35 | 地形粗糙度 | roughness_log1p_mean, roughness_mean | 2 | 静态 |
| 36–37 | 坡度 | slope_log1p_mean, slope_mean | 2 | 静态 |
| 38 | 目标年份 | year | 1 | 年度索引 |

> `*_mean` = 行政单元（掩膜内）均值；`*_log1p_mean` = log1p 变换后均值；`*_pct` = 类别像元占比。
> 训练侧 38 特征 = 13 个连续变量 × 2 + 9 个 CLCD 占比 + 2 个 GRUS 指示 + year。
> 注意：模型训练脚本中没有硬编码 FEATURES 常量——特征来自两矩阵**数值公共列**的字母序排序，再经 usable() 过滤（全缺失列、唯一值 ≤1 列剔除），最终恰为 38 个；冻结快照在 training_config.json。**训练侧实际剔除**：building_volume_log1p_mean / building_volume_mean（全缺失）、grus_semiurban_pct（常量）。推理侧（v11_common / v11_pixel_prediction）硬编码 FEATURES 并校验 bundle 一致性。

### 5.2 协变量栅格清单与源路径
| 逻辑名 | 数据 | 目录（DATA 下） | 时间处理 |
|---|---|---|---|
| dem / slope / aspect / roughness | Copernicus DEM 30m 派生产品（100m 重采样版） | 2.3_DEM坡度坡向\100米分辨率 | 静态 |
| river_all / river_main | HydroRIVERS 河流距离（所有河流/主要河流） | 2.10_水系_HydroRIVERS | 静态 |
| coast | 海陆距离 | 2.8_海岸距离 | 静态 |
| lon / lat | 经纬度栅格（Albers） | 2.9_经纬度栅格 | 静态 |
| ntl | 夜光（DMSP/VIIRS 校准序列：1992–2011 simulated + 2012–2024 SVDNB） | 2.11_夜光数据\中国区裁剪_100米 | 逐年（2025 用 2024） |
| ghs | GHS-BUILT-S 不透水面 | 2.5_GHS不透水面数据\处理后的100米的数据集 | 五期映射（见 5.3） |
| hfp | Human Footprint | 2.13_人物足迹数据集\处理后的100米的数据集 | 逐年（2023+ 用 2022） |
| road | 道路密度 | 2.7_道路数据逐年\2000-2025年的道路密度 | 可用年份映射 |
| grus | GRUS 乡村城市聚落 | 2.4_GRUS_乡村城市聚落\GRUS_100m中国区域并镶嵌 | 逐年 |
| clcd_*（9 类） | CLCD 30m 升 100m 类别面积比例 VRT | 4.5_...\03_中间数据\06_CLCD比例特征升级\validated_clcd_vrt | 逐年 |

### 5.3 逐年显式映射表（covariate_year_map_explicit.csv，598 行 = 26 年 × 23 项）★
每年固定 23 个逻辑协变量：9 静态 + ghs + grus + hfp + ntl + road + 9 类 clcd。**跨年借用规则**（其余年份全部用当年自身数据）：

| 协变量 | 可用源年份 | 借用规则 |
|---|---|---|
| ghs | 2000, 2005, 2010, 2015, 2020, 2025（六期） | 目标年落在两期之间 → 用**前一期**（如 2001–2002→2000、2003–2007→2005、2008–2012→2010、2013–2017→2015、2018–2022→2020、2023–2025→2025） |
| road | 2000, 2013, 2014, 2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025 | 2000–2006→2000；2007–2013→2013；2014 起逐年 |
| hfp | 2000–2022 | 2023–2025 → hfp2022 |
| ntl | 2000–2024 | 2025 → 2024 |
| 其余（静态 + grus + clcd） | 逐年/静态 | 无借用 |

> 补充：`ghs_fill_years.py` 曾把六期 GHS 按**时间距离最近（平手取较早）**复制补齐为每年一个文件（`ghs_built_s_{year}_100m_Albers.tif`）；显式映射表则直接把目标年指向前一期 GHS 文件（两者等价，以映射表为准）。

> 依据：`F:\v11_work\configs\covariate_year_map_explicit.csv`（每次运行由 `load_covariate_map` 全量校验，缺失/冲突直接报错；v11_common.py covariates_for_year 要求 26 个目标年全部有映射）。

### 5.4 zonal 特征聚合方法（v11_build_zonal_features.py / v11_build_township_zonal_features.py）
- **像元筛选**：`valid = (mask == 1) & isfinite(data) & (data != nodata)`（掩膜=1 的像元，排除 nodata）。
- **数值变量累加器**（NumericAccumulator）：每行政单元累计 count / sum / sumsq / logsum（logsum 权重 = log1p(max(v,0))）→ 输出 `{prefix}_valid_pix`、`{prefix}_mean`、`{prefix}_std`（负方差置 0）、`{prefix}_log1p_mean`。
- **类别累加器**（ClassAccumulator）：按 `values == class` 计数 → `{prefix}_{class}_pct` = 类像元数/有效像元数。
- **单元集**：掩膜内出现过的所有 base2020_raster_id（乡镇版为 township_raster_id）；缺数据单元为 NaN。
- **输出**：县级逐年 `F:\v11_work\stage5\fixed2020_county_features_{year}.parquet`（+csv）；乡镇仅普查年 `township_features_{year}.parquet`；训练矩阵 `model_training_matrix_fixed2020.parquet`（+乡镇版）。
- 注意：zonal 脚本本身不含 aspect/roughness/grus 的提取（这三项由显式映射 CSV 声明，由 V11 其他版本脚本产出后并入矩阵——矩阵中实际含全部特征列，训练时以公共列交集为准）。

### 5.5 CLCD 比例特征升级（v11_prepare_clcd_vrt.py + v11_build_clcd_fraction_stage5.py）★
- **源语义**：源栅格值 = `equivalent_30m_pixel_sum`（30m 等效像元数之和），文档化比例因子 10000/900 ≈ 11.111111；物理面积比例 = 源值 × 0.09。
- **VRT 修正**：gdal_translate `-scale 0 11.111111111111 0 1 -a_nodata -9999.0` → 0–1 面积比例 VRT（`validated_clcd_vrt\{year}\CLCD_{year}_{class}_pct_100m.vrt`）；写入 tags（VALUE_SEMANTICS=area_fraction_0_1、VRT_SCALE_RATIO=0.09 等）；逐年生成长度 234 = 26 年 × 9 类。
- **像素级验证**：9 个采样窗口 × 每窗口 512×512；要求值域 [-1e-5, 1+1e-5]、正像元九类和 |sum−1| ≤ 1e-5。
- **聚合**：掩膜内像元按县/乡镇累计；`fraction = class_sum / valid_pix`；对部分覆盖像元先按像元行和归一化（raw_totals ∈ (1e-5, 1±1e-5) 时 fractions /= totals）。
- **矩阵替换**：旧矩阵 drop 10 列（clcd_valid_pix + 9 个 clcd_*_pct）→ 与新特征表 merge（县级 one_to_one、乡镇 many_to_one）→ 行数不变校验、clcd_valid_pix 非 NaN 校验 → 保持原列顺序原子写。类名映射：源 `grass` → 模型列 `clcd_grassland_pct`，其余同名。

### 5.6 像元级特征重建（推理侧）
- 预测时按块窗口读取掩膜像元的原始栅格值（不做窗聚合）：13 个连续变量直接作为 `{p}_mean`，`{p}_log1p_mean = log1p(clip(v,0))`（v11_common.make_feature_matrix / v11_pixel_prediction.build_features）。
- CLCD 九类分数按像元归一化（totals > 1e-5 时 fractions /= totals），缺失置 0。
- GRUS：`==1 → grus_urban_pct`、`==2 → grus_rural_pct`（0/1 指示）。
- `year` 为常量特征。
- 缺失值：连续变量 NaN 交由模型包内 imputer（SimpleImputer median + add_indicator）；CLCD 九类和异常（<0.5 或 >1.5）置 NaN 一并 impute。

### 5.7 排除规则（防泄漏）
- `ref_`、`support_external_mix_` 前缀字段**禁止进入模型**（出现即 raise ValueError）；`support_external_mix`（WorldPop+LandScan+PopSE 混合支撑）只用于 crosswalk，不参与训练。
- 训练侧另剔除 pop_/source_/crosswalk_ 前缀与行政名类列（base2020_code/name/pref/prov、admin_change_flag）。

---


### 5.8 输入数据详解（每个数据的档案）★

> 本节逐个介绍进入 V11 工作流的输入数据：是什么、谁生产的、什么方法、什么分辨率/年份、在本项目里怎么用。外部产品的引文以论文参考文献为准（联网核实的官方页面信息已注明）。

**5.8.1 人口统计（面板真值）**
| 项 | 内容 |
|---|---|
| 全国人口普查 | 第五次（2000）、第六次（2010）、第七次（2020）全国人口普查常住人口——**县级/乡镇级空间锚点**与面板普查年目标（census_resident） |
| 统计年鉴/公报 | 《中国县域统计年鉴》2000–2025（县级）、地级市州常住与城镇常住面板 1998–2023（章汕整理，337 市）、国家统计局公报（省级 1949–2025）——非普查年逐年真值（yearbook_total） |
| 户籍统计 | 部分地区户籍人口（hukou_fallback，仅作兜底代理） |
| 香港 | 政府统计处（C&SD）表 110-02001：区议会分区**年中陆地人口**，2000–2025；2000–2001 用官方 CSV（FA100096） |
| 台湾 | 内政部户政司（RIS）：**年底户籍人口**，22 县市，2000–2025；历史县名（臺北/桃園/臺中/臺南/高雄县）并入现行 22 县市 |
| 用途 | 训练目标、年度总量校准、守恒面板、来源审计 |

**5.8.2 行政边界：CTAmap v2.0**
- 内容：2000–2025 年逐年县级/地级/省级行政区划矢量（依据逐年变更资料保留代码/名称/上下级归属；方法学论文 Cheng 等 2025，其统计区间为 2009–2023）。
- 用法：历史 crosswalk 的源边界（统计年 N ↔ T(N+1) 边界）；大陆固定 2020 县界为跨年公共支撑；港台现行边界另由 `hk_tw_current_boundaries_ctamap_attrs.gpkg` 提供。
- 版本：v2.0（作者定稿口径，覆盖 2000–2025；下载页历史版本 v1.20/v1.30 为 2000–2024）。
- 版权：© CTAmap v2.0（程锐/锐多宝，shengshixian.com）。

**5.8.3 土地覆盖：CLCD（Yang & Huang，2021，ESSD 13:3907–3925）**
- 内容：中国 30 m 年度土地覆盖（本项目使用 2000–2025 共 26 期），9 类：耕地/林地/灌木/草地/水域/冰雪/裸地/不透水面/湿地（类码 1–9）。
- 方法：Landsat 系列（含历史 MSS）逐像元随机森林分类 + 时空一致性滤波（后处理），总体精度约 80%（原作者评估；文献 Yang & Huang 2021）。
- 本项目用法：① 38 特征中 9 个 `clcd_*_pct`（30m→100m 面积比例，经 validated_clcd_vrt 验证）；② 30 m 降尺度权重（类 1 耕地 0.10、类 8 不透水 1.0）；③ 居住区掩膜（不透水/可居/持久不可居判定）；④ 低密度候选地类与禁入地类；⑤ 30 m 引擎的 CLCD 30 m 原生网格即 canonical 30 m 网格。
- 本地文件：`2.1_CLCD土地覆盖数据\30米\CLCD_v01_{Y}_albert.tif`、`100米\`（100m 重采样）、`100米各类别\`（九类分离栅格）。

**5.8.4 地形：Copernicus DEM GLO-30（ESA/Copernicus）**
- 内容：全球 30 m 高程（GLO-30，标称垂直精度 ±4 m 量级；本项目另有 100 m 重采样版与派生坡度/坡向/粗糙度）。
- 本项目用法：38 特征中 dem/slope/aspect/roughness 四项（mean + log1p_mean）；30 m 引擎坡度因子（slope>35° 线性衰减至 0.05 下限）；居住区掩膜硬排除（海拔>5000 m、坡度>25°）。
- 本地文件：`2.3_DEM坡度坡向\100米分辨率\全国哥白尼{DEM,坡度,坡向,粗糙度}数据.tif`、`30米分辨率\全国坡度数据\全国哥白尼坡度数据.tif`。

**5.8.5 建成环境：GHS-BUILT-S（JRC GHSL 框架）**
- 内容：GHS built-up surface 多时期（1975–2030 每 5 年；官方产品 30 arcsec，本地处理为 100 m Albers 中国区，值域为建筑覆盖强度量纲，非 0–1 归一）。
- 本项目用法：38 特征中 ghs 两项；低密度活动锚点（zone 内 >0 覆盖率 ≤0.95 才参与，否则视为无有效信息跳过）；居住区掩膜（连续两时相 >0）；30 m 引擎不直接用 GHS（用 CLCD+CNBH+距离）。
- 本地文件：`2.5_GHS不透水面数据\处理后的100米的数据集\ghs_built_s_{2000,2005,...,2025}_100m_Albers.tif`（六期；ghs_fill_years.py 补齐为逐年）。

**5.8.6 聚落分类：GRUS（乡村-城市聚落）**
- 内容：中国区域 100 m 聚落类型分类，逐年 2000–2025（本地 `2.4_GRUS_乡村城市聚落\GRUS_100m中国区域并镶嵌\GRUS_{Y}_China_100m.tif`）。
- 类别（代码语义，与代码 `grus==1/2/3` 对应）：1 = 城市、2 = 乡村、3 = 半城市化（半城市化占比在训练矩阵中为常量，被特征筛选剔除）。
- 本项目用法：38 特征中 `grus_urban_pct`（==1 占比）与 `grus_rural_pct`（==2 占比）；低密度活动锚点（∈{1,2}）与 activity 加分（城市 +2、乡村 +1）。

**5.8.7 建筑高度：CNBH-10m（Wu 等，2023，RSE 291:113578）**
- 内容：中国 10 m 建筑高度估计（多源地球观测 + 机器学习），本地有 30 m 重采样中国区版（`2.2_CNBH_10m\CNBH30m_China_EPSG4326.tif` 及 V9 预 warp 的 `cnbh_30m_albers.tif`）。
- 本项目用法：**仅用于 30 m 降尺度权重**（建筑高度归一化 cnbh/30 封顶 1.5；>10 m 高建筑提权 +1）；不进入 38 特征。

**5.8.8 夜光：DMSP-OLS + VIIRS SVDNB 校准序列**
- 内容：DMSP-OLS（1992–2013，稳定灯光）+ VIIRS DNB SVDNB（2012–2024）；本项目使用校准后的中国区 100 m 序列（1992–2011 simulated + 2012–2024 SVDNB，`2.11_夜光数据\中国区裁剪_100米\夜光数据_100米_{Y}.tif`）。
- 本项目用法：38 特征中 ntl 两项（2025 年回退用 2024）；居住区掩膜（连续两年 >0.6）；低密度活动锚点与 activity（权重 2.0）。

**5.8.9 人类足迹：HFP（Human Footprint）**
- 内容：全球人类足迹指数系列（综合人口密度、土地利用、道路、夜间灯光等压力维度；全球 1 km 级，本地重采样/处理为 100 m：`2.13_人物足迹数据集\处理后的100米的数据集\hfp{Y}.tif`，2000–2022 逐年）。
- 本项目用法：38 特征中 hfp 两项（2023–2025 回退用 2022）；居住区掩膜硬排除（所有可用年份均 <6）。

**5.8.10 水系：HydroRIVERS（Linke 等，2019，Sci. Data）**
- 内容：全球河流网络矢量（HydroRIVERS，Linke 等 2019，Sci. Data；本地中国区裁剪约 149 万条 LineString，`2.10_水系_HydroRIVERS\中国所有河流_裁剪.gpkg`；含 Strahler 等级、流量等属性。注：论文 References 未单列 HydroRIVERS 引文，此处为数据出处补注）。
- 本项目用法：100 m 特征 river_all/river_main 距离栅格（`河流距离_100m_所有河流/主要河流.tif`）；30 m 引擎河流距离因子（`river_dist_30m_albers.tif`，500 m 内提权 ≤1.3 倍）。

**5.8.11 道路：OSM 中国全量道路**
- 内容：OpenStreetMap 中国道路（本地 `2.7_道路数据逐年\` 含原始逐年 shp 与 `2000-2025年的道路密度\道路密度_{Y}.tif` 100 m 密度序列；30 m 引擎另用全量 871 万条 LineString 生成距离栅格）。
- 本项目用法：38 特征中 road 两项；30 m 引擎道路距离因子（1 km 内提权 ≤1.5 倍）。

**5.8.12 派生静态栅格**
- 海岸距离：`2.8_海岸距离\海陆距离_100m.tif`（距海距离，静态；特征 coast 两项）。
- 经纬度：`2.9_经纬度栅格\lon/lat_100m_Albers.tif`（Albers 坐标网格，静态；特征 lat/lon 四项，用于捕捉空间趋势）。

**5.8.13 外部混合支撑（support_external_mix_2020）**
- 内容：WorldPop 2020 + LandScan 2020 + PopSE 2020 各自归一化后等权（1/3）混合、×1e12 缩放的 100 m 栅格（`4.4_..._第三版\中间数据\stage2_crosswalk\support\support_external_mix_2020_100m.tif`）。
- 用途：**仅限历史 crosswalk 权重**；`support_external_mix_` 前缀字段被训练排除（防泄漏）。

**5.8.14 早期实验数据（未进入最终模型）**
- POI：2018 高德（340 城市）/2022-03（369 省）/2023 高德（332 城市）兴趣点（`2.6_POI数据\`）；曾用于 V1–V6 早期实验（POI 密度栅格等），**V7.2 最终 38 特征未纳入 POI**（特征清单与显式映射表均无 POI）。
- 建筑体积（GloBFP 等）：曾出现在候选特征中，因全缺失被剔除（见 §5.1 注）。

### 5.9 港台产品链细节（香港 18 区 / 台湾 22 县市）★
- **生产规则**（V8 技术细节记录 §8；V11 沿用同一批港台产品与整合掩膜）：港台使用与大陆**同一特征顺序、锚点、插值与平滑规则**，最后分别按香港 18 区、台湾 22 县市**逐年校准**；港台详细边界在公共网格中拥有优先权，大陆校准只在港台并集掩膜外重复执行（v11_stage56.integrate_year，见 §9.7）。
- **港台并集掩膜**：含 3,960,789 个像元（标称面积 39,607.89 km²）；与 10 个大陆县级 ID 和 10 个乡镇 ID 标签重叠（hktw_mainland_overlap_summary.json）。
- **协变量缺失情况（V8 实测，V11 沿用待复核）**：香港每个锚点年有 43,347 个居住区模型像元，GHS 与道路图层**全为 NoData**、HFP 几乎全部缺失；台湾有 1,198,570 个居住区模型像元，道路**全为 NoData**、约 97.9% 像元缺失 GHS。缺失值交由模型包内固定 imputer 处理（median + add_indicator），不新增特征、不静默填零。
- **口径**：香港年中陆地人口（政府统计处表 110-02001）、台湾年底户籍人口（内政部户政司）；港台不参与大陆 raking；三地算术总和仅用于守恒检查，不作概念同质总量。
- **文件位置**：`Z:\...\runs\20260724_093649_stage234_r01\hk_tw_integrated\{hong_kong|taiwan}\annual_population\population_100m_{region}_{year}.tif`。
- **已知边界**：金门县（福建 350527）虽为台湾 22 县市统计口径之一，其栅格区域按大陆链 county_id=930 处理（§3.1/§12.3）；PopSE 等外部产品在港台无覆盖，港台对比时其 WAPE 异常大属覆盖缺失（§13.7.3）。

## 6. 人口居住区掩膜（生成规则）★

> 生成脚本（V8 组件，V11 沿用）：`Z:\...\1.数据\4.3_全国人口密度100米_2026.07.06\掩膜的中间数据\代码\build_settlement_mask_fixed_2000_2025.py`；技术方案：同目录 `居住区掩膜生成技术方案_2026.07.07.md`。

### 6.1 用途与规格
- 用途：机器学习**硬预测域**（预测只在掩膜=1 像元上做）；低密度再分配中作为**活动锚点之一**（非唯一候选范围）；不参与 crosswalk。
- 产品：`1.3_人口居住掩膜产品数据\人口居住区掩膜.tif`（settlement_mask_fixedgrid_2000_2025_100m.tif）：uint8、nodata=255、DEFLATE、predictor=2、tiled 512、BIGTIFF；网格 = 全国哥白尼 DEM 100 m 参考栅格（Albers，48,413 × 40,524）。
- **值域：1 = 居住区（可分配人口）；0 = 非居住区；255 = 中国域外**。

### 6.2 输入与默认阈值 ★
| 输入 | 文件 | 阈值 |
|---|---|---|
| DEM | 全国哥白尼 DEM 100m | **海拔 > 5,000 m 硬排除** |
| 坡度 | 全国哥白尼坡度（**90−raw 编码**：本地栅格平坦区≈90） | **校正后坡度 > 25° 硬排除** |
| CLCD 2000–2025 | CLCD_v01_{Y}_albert_100m.tif | 任一 CLCD 年类 8（不透水）→ 候选；**所有可用年份均 ∈{5,6,7,9}（水/冰雪/裸地/湿地）且至少一年有效 → 持久不可居硬排除** |
| 夜光 2000–2024 | 夜光数据_100米_{Y}.tif | **连续两个可用年份均 > 0.6 → 候选** |
| GHS 2000/2005/2010/2015/2020/2025 | ghs_built_s_{Y}_100m_Albers.tif | **连续两个可用时相均 > 0 → 候选** |
| HFP 2000–2022 | hfp{Y}.tif | **所有可用年份均有有效值且均 < 6 → 硬排除**（hfp_all_lt6；实际栅格按 hfp_activity_allowed 方向写出） |
| 全国范围掩膜 | 全国范围掩膜_100m_Int8.tif | 域内/域外判定 |

> 掩膜脚本对缺失年份自动用现有年份（existing_years 回退）；GHS 六期与 HFP 2000–2022 的可用年份即如表中所示。

### 6.3 合成规则（最终采用 consecutive2 模式）★
```
候选 candidate = clcd_impervious_any | ghs_consecutive2 | ntl_consecutive2
硬排除 hard     = dem>5000 | 坡度>25 | persistent_uninhabitable(CLCD全时段∈{5,6,7,9}) | hfp_all_lt6
掩膜值           = 1  where 域内 & candidate & ~hard
                  0  where 域内 & ~candidate
                  255 where 域外
```
- 补充硬排除（recompose_settlement_mask_with_clcd245679.py）：`intermediate_clcd_habitable_inclu_245679 == 0`（**全时段 ∈ {2,4,5,6,7,9}** 林地/草地/水/冰雪/裸地/湿地）并入 hard（`new_hard = old_hard | (clcd==0)`）。
- 道路子句最终**未采用**（near_road AND ntl_any AND clcd_habitable_any 是 ntl_any 子集，不改变公式）。
- 中间栅格：intermediate_clcd_impervious_any / clcd_habitable_any / persistent_uninhabitable_landcover / hfp_all_lt6 / ntl_consecutive2_gt_0p6 / ghs_consecutive2_gt_0 / hard_exclusion / candidate（uint8；1/0/255）。

### 6.4 零像元县回退（apply_zero_county_fallback_to_settlement_mask.py）★
- 触发：县级 QC（settlement_mask_by_2020_county_qc.csv）中 status == zero_settlement 的正人口县。
- **配额**：`quota = clamp(ceil(pop_person / 20), 200, 5000)` 像元。
- **四阶段候选池**（逐级回退，均要求地形合格 = 县内 & 中国内 & DEM≤5000 & 坡度≤25 & ~持久不可居）：
  1. evidence_terrain：地形合格 & (CLCD 不透水 | GHS>0 | 夜光>0.5)
  2. habitable_terrain：地形合格 & CLCD 可居（类 1/4/8）
  3. terrain_only：地形合格
  4. valid_only：县内全部有效像元
- **评分排序**：`score = impervious×100000 + (ghs_max>1000)×50000 + min(ghs_max,1000)×10 + ntl_any×5000 + habitable×1000 − slope×20 − max(dem−3500,0)×0.5`；取最高配额个像元直接覆写掩膜=1，保留审计记录。

### 6.5 与论文的对应
- 论文 §2.4 描述（CLCD 不透水面、GHS 建成强度、夜光与地形证据；高海拔、陡坡及长期不可居住地类排除；回退程序保留审计记录）与此处一致；阈值明细以上表为准。
- 掩膜在有限承载再分配中仅作活动锚点之一（§9.6）；与 crosswalk 支撑在功能上分离。
## 7. 机器学习模型（V7.2，V11 重训）★

### 7.1 训练数据
| 项 | 值 |
|---|---|
| 监督训练记录 | **177,243** = 县级 74,100 + 乡镇级 103,143 |
| 无人口目标的乡镇特征记录 | 25,695（不进入监督训练） |
| 县级目标 | county_population_panel_v5.parquet（V5 平滑版；固定2020县界口径） |
| 乡镇目标 | township_training_matrix.parquet 的 population_person（异常处理后） |
| 单元标识 | unit_type（county/township）、unit_id、unit_key、county_group（县级码；乡镇用映射县码）、province_group（省级码前 2 位） |
| 面积 | area_km2 = mask_valid_pix × 0.01（居住掩膜有效像元数 × 像元面积） |

### 7.2 响应变量与截尾
- **y = log1p(population_person / area_km2)**（掩膜面积单位 km²），bundle 中记录 target_transform = "log1p(population_person / inhabited_area_km2)"。
- 合格条件：人口非缺失且 ≥0、面积有限且 >0。
- **截尾（winsor）**：训练集自身 log 密度的 **99.5% 分位**截尾（clip upper；逐 split 计算）；测试集不截尾。
  - 全局阈值：log 10.98285 → **58,854.77 人/km²**（全部 177,243 条监督数据的 99.5% 分位）；
  - 严格训练集自身阈值：log 11.05322 → 63,145.72 人/km²。
- 低密度：**不删除、不改成 0**；低阈值 log 3.13012 → 21.88 人/km²；高/低密度各标记 887 条（outlier_inventory）。
- 最大密度 1,259,075 人/km²；最小 0.0232 人/km²（多为掩膜面积过小的行政单元）。

### 7.3 样本加权（县 26 年总权重 = 1）
```python
repeats = supervised.groupby("unit_key")["unit_key"].transform("size")
sample_weight = 1.0 / repeats
sample_weight /= sample_weight.mean()   # 样本平均权重 = 1
```
同一县/乡镇的历年重复记录权重取倒数（如县 3 个年份 → 每行 1/3，每县跨年总权重 = 1），避免长序列压过乡镇观测。

### 7.4 模型结构与超参数 ★
**Stacked generalization**：基学习器 RandomForest + XGBoost + LightGBM → 元模型 LinearRegression（fit_intercept=True），元模型输入 = **5 折 GroupKFold（组内 OOF）预测矩阵**（3 列，列序 = model_order），带 sample_weight。

| 模型 | 超参数（best_params_checkpoint.json，V11 复用 V7 正式参数，未重调） |
|---|---|
| RandomForest | n_estimators=260, max_depth=None, max_features=0.65, min_samples_leaf=6 |
| XGBoost | n_estimators=850, max_depth=8, learning_rate=0.035, min_child_weight=10, subsample=0.85, colsample_bytree=0.8, reg_lambda=2.0（objective=reg:squarederror, tree_method=hist） |
| LightGBM | n_estimators=750, num_leaves=63, max_depth=-1, learning_rate=0.04, min_child_samples=35, subsample=0.85, colsample_bytree=0.85, reg_lambda=1.0（objective=regression） |
| 元模型 | LinearRegression（sklearn 默认，fit_intercept=True） |

其他固定项：RANDOM_STATE = **20260721**；HOLDOUT_FRACTION = **0.15**；WINSOR_QUANTILE = **0.995**；n_jobs = **16**；OOF 折数 = 5（quick 模式 3）；imputer = SimpleImputer(strategy="median", add_indicator=True)（38 → 50 变换列）。

### 7.5 数据划分
- **strict_spatial_holdout**：按省分层随机抽取县组 15% 作留出（每省 n_groups≥7 时至少留 1 组）；实际留出 **417 个县组**、测试记录 **14,988 条**（全为乡镇行，含 2000/2010/2020 三普查年）；**严格训练集剔除留出县的全部县+乡镇记录**（151,413 = 县 63,258 + 乡镇 88,155），县泄漏断言校验（train county_group ∩ holdout = ∅）。
- **popse_compatible_township_holdout**：与严格版共用同一 417 留出县组；差异 = 留出县的**县级记录仍留在训练集**（仅乡镇记录进测试），用于近似 PopSE 论文口径的对照。
- **按年子集**：all / year_2000 / year_2010 / year_2020 分别评估。
- 调参（--retune 才启用；默认复用 V7 正式参数）：GroupKFold 3 折组 CV，按截尾 log 目标 R² 选优；网格见 best_params 注释（RF 候选 {260,None,0.65,6}、XGB {850,8,0.035,10,0.85,0.8,2.0}、LGB {750,63,-1,0.04,35,0.85,0.85,1.0} 均取第二/第一候选）。

### 7.6 评估指标与结果
指标定义（evaluate_predictions，测试用**未截尾**真实值；pred_density = max(expm1(pred_log), 0)）：
- r2_log / rmse_log / mae_log（对数密度）；r2_density / rmse_density / mae_density（密度尺度，对极端值敏感）；mape_density_pct（正密度样本 APE 均值）；median_ape_density_pct；bias_density_pct = (mean_pred − mean_true)/mean_true×100。

**V11 严格留出结果（14,988 条；F:\v11_work\models\tables\model_metrics.csv）**：
| 模型 | R²_log | RMSE_log | MAE_log | R²_density | RMSE_density(人/km²) | 中位APE(%) |
|---|---:|---:|---:|---:|---:|---:|
| RandomForest | 0.8966 | 0.5001 | 0.3243 | 0.4200 | 10,119.89 | 21.96 |
| XGBoost | 0.9051 | 0.4792 | 0.3138 | 0.4583 | 9,780.10 | 21.20 |
| LightGBM | 0.9035 | 0.4830 | 0.3181 | 0.4771 | 9,609.23 | 21.53 |
| **Stacking** | **0.9059** | **0.4771** | **0.3121** | 0.4702 | 9,672.27 | **21.09** |

> 对比 V10（旧数据训练的 V7.2）：Stacking R²_log 0.8909 → 0.9059（slope/GHS/road 数据修复后重训的增益）。PopSE 兼容口径 Stacking R²_log = 0.9068；聚合诊断 LightGBM（68 特征）= 0.9191（仅诊断，不可部署）。
> 上述指标描述**比例校准前**行政单元特征预测的泛化，不能与端到端 100 m 像元精度等同（PopSE 论文的 0.8936 是最终栅格聚合评估，口径不同不可直接比较）。

### 7.7 模型资产（F:\v11_work\models\）
- `models\production_main_complete_bundle.joblib`（生产 bundle：features / transformed_features(50) / imputer / models / meta_model / model_order / target_transform / target_cap_log / target_cap_density / winsor_quantile / random_state / training_rows(177,243) / best_params）
- `models\production_main_{imputer,stacking_meta,randomforest,xgboost,lightgbm}.joblib`、`evaluation_strict_main_*`（评估 bundle）
- `tables\model_metrics.csv`（全部 split × 模型 × 指标）、`strict_spatial_holdout_predictions.csv`、`popse_compatible_holdout_predictions.csv`、`feature_importance.csv`（归一化重要性；Top20 图）、`outlier_inventory.csv`、`holdout_county_groups.csv`、`grouped_cv_parameter_search.csv`
- `reports\模型训练评估报告.md`（2026-08-09 生成）
- **bundle 加载校验**：`list(bundle["features"]) != FEATURES` 即抛错（冻结序契约）。

---

## 8. 锚点年预测与县级校准

### 8.1 像素预测（v11_pixel_prediction.py，两遍法）
- **预测域**：`vm = (mask == 1) & (id > 0)`（居住区掩膜=1 且县级 ID>0 的像元）；其余写 0。
- **特征重建**：按块（默认 2048）读掩膜像元的协变量原始值 → 38 特征（见 §5.6）；CLCD 九类分数按像元归一化（totals>1e-5 时 fractions/=totals）。
- **预测**：imputer.transform → 三个基模型 predict → column_stack → meta_model.predict → **expm1 反变换**得密度（人/km²）→ clip ≥ 0。
- **临时栅格**：`anchor_years\intermediate\v7_2_0_county_calibrated\_tmp_density_{year}.tif`（lzw 压缩）。
- **县级累计**：`county_pred[cid] += Σ(dens × 0.01)`（密度×像元面积 = 人口）。
- 协变量检索：静态 9 项固定路径；动态 5 项按 `*{year}*.tif` glob，无精确匹配取文件名数字与目标年**绝对差最小**的文件（数字取前 4 位）；CLCD 9 类 VRT 缺失即报错。
- 网格一致性：所有协变量必须与 ID 栅格 width/height/crs/transform 全同，否则 raise。

### 8.2 县级比例校准（Pass 2）
- 真实人口：`model_training_matrix_fixed2020.parquet` 中该年 `pop_fixed2020_person`（与面板同源）。
- **公式**：`ratio[cid] = true_pop / pred_pop`（仅当 pred>0 且 true>0；否则 skip）。
- **应用**：逐块 `blk *= ratio[id]`（无 ratio 的县乘 1.0 原样保留）。
- 输出：`population_mainland_county_calibrated_{year}.tif`（密度，人/km²）+ `population_mainland_pop_{year}.tif`（人口 = 密度 × 0.01）+ `stats_v11_anchor_{year}.json` + `.complete.json`（stage = `v11_model_prediction_county_calibrated`）。
- 金字塔：gdaladdo -ro -r average，级别 [2,4,8,16,32,64]，LZW。
- **零支撑回退**：`1+GHS+NTL 比例回退`在本脚本内**未实现**（pred=0 或 true=0 的县仅跳过校准）；该回退机制在早期 V8 版本存在（技术细节记录 §6），V11 预测链中未启用（2025 年等年度若出现无支撑县由下游精度校正报错暴露）。

### 8.3 锚点产物与 marker 契约
| 文件 | 说明 |
|---|---|
| population_mainland_county_calibrated_{y}.tif | 密度（人/km²），校准后 |
| population_mainland_pre_low_density_{y}.tif | **人口/像元**（密度 × 0.01），v11_fix_pre_low_density.py 生成；marker stage = `v10_county_only_anchor`、unit=person_per_pixel |
| population_mainland_pop_{y}.tif | 人口栅格（= 密度 × 0.01） |

> V11 stage56 的 import_anchors 契约：锚点 marker stage 必须为 `v11_model_prediction_county_calibrated`（预检），复制到 V11 路径后重新打标 stage=`v10_county_only_anchor`；V11 全链用 pre_low_density（人口单位）作为插值/低密度输入（单位修复见 §9.2）。

---

## 9. 100 m 全链生产（v11_stage56.py）

### 9.1 阶段与命令
`python v11_stage56.py --config F:\v11_work\configs\run_config.json --command {anchors|interpolate|smooth|low_density|integrate|all}`；默认 block_size=1024、cpus=20。

### 9.2 锚点导入与单位修复 ★
- import_anchors：从 `F:\v11_work\anchor_years` 复制 V11 自产 county_calibrated → 检查 marker stage → 复制为 `population_mainland_pre_low_density_{y}.tif` 并打 `v10_county_only_anchor` marker。
- **单位修复根因**（v11_fix_pre_low_density.py 注释）：county_calibrated 为密度（人/km²），而低密度环节按人口/像元设计；V11 初版直接复制导致曲麻莱 2020 条带（663,400 正像元 vs 正确 12,700）。修复：`pre_low_density = county_calibrated × 0.01`（clip ≥ 0），marker 记录 unit=person_per_pixel。
- **执行顺序（2026-08-10 修复链）**：先跑 `v11_fix_pre_low_density.py`（生成正确的人口单位 pre_low_density + marker），再跑 `v11_fix_sansha_anchors.py`（三沙像元补丁），最后才执行 stage56 全链——此时 import_anchors 因 is_complete 判定直接跳过（不会覆盖修复产物）。生成校验：2025 年 pre_low_density sum=1,446,408,064 vs 面板 1,446,427,469（差 0.0013%）。
- **三沙锚点补丁**（v11_fix_sansha_anchors.py）：V11 新模型对三沙（county_id 1/2）输出全 0 → 从 V8 中间产物（F:\china_pop_v7_ts\20260724_104800_stage5678_r01\intermediate\county_calibrated）复制 county 1/2 像元（bbox rows 38400–39936 × cols 34816–36864，Block 512；只覆盖三沙像元，其余不动；幂等）。
- **GHS 病态覆盖防护**（v11_stage56.py 低密度内）：zone 内 `ghs > 0` 覆盖率 > `ghs_max_valid_coverage = 0.95` 时视为 GHS 无有效信息，跳过其 anchor 与 activity 贡献（波密/曲麻莱条带根因；修复后波密 anchor_frac 0.0071、EDT≤3000m 覆盖 22.8%）。

### 9.3 县内对数份额插值（interpolate_year）
- 时段：2001–2009（端点 2000/2010）、2011–2019（端点 2010/2020）、2021–2024（端点 2020/2025）。
- **公式**：对像元 i，份额 w = p / P_county（端点年）；中间年 t 令 s = (t−t0)/(t1−t0)、ε = interpolation_epsilon = **1e-12**：
  `w̃ = exp((1−s)·log(max(w_t0, ε)) + s·log(max(w_t1, ε)))`；**只在任一端点为正的像元上建立支撑**（support = (a>0)|(b>0)）；log 结果 clip 到 [-745, 100] 防溢出。
- 归一化：`p_i = P_c,t · w̃_i / Σ_j w̃_j`（县内归一化后乘当年面板目标）。
- 随后执行 **precision_correct_counties**（见 9.5）。
- 港台聚合县 ID（hktw_aggregate_county_ids_excluded = [2215, 2850]）与域外（id≤0）权重置 0。

### 9.4 2021–2024 平滑（smooth_year）
- 对年份 y ∈ {2021,2022,2023,2024}：用 y−1、y、y+1 三份源栅格（锚点用 anchor、中间年用 interp）的**县内相对份额**做 1:2:1 加权平均（smoothing_weights = [1.0, 2.0, 1.0]），再乘以当年县级面板目标并精度校正。
- **端点保护**：run_all 中平滑前后对 2020、2025 锚点文件做 SHA-256 对比（anchor_endpoint_hash_guard.json），不一致即 raise。

### 9.5 精度校正（precision_correct_counties / precision_correct_integrated_mainland）★
- 迭代（最多 6–7 轮）：按 county_id 分区聚合现值 → 误差 = sum − target（仅 target>0 的县）→ 若 max|误差| ≤ **tolerance = 0.5 人** 则完成；否则按 factor = target/sum 等比缩放（仅 sum>0 的县；target>0 但 sum≤0 的县直接 raise "Positive county targets without support"）。
- **0.5 人容差的由来**（2026-08-10 注释）：float32 写入量化噪声下限 ~0.1 人；0.005 人容差下 7 轮后误差卡在 0.0752 不收敛。0.5 人 ≈ 全国 14 亿人的 3.5×10⁻⁹ 相对误差，不可观测；仍为停止条件，百万级误差照样 raise。守恒另由逐县 ≤0.1% 独立验证把关。
- 整合版（integrated）在港台并集掩膜（=1 保护）外做相同校正（最多 7 轮）；checked = (target>0) | (sum>tolerance)。

### 9.6 低密度有限承载再分配（low_density_year，county-only）★
**触发条件（全部满足）**：
```
P_z > min_population_person (0.0) 且 A_z ≥ min_area_km2 (50) 
且 P_z/A_z ≤ max_density_person_km2 (300 人/km²) 
且 n+/n ≤ max_positive_pixel_fraction (0.01)
```
（A_z：三沙代表县用 sansha_group_area_km2 = 5,411.677604 km² 替换。）

**候选与禁止**：
- 候选地类：不透水 ≥0.01 或 耕地 ≥0.01 或 草地 ≥0.01 或 灌木 ≥0.01（比例）。
- 禁止：`水+裸地+冰雪+湿地` 合计比例 ≥ **forbidden_fraction_threshold = 0.5** 的像元。

**权重与容量**（run_config low_density）：
```
land_weight = 50·impervious + 10·cropland + 2·grass + 1·shrub
capacity   = min(500, 500·impervious + 80·cropland + 20·grass + 10·shrub)
activity   = 4·settlement + 4·normalize(current) + (3·normalize(ghs) if ghs_ok else 0)
             + 2·normalize(ntl) + 2·(grus==1) + 1·(grus==2)
weight     = (0.01 + land_weight + activity) · exp(−distance / 1500)
```
- normalize：除以 zone 内正值的 **95 分位**后 clip [0,1]；距离 = EDT(~anchor)×100（米）；anchor = zone & (current>0 | 掩膜=1) | (ntl>0) | (grus∈{1,2}) | (ghs>0 if ghs_ok)。
- 搜索半径：**[3000, 5000, 8000] m**；容量余量 **1.05**；每选中像元人口上限 **5 人**（wanted = max(100, 10·n_positive, ceil(target/5))）。
- 选择：按 weight 降序取 top-wanted 候选，容量不足时顺序补加至 ≥ target×1.05。
- **allocate**：迭代比例分配（最多 200 轮），每轮按剩余人口×权重比例分配、钳制到像元剩余容量、饱和像元退出；剩余 >0.01 人即失败。
- 分配后 correct_float32（把 float32 舍入差累加到最大正值像元，20 轮内收敛）；`|residual| > conservation_tolerance_person (0.1)` 判失败。
- 成功标准：`capacity_sum ≥ target × 1.05`；禁入地类人口 = 0；县外变化 = 0（unexpected 即 raise）。
- 失败原因记录：no_activity_anchor / candidate_empty_or_capacity_insufficient / allocation_failed / float32_conservation_error / missing_county_bounds（保留原值）。
- 审计输出：`reports\annual_low_density_trigger_audit_{year}.csv`（28 列，含 triggered/processed_successfully/status/population_before_after/conservation_error_person/radius_m/forbidden_population_after/outside_target_change_pixels/top1_share 等）。
- 并行：`parallel_low_density_workers=3` × `low_density_threads_per_worker=5`；每 worker 内存 8 GB、GDAL 缓存 1024 MB。
- **26 年汇总**：74,074 分区-年（26 × 2,849），触发 **2,444**（94/年），全部成功处理，failed = 0。

### 9.7 港台整合与三沙（integrate_year）★
- **港台并集掩膜**（hktw_union_mask_100m.tif）：由 `hk_18_districts` + `tw_22_counties` 边界栅格化并集（uint8；优先复制 V8 现成 mask；不满足网格则重建）。政策：**港台详细边界优先**（mask=1 区域大陆校准不触碰）。
- 整合：逐区域把港台 `population_100m_{region}_{year}.tif` 产品按 mask==1 覆盖进大陆栅格（源产品来自 `...\runs\20260724_093649_stage234_r01\hk_tw_integrated\`）。
- 整合后大陆在掩膜外执行 precision_correct_integrated_mainland（tolerance 0.5 人，最多 7 轮）。
- 密度 = 人口 / 0.01（写入 annual_density）；两个文件都建内部金字塔并打 marker。
- **三沙联合守恒组**（sansha_group_county_ids = [1, 2]，representative = 1）：两成员面板值必须一致（不一致 raise），重复市级总量只计一次；组人口落到 ID 1 支持像元；联合平均密度按 5,411.677604 km² 计算；ID 2 无有效像元。

### 9.8 产物与命名
| 产物 | 命名 | 位置 |
|---|---|---|
| 100 m 密度（终） | `population_density_100m_v10_{y}.tif`（**沿用 v10 内部命名**，V11 内容） | F:\v11_work\annual_density |
| 100 m 人口（终） | `population_100m_v10_ts_{y}.tif` | F:\v11_work\annual_population |
| 中间件 | `population_mainland_pre_low_density_{y}.tif`（anchor_years）、`..._{y}.tif`（interpolated_years）、`intermediate/pre_low_density`、`intermediate/post_low_density` | F:\v11_work |
| 审计 | `annual_low_density_trigger_audit_{y}.csv`、`anchor_endpoint_hash_guard.json`、`stage5_6_completion.json` | F:\v11_work\reports |

---

## 10. 30 m 降尺度引擎（v11_30m_downscale.py）★

### 10.1 先验与网格
- **先验 DENS100**：`F:\v11_work\annual_density\population_density_100m_v10_{y}.tif`（V11 100m 守恒密度；**V11 全链重训重产后不复用 V10 先验**）。
- **canonical 30 m 网格** = CLCD 原生 Albers 30 m 网格（`2.1_CLCD土地覆盖数据\30米\CLCD_v01_2020_albert.tif` 的 transform/shape；161,378 × 135,079；30 m；0.0009 km²/像元）。
- **行政区范围**：引擎按大陆县级矢量（`F:\v11_work\vec\2020年全国常住人口县级矢量数据.gpkg`，约 2,850 县）逐县处理；香港 18 区与台湾 22 县市不参与 30 m 降尺度（沿用 100 m 产品）；金门县几何在大陆矢量中（县级码 350527）。
- 静态坡度/CNBH 复用 **V9 预 warp 产物**：`F:\v9_30m_work\static30\slope_30m_albers.tif`、`cnbh_30m_albers.tif`（不重复 warp）；`--prepare` 模式用 gdalwarp（-tr 30 -r average，nodata：slope=-9999、cnbh=0）重新生成。

### 10.2 静态要素（static30）★
| 文件 | 内容 | 生成方式 |
|---|---|---|
| road_dist_30m_albers.tif | 到最近道路欧氏距离（米，float32，nodata=-9999） | v11_static_factors.py：全量 OSM 道路 871 万条 LineString |
| river_dist_30m_albers.tif | 到最近河流欧氏距离（米） | v11_static_factors.py：HydroRIVERS 中国河流 149 万条 LineString |

- **用户口径（2026-08-09）：不筛选，全量矢量分块生成**（不做 ORD_STRA/等级筛选）。
- 方法：EPSG:4326 → Albers（pyproj Transformer）→ STRtree 空间索引 → 每块（**12,000 像元 + 3,000 m padding**）rasterize 线（all_touched=False）→ `scipy.ndimage.distance_transform_edt` → **距离（米）= 像元距离 × 30.0** → 线像元本身置 0 → 只写块窗口（无重叠）；写入统一由主进程串行（多进程并发写 GTiff 会竞争 tile 表）。
- 网格对齐：输出与 CLCD 30m 网格 CRS/transform/shape 全同；profile：float32 / nodata=-9999 / DEFLATE / tiled 512 / BIGTIFF。
- 资源：`--workers` 默认 5（每 worker ~2GB、主进程 ~12GB）；padding 3000 m > 权重衰减尺度（道路 1 km / 河流 500 m），边缘截断影响 ≤1.03 倍。

### 10.3 权重公式（build_weight）★
```
CLS_W = {1: 0.10, 8: 1.0}        # CLCD 类 1=耕地 → 0.10；类 8=不透水面 → 1.0；其余（林/草/水/荒/雪）= 0
cnbh_n = clip(cnbh / 30.0, 0, 1.5)         # CNBH 建筑高度归一化（封顶 1.5）
hi     = (cnbh > 10.0)                     # 高建筑提权项（+1）
slope_factor: s ≤ 35 → 1.0；s > 35 → clip(1 − (s−35)/20, 0.05, 1.0)；s < −900 → 0
road_factor  = 1 + 0.5·exp(−d_road / 1000)     # 道路 1 km 内提权 ≤1.5 倍
river_factor = 1 + 0.3·exp(−d_river / 500)     # 河流 500 m 内提权 ≤1.3 倍
（距离栅格 nd=-9999 先归 0 再进 exp）

W = Σ_c CLS_W[c]·(clcd==c) · (1 + 0.3·cnbh_n + hi) · slope_factor · (clcd > 0) · road_factor · river_factor
```
- 高建筑提权（§8.1.5 防复发）：抑制产业园区等高建成低人口区域出现密度洼地。
- 水系/道路因子为 V11 新增（spec 2026-08-09 默认参数，标"可调，需用户确认"）。

### 10.4 cap_alloc 守恒分配（含 fix2 三级回补）★
```
输入：basis（权重）、mask（县内像元）、target（县人口目标，来自 100m 密度读回×0.01）、
     cap = CAP_DENS = 250,000 人/km²（≈225 人/30 m 像元）、pix = 0.0009、dens0（钳制后现量）、fb_basis（100m 先验）
1. 主循环（≤8 轮）：free = mask & (dens < cap−1e-6)；
   inc = min(basis·(rem/(pix·Σbasis)), cap − dens[free])；dens += inc
2. fix2-a：主权重不足时用 fb_basis（100m 先验 pm）回补（≤8 轮）——差额尽量回到聚落周边
3. fix2-b：仍不足时均匀兜底（≤8 轮）——守恒必达
```
- **背景**：fix2 前单级回补导致拉孜县 540225 2000 年丢 68% 人口（w>0 仅 6 像元、58 超密像元钳制后 rem=30,857 无法回补）；fix2 后 26 年全部精确守恒（test_cap_alloc_fix2.py 复刻该场景：无 fb_basis 对照组必然丢失 ~3.2 万人）。
- 主流程调用：先 `dens30 = min(dens30, CAP_DENS)` 钳制，再 `cap_alloc(w·mask30, mask30, target, CAP_DENS, PIX30, dens0=dens30, fb_basis=pm·mask30)`。

### 10.5 块归一化与全局比例修正
- **局地块 B=3（≈90 m 窗口）**：块内守恒 100m 先验人口，按权重分配（factor = Σ块内 pm / Σ块内 pm·w；块内无权重但有先验 → 直接回落先验 pm），防跨块饥饿/吸干，使聚合回 100m ≈ 先验。
- **全局比例修正**：`dens30 ×= target / Σ(dens30[mask30])·0.0009` → 县总量精确守恒。
- **读-改-写**：每县只写本县 polygon 像元（cur[mask30] = dens30[mask30]），修 bbox 重叠覆盖 bug（邻县重叠区保留先写值）。

### 10.6 分块驱动与资源限制
- 引擎进程环境（import rasterio 前设置）：GDAL_CACHEMAX=1500 MB、GDAL_NUM_THREADS=4、GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR。
- `v11_run_year.py`：**进程重生机制**——每块 80 县（V10_CHUNK_SIZE）一个全新引擎子进程（create-only 进程建空文件+报县数 → 逐块 `--county-start/--county-stop`，第 0 块写表头、其余 `--diag-append`），规避长进程内存膨胀。
- `v11_run_30m_all.py`：**每波 3 个年份并行**（3 引擎 × 4 GDAL 线程 = 12 峰值），波间顺序；断点判定 = diag_all_{y}.csv 存在 且 产物存在 且 ≥256 MB；产物直写 K 盘 results30（F 盘空间不足）；2000–2005 曾用特殊串行版（v11_run_30m_2000_2005_fix.py，理塘条带=旧 100m 先验版本，F 盘跑一年移一年）。
- 输出：`population_density_30m_v11_{y}.tif`（K 盘 results30）+ `diag30\diag_all_{y}.csv`（列：code,name,year,target,cov_px,n_px,written,clamp_px）。

### 10.7 园区/功能区修复（park_fix，V9/V10 历史组件，V11 继承其防复发逻辑）
- 问题：园区/功能区（产业园等）人口密度异常偏低；B 方案 = **高建筑加权 + 县内守恒重分配**（v11_park_fix.py，作用于 V10 产品 v10_30m/v10_100m）。
- 关键逻辑：built = (CLCD==8) | (CNBH>10)；参照 = 县内非功能区建成区正像元均值密度 ref_dens；修复 = 非豁免 park 的 built 像元密度设为 max(dens, ref_dens)（**只升不降，一次收敛**），CAP_FACTOR=3.0 封顶；从县内非 park 建成区等比扣减以保持县总量守恒。
- 豁免关键词（低密度合理，不修复）：机场|农业园区|现代农业|生态农业|农业开发|风景区|旅游|水库|湖区|湿地|保税|物流|化工|港口|港区|码头|大学城|公园。
- **V11 30m 引擎的 CNBH>10m 高建筑提权（hi 项）与 per-pixel 钳制 + cap_alloc 守恒回补即该方案的引擎内化**（v11_30m_downscale.py §8.1.5 注释）。

### 10.8 验证（30m 专用）
- 引擎内：每县 `written = Σdens30[mask30]·0.0009`；完成时打印全图守恒误差 max/mean。
- fix2 全量审计（_audit_30m_fix2.py）：26 个 diag_all 文件；`err = |written−target|/target×100`；**err > 0.1% 判超标**；target≤0 跳过；结果：74,107 条（正人口）全部 ≤0.1%，**0 超标**，拉萨城关区 540102 26 年误差约 10⁻¹⁴ 量级（V10 遗留残差已消除）。

---

## 11. 密度→人口换算（v11_to_count.py）

### 11.1 换算因子
| 产品 | 因子 | 说明 |
|---|---|---|
| 100 m | **0.01** | 100 m × 100 m = 0.01 km² |
| 30 m | **0.0009** | 30 m × 30 m = 0.0009 km² |

- **只做数值换算**：`count = density × factor`（float32 乘法），不重投影、不重采样；输出继承源文件全部规格（CRS/transform/dtype/nodata），profile 更新为 DEFLATE、predictor=3、BIGTIFF=IF_SAFER、tiled 512。
- 源：100m 密度 = `F:\v11_work\annual_density\population_density_100m_v10_{y}.tif`（**源文件名沿用 v10 命名**）；30m 密度 = `K:\...\results30\population_density_30m_v11_{y}.tif`。
- 目标：`K:\...\population_count_100m\population_count_100m_v11_{y}.tif`、`population_count_30m\population_count_30m_v11_{y}.tif`。

### 11.2 校验
- 全图求和比对：`ratio = Σdst / (Σsrc × factor)`，日志打印（实测 ratio = **0.99999998**，即纯常数乘法下的 float32 一致性）。
- 分块 2048 读写；`python v11_to_count.py [year] [100m|30m]`（year 缺省 = 全部）。

### 11.3 进度状态（2026-08-12 21:00）
| 产品 | 状态 |
|---|---|
| population_count_100m | **26/26 完成**（08-12 17:32 前后写完；.bak_jy_km_fix 备份在 13:28） |
| population_count_30m | **26/26 完成**（2000–2025 齐全；.bak_jy_km_fix 备份在 14:32、修复写于 18:41；2026-08-16 盘点确认无缺年） |
| 年际差值 | 无（v11_stage56 无差值逻辑；V8 时代 annual_difference 25 个可参照） |

---

## 12. 发布前修复链（2026-08-12 定稿流程）★

### 12.1 面板锚点修复（127 县 × 1,776 县-年）
- **目标文件**：`F:\v10_work\fix\v10_panel_fix_targets.json`（127 个县码键；每项 {name, source, years:{年:人口}}；source 分布 tier2=101 / batch25=25 / jianyang_fix=1；合计 **1,776 县-年**，覆盖 2000–2020）。
- **目标值来源**：2000/2010/2020 三次普查真值的对数线性插值（V8/V9 三个修复日志合并整理，V11 与 V10 共享同一目标）。
- **脚本**：`v11_apply_panel_fixes.py`（--dry-run / --apply；--codes 过滤；--products 默认 100m,30m）。
- **实现**：按县窗口（vec 几何 bounds ± PAD：100m=500 m / 30m=1500 m）读像元 → `cur_persons = Σ(valid)·像元面积`（100m 0.01 / 30m 0.0009）→ **`scale = target / cur_persons`** → `d_fix[valid] = d[valid] × scale`（等比缩放，不改县内空间分布，不做 CAP）。
- **备份**：每县每产品一个 `F:\v11_work\fix\backups\{prod}\{code}_{yr}.npz`（实证：backups/100m 下 1,776 个 npz）。
- **读回验证**：`|post − target|/target < 0.001%`。
- **执行实况**（v11_panel_fix_log.json，1,776 条）：全部 product=100m、file_loc=F（**30m 产品未执行**——30m 通过 100m 先验传导）；scale 范围 0.4425–5.4526；err_pct 全 0.0。

### 12.2 简阳修复（2000–2013）★
- **根因**：简阳 2000–2013 面板 source_best_type=missing（无源插值外推），恰逢 2016 年由资阳划归成都的区划断链；2000 年面板 44.9 万 vs 五普 141.25 万（−68%）。
- **面板锚点**（_fix_panel_jianyang.py）：2000 = 1,412,523（五普）、2010 = 1,071,214（六普）、2013 = 1,046,800（成都年鉴）；中间年对数插值 `v0·(v1/v0)^((t−t0)/(t1−t0))`。
- **写列**：population_person / pop_fixed2020_person / pop_fixed2020_wan(=v/10000) / pop_fixed2020_person_v4 / pop_fixed2020_wan_v4 / pop_temporal_smoothed_person_pre_rake_v5 / source_best_person；source_best_type：2000/2010→census_resident、2013→yearbook_total、其余→interpolated_census_yearbook；temporal_repair_flag=0、method=manual_jianyang_real_population。
- **栅格修复**（_fix_100m_kmjy.py 等）：只改 865（简阳）BBOX 区域（rows 26799–27422 × cols 25526–26197），factor = 面板目标/(sum×0.01)，2000–2013 生效（2014+ 不动）；幂等（|factor−1|<1e-4 skip）。

### 12.3 金门修复（26 年）★
- **根因**：金门被当作"港台保护区县"（hktw_frac≥0.5）跳过守恒判定，100m 产物金门 sum = 面板的 1.5–5.4 倍，且有极端尖峰像元（max 145 万–298 万人/km²，单像元顶一个县）。
- **面板事实**：金门面板量级本身正常（2000=9.98 万、2025=13.8 万），但 **2015–2023 被 temporal repair 误伤压低**（2018=3.1 万 vs 实际 ~13–14 万）——该面板值**未修复**（待台湾内政部数据二次确认），产物对齐的是当前面板值。
- **栅格修复**：BBOX (32707–32897, 39630–39937)；先 **cap = min(p99×3, 50,000) 人/km²** 截顶（守恒重分配：excess 按 below 值比例回补），再乘 factor 对齐面板；26 年全修。
- 备份：修复过的 tif 自带 `.bak_jy_km_fix`（count 100m/30m 与 F 盘 dens 100m）。

### 12.4 dip 县修复（孟津/旬阳/禄丰）★
| 县 | 修复区间 | 端点（repair_flag=0 可信值） | 插值 |
|---|---|---|---|
| 孟津县 | 2007–2014 | 2006=392,974.43 → 2015=422,972.44 | log 插值 |
| 旬阳县 | 2004–2014 | 2003=424,452.11 → 2015=379,426.05 | log 插值 |
| 禄丰县 | 2011–2022 | 2010=429,934.85 → 2023=352,520.45 | log 插值 |

- source_best_type = interpolated_neighbor_anchor；method = manual_dip_fix_neighbor_anchor；备份 `.bak_20260812_dips`。
- 栅格：5 县（含金门、简阳）区域整体乘法对齐面板（_fix_county_scale.py 默认只处理金门，`--counties` 显式指定其他县；bbox 从 county_id 栅格扫描并缓存 bbox_cache.json）。

### 12.5 邻县审计方法（_audit_neighbors_v3.py）
- 邻接定义：几何 intersects（共边/共点）sjoin，排除自身。
- 密度 = 面板人口 / vec 几何面积（Albers，km²）。
- 参考值：邻县密度**中位数**（邻县 ≥3）→ 否则同省当年密度中位数（≥5 县）→ 否则无参考。
- 标记：ratio = density/ref_median；**ratio < 0.5 → low；ratio > 2.0 → high**。
- 产出：audit_v3_{year}.csv、audit_v3_summary_all.csv、audit_v3_by_county.csv；26 年全 flag 的县多为天然差异（主城区/山区/滩涂），仅"部分年份 flag + source=missing"列为数据错误候选（713 县-年，~80 县），人工核查确认孟津/旬阳/禄丰为数据错误并修复，其余候选（长泰县、濠江区、麻章区等）留待用户对照年鉴确认。

### 12.6 执行状态与一致性说明 ★
| 产品 | 5 县修复 | 证据 |
|---|---|---|
| 100 m 密度（F 盘 annual_density） | 完成（.bak_jy_km_fix） | verify_all_fixed.csv：5 县 × 26 年共 130 行全 ok，err < 2.4×10⁻⁷% |
| 100 m 人口（K 盘 count_100m） | 完成（.bak_jy_km_fix） | 同上 |
| 30 m 人口（K 盘 count_30m） | 2000–2006 完成；2007–2025 待换算后修复 | .bak_jy_km_fix 仅 7 年 |
| 30 m 密度（K 盘 results30） | **未执行**（无备份、mtime 08-11 = fix2 后原状） | _fix_30m_counties.py 已备未跑 → **已知问题** |

---

## 13. 验证体系

### 13.1 30 m 逐县读回守恒 ★
- 主审计：`F:\v11_work\diag30\diag_all_{y}.csv`（26 个；引擎逐县写出 written vs target）。
- fix2 后全量统计：正人口县-年 **74,107** 条，err = |written−target|/target ≤ 0.1% 全部通过，**0 超标**；10 条 target≤0 跳过；最大 |err| = 0.000000%；**拉萨城关区 540102 26 年约 10⁻¹⁴ 量级（V10 遗留残差已消除）**。
- 独立读回复核：`v11_verify_conservation.py`（Windows 多进程安全；VEC 矢量逐县 geometry 读回 ×0.0009 vs diag target；|err|>1% 判失败 → 退出码 1；过滤"不统计"县码 0/不统计；输出 reports\verify30_conservation_{y}.csv）。
- 26 年汇总工具：`_verify_26y_audit.py`（triggered/processed/failed 一致性 + 三县抽查：曲麻莱 2020 / 波密 2012 / 拉孜 2000，判定 |rel|<0.5%）。

### 13.2 低密度触发审计（100 m）
- 26 个 `annual_low_density_trigger_audit_{y}.csv`：审计分区-年 74,074（26 × 2,849），触发 2,444（94/年），**成功处理 2,444（100%），failed = 0**。
- 成功处理后的守恒残差绝对值最大 0.0015 人（2009 年安多县）。
- 检查项：禁入地类人口=0（forbidden_population_after）、县外零变化（outside_target_change_pixels）。

### 13.3 national 验证与 suspect 审计（30 m）
- `v11_validate_national.py [year]`：
  - diag 守恒汇总 → reports\validation30\conservation_per_year.csv、conservation_worst10.csv；
  - 逐县指标：R（30m→100m average 聚合 vs 100m 先验的相关系数，len>10 且双方 std>0）、max30（密度最大值）、built_frac（CLCD==8 不透水占比）、valid_pct（正像元占比）、rb_pop（读回人口）、cons_rb%（读回守恒 vs 100m 先验）→ validation30\audit_{y}.csv；
  - **suspect 规则**：`max30 > 300,000 且 built_frac < 0.01 且省级不在牧区{西藏/青海/新疆/内蒙古}` → suspect_{y}.csv。
- 100 m 整体审查 `v11_review_anomalies.py`：逐县 rb_pop/mean_dens/max_dens/p999/n_gt100k/n_gt250k/hktw_frac；**hktw_frac≥0.5 的县按港台口径处理（target 置 NaN 不参与守恒判定）**；err_pct>0.1% 判 err_bad；max_dens>1e6 判 max_bad；watch 关键词（金门/简阳/三沙/西沙/南沙）；输出 F:\v10_work\reports\review100_{y}.csv（注意：**输出目录为 v10_work，V11 使用时有路径遗留问题，见 §15**）。

### 13.4 年际差值 / 密度-人口等价
- 密度-人口等价：100 m = 恒定除法（密度=人口/0.01）；count 换算由 v11_to_count 全图 ratio 校验（0.99999998）。
- 年际差值：V11 **未生成**（V8 时代 4.6\annual_difference 有 25 个可参照）；按发布口径（只发布 100 m/30 m 人口计数栅格）不生成、不发布。

### 13.5 外部比较（基准数据与路径）
- 行政单元/公共网格外部对比实验（V8/V10 时代）：`Z:\...\1.数据\4.6_..._V8_最终结果\validation_benchmark_2020_2025\`（data\county_township_metrics.csv、extended_all_available_2000_2025\）。
- **V11 已重跑（2026-08-14/15）**，结果见 §13.8.4–13.8.6；图件与中间数据：
  - `3.图表/Figure.RDB-Pop相关性散点图/data/common_grid_v11/`（V11 1km 网格，总量守恒差 <0.001%）与 `reports/V11_metrics.txt`（面板一致性+外部池化明细）；
  - `3.图表/Figure7.外部产品landscan等空间比较/第二版/data/`（region_crops_native_v11、figure7_v11_*.csv）与 `reports/V11_metrics.txt`（2020 单年 r、县级 WAPE、年份范围）。
- V10 基准（仅存档对照）：`3.图表/Figure9.RDB-Pop相关性散点图/data/`（common_grid_v10、figure9_*_metrics_by_year.csv）、`figure10.RDB-POP的30米和100米的散点图\data\`。

### 13.6 检查阈值速查
| 检查 | 阈值 |
|---|---|
| 30 m 逐县读回守恒（fix2 审计） | ≤0.1%（74,107 条） |
| 30 m 独立读回复核 | |err|>1% → 失败 |
| 100 m 精度校正停止容差 | 0.5 人（最多 7 轮） |
| 100 m 逐县守恒（review） | ≤0.1% |
| 锚点读回 | ≤0.005 人 或 0.1% |
| 低密度 26 年抽查 | <0.5% |
| 低密度分配守恒 | |残差| ≤ 0.1 人（correct_float32 后） |
| 密度-人口等价 | <0.01 人/像元（V8 时代口径） |

---


### 13.7 对标产品详解（7 个外部人口产品档案）★

> 本节逐个介绍论文中用于描述性比较的 7 个外部栅格人口产品：是什么、谁生产、什么方法、什么分辨率/年份、在本项目怎么用、与 RDB-Pop 对比时注意的口径差异。引文见论文 References；GHS-POP 官方页面（Copernicus GHSL）已核实。

**13.7.1 WorldPop（R2025A 系列）**
- 机构/出处：英国南安普顿大学 WorldPop 组（Bondarenko 等，2025，SOTON 数据 DOI 10.5258/SOTON/WP00845；方法基础 Stevens 等，2015；Tatem，2017）。
- 方法与口径：随机森林 dasymetric 建模——将普查/统计单元人口与遥感、交通、地理等协变量关系学习后降尺度到栅格；人口概念为"通常居住人口"的估计。
- 分辨率/年份：30 角秒（赤道约 1 km）；R2025A 覆盖 **2015–2030**；本项目使用 **2015–2025** 部分。
- 在本项目中的角色：**历史 crosswalk 支撑（1/3 权重）** + 描述性外部比较。
- 对比注意：与 RDB-Pop 的差异来源 = 人口口径（普查常住 vs 混合年度面板）、参考时点、空间支撑（1 km vs 100 m）、辅助数据与模型。

**13.7.2 LandScan Global**
- 机构/出处：美国橡树岭国家实验室（ORNL；Dobson 等，2000；Rose 等，2021）。
- 方法与口径：**ambient（现时人口）**——24 小时平均人口分布；多源数据（遥感、行政区划、道路、坡度、土地利用）结合"智能插值"与加权分配，面向暴露评估设计。
- 分辨率/年份：约 1 km（30 角秒）；逐年发布；本项目使用 **2000–2024**。
- 在本项目中的角色：**历史 crosswalk 支撑（1/3 权重）** + 描述性外部比较。
- 对比注意：ambient 口径与 RDB-Pop 的"常住"口径不可互换；LandScan 不发布乡镇级历史边界，乡镇比较仅限 2020。

**13.7.3 PopSE China 2020（中国 100 m 普查人口空间化）**
- 机构/出处：Chen 等（2024a，ESSD 16:3705–3718；数据 2024b，figshare）。
- 方法与口径：基于**第七次全国人口普查**、**stacking 集成学习**与多源地理大数据（含位置大数据）构建的 100 m 栅格人口；与 RDB-Pop 的空间模型同源（本文方法基础）。
- 分辨率/年份：100 m；**单期 2020**。
- 在本项目中的角色：**历史 crosswalk 支撑（1/3 权重）** + 描述性外部比较（2020 单年；亦用于乡镇比较）。
- 对比注意：与 PopSE 的比较是"近亲比较"——两者模型结构同源（本文模型即其方法扩展），比较结果用于方法演进对照而非独立验证；PopSE 港台区域无覆盖（港台比较中其 WAPE 异常大，属覆盖缺失而非误差）。

**13.7.4 GHS-POP（R2023A）**
- 机构/出处：欧盟委员会联合研究中心（JRC）GHSL 框架（Schiavina 等，2023，数据 DOI 10.2905/2FF68A52-5B5B-4A22-8F40-C41DA8332CFE；官方页面：GHSL 1975–2030 multitemporal population grid，开放获取）。
- 方法与口径：将普查/统计人口按 GHSL 建成区（built-up）与城市中心体系 disaggregation 到 30 角秒网格；多时期一致框架。
- 分辨率/年份：30 角秒；**1975–2030 每 5 年**；本项目使用 **2005、2010、2015、2020、2025** 五期（2000 及更早未纳入——其原始数据未通过本项目统一掩膜与处理链质量审核，诊断见技术细节记录）。
- 在本项目中的角色：描述性外部比较（未参与 crosswalk、未参与训练）。
- 对比注意：GHS-POP 的人口概念与参考时点随时期不同（census-based 多源）；其有效掩膜与 RDB-Pop 不同，Jaccard 解读需结合密度相关性。

**13.7.5 GPWv4（Gridded Population of the World v4）**
- 机构/出处：NASA SEDAC / 哥伦比亚大学 CIESIN（Doxsey-Whitfield 等，2015）。
- 方法与口径：**普查总量的透明再分配**——把普查人口按行政单元等权（或面积加权）分配到网格，不做模型化空间分配；强调可追溯性。
- 分辨率/年份：30 角秒；提供 **2000、2005、2010、2015、2020** 五期（本项目五期全部使用）。
- 在本项目中的角色：描述性外部比较（未参与 crosswalk）。
- 对比注意：GPWv4 不利用辅助信息，空间细节弱于 dasymetric 产品；其与 RDB-Pop 的差异最大程度反映"辅助数据/模型"带来的分配差异。

**13.7.6 globalPOP（GlobPOP）**
- 机构/出处：Liu 等（2024，Sci. Data 11:124）。
- 方法与口径：**聚类分析 + 统计学习融合**——对 GHS-POP、GRUMP、GPWv4、LandScan、WorldPop 五种产品做特征聚类，再用统计学习（随机森林等）生成融合栅格。
- 分辨率/年份：约 1 km；**1990–2020 逐年**连续产品；本项目使用 **2000–2020**。
- 在本项目中的角色：描述性外部比较（未参与 crosswalk）。
- 对比注意：globalPOP 是"产品融合"型数据，与任何单一源产品都不完全独立；其时间一致性依赖五种源产品的年度可用性。

**13.7.7 RESDC 中国 1 km 人口格网**
- 机构/出处：中国科学院资源环境科学数据中心（Xu，2017；resdc.cn）。
- 方法与口径：基于人口普查与统计年鉴数据，按土地利用/居民地等空间化生成的公里网格人口（中国人口空间分布公里网格数据集）。
- 分辨率/年份：1 km；本项目使用 **2000、2005、2010、2015、2019、2020** 六期。
- 在本项目中的角色：描述性外部比较（未参与 crosswalk）。
- 对比注意：RESDC 仅覆盖中国；其空间化方法与 RDB-Pop 差异较大，但同为"统计真值 + 空间辅助"路线，县级 WAPE 相对较低。

**13.7.8 七产品与本项目的对比口径汇总**
| 产品 | 分辨率 | 年份（本项目使用） | 人口口径 | 参与 crosswalk | 比较独立性 |
|---|---|---:|---|---|---|
| WorldPop R2025A | 30″(~1km) | 2015–2025 | 常住估计 | 是（1/3） | 低（描述性） |
| LandScan Global | ~1km | 2000–2024 | ambient 现时 | 是（1/3） | 低（描述性） |
| PopSE China 2020 | 100m | 2020 | 七普常住 | 是（1/3） | 低（近亲比较） |
| GHS-POP R2023A | 30″ | 2005/2010/2015/2020/2025 | 普查派生 | 否 | 中 |
| GPWv4 | 30″ | 2000/2005/2010/2015/2020 | 普查透明再分配 | 否 | 中 |
| globalPOP | ~1km | 2000–2020 | 五产品融合 | 否 | 中 |
| RESDC 中国 1km | 1km | 2000/2005/2010/2015/2019/2020 | 普查/年鉴空间化 | 否 | 中 |


### 13.8 数据质量评估与对比结果汇总（"这个数据怎么样"）★

> 本节汇总 RDB-Pop 的质检结果，回答"数据质量如何"。**§13.8.4–13.8.6 的数字均为 V11 定稿产品实测值（2026-08-14/15 重跑，来源见各小节与 `reports/v11_chapter4_update_问题记录.md`）；历史 V10 基准值保留在 `_v10 对照` 行以便追溯。**

**13.8.1 总体评价**
- RDB-Pop 的优势不是宣称"像元级绝对精度"，而是：① 固定 2020 县界空间支撑下 26 年逐年序列可追溯可比；② 县级总量守恒硬保证（逐县 ≤0.1%，30 m 74,107 条 0 超标）；③ 人口口径/来源/时点显式保留在元数据中；④ 模型泛化、数值完整、空间一致性三个证据层级分开论证。
- 与 7 个外部产品比较：行政聚合一致性（县级 WAPE）普遍优于多数外部产品，但 2020 年 WorldPop 单年县级 WAPE 略优（4.23% vs 4.32%），且所有外部比较都受"校准面板复用 + 部分产品参与 crosswalk"限制，只能作描述性空间一致性证据，不能作独立精度排名。

**13.8.2 模型泛化指标（V11，比例校准前）**
| 指标 | 值 | 含义 |
|---|---|---|
| 严格留出 Stacking R²(log) | **0.9059** | 行政单元特征→对数密度的解释力（417 县组空间留出，14,988 条） |
| RMSE(log) / MAE(log) | 0.4771 / 0.3121 | 对数密度误差 |
| 中位绝对百分比误差（密度尺度） | **21.09%** | 密度中位数相对误差（对极端值稳健） |
| R²(density) | 0.4702 | 密度尺度（对极端值敏感，仅参考） |
> 对比：V10（旧数据训练的 V7.2）R²(log)=0.8909、中位 APE 24.62% → V11 数据修复后重训显著提升。该指标描述模型在行政单元上的泛化，**不是**最终栅格的像元精度。

**13.8.3 数值完整性与守恒（V11）**
| 检查 | 结果 |
|---|---|
| 100 m 各层级守恒 | 精度校正停止容差 0.5 人（≈全国总量 3.5×10⁻⁹）；逐县 ≤0.1% 独立把关 |
| 30 m 逐县读回守恒 | 74,107 条正人口县-年全部 ≤0.1%，**0 超标**；拉萨城关区 540102 26 年约 10⁻¹⁴（V10 遗留残差已消除） |
| 低密度再分配 | 74,074 分区-年中 2,444 触发、2,444 成功（100%）；最大守恒残差 0.0015 人；禁入地类人口=0；县外零变化 |
| 负值/非有限像元 | 0（26 年 × 全部产品） |
| 密度-人口等价 | 常数换算全图求和比值 0.99999998（count 产品） |
| 面板修复读回 | 127 县 × 1,776 县-年零失败；5 县发布前修复 130 条 err < 2.4×10⁻⁷% |

**13.8.4 外部产品对比结果（V11 已重跑；V10 基准保留作对照）**
(1) **2020 年公共约 1 km 网格空间一致性（论文 Figure 11b）**——log1p 人口 Pearson r（RDB-Pop V11 vs 各产品，按共同有效像元）：
| 产品 | 2020 单年 r | 共同有效像元 | 多年池化 r | 池化 Jaccard | 缩放后 MAE（人/单元） |
|---|---:|---:|---:|---:|---:|
| LandScan | 0.8012 | 4,580,544 | 0.7764 | 0.9684 | 227.21 |
| globalPOP | 0.8050 | 4,582,935 | 0.7966 | 0.9925 | 186.13 |
| WorldPop | 0.8142 | 3,691,349 | 0.8111 | 0.9998 | 243.29 |
| RESDC | 0.7049 | 4,582,935 | 0.6960 | 0.9894 | 187.00 |
| GHS-POP | 0.7789 | 4,582,935 | 0.7727 | 0.7589 | 230.74 |
| GPWv4 | 0.6832 | 4,582,935 | 0.6988 | 0.9876 | 215.51 |
| PopSE | 0.7908 | 4,558,327 | 0.7908 | 0.6746 | 230.56 |
> 论文口径：2020 单年 r 范围 0.683（GPWv4）–0.814（WorldPop）；多年池化 r 0.696–0.811、Jaccard 0.675–1.000、缩放 MAE 186.13–243.29 人/单元（Figure 12 面板）。WorldPop Jaccard=1.0 因其有效范围更窄（3,691,349 vs 4,582,935 公共单元）；PopSE Jaccard 低（0.6746）反映其正人口像元口径与公共有效单元判定差异。
> _v10 对照（2020 单年 r）：LandScan 0.7946 / WorldPop 0.7713 / PopSE 0.7516 / GHS-POP 0.7497；V11 提升主要来自 V11 100m 网格（common_grid_v11 缓存）。

(2) **同年县级平均 WAPE（论文 Figure 11c；RDB-Pop 按各产品匹配年份子集计算）**：
| 时期 | 产品 | RDB-Pop(V11) WAPE | 产品 WAPE |
|---|---|---:|---:|
| 2020 | PopSE | 4.51% | 5.64% |
| 2000–2024 | LandScan | 6.53% | 16.77% |
| 2015–2025 | WorldPop | 4.13% | 11.19% |
| 2005–2025 | GHS-POP | 5.79% | 18.78% |
| 2000–2020 | GPWv4 | 6.38% | 14.73% |
| 2000–2020 | globalPOP | 7.27% | 15.58% |
| 2000–2020 | RESDC | 6.14% | 12.13% |
> 论文口径（Figure 11c 示例）：vs LandScan 6.53% 对 16.77%、vs WorldPop 4.13% 对 11.19%；RDB-Pop 侧全部为 V11 值（_v10 对照：vs LandScan 7.25%、vs WorldPop 4.39%）。像素级池化散点总体贴近 1:1。

(3) **2020 年乡镇尺度（外部产品；V11 未重跑，保留 V10 基准）**：RDB-Pop WAPE 9.52% / PopSE 21.17% / WorldPop 29.70% / LandScan 43.77%；RDB-Pop log1p r=0.8413（乡镇目标曾参与 V8 校准，V10/V11 已改为仅县级校准，故该值反映行政一致性而非独立精度）。论文未引用本组数字。

(4) **港台详细单元（2020–2025，V11 未重跑，保留 V10 基准）**：RDB-Pop 均值 WAPE 2.26%、r=0.9968；WorldPop 5.92%/0.9901；LandScan（2020–2024）9.93%/0.9556；PopSE 港台无覆盖（WAPE 99.66% 属覆盖缺失）。论文未引用本组数字。

**13.8.5 与统计面板的行政一致性（V11 已重跑；口径=当年 CTAmap 边界 zonal vs 当年统计人口）**
| 层级 | pooled log1p r | 观测数 | pooled WAPE |
|---|---:|---:|---:|
| 县级 | 0.964 | 74,254 县-年 | 6.24% |
| 地级 | 0.981 | 9,492 地级-年 | 4.30% |
| 乡镇（三普查年） | 0.687 | 103,617 乡镇-普查年 | 41.98% |
> 口径说明（2026-08-15 作者定稿）：栅格侧按**当年县级/地级边界**（`0_整理后的面板数据/4.每年的县级常住人口_2000_2025/矢量数据_插值`、`2.每年的地级常住人口`）zonal 合计，参照侧为**当年原始统计人口**（常住人口_万人×10000），逐年 26 年均有当年矢量；乡镇沿用普查年面板（未参与校准，属相对独立参照）。地级 2001–2009/2011 年 `fill_method=③跨层镜像` 占位行已按当年县级表重新聚合；县级浮点尘埃行（<0.01 万）已剔除；香港/台湾/海西州整州行排除，澳门 820000 纳入。
> _v10 对照（统一面板口径）：县级 0.908/74,144/7.04%、地级 0.976/8,660/4.30%、乡镇 0.654/47.08%——论文不采用（对比校准目标 r≈1 无信息量，用户否决）。
> 另注：固定 2020 县界 vs 统一面板（校准目标）的 V11 实测为县级 r=0.9996/WAPE 0.83%、地级 0.9999/0.22%，仅作守恒自检，不入论文。

**13.8.6 30 m 内部一致性（V11 已重跑）**
- 30 m 聚合回 100 m 的 pooled log1p 密度 R² = **0.8040**、WAPE **16.83%**、MAE **74.07 人/km²**、n = **8.16×10⁹**；逐年 R² **0.7984–0.8126**（2008 最低、2020 最高）总体稳定（_v10 对照：R² 0.7869/WAPE 16.43%/MAE 72.2、逐年 0.7835–0.7930）。
- 30 m 逐县读回守恒（V11）：74,107 条 ≤0.1%（见 13.8.3）；全国 suspect 审计为零。

**13.8.7 时空格局（V11 面板口径）**
- 区域指数（2000=100，2025）：大陆 **111.28**、香港 112.62、台湾 104.59（大陆指数较早期 111.36 下修源于简阳 2000–2013 面板真值校正抬高 2000 基准，见 §12.2）。
- 2000 年大陆面板合计 12.6133 亿人、2025 年 14.0357 亿人（面板直接统计）。

**13.8.8 对比指标定义（论文 §3.9，供复现）**
- 公共网格构建：各产品按像元人口数处理，以**守总量**方式重投影/聚合至与 RDB-Pop 对齐的约 1 km China Albers 等积公共网格。
- 指标：总量相对误差、MAE、RMSE、WAPE、按参考总量缩放后的 WAPE、行政单元人口 log1p 的 Pearson r；"缩放后 MAE" = 先按两产品公共有效单元总人口之比等比缩放产品、再算绝对误差均值（单位：人），刻画消除总量水平差异后的空间分配差异。
- 年份匹配：每个外部产品只与 RDB-Pop 相同年份求均值；缺失年份不插值、不就近替代。
- 乡镇比较限于有统计人口与空间支撑的 2020 年参照单元；RDB-Pop 与普查乡镇面板的内部比较覆盖 2000/2010/2020 三个普查年。


**13.8.9 V11 与 V10 的 100 m 对比（生产迭代证据）**
- 来源：`F:\v11_work\reports\v11_vs_v10_100m_summary.md`（2026-08-10 19:03 生成，问题 1 修复后、简阳/金门修复前；对比口径：密度×0.01 按 county_id 分区聚合，面板 = V11 unified_panel）。
- 逐年全国总量差（V11 vs V10）：2000 −0.232%、2005 −0.119%、2010 +0.030%、2015 +0.033%、2020 +0.213%、**2021–2025 ±0.000%**（2021 起两版完全一致，因为 2021–2025 的插值/平滑链路与修复目标相同）。
- 早期年份差异来源：① slope/GHS/road 数据修复改变了模型预测与锚点空间分布 → 县级聚合总量的级联差异（2000–2019 年 |V11−V10|>5% 的县 25–108 个，多为低密度/高原县）；② 该表时点 V11 面板尚未含 08-12 简阳/金门/dip 修复（表中 2000–2019 的大差异县含简阳等）。
- 低密度触发县数：V11 与 V10 **均为 94 县/年**（26 年完全一致）。
- 说明：该表为迭代中间证据（简阳/金门/dip 修复前）；修复后 5 县 130 条读回 err < 2.4×10⁻⁷%（§12.6），最终 V11 与 V10 的差异集中于空间形态（数据修复带来的）而非总量。

**13.8.10 适用性与局限（对应论文 §5.4 表 8）**

- 适用：长期区域暴露、县级趋势、环境压力叠加、可达性研究、用户自定义分区聚合。
- 局限：大陆面板含较多插值记录；2025 为建模端点、中间年为重建；区域协变量覆盖差异；无独立 100 m 真值；金门 2015–2023 面板待二次确认；30 m 依赖 CNBH/CLCD 可用范围；年际差值栅格与 30 m 人口换算未完成（见 §15）。

## 14. 计算环境与资源

### 14.1 软件环境
- Python：`F:\anaconda\envs\geopanadas_rasterio_env\python.exe`（conda 环境 geopanadas_rasterio_env）。
- 版本（V8 时代技术细节记录 §10，V11 沿用）：Python 3.9.21、NumPy 1.26.4、pandas 2.3.1、Rasterio 1.4.3、GeoPandas 1.0.1、scikit-learn 1.6.0、XGBoost 2.1.4、LightGBM 4.6.0、SciPy 1.13.1、Matplotlib 3.9.4；GDAL 工具链（gdalwarp/gdaladdo/gdal_translate）位于环境 Library\bin。
- 线程环境（set_thread_env）：OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS、GDAL_NUM_THREADS 统一设置；可选 GDAL_CACHEMAX 与内存上限（V7_MEMORY_LIMIT_GB，psutil 检查 RSS，超限抛 MemoryError）。

### 14.2 资源限制
| 场景 | 限制 |
|---|---|
| stage56 主进程 | cpus=20、memory_limit_gb=36、gdal_cachemax_mb=3072、block_size=1024 |
| 低密度并行 | 3 worker × 5 线程 = 15 CPU；每 worker 内存 8 GB、GDAL 缓存 1024 MB（合计 ≤30 GiB） |
| 30 m 引擎进程 | GDAL_CACHEMAX=1500 MB、GDAL_NUM_THREADS=4；3 年并行 = 12 线程峰值 |
| 30 m 分块 | 80 县/块（V10_CHUNK_SIZE），每块全新进程（内存被 OS 回收） |
| static30 生成 | workers=5（每 worker ~2GB、主进程 ~12GB），单进程 ≤40 GB |
| 训练 | n_jobs=16；阶段 5 CLCD 聚合 cpus=1、memory 9.5 GB |
| 验证脚本 | GDAL_CACHEMAX=1500、GDAL_NUM_THREADS=3、4 workers |

### 14.3 可恢复性与完整性
- 完成标记 `.complete.json` 与目标文件同时存在才算完成；重跑拒绝覆盖（FileExistsError）。
- 原子写：`.part.*` → os.replace；`atomic_finish`。
- 断点续跑：run_all 逐阶段/逐年检查 is_complete；30m run_all 按 diag+产物大小（≥256 MB）判定；OVR 构建按 `.ovr` 大小（>1024 B）判定。
- 哈希保护：锚点/端点平滑前后 SHA-256 对比（anchor_endpoint_hash_guard.json）；文件复制后大小+MD5 校验（v11_move_to_K / v11_stash_30m_to_K）。
- 清理策略：可再生中间产物（interpolated_years/intermediate/annual_population/anchor intermediate/kinmen 备份）在空间紧张时删除（v11_clean_100m_intermediates.py），终产物（annual_density、county_calibrated、static30、models、stage5、fix、reports）保留。

---

## 15. 已知问题与待办清单（文档内登记，不改代码）★

> 以下为 2026-08-12 21:00 时点核实的事实/疑点（2026-08-16 按审校报告同步更新了已完成项）。凡涉及生产缺陷的，**本文件只登记不修改**；处理动作由用户决定后另行执行。

1. **30 m count 换算（已解决）**：population_count_30m 曾仅 2000–2006（7/26），`v11_to_count_30m.proc.log` 中断于 2005/2006；**截至 2026-08-16 已 26/26 完成**（`K:\...\population_count_30m\population_count_30m_v11_2000..2025.tif` 齐全），5 县 `_fix_30m_counties.py --product count` 已随完成批次处理。
2. **results30（30 m 密度）5 县修复（待确认）**：results30 无 `.bak_jy_km_fix` 备份、mtime 为 08-11（fix2 后原状）；count_30m 2000–2006 已修复（08-12 18:41）→ **30 m 密度与 30 m 人口在简阳/金门/孟津/旬阳/禄丰 5 县区域可能不一致**。待跑：`python _fix_30m_counties.py --product dens` 并核对 5 县区域一致性后归档。
3. **金门面板 2015–2023 偏低**：temporal-repair 遗留（2018=31,328 vs 实际约 13–14 万）；产物已对齐当前面板值；待台湾内政部户籍序列二次确认后需同步修订面板（_fix_panel_*.py 流程）与栅格。
4. **年际差值栅格未生成**：v11_stage56 无差值逻辑；F:\v11_work\annual_difference 为空。参照 V8：`4.6_..._V8_最终结果\annual_difference\`（25 个 tif）。
5. **100 m 密度文件名沿用 v10 标识**（population_density_100m_v10_*.tif）：工程命名，发布命名待定；论文 §6 已注明。
6. **配套文档滞后**：`RDB-Pop_技术路线.md`（§6 仍为乡镇+县级双层校准、§10 无 30 m 产品与 count 换算）、`RDB-Pop_技术细节记录.md`（基于 V8 最终成果）、根 `README.md`（2026-06-27）均未反映 V11；本文件为 V11 现行权威档案。
7. **v11_review_anomalies.py 输出目录遗留**：审查结果写 `F:\v10_work\reports\review100_{y}.csv`（脚本内 OUT 目录为 V10 路径），V11 使用时会写到 V10 工作区（功能不受影响，但归档位置混乱，建议后续改路径）。
8. **v11_apply_panel_fixes.py 的 K 盘路径段**：脚本候选路径含 `K:\...\annual_density_100m\population_density_100m_v10_{y}.tif` 与 `annual_density_30m\population_density_30m_v10_{y}.tif`，但 K 盘实际目录为 `results30`（v11 命名）——V11 执行时 100m 命中 F 盘路径、30m 未执行，与该段路径描述不符（不影响已执行结果，仅代码注释/候选路径与现状不一致）。
9. **面板审计计数口径差异**：时序异常修正按 flag 计数为 2,276（论文/旧审计为 2,296）、时序平滑按 flag 计数为 46,695（旧审计为 1,968）——旧审计为初始面板阶段统计，08-12 修复与定义差异所致；论文保留初始审计口径并加注。
10. **模型 bundle 不含 feature_importances**：重要性输出在独立 CSV（tables\feature_importance.csv），bundle 内仅模型对象自身属性。
11. **锚点"零支撑回退"（1+GHS+NTL）未在 V11 预测链实现**：V8 技术细节记录 §6 有描述；V11 无 pred_pop=0 县的自动回退（仅跳过校准）——若出现正人口县模型支撑为零，由 stage56 精度校正直接 raise。V11 生产中以三沙补丁（V8 复制）规避了三沙的零支撑问题。
12. **hktw 聚合县 ID 固定 [2215, 2850]**：含义为港台占位/聚合县；与 2,850 个大陆活动单元的关系见论文 §3.8 说明。
13. **论文 References 引文缺口**：HydroRIVERS（Linke 等 2019）、HFP、GRUS 三个输入数据在论文 References 中无对应引文（本文件 §5.8 已补注数据出处）；投稿前建议补引，避免审稿质疑。
14. **外部产品信息核对说明**：§13.7 各产品描述以论文参考文献（作者/年份/期刊/DOI）为准，联网核实时 GHS-POP 官方页面（Copernicus GHSL）确认了 1975–2030 多时期与开放获取；LandScan 官方站为 JS 应用、Nature 论文页需登录，未能抓取正文，相关方法描述以论文引文（Dobson 2000；Rose 2021；Liu 2024）为准。

---


## 16. 附录

### E. 与论文正文的对应关系
| 论文章节 | 本文件章节 |
|---|---|
| §2.1 网格 | §2 |
| §2.2 面板与表 1 | §3 |
| §2.3 crosswalk | §4（V8 组件） |
| §2.4 掩膜（图 2） | §6（V8 组件） |
| §2.5 外部产品 | §13.5 |
| §3.3 模型与校准 | §7、§8 |
| §3.4 时间重建 | §9.3–9.4 |
| §3.5 低密度/三沙 | §9.6–9.7 |
| §3.6 栅格输出 | §9.8、§11 |
| §3.8 守恒验证（表 5） | §13 |
| §3.10 30 m 降尺度 | §10 |
| §4.3 低密度结果 | §13.2 |
| §6 数据记录 | §0.4、§11.3 |

> 本文件生成后，论文正文的修改记录见同目录《修改说明.md》。

---

### F. 论文关键数字溯源表（数字 → 文档/数据文件）★
| 论文位置 | 数字 | 版本 | 本文件 | 数据文件 |
|---|---|---|---|---|
| 摘要：75,140 条 | 面板总记录 | V11 ✓ | §3.1 | unified_panel parquet |
| 表 1：2,850/18/22、74,100/468/572 | 面板组成 | V11 ✓ | §3.1 | 同上（region/status 计数） |
| 表 2：输入数据 | — | V11 ✓ | §5.8/§13.7 | 各数据目录 |
| 表 3：26/26/25/26 栅格 | 产品组成 | V11 ✓（年际差值按发布口径不生成，见 §13.4） | §11.3 | K 盘目录实况 |
| 表 4：模型指标 | 0.8966–0.9059 等 | **V11 ✓** | §7.6 | models\tables\model_metrics.csv |
| 表 5：守恒检查 | ≤0.1% / 0.5 人 | V11 ✓ | §13.6 | diag30\diag_all_*.csv |
| 表 6：2020 公共网格 r/Jaccard/MAE | 0.683–0.814 等 | **V11 ✓** | §13.8.4 | 3.图表\Figure7.外部产品landscan等空间比较\第二版\reports\V11_metrics.txt |
| 表 7：县级 WAPE | 4.13–7.27%（RDB-Pop 侧） | **V11 ✓** | §13.8.4 | 同上（figure7_v11_*.csv） |
| §4.1：来源审计 7,562/47,744/8,791/10,055 | 四分类 | V11（初始审计） | §3.5 | 面板 source_best_type |
| §4.2：指数 111.28/112.62/104.59 | 区域指数 | V11 ✓ | §13.8.7 | 面板按年合计 |
| §4.3：74,074 分区年/2,444 触发 | 低密度审计 | V11 ✓ | §13.2 | reports\annual_low_density_trigger_audit_*.csv |
| §4.3：0.0015 人最大残差 | 低密度守恒 | V11 ✓ | §13.2 | 同上（conservation_error_person） |
| §4.3：5 县修复 err<2.4e-7% | 读回核对 | V11 ✓ | §12.6 | reports\verify_all_fixed.csv |
| §4.4：r=0.964/0.981/0.687（当年口径） | 面板一致性 | **V11 ✓** | §13.8.5 | 3.图表\Figure.RDB-Pop相关性散点图\reports\V11_metrics.txt（annual 追加段） |
| §4.4：R²=0.8040/16.83%/74.07 | 30m 一致性 | **V11 ✓** | §13.8.6 | figure10.RDB-POP...\data（figure10_v11_pooled_acc.json） |
| §3.8：74,107 条 ≤0.1% | 30m 读回守恒 | V11 ✓ | §13.1 | diag30\diag_all_*.csv |
| §3.2：127 县 × 1,776 县-年 | 面板锚点修复 | V11 ✓ | §12.1 | v10_panel_fix_targets.json / v11_panel_fix_log.json |

### G. 关键文件 SHA-256 校验值（2026-08-12 现算）★
| 文件 | SHA-256 | 大小 |
|---|---|---|
| models\models\production_main_complete_bundle.joblib | `38e391019984269d3864ebb2b2e241f80ce6047e16ea9c8290d838e87c8b8136` | 227.5 MB |
| stage5_clcd\model_training_matrix_fixed2020.parquet | `43439ad20cd254c808ccbf2104929f25bc6fdd55cc6251585e009d2e4a514f7c` | 14.7 MB |
| 统一面板 unified_population_panel_2000_2025_v7_ts_hktw.parquet | `64b761688655fb12604874ef667ce380296876e0091db2c155a63713e621c3c8` | 6.2 MB |
| configs\run_config.json | `19e8edc2ffcaf8ae18b40fa90619e62c2e00b35df43f3287341d5f31c92082be` | — |
| configs\covariate_year_map_explicit.csv | `61079e3b3164dbb6587f233a93b96d98a874a867d52ff73ad08d4195cfb70fa0` | — |

> 注：V8 时代登记的面板哈希（`b44df95a...`）为 08-12 面板修复前版本，现已失效；以上为**当前**（修复后）校验值。锚点/30m/100m 大栅格（GB 级）未逐文件哈希，完整性以 `.complete.json` marker 与 .ovr 判定为准。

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

## 18. 问题案例档案（现象-根因-修复-验证）★

> V11 生产过程中修复的六个典型问题，按发生时间排列；每个案例给出现象、根因、修复动作、验证结果与当前状态。可用于答辩/审稿的"数据质量控制"叙述。

### 18.1 曲麻莱条带（2026-08-10，100 m 低密度单位 bug）
- 现象：曲麻莱县（632726）2020 年出现 66.3 万正像元、密度集中在 [2.5, 6.5] 人/km² 的横向条带（V10 同年仅 1.27 万正像元）；修复前触发县 45 个（应为 94 个）。
- 根因：**单位不匹配**——低密度环节按人口/像元设计，但 V11 初版把密度（人/km²）栅格直接当作 pre_low_density 输入；target 被放大 100 倍，wanted = max(100, 10·n⁺, ceil(target/5)) 爆炸 52–54 倍。
- 修复：`v11_fix_pre_low_density.py` 对 4 个锚点年执行 `county_calibrated × 0.01 → pre_low_density`（marker 记录 unit=person_per_pixel）；随后全链重跑。
- 验证：曲麻莱 2020 正像元 12,700（0.272%）、条带像元 0、守恒 −0.000001%（面板 35,291.2）；触发县 94/年 × 26 年全部恢复；failed=0。
- 状态：✅ 已修复并纳入正式流程（执行顺序见 §9.2）。

### 18.2 波密条带（2026-08-11，GHS 全覆盖致 EDT 失效）
- 现象：波密县（540424，2012）等低密度县出现横向条带 + 刀切式截断（row_coverage 0.649）。
- 根因：新版 GHS 不透水面在低密度县**全覆盖**（波密 zone 内 ghs>0 覆盖率 = 1.0，值域 1–4538）→ anchor 覆盖率 1.0 → `distance_transform_edt(~anchor)` 全 0 → 距离衰减失效 → 选择退化为纯 land_weight 排序，沿 CLCD 河谷分布形成条带 + top-N 阈值刀切截断。
- 修复：`v11_stage56.py` 低密度内增加 **GHS 覆盖率自适应**——zone 内 ghs>0 覆盖率 > 0.95 时跳过 GHS 的 anchor 与 activity 贡献（通用逻辑，所有县/年份自动生效）。
- 验证：波密 anchor_frac 0.0071、EDT ≤3000m 覆盖 22.8%，距离衰减恢复作用；26 年低密度 failed=0。
- 状态：✅ 已修复（v11_lowdensity_fix_report.md / v11_100m_ghs_fix_report.md）。

### 18.3 理塘条带（2026-08-11，30 m 旧先验版本错位）
- 现象：理塘县等 2000–2005 年 30 m 产物出现条带（对比预览 `_v11_fix_preview\litang_*.png`）。
- 根因：2000–2005 的 30 m 重跑使用了**旧版 100m 先验**（空间错位版本）。
- 修复：`v11_run_30m_2000_2005_fix.py` 串行重跑 6 年（F 盘输出、每年完成校验后移动覆盖 K 盘 results30；diag 旧文件备份防重复追加）。
- 验证：重跑产物 ≥256MB 完整性校验 + diag 行数校验；2026-08-11 21:02 全部完成并定稿。
- 状态：✅ 已修复（此后恢复 K 盘直跑）。

### 18.4 拉孜丢人口（2026-08-11，30 m cap_alloc 单级回补不足）
- 现象：拉孜县（540225）2000 年 30 m 产品丢失约 68% 人口（应 ~45,257.73 人，实际仅 ~14.4 千）；2020 年另有多县超标（540227 43.1%、540230 2.2%）。
- 根因：`cap_alloc` 主权重（CLCD 类权重）不足——拉孜 2000 年 CLCD 无耕地类、w>0 仅 6 像元，58 个超密像元被钳制后 rem≈30,857 无法回补，剩余人口被丢弃。
- 修复（fix2）：cap_alloc 增加**两级回退**——fb_basis（100 m 先验权重）→ 均匀兜底，守恒成为硬保证（`v11_30m_downscale.py` L128-159；单测 `test_cap_alloc_fix2.py` 复刻该场景，对照组必然丢失 ~3.2 万人）。
- 验证：26 年全部精确守恒；拉孜 2000 written=45,257.73（100.0000%）；全量 74,107 条 ≤0.1%、0 超标；拉萨城关区 26 年约 10⁻¹⁴ 量级（V10 遗留残差随之消除）。
- 状态：✅ 已修复（fix2，2026-08-11 12:46 全量完成，耗时 7.2h）。

### 18.5 简阳面板错误（2026-08-12，missing 源插值外推 + 区划断链）
- 现象：简阳市 2000 起多年人口密度明显低于周边城市（2000 年面板 44.9 万 vs 邻县 140 万量级）。
- 根因：面板 2000–2013 全部 `source_best_type=missing`（无源插值外推），恰逢简阳 2016 年由资阳划归成都的区划断链；产物与面板 1:1 传导（zonal sum×0.01 = 面板值，分毫不差——**产物没错，面板错了**）。
- 修复：面板按五普（2000=141.25 万）/六普（2010=107.12 万）/成都年鉴（2013=104.68 万）校正 + 端点 log 插值；100 m 栅格按县 BBOX 等比缩放（factor 3.144 等，2000–2013）。
- 验证：5 县 130 条读回 err < 2.4×10⁻⁷%。
- 状态：100 m ✅；30 m 密度未执行（§15-2）。

### 18.6 金门超量 + 尖峰（2026-08-12，港台口径跳过守恒）
- 现象：金门县（930）100 m 产物区域 sum = 面板的 1.5–5.4 倍，且存在极端尖峰像元（max 145 万–298 万人/km²，单像元顶一个县）。
- 根因：金门在守恒校验中被当作"港台保护区县"（hktw_frac≥0.5）**跳过守恒判定**，产物生成未按面板约束；另有尖峰像元。
- 修复：`cap = min(p99×3, 50,000) 人/km²` 截顶重分配（守恒）→ 再乘 factor 对齐面板（26 年）。
- 验证：5 县 130 条读回全部 ok（err < 2.4×10⁻⁷%）。
- 状态：100 m ✅；**面板 2015–2023 偏低（2018=3.1 万 vs 实际约 13–14 万）仍未确认修复**（待台湾内政部数据，§15-3）；30 m 密度未执行（§15-2）。

### 18.7 孟津/旬阳/禄丰凹陷（2026-08-12，邻县审计发现）
- 现象：三县在部分年份面板出现 V 形凹陷（孟津 2011=22.2 万 → 应 40.9 万；旬阳 2007=14.5 万；禄丰 2018=16.1 万）。
- 根因：missing 源县被 temporal-repair 误伤（面板凹陷），产物 1:1 传导。
- 发现方法：`_audit_neighbors_v3.py` 邻县密度中位数审计（2800+ 县 × 26 年、16,280 邻接对；ratio<0.5 或 >2.0 标记；仅"部分年份 flag + source=missing"列为数据错误候选，人工核查确认）。
- 修复：面板端点 log 插值（孟津 2007–2014、旬阳 2004–2014、禄丰 2011–2022）+ 100 m 栅格等比缩放。
- 验证：5 县 130 条读回全部 ok。
- 状态：100 m ✅；30 m 密度未执行（§15-2）。
