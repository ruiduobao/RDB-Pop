# -*- coding: utf-8 -*-
"""Train V7.2 county + township models with validated CLCD fractions.

This follows the PopSE stacking design while adding strict spatial holdout,
target-lineage checks, and a pixel-deployable feature profile.
"""
from __future__ import annotations

import argparse
import gc
import json
import time
from pathlib import Path
from typing import Any, Callable

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold
from xgboost import XGBRegressor


DATA_ROOT = Path(r"Z:\Mywork\论文\中国人口密度2000-2026\1.数据")
PROJECT_ROOT = DATA_ROOT / "4.5_全国人口密度100米_V7_ML_乡镇县级台港补充"
STAGE5 = Path(r"F:\v11_work\stage5_clcd")
COUNTY_PANEL_DIR = PROJECT_ROOT / "02_输入与面板" / "01_县级人口面板"
OUT = Path(r"F:\v11_work\models")
MODEL_DIR = OUT / "models"
TABLE_DIR = OUT / "tables"
FIGURE_DIR = OUT / "figures"
REPORT_DIR = OUT / "reports"

COUNTY_MATRIX = STAGE5 / "model_training_matrix_fixed2020.parquet"
TOWNSHIP_MATRIX = STAGE5 / "township_training_matrix.parquet"
TOWNSHIP_MAPPING = STAGE5 / "township_id_mapping.csv"
COUNTY_PANEL_V5 = COUNTY_PANEL_DIR / "county_population_panel_v5.parquet"
LEGACY_BEST_PARAMS = (
    PROJECT_ROOT / "04_模型与评估" / "正式模型"
    / "best_params_checkpoint.json"
)

RANDOM_STATE = 20260721
HOLDOUT_FRACTION = 0.15
WINSOR_QUANTILE = 0.995
FORBIDDEN_FEATURE_PREFIXES = ("ref_", "support_external_mix_")


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def json_default(value: Any) -> Any:
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Cannot JSON serialize {type(value)!r}")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=json_default),
        encoding="utf-8",
    )


def normalize_code(series: pd.Series, width: int = 6) -> pd.Series:
    values = series.astype("string").str.strip().str.replace(r"\.0$", "", regex=True)
    valid = values.str.fullmatch(r"\d+", na=False)
    result = pd.Series(pd.NA, index=series.index, dtype="string")
    result.loc[valid] = values.loc[valid].str.zfill(width)
    return result


