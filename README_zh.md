# RDB-Pop

> [English](README.md) | **中文版**

**RDB-Pop：重建中国 2000–2025 年 30 m 与 100 m 分辨率年度人口分布。**

RDB-Pop 提供覆盖中国大陆及港澳台的 2000–2025 年（26 年）年度人口分布栅格，包含 100 m 分辨率产品及 30 m 降尺度产品。产品将"人口总量"与"县内空间分配"分离：统一统计人口面板（75,140 条行政单元-年记录）决定各县各年的人口总量，堆叠机器学习模型与后续分配步骤仅决定人口在县内各像元间的分布，并严格保证县级人口总量守恒。

**论文**：Cheng R., Xiao C., Hu Y. *RDB-Pop: Reconstructing annual population distributions at 30 m and 100 m resolutions for China, 2000–2025*（审稿中）。数据本体将发布于 Zenodo（发表时分配 DOI，见论文 Data availability 一节）。

---

## 仓库内容

```
RDB-Pop/
├── README.md                        # 英文说明
├── README_zh.md                     # 本文件（中文）
├── LICENSE                          # MIT 许可
├── requirements.txt                 # pip 依赖
├── environment.yml                  # conda 环境
├── code/                            # V11 生产流水线（Python）
│   ├── v11_common.py                #   网格与栅格文件契约（Albers 网格、GTiff 输出配置）
│   ├── v11_prepare_clcd_vrt.py      #   阶段1：CLCD 类别比例 VRT 构建
│   ├── v11_build_clcd_fraction_stage5.py
│   ├── v11_build_zonal_features.py  #   38 项分区协变量（县/乡镇）
│   ├── v11_build_township_zonal_features.py
│   ├── v11_train_v7_2.py            #   阶段2：堆叠机器学习模型训练
│   ├── v11_pixel_prediction.py      #   阶段3：锚点年像元预测（两遍法）
│   ├── v11_run_anchor_all.py
│   ├── v11_check_anchors.py
│   ├── v11_fix_pre_low_density.py   #   阶段4：锚点单位修复（人/km² → 人/像元）
│   ├── v11_fix_sansha_anchors.py
│   ├── v11_stage56.py               #   阶段5：100 m 全链（插值/平滑/低密度/整合）
│   ├── v11_static_factors.py        #   阶段6：30 m 静态要素（水系/道路距离）
│   ├── v11_30m_downscale.py         #   30 m 守恒降尺度引擎（cap_alloc，fix2 两级回退）
│   ├── v11_run_year.py / v11_run_30m_all.py
│   ├── v11_to_count.py              #   阶段7：密度 → 人口数量换算
│   ├── v11_apply_panel_fixes.py     #   阶段8：发布后面板与产物修复
│   ├── _fix_*.py                    #   针对性修复（简阳/金门/dip 县/30 m）
│   ├── v11_verify_conservation.py   #   阶段9：守恒与全国验证
│   ├── v11_validate_national.py
│   └── test_cap_alloc_fix2.py       #   fix2 守恒逻辑单元测试
├── configs/
│   ├── run_config.example.json      #   配置模板（需按本机路径调整）
│   └── covariate_year_map_explicit.csv
└── docs/
    ├── REPRODUCTION.md              # 端到端复现指南（命令与环境）
    └── RDB-Pop_V11_technical_details.md  # V11 完整技术细节文档
```

## 流水线概览

生产流程对应论文第 3 章的三阶段设计（可执行命令见 `docs/REPRODUCTION.md`）：

1. **统计人口面板与边界对齐**——构建 2000–2025 年统一面板（75,140 条记录），并通过历史边界 crosswalk 对齐到固定 2020 县级空间支撑。
2. **协变量处理与机器学习加权**——38 项分区特征（聚落、夜光、建筑体积、DEM/坡度、距离、CLCD 类别比例等）聚合到县/乡镇尺度；堆叠模型（Gradient-boosted / LightGBM / XGBoost 基学习器 + 随机森林元学习器）预测逐像元对数份额权重，并做县级 26 年总权重归一化。
3. **100 m 与 30 m 分配流水线**——锚点年（2000/2010/2020/2025）预测并做县级校准；其余年份以县内对数份额插值、时序平滑与低密度有限承载再分配补全；100 m 结果再由守恒降尺度引擎（`cap_alloc`，两级回退）降到 30 m。两套产品均严格守恒各县年度人口总量（相对误差 ≤ 0.10%）。

## 复现

- 完整命令序列与软件环境：`docs/REPRODUCTION.md`；
- 流水线描述、网格契约、数据清单与已记录的修复案例：`docs/RDB-Pop_V11_technical_details.md`；
- 原始生产环境中的机器相关绝对路径**不随仓库分发**，请按本机情况修改 `configs/run_config.example.json`。

## 运行环境

- Python 3.9（实测 conda 环境 `geopanadas_rasterio_env`）。
- 核心依赖：numpy、pandas、rasterio、geopandas、scikit-learn、XGBoost、LightGBM、scipy、matplotlib；环境 `Library\bin` 中需含 GDAL 命令行工具（`gdalwarp`、`gdaladdo`、`gdal_translate`）。
- 固定版本见 `requirements.txt` / `environment.yml`。

## 数据获取

RDB-Pop 数据集（2000–2025 年逐年 100 m 与 30 m 密度/人口栅格，GeoTIFF，中国 Albers 等积投影）将在 Zenodo 发布（发表时分配 DOI）。栅格值表示对应像元内的人口数；聚合时请使用**求和**——双线性插值不适用于计数型栅格。

## 引用

如使用 RDB-Pop 或本代码，请引用：

> Cheng R., Xiao C., Hu Y. RDB-Pop: Reconstructing annual population distributions at 30 m and 100 m resolutions for China, 2000–2025.（论文与数据 DOI 待分配）

## 许可

MIT License，详见 [LICENSE](LICENSE)。
