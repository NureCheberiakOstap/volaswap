"""Градієнтний бустинг LightGBM.

Модель навчається на втраті QLIKE, бо та збігається з гамма-регресією:
втрата гамма-регресії y·exp(-s) + s за y = дисперсія і s = log(прогноз дисперсії) і є QLIKE
з точністю до сталої.
"""
import lightgbm as lgb
import numpy as np
import pandas as pd

from .config import SEED
from .features import FEATURES, TARGET

VARIANCE_SCALE = 1e4  # погодинна дисперсія близько 1e-5, множник прибирає надто малі числа
THREADS = 4

LIGHTGBM_DEFAULTS = {
    "objective": "gamma", "n_estimators": 400, "learning_rate": 0.03, "num_leaves": 31,
    "min_child_samples": 100, "subsample": 0.8, "subsample_freq": 1, "colsample_bytree": 0.8,
    "random_state": SEED, "deterministic": True, "force_row_wise": True, "n_jobs": THREADS, "verbose": -1,
}


def to_variance(log_volatility):
    return np.exp(2 * log_volatility) * VARIANCE_SCALE


def to_log_volatility(variance):
    return 0.5 * np.log(np.asarray(variance) / VARIANCE_SCALE)


def fit_lightgbm(train: pd.DataFrame, features: list[str] = FEATURES, **params) -> lgb.LGBMRegressor:
    model = lgb.LGBMRegressor(**{**LIGHTGBM_DEFAULTS, **params})
    return model.fit(train[features], to_variance(train[TARGET]))


def predict_lightgbm(model, data: pd.DataFrame, **kwargs) -> np.ndarray:
    return to_log_volatility(model.predict(data[model.feature_name_], **kwargs))