def validate_inputs() -> None:
    required = [COUNTY_MATRIX, TOWNSHIP_MATRIX, TOWNSHIP_MAPPING, COUNTY_PANEL_V5]
    missing = [path for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing inputs: " + "; ".join(map(str, missing)))
    for directory in [OUT, MODEL_DIR, TABLE_DIR, FIGURE_DIR, REPORT_DIR]:
        directory.mkdir(parents=True, exist_ok=True)


def feature_candidates(
    county: pd.DataFrame, township: pd.DataFrame
) -> tuple[list[str], list[str]]:
    common = sorted(set(county.columns).intersection(township.columns))
    main: list[str] = []
    aggregate: list[str] = []
    for col in common:
        if col.startswith(FORBIDDEN_FEATURE_PREFIXES):
            continue
        if col.endswith("_year_used") or col.endswith("_year"):
            continue
        if not (
            pd.api.types.is_numeric_dtype(county[col])
            and pd.api.types.is_numeric_dtype(township[col])
        ):
            continue
        is_main = col == "year" or col.endswith(("_mean", "_log1p_mean", "_pct"))
        is_aggregate = is_main or col.endswith(("_std", "_valid_pix"))
        if is_main:
            main.append(col)
        if is_aggregate:
            aggregate.append(col)
    return main, aggregate


def load_supervised_data(
) -> tuple[pd.DataFrame, list[str], list[str], dict[str, Any]]:
    log("Reading Stage 5 matrices and authoritative V5 county targets")
    county_raw = pd.read_parquet(COUNTY_MATRIX)
    township_raw = pd.read_parquet(TOWNSHIP_MATRIX)
    mapping = pd.read_csv(
        TOWNSHIP_MAPPING,
        dtype={
            "township_raster_id": "int64",
            "area_code": "string",
            "县级编码": "string",
        },
    )
    panel = pd.read_parquet(COUNTY_PANEL_V5)

    main_features, aggregate_features = feature_candidates(county_raw, township_raw)
    if not main_features:
        raise ValueError("No common pixel-deployable features were found.")
    forbidden = [
        c for c in main_features + aggregate_features
        if c.startswith(FORBIDDEN_FEATURE_PREFIXES)
    ]
    if forbidden:
        raise ValueError(f"External population features leaked: {forbidden}")

    unsafe_prefixes = ("pop_", "source_", "crosswalk_", "ref_")
    unsafe_exact = {
        "admin_change_flag",
        "base2020_code",
        "base2020_name",
        "base2020_pref_name",
        "base2020_prov_name",
    }
    county_keep = [
        col for col in county_raw.columns
        if not col.startswith(unsafe_prefixes) and col not in unsafe_exact
    ]
    county = county_raw[county_keep].copy()
    panel_cols = [
        "base2020_raster_id",
        "year",
        "base2020_code",
        "base2020_name",
        "base2020_pref_name",
        "base2020_prov_name",
        "pop_fixed2020_person",
        "temporal_smooth_flag_v5",
    ]
    county = county.merge(
        panel[panel_cols],
        on=["base2020_raster_id", "year"],
        how="left",
        validate="one_to_one",
    )
    if county["pop_fixed2020_person"].isna().any():
        raise ValueError("The V5 join produced missing county targets.")
    county["unit_type"] = "county"
    county["unit_id"] = county["base2020_raster_id"].astype("int64")
    county["unit_key"] = "county:" + county["unit_id"].astype(str)
    county["county_code"] = normalize_code(county["base2020_code"])
    county["county_group"] = county["county_code"].fillna(
        "county_id_" + county["unit_id"].astype(str)
    )
    county["province_group"] = county["county_code"].str[:2].fillna(
        county["base2020_prov_name"].astype(str)
    )
    county["unit_name"] = county["base2020_name"].astype("string")
    county["province_name"] = county["base2020_prov_name"].astype("string")
    county["population_person"] = pd.to_numeric(
        county["pop_fixed2020_person"], errors="coerce"
    )
    county["mask_valid_pix"] = pd.to_numeric(
        county["county_mask_valid_pix"], errors="coerce"
    )

    town = township_raw.copy()
    mapping_keep = mapping[
        ["township_raster_id", "县级编码", "县级名", "所属省级名称"]
    ].rename(
        columns={
            "县级编码": "mapped_county_code",
            "县级名": "mapped_county_name",
            "所属省级名称": "mapped_province_name",
        }
    )
    town = town.merge(
        mapping_keep,
        on="township_raster_id",
        how="left",
        validate="many_to_one",
    )
    town["unit_type"] = "township"
    town["unit_id"] = town["township_raster_id"].astype("int64")
    town["unit_key"] = "township:" + town["unit_id"].astype(str)
    town["county_code"] = normalize_code(town["mapped_county_code"])
    town["county_group"] = town["county_code"].fillna(
        "town_county_unknown_" + town["unit_id"].astype(str)
    )
    town["province_group"] = town["county_code"].str[:2].fillna(
        town["mapped_province_name"].astype(str)
    )
    town["unit_name"] = town["乡镇边界名称"].astype("string")
    town["province_name"] = town["mapped_province_name"].fillna(
        town["所属省级名称"]
    ).astype("string")
    town["population_person"] = pd.to_numeric(
        town["population_person"], errors="coerce"
    )
    town["mask_valid_pix"] = pd.to_numeric(
        town["township_mask_valid_pix"], errors="coerce"
    )

    common_columns = sorted(set(county.columns).intersection(town.columns))
    data = pd.concat(
        [county[common_columns], town[common_columns]],
        ignore_index=True,
        sort=False,
    )
    data["area_km2"] = data["mask_valid_pix"] * 0.01
    data["target_available"] = data["population_person"].notna()
    data["invalid_area"] = ~np.isfinite(data["area_km2"]) | (data["area_km2"] <= 0)
    data["invalid_population"] = (
        ~np.isfinite(data["population_person"])
        | (data["population_person"] < 0)
    )
    data["training_eligible"] = (
        data["target_available"]
        & ~data["invalid_area"]
        & ~data["invalid_population"]
    )
    data["pop_density_raw"] = np.where(
        data["training_eligible"],
        data["population_person"] / data["area_km2"],
        np.nan,
    )
    data["log_pop_density_raw"] = np.log1p(data["pop_density_raw"].clip(lower=0))

    supervised = data.loc[data["training_eligible"]].copy().reset_index(drop=True)
    repeats = supervised.groupby("unit_key")["unit_key"].transform("size")
    supervised["sample_weight"] = 1.0 / repeats.astype(float)
    supervised["sample_weight"] /= supervised["sample_weight"].mean()

    def usable(columns: list[str]) -> tuple[list[str], dict[str, str]]:
        kept: list[str] = []
        dropped: dict[str, str] = {}
        for col in columns:
            values = pd.to_numeric(supervised[col], errors="coerce").replace(
                [np.inf, -np.inf], np.nan
            )
            if values.notna().sum() == 0:
                dropped[col] = "all_missing"
            elif values.nunique(dropna=True) <= 1:
                dropped[col] = "constant"
            else:
                supervised[col] = values
                kept.append(col)
        return kept, dropped

    main_features, dropped_main = usable(main_features)
    aggregate_features, dropped_aggregate = usable(aggregate_features)
    supervised["unit_type_code"] = (
        supervised["unit_type"] == "township"
    ).astype("int8")
    aggregate_features = aggregate_features + ["area_km2", "unit_type_code"]

    audit = {
        "county_matrix_rows": int(len(county_raw)),
        "township_matrix_rows": int(len(township_raw)),
        "v5_panel_rows": int(len(panel)),
        "supervised_rows": int(len(supervised)),
        "supervised_county_rows": int((supervised["unit_type"] == "county").sum()),
        "supervised_township_rows": int((supervised["unit_type"] == "township").sum()),
        "township_rows_without_population": int(
            ((data["unit_type"] == "township") & ~data["target_available"]).sum()
        ),
        "invalid_area_rows": int(data["invalid_area"].sum()),
        "negative_population_rows": int(
            (data["population_person"] < 0).fillna(False).sum()
        ),
        "main_feature_count": len(main_features),
        "aggregate_diagnostic_feature_count": len(aggregate_features),
        "dropped_main_features": dropped_main,
        "dropped_aggregate_features": dropped_aggregate,
        "forbidden_feature_prefixes": list(FORBIDDEN_FEATURE_PREFIXES),
        "county_target_source": str(COUNTY_PANEL_V5),
    }
    return supervised, main_features, aggregate_features, audit


def choose_holdout_groups(data: pd.DataFrame) -> pd.DataFrame:
    towns = data[data["unit_type"] == "township"].copy()
    county_codes = set(
        data.loc[data["unit_type"] == "county", "county_code"].dropna()
    )
    towns = towns[towns["county_code"].isin(county_codes)]
    group_table = (
        towns.groupby(["county_group", "province_group"], as_index=False)
        .agg(
            township_rows=("unit_key", "size"),
            township_units=("unit_key", "nunique"),
        )
    )
    if group_table.empty:
        raise ValueError("No township groups match fixed-2020 county codes.")
    rng = np.random.default_rng(RANDOM_STATE)
    selected: list[pd.DataFrame] = []
    for _, rows in group_table.groupby("province_group", dropna=False):
        n_groups = len(rows)
        n_test = int(round(n_groups * HOLDOUT_FRACTION))
        if n_groups >= 7:
            n_test = max(1, n_test)
        n_test = min(n_test, max(0, n_groups - 1))
        if n_test:
            chosen = rng.choice(rows.index.to_numpy(), size=n_test, replace=False)
            selected.append(rows.loc[chosen])
    holdout = pd.concat(selected, ignore_index=True)
    holdout["holdout_fraction"] = HOLDOUT_FRACTION
    holdout["random_state"] = RANDOM_STATE
    return holdout.sort_values(
        ["province_group", "county_group"]
    ).reset_index(drop=True)


def split_data(
    data: pd.DataFrame, holdout_groups: set[str], strict: bool
) -> tuple[pd.DataFrame, pd.DataFrame]:
    is_test = (
        (data["unit_type"] == "township")
        & data["county_group"].isin(holdout_groups)
    )
    test = data.loc[is_test].copy()
    if strict:
        train = data.loc[~data["county_group"].isin(holdout_groups)].copy()
    else:
        train = data.loc[~is_test].copy()
    leakage = set(
        train.loc[train["unit_type"] == "county", "county_group"]
    ).intersection(holdout_groups)
    if strict and leakage:
        raise ValueError(f"Strict split has county leakage: {sorted(leakage)[:5]}")
    if test.empty:
        raise ValueError("The township test set is empty.")
    return train.reset_index(drop=True), test.reset_index(drop=True)


def make_rf(params: dict[str, Any], n_jobs: int) -> RandomForestRegressor:
    return RandomForestRegressor(
        n_estimators=params["n_estimators"],
        max_depth=params["max_depth"],
        max_features=params["max_features"],
        min_samples_leaf=params["min_samples_leaf"],
        n_jobs=n_jobs,
        random_state=RANDOM_STATE,
    )


def make_xgb(params: dict[str, Any], n_jobs: int) -> XGBRegressor:
    return XGBRegressor(
        objective="reg:squarederror",
        n_estimators=params["n_estimators"],
        max_depth=params["max_depth"],
        learning_rate=params["learning_rate"],
        min_child_weight=params["min_child_weight"],
        subsample=params["subsample"],
        colsample_bytree=params["colsample_bytree"],
        reg_lambda=params.get("reg_lambda", 1.0),
        n_jobs=n_jobs,
        random_state=RANDOM_STATE,
        tree_method="hist",
    )


def make_lgb(params: dict[str, Any], n_jobs: int) -> LGBMRegressor:
    return LGBMRegressor(
        objective="regression",
        n_estimators=params["n_estimators"],
        num_leaves=params["num_leaves"],
        max_depth=params["max_depth"],
        learning_rate=params["learning_rate"],
        min_child_samples=params["min_child_samples"],
        subsample=params["subsample"],
        colsample_bytree=params["colsample_bytree"],
        reg_lambda=params.get("reg_lambda", 1.0),
        n_jobs=n_jobs,
        random_state=RANDOM_STATE,
        verbosity=-1,
    )


RF_GRID = [
    {
        "n_estimators": 260,
        "max_depth": 18,
        "max_features": 0.75,
        "min_samples_leaf": 3,
    },
    {
        "n_estimators": 260,
        "max_depth": None,
        "max_features": 0.65,
        "min_samples_leaf": 6,
    },
]
XGB_GRID = [
    {
        "n_estimators": 650,
        "max_depth": 6,
        "learning_rate": 0.045,
        "min_child_weight": 5,
        "subsample": 0.85,
        "colsample_bytree": 0.85,
        "reg_lambda": 1.5,
    },
    {
        "n_estimators": 850,
        "max_depth": 8,
        "learning_rate": 0.035,
        "min_child_weight": 10,
        "subsample": 0.85,
        "colsample_bytree": 0.8,
        "reg_lambda": 2.0,
    },
]
LGB_GRID = [
    {
        "n_estimators": 750,
        "num_leaves": 63,
        "max_depth": -1,
        "learning_rate": 0.04,
        "min_child_samples": 35,
        "subsample": 0.85,
        "colsample_bytree": 0.85,
        "reg_lambda": 1.0,
    },
    {
        "n_estimators": 900,
        "num_leaves": 31,
        "max_depth": -1,
        "learning_rate": 0.035,
        "min_child_samples": 55,
        "subsample": 0.9,
        "colsample_bytree": 0.8,
        "reg_lambda": 2.0,
    },
]


def fit_imputer(train: pd.DataFrame, features: list[str]) -> SimpleImputer:
    imputer = SimpleImputer(strategy="median", add_indicator=True)
    imputer.fit(train[features])
    return imputer


def cap_target(train: pd.DataFrame) -> tuple[np.ndarray, float]:
    cap = float(train["log_pop_density_raw"].quantile(WINSOR_QUANTILE))
    target = train["log_pop_density_raw"].clip(upper=cap).to_numpy(dtype="float64")
    return target, cap


def tune_model(
    model_name: str,
    factory: Callable[[dict[str, Any], int], Any],
    grid: list[dict[str, Any]],
    train: pd.DataFrame,
    features: list[str],
    n_jobs: int,
    quick: bool,
) -> tuple[dict[str, Any], pd.DataFrame]:
    imputer = fit_imputer(train, features)
    X = imputer.transform(train[features]).astype("float32")
    y, _ = cap_target(train)
    weights = train["sample_weight"].to_numpy(dtype="float64")
    groups = train["county_group"].astype(str).to_numpy()
    unique_groups = np.unique(groups)
    n_splits = min(3 if not quick else 2, len(unique_groups))
    gkf = GroupKFold(n_splits=n_splits)
    candidates = grid[:1] if quick else grid
    rows: list[dict[str, Any]] = []
    best_score = -np.inf
    best_params = candidates[0]
    for candidate_id, params in enumerate(candidates, start=1):
        fold_scores: list[float] = []
        for fold, (fit_idx, val_idx) in enumerate(
            gkf.split(X, y, groups=groups), start=1
        ):
            model = factory(params, n_jobs)
            model.fit(
                X[fit_idx],
                y[fit_idx],
                sample_weight=weights[fit_idx],
            )
            prediction = model.predict(X[val_idx])
            score = float(r2_score(y[val_idx], prediction))
            fold_scores.append(score)
            rows.append(
                {
                    "model": model_name,
                    "candidate": candidate_id,
                    "fold": fold,
                    "r2_log_capped": score,
                    "params": json.dumps(params, ensure_ascii=False),
                }
            )
        mean_score = float(np.mean(fold_scores))
        if mean_score > best_score:
            best_score = mean_score
            best_params = params
    log(f"Tuning {model_name}: best grouped-CV R2={best_score:.4f}")
    return best_params, pd.DataFrame(rows)


def model_factories() -> dict[str, Callable[[dict[str, Any], int], Any]]:
    return {
        "RandomForest": make_rf,
        "XGBoost": make_xgb,
        "LightGBM": make_lgb,
    }


def build_stack(
    train: pd.DataFrame,
    features: list[str],
    best_params: dict[str, dict[str, Any]],
    n_jobs: int,
    n_splits: int = 5,
) -> tuple[dict[str, Any], pd.DataFrame]:
    factories = model_factories()
    y_capped, target_cap = cap_target(train)
    y_raw = train["log_pop_density_raw"].to_numpy(dtype="float64")
    weights = train["sample_weight"].to_numpy(dtype="float64")
    groups = train["county_group"].astype(str).to_numpy()
    n_splits = min(n_splits, len(np.unique(groups)))
    splitter = GroupKFold(n_splits=n_splits)
    oof = np.full((len(train), len(factories)), np.nan, dtype="float64")

    log(f"Building {n_splits}-fold grouped OOF predictions")
    for fold, (fit_idx, val_idx) in enumerate(
        splitter.split(train, y_capped, groups=groups), start=1
    ):
        fold_train = train.iloc[fit_idx]
        fold_val = train.iloc[val_idx]
        fold_imputer = fit_imputer(fold_train, features)
        X_fit = fold_imputer.transform(fold_train[features]).astype("float32")
        X_val = fold_imputer.transform(fold_val[features]).astype("float32")
        for model_idx, (model_name, factory) in enumerate(factories.items()):
            model = factory(best_params[model_name], n_jobs)
            model.fit(
                X_fit,
                y_capped[fit_idx],
                sample_weight=weights[fit_idx],
            )
            oof[val_idx, model_idx] = model.predict(X_val)
        log(f"OOF fold {fold}/{n_splits} complete")

    if np.isnan(oof).any():
        raise ValueError("OOF stacking matrix contains missing predictions.")
    meta = LinearRegression()
    meta.fit(oof, y_capped, sample_weight=weights)

    imputer = fit_imputer(train, features)
    X_train = imputer.transform(train[features]).astype("float32")
    models: dict[str, Any] = {}
    for model_name, factory in factories.items():
        model = factory(best_params[model_name], n_jobs)
        model.fit(X_train, y_capped, sample_weight=weights)
        models[model_name] = model

    oof_table = train[
        [
            "unit_key",
            "unit_id",
            "unit_type",
            "county_group",
            "province_name",
            "unit_name",
            "year",
            "population_person",
            "area_km2",
            "pop_density_raw",
            "log_pop_density_raw",
            "sample_weight",
        ]
    ].copy()
    for model_idx, model_name in enumerate(factories):
        oof_table[f"pred_log_{model_name}"] = oof[:, model_idx]
    oof_table["pred_log_Stacking"] = meta.predict(oof)
    oof_table["target_log_capped"] = y_capped
    oof_table["was_winsorized"] = y_raw > target_cap

    transformed_names = list(imputer.get_feature_names_out(features))
    bundle = {
        "features": features,
        "transformed_features": transformed_names,
        "imputer": imputer,
        "models": models,
        "meta_model": meta,
        "model_order": list(factories),
        "target_transform": "log1p(population_person / inhabited_area_km2)",
        "target_cap_log": target_cap,
        "target_cap_density": float(np.expm1(target_cap)),
        "winsor_quantile": WINSOR_QUANTILE,
        "random_state": RANDOM_STATE,
        "training_rows": int(len(train)),
        "training_county_rows": int((train["unit_type"] == "county").sum()),
        "training_township_rows": int((train["unit_type"] == "township").sum()),
        "best_params": best_params,
    }
    return bundle, oof_table


def predict_bundle(bundle: dict[str, Any], data: pd.DataFrame) -> dict[str, np.ndarray]:
    X = bundle["imputer"].transform(data[bundle["features"]]).astype("float32")
    predictions: dict[str, np.ndarray] = {}
    base_matrix: list[np.ndarray] = []
    for model_name in bundle["model_order"]:
        prediction = bundle["models"][model_name].predict(X)
        predictions[model_name] = prediction
        base_matrix.append(prediction)
    stacked = np.column_stack(base_matrix)
    predictions["Stacking"] = bundle["meta_model"].predict(stacked)
    return predictions


def metric_record(
    true_log: np.ndarray,
    pred_log: np.ndarray,
    model_name: str,
    split_name: str,
    subset: str,
) -> dict[str, Any]:
    true_density = np.expm1(true_log)
    pred_density = np.maximum(np.expm1(pred_log), 0.0)
    positive = true_density > 0
    percentage_error = np.abs(
        (pred_density[positive] - true_density[positive]) / true_density[positive]
    )
    return {
        "split": split_name,
        "subset": subset,
        "model": model_name,
        "n": int(len(true_log)),
        "r2_log": float(r2_score(true_log, pred_log)) if len(true_log) > 1 else np.nan,
        "rmse_log": float(np.sqrt(mean_squared_error(true_log, pred_log))),
        "mae_log": float(mean_absolute_error(true_log, pred_log)),
        "r2_density": float(r2_score(true_density, pred_density)) if len(true_log) > 1 else np.nan,
        "rmse_density": float(np.sqrt(mean_squared_error(true_density, pred_density))),
        "mae_density": float(mean_absolute_error(true_density, pred_density)),
        "mape_density_pct": float(percentage_error.mean() * 100) if positive.any() else np.nan,
        "median_ape_density_pct": float(np.median(percentage_error) * 100) if positive.any() else np.nan,
        "bias_density_pct": float(
            (pred_density.mean() - true_density.mean())
            / (true_density.mean() + 1e-12)
            * 100
        ),
    }


def evaluate_predictions(
    data: pd.DataFrame,
    predictions: dict[str, np.ndarray],
    split_name: str,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    true_log = data["log_pop_density_raw"].to_numpy(dtype="float64")
    metrics: list[dict[str, Any]] = []
    detail = data[
        [
            "unit_key",
            "unit_id",
            "unit_type",
            "county_code",
            "county_group",
            "province_name",
            "unit_name",
            "year",
            "population_person",
            "mask_valid_pix",
            "area_km2",
            "pop_density_raw",
            "log_pop_density_raw",
        ]
    ].copy()
    subsets: list[tuple[str, np.ndarray]] = [("all", np.ones(len(data), dtype=bool))]
    for year in sorted(data["year"].unique()):
        subsets.append((f"year_{int(year)}", data["year"].to_numpy() == year))
    for model_name, pred_log in predictions.items():
        detail[f"pred_log_{model_name}"] = pred_log
        detail[f"pred_density_{model_name}"] = np.maximum(np.expm1(pred_log), 0.0)
        for subset_name, mask in subsets:
            if mask.sum() < 2:
                continue
            metrics.append(
                metric_record(
                    true_log[mask],
                    pred_log[mask],
                    model_name,
                    split_name,
                    subset_name,
                )
            )
    return pd.DataFrame(metrics), detail


def feature_importance_table(
    bundle: dict[str, Any], profile: str
) -> pd.DataFrame:
    names = bundle["transformed_features"]
    rows: list[pd.DataFrame] = []
    for model_name, model in bundle["models"].items():
        values = getattr(model, "feature_importances_", None)
        if values is None:
            continue
        importance = pd.DataFrame(
            {
                "profile": profile,
                "model": model_name,
                "feature": names,
                "importance": np.asarray(values, dtype=float),
            }
        )
        total = importance["importance"].sum()
        importance["importance_normalized"] = np.where(
            total > 0, importance["importance"] / total, 0.0
        )
        rows.append(importance)
    return pd.concat(rows, ignore_index=True)


def save_bundle_assets(bundle: dict[str, Any], prefix: str) -> None:
    joblib.dump(bundle, MODEL_DIR / f"{prefix}_complete_bundle.joblib", compress=3)
    joblib.dump(bundle["imputer"], MODEL_DIR / f"{prefix}_imputer.joblib", compress=3)
    joblib.dump(bundle["meta_model"], MODEL_DIR / f"{prefix}_stacking_meta.joblib", compress=3)
    for model_name, model in bundle["models"].items():
        joblib.dump(
            model,
            MODEL_DIR / f"{prefix}_{model_name.lower()}.joblib",
            compress=3,
        )
    metadata = {
        key: value
        for key, value in bundle.items()
        if key not in {"imputer", "models", "meta_model"}
    }
    write_json(MODEL_DIR / f"{prefix}_metadata.json", metadata)


def plot_feature_importance(importance: pd.DataFrame) -> None:
    summary = (
        importance.groupby("feature", as_index=False)["importance_normalized"]
        .mean()
        .nlargest(20, "importance_normalized")
        .sort_values("importance_normalized")
    )
    fig, ax = plt.subplots(figsize=(9, 7))
    ax.barh(summary["feature"], summary["importance_normalized"], color="#2878B5")
    ax.set_xlabel("Mean normalized importance across base models")
    ax.set_title("Top 20 pixel-deployable features")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "feature_importance_top20.png", dpi=220)
    plt.close(fig)


def plot_scatter(detail: pd.DataFrame, split_name: str) -> None:
    true_log = detail["log_pop_density_raw"].to_numpy()
    pred_log = detail["pred_log_Stacking"].to_numpy()
    fig, ax = plt.subplots(figsize=(7.5, 7))
    hb = ax.hexbin(true_log, pred_log, gridsize=55, mincnt=1, cmap="viridis")
    limits = [min(true_log.min(), pred_log.min()), max(true_log.max(), pred_log.max())]
    ax.plot(limits, limits, color="#D95319", linewidth=1.3, linestyle="--")
    ax.set_xlim(limits)
    ax.set_ylim(limits)
    ax.set_xlabel("Observed log1p population density")
    ax.set_ylabel("Predicted log1p population density")
    ax.set_title(f"Stacking: {split_name}")
    fig.colorbar(hb, ax=ax, label="Sample count")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / f"prediction_scatter_{split_name}.png", dpi=220)
    plt.close(fig)


