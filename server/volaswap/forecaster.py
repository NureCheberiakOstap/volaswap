"""Прогноз моделі разом із поясненням і звітом для сховища."""
import hashlib
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from dexfee.config import PAIRS
from dexfee.features import FEATURES, LABELS, build_features, clean
from dexfee.models import to_log_volatility

MAX_PPM = 1_000_000
TOP_FACTORS = 5


class Forecaster:
    def __init__(self, folder: Path):
        self.meta = json.loads((folder / "meta.json").read_text())
        self.features_used = self.meta["features"]
        if not set(self.features_used) <= set(FEATURES):
            raise ValueError("Модель потребує ознак, яких конвеєр не обчислює")
        artifact = folder / "model.txt"
        self.version = self.meta["version"]
        self.artifact_hash = "0x" + hashlib.sha256(artifact.read_bytes()).hexdigest()
        self.booster = lgb.Booster(model_file=artifact)

    def features(self, market, pair: str, hour: pd.Timestamp) -> pd.DataFrame:
        hours = clean(market.hours(pair, hour))
        btc = hours if pair == "BTCUSDT" else clean(market.hours("BTCUSDT", hour))
        row = build_features(hours, 0.5 * np.log(btc["rv"]), PAIRS.index(pair)).iloc[[-1]][self.features_used]
        if not np.isfinite(row.to_numpy()).all():
            raise ValueError("Серед ознак є нечислові значення")
        return row

    def predict(self, row: pd.DataFrame) -> dict:
        center = float(to_log_volatility(self.booster.predict(row))[0])
        low, high = (center + shift for shift in self.meta["interval"])
        # Внески TreeSHAP складаються в логарифм дисперсії. exp(внесок / 2) – у скільки разів ознака змінила волатильність.
        contributions = self.booster.predict(row, pred_contrib=True)[0][:-1]
        order = np.argsort(-np.abs(contributions))[:TOP_FACTORS]
        return {
            "volatility": float(np.exp(center)), "low": float(np.exp(low)), "high": float(np.exp(high)),
            "ppm": int(np.clip(round(np.exp(center) * 1e6), 1, MAX_PPM)),
            "factors": [{"feature": row.columns[i], "label": LABELS[row.columns[i]], "value": float(row.iloc[0, i]),
                         "effect": float(np.exp(contributions[i] / 2) - 1)} for i in order],
        }

    def unusual(self, row: pd.DataFrame) -> list[str]:
        """Ознаки за межами 99,8 % навчальних значень: там модель може помилятися сильніше."""
        ranges = self.meta["ranges"]
        return [LABELS[name] for name in self.features_used if not ranges[name][0] <= row.iloc[0][name] <= ranges[name][1]]

    def report(self, market, pair: str, period_start: int, model_id: int) -> dict:
        """Усе, що потрібно для повторення прогнозу: модель, година даних і точні значення ознак."""
        hour = market.data_hour(period_start)
        row = self.features(market, pair, hour)
        return {
            "periodStart": period_start, "pair": pair, "source": market.name, "dataHour": hour.isoformat(),
            "model": {"id": model_id, "version": self.version, "sha256": self.artifact_hash},
            "forecast": self.predict(row), "unusual": self.unusual(row), "inputs": {name: float(row.iloc[0][name]) for name in self.features_used},
        }