def build_anomaly_inventory(data: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    high = float(data["log_pop_density_raw"].quantile(WINSOR_QUANTILE))
    low = float(data["log_pop_density_raw"].quantile(1.0 - WINSOR_QUANTILE))
    inventory = data[
        [
            "unit_key", "unit_id", "unit_type", "county_code", "county_group",
            "province_name", "unit_name", "year", "population_person",
            "mask_valid_pix", "area_km2", "pop_density_raw", "log_pop_density_raw",
        ]
    ].copy()
    inventory["high_density_flag"] = inventory["log_pop_density_raw"] > high
    inventory["low_density_flag"] = inventory["log_pop_density_raw"] < low
    inventory = inventory[
        inventory["high_density_flag"] | inventory["low_density_flag"]
    ].sort_values("pop_density_raw", ascending=False)
    summary = {
        "winsor_quantile": WINSOR_QUANTILE,
        "global_high_log_threshold": high,
        "global_high_density_threshold": float(np.expm1(high)),
        "global_low_log_threshold": low,
        "global_low_density_threshold": float(np.expm1(low)),
        "high_density_rows": int(inventory["high_density_flag"].sum()),
        "low_density_rows": int(inventory["low_density_flag"].sum()),
        "maximum_density": float(data["pop_density_raw"].max()),
        "minimum_density": float(data["pop_density_raw"].min()),
        "zero_population_rows": int((data["population_person"] == 0).sum()),
        "note": "Training caps high targets; test metrics use uncapped observations.",
    }
    return inventory, summary


def aggregate_profile_diagnostic(
    train: pd.DataFrame,
    test: pd.DataFrame,
    features: list[str],
    params: dict[str, Any],
    n_jobs: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    imputer = fit_imputer(train, features)
    X_train = imputer.transform(train[features]).astype("float32")
    X_test = imputer.transform(test[features]).astype("float32")
    y_train, cap = cap_target(train)
    model = make_lgb(params, n_jobs)
    model.fit(
        X_train,
        y_train,
        sample_weight=train["sample_weight"].to_numpy(dtype="float64"),
    )
    pred = model.predict(X_test)
    metrics, detail = evaluate_predictions(
        test,
        {"LightGBM_all_aggregate_features": pred},
        "strict_spatial_holdout_aggregate_diagnostic",
    )
    joblib.dump(
        {
            "features": features,
            "imputer": imputer,
            "model": model,
            "target_cap_log": cap,
            "deployment_warning": (
                "Contains area, unit type, standard deviation, or valid-pixel count; "
                "not directly deployable to one 100 m pixel."
            ),
        },
        MODEL_DIR / "diagnostic_aggregate_lightgbm.joblib",
        compress=3,
    )
    return metrics, detail


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n-jobs", type=int, default=16)
    parser.add_argument(
        "--phase",
        choices=["evaluation", "production", "all"],
        default="all",
        help="Run evaluation, production refit, or both.",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Use one parameter candidate and three OOF folds for a smoke run.",
    )
    parser.add_argument(
        "--skip-aggregate-diagnostic",
        action="store_true",
        help="Skip the non-deployable aggregate-feature LightGBM comparison.",
    )
    parser.add_argument(
        "--retune",
        action="store_true",
        help="Run parameter search instead of reusing the V7 formal parameters.",
    )
    return parser.parse_args()


def report_markdown(
    audit: dict[str, Any],
    anomaly: dict[str, Any],
    holdout: pd.DataFrame,
    metrics: pd.DataFrame,
    strict_bundle: dict[str, Any],
    production_bundle: dict[str, Any],
) -> str:
    overall = metrics[metrics["subset"] == "all"].copy()
    overall = overall[
        [
            "split", "model", "n", "r2_log", "rmse_log", "mae_log",
            "r2_density", "rmse_density", "median_ape_density_pct",
        ]
    ].round(4)
    lines = [
        "# V7.2 CLCD 比例特征县级+乡镇级 PopSE 风格模型训练报告",
        "",
        f"> 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"> 县级目标：{COUNTY_PANEL_V5.name}（V5 平滑版）",
        "> 当前阶段只训练与评估，不执行100米逐像元预测和人口守恒校准。",
        "",
        "## 1. 关键方法口径",
        "",
        "- 县级与有普查人口的乡镇记录合并训练。县级26年重复记录按同一县总权重为1处理，避免压倒乡镇样本。",
        "- 目标为 log1p(人口 / 居住掩膜有效面积)；100米像元面积按0.01 km²计算。",
        "- 主模型只用以后能映射到100米像元的特征，不使用行政面积、单元类型、分区标准差和有效像元数。",
        "- 九个 CLCD 字段保持原名称，值改为经验证的100米像元类别面积比例；其他 Stage 5 字段保持不变。",
        "- ref_ 和 support_external_mix_ 均未进入训练，避免外部人口产品泄漏。",
        "- 高密度目标仅在训练时按训练集99.5%分位截尾；测试指标针对未截尾真实值。低密度值不删除、不改成0。",
        "- 主评估为严格县级空间留出。另给出PopSE兼容口径，便于近似对照论文。",
        "",
        "## 2. 数据规模",
        "",
        f"- 监督训练记录：{audit['supervised_rows']:,}；县级 {audit['supervised_county_rows']:,}；乡镇级 {audit['supervised_township_rows']:,}。",
        f"- 无人口乡镇特征记录：{audit['township_rows_without_population']:,}，未进入监督训练。",
        f"- 主模型特征：{audit['main_feature_count']}；聚合诊断特征：{audit['aggregate_diagnostic_feature_count']}。",
        f"- 空间留出县组：{len(holdout):,}。",
        "",
        "## 3. 异常值",
        "",
        f"- 全局99.5%密度阈值：{anomaly['global_high_density_threshold']:,.2f} 人/km²。",
        f"- 高密度标记 {anomaly['high_density_rows']:,} 条，低密度标记 {anomaly['low_density_rows']:,} 条。",
        f"- 最大密度：{anomaly['maximum_density']:,.2f} 人/km²；最小密度：{anomaly['minimum_density']:,.4f} 人/km²。",
        "- 极高密度往往由居住掩膜面积过小导致，详见 tables/outlier_inventory.csv。",
        "",
        "## 4. 留出测试结果",
        "",
        overall.to_markdown(index=False),
        "",
        "r2_log 是本阶段直接模型指标；r2_density 对极端值非常敏感。MAPE在接近0的真实密度上会爆炸，因此同时报告中位绝对百分比误差。",
        "",
        "## 5. PopSE论文数字的可比性",
        "",
        "PopSE论文的0.8936是2020年最终100米栅格聚合到留出乡镇后的评估，包含逐像元预测、有人区约束以及县级ratio校准。本报告目前是行政单元聚合特征直接预测密度，尚未经过逐像元预测与校准，因此不能把本阶段R²与0.8936直接判定为同一指标。",
        "",
        "## 6. 模型资产",
        "",
        f"- 严格留出主模型训练行数：{strict_bundle['training_rows']:,}。",
        f"- 全量生产候选模型训练行数：{production_bundle['training_rows']:,}。",
        f"- 生产候选训练目标截尾阈值：{production_bundle['target_cap_density']:,.2f} 人/km²。",
        "- 推荐后续逐像元预测读取 models/production_main_complete_bundle.joblib。",
        "",
        "## 7. 下一步",
        "",
        "将每个年度100米协变量转换为与主模型完全一致的特征顺序，只在居住掩膜=1区域预测，再在乡镇优先、县级残余/县级兜底单元内进行ratio人口守恒校准。",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    args = parse_args()
    validate_inputs()
    data, main_features, aggregate_features, audit = load_supervised_data()
    log(
        f"Eligible rows={len(data):,}; county={(data.unit_type == 'county').sum():,}; "
        f"township={(data.unit_type == 'township').sum():,}; main features={len(main_features)}"
    )

    holdout = choose_holdout_groups(data)
    holdout_groups = set(holdout["county_group"])
    strict_train, test = split_data(data, holdout_groups, strict=True)
    popse_train, popse_test = split_data(data, holdout_groups, strict=False)
    if set(strict_train["county_group"]).intersection(holdout_groups):
        raise AssertionError("Strict spatial split leakage.")
    if set(test["year"].unique()) != {2000, 2010, 2020}:
        raise ValueError("Township test set does not contain all three census years.")
    holdout.to_csv(TABLE_DIR / "holdout_county_groups.csv", index=False, encoding="utf-8-sig")

    anomaly_inventory, anomaly_summary = build_anomaly_inventory(data)
    anomaly_inventory.to_csv(
        TABLE_DIR / "outlier_inventory.csv", index=False, encoding="utf-8-sig"
    )
    write_json(REPORT_DIR / "outlier_summary.json", anomaly_summary)

    grids = {
        "RandomForest": RF_GRID,
        "XGBoost": XGB_GRID,
        "LightGBM": LGB_GRID,
    }
    factories = model_factories()
    best_params_path = OUT / "best_params_checkpoint.json"
    oof_folds = 3 if args.quick else 5
    metrics: pd.DataFrame | None = None
    strict_bundle: dict[str, Any] | None = None

    if args.phase in {"evaluation", "all"}:
        if args.retune:
            best_params: dict[str, dict[str, Any]] = {}
            tuning_rows: list[pd.DataFrame] = []
            for model_name in factories:
                best, rows = tune_model(
                    model_name,
                    factories[model_name],
                    grids[model_name],
                    strict_train,
                    main_features,
                    args.n_jobs,
                    args.quick,
                )
                best_params[model_name] = best
                tuning_rows.append(rows)
            pd.concat(tuning_rows, ignore_index=True).to_csv(
                TABLE_DIR / "grouped_cv_parameter_search.csv",
                index=False,
                encoding="utf-8-sig",
            )
            parameter_source = "V7.2 grouped CV retuning"
        else:
            if not LEGACY_BEST_PARAMS.exists():
                raise FileNotFoundError(LEGACY_BEST_PARAMS)
            best_params = json.loads(LEGACY_BEST_PARAMS.read_text(encoding="utf-8"))
            pd.DataFrame([
                {
                    "model": model_name,
                    "parameter_source": str(LEGACY_BEST_PARAMS),
                    "params": json.dumps(params, ensure_ascii=False),
                }
                for model_name, params in best_params.items()
            ]).to_csv(
                TABLE_DIR / "grouped_cv_parameter_search.csv",
                index=False,
                encoding="utf-8-sig",
            )
            parameter_source = "reused V7 formal parameters"
            log(f"Reusing formal V7 parameters: {LEGACY_BEST_PARAMS}")
        write_json(best_params_path, best_params)

        strict_bundle, strict_oof = build_stack(
            strict_train,
            main_features,
            best_params,
            args.n_jobs,
            n_splits=oof_folds,
        )
        save_bundle_assets(strict_bundle, "evaluation_strict_main")
        strict_oof.to_parquet(
            TABLE_DIR / "strict_training_oof_predictions.parquet", index=False
        )
        strict_predictions = predict_bundle(strict_bundle, test)
        strict_metrics, strict_detail = evaluate_predictions(
            test, strict_predictions, "strict_spatial_holdout"
        )
        strict_detail.to_csv(
            TABLE_DIR / "strict_spatial_holdout_predictions.csv",
            index=False,
            encoding="utf-8-sig",
        )
        plot_scatter(strict_detail, "strict_spatial_holdout")

        popse_bundle, _ = build_stack(
            popse_train,
            main_features,
            best_params,
            args.n_jobs,
            n_splits=oof_folds,
        )
        popse_predictions = predict_bundle(popse_bundle, popse_test)
        popse_metrics, popse_detail = evaluate_predictions(
            popse_test, popse_predictions, "popse_compatible_township_holdout"
        )
        popse_detail.to_csv(
            TABLE_DIR / "popse_compatible_holdout_predictions.csv",
            index=False,
            encoding="utf-8-sig",
        )
        plot_scatter(popse_detail, "popse_compatible_township_holdout")
        del popse_bundle
        gc.collect()

        metric_tables = [strict_metrics, popse_metrics]
        if not args.skip_aggregate_diagnostic:
            aggregate_metrics, aggregate_detail = aggregate_profile_diagnostic(
                strict_train,
                test,
                aggregate_features,
                best_params["LightGBM"],
                args.n_jobs,
            )
            metric_tables.append(aggregate_metrics)
            aggregate_detail.to_csv(
                TABLE_DIR / "aggregate_diagnostic_predictions.csv",
                index=False,
                encoding="utf-8-sig",
            )
        metrics = pd.concat(metric_tables, ignore_index=True)
        metrics.to_csv(
            TABLE_DIR / "model_metrics.csv", index=False, encoding="utf-8-sig"
        )
        importance = feature_importance_table(
            strict_bundle, "strict_evaluation_main"
        )
        importance.to_csv(
            TABLE_DIR / "feature_importance.csv",
            index=False,
            encoding="utf-8-sig",
        )
        plot_feature_importance(importance)
        log("Evaluation phase complete")

    production_bundle: dict[str, Any] | None = None
    if args.phase in {"production", "all"}:
        if best_params_path.exists():
            best_params = json.loads(best_params_path.read_text(encoding="utf-8"))
        elif args.quick:
            best_params = {
                "RandomForest": RF_GRID[0],
                "XGBoost": XGB_GRID[0],
                "LightGBM": LGB_GRID[0],
            }
        else:
            raise FileNotFoundError(
                f"Run --phase evaluation first; missing {best_params_path}"
            )
        if strict_bundle is not None:
            del strict_bundle
            gc.collect()
        log("Training production candidate on all eligible county + township rows")
        production_bundle, production_oof = build_stack(
            data,
            main_features,
            best_params,
            args.n_jobs,
            n_splits=oof_folds,
        )
        save_bundle_assets(production_bundle, "production_main")
        production_oof.to_parquet(
            TABLE_DIR / "production_training_oof_predictions.parquet",
            index=False,
        )
        log("Production phase complete")

    if metrics is None and (TABLE_DIR / "model_metrics.csv").exists():
        metrics = pd.read_csv(TABLE_DIR / "model_metrics.csv")
    config = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "conda_environment": "geopanadas_rasterio_env",
        "quick_mode": args.quick,
        "retuned_parameters": args.retune,
        "parameter_source": (
            "V7.2 grouped CV retuning" if args.retune
            else f"reused from {LEGACY_BEST_PARAMS}"
        ),
        "n_jobs": args.n_jobs,
        "random_state": RANDOM_STATE,
        "holdout_fraction": HOLDOUT_FRACTION,
        "winsor_quantile": WINSOR_QUANTILE,
        "best_params": (
            json.loads(best_params_path.read_text(encoding="utf-8"))
            if best_params_path.exists() else {}
        ),
        "main_features": main_features,
        "aggregate_diagnostic_features": aggregate_features,
        "data_audit": audit,
        "anomaly_summary": anomaly_summary,
    }
    write_json(OUT / "training_config.json", config)
    if (
        metrics is not None
        and production_bundle is not None
        and (MODEL_DIR / "evaluation_strict_main_metadata.json").exists()
    ):
        strict_metadata = json.loads(
            (MODEL_DIR / "evaluation_strict_main_metadata.json").read_text(
                encoding="utf-8"
            )
        )
        report = report_markdown(
            audit,
            anomaly_summary,
            holdout,
            metrics,
            strict_metadata,
            production_bundle,
        )
        (REPORT_DIR / "模型训练评估报告.md").write_text(report, encoding="utf-8")
    log(f"Stage 6 complete: {OUT}")


if __name__ == "__main__":
    main()
