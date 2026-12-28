"""Ознаки й цільова змінна. Кожна ознака відома на кінець години t, ціль – година t + 1."""
import numpy as np
import pandas as pd

from .config import DATA_DIR, PAIRS

TARGET = "target"
MIN_VARIANCE = 1e-9
FEATURES = [
    "vol_1", "vol_2", "vol_3", "vol_24", "vol_168", "vol_same_hour", "vol_btc", "vol_15m",
    "return_1", "abs_return_1", "range_1", "downside", "volume", "trades", "taker",
    "hour_sin", "hour_cos", "weekend", "pair",
]

LABELS = {
    "vol_1": "Волатильність останньої години", "vol_2": "Волатильність 2 години тому", "vol_3": "Волатильність 3 години тому",
    "vol_24": "Середня волатильність за добу", "vol_168": "Середня волатильність за тиждень",
    "vol_same_hour": "Волатильність цієї години вчора", "vol_btc": "Волатильність BTC", "vol_15m": "Волатильність останніх 15 хвилин",
    "return_1": "Зміна ціни за годину", "abs_return_1": "Розмір зміни ціни за годину", "range_1": "Розмах цін за годину",
    "downside": "Частка руху вниз", "volume": "Обсяг відносно тижня", "trades": "Кількість угод відносно тижня",
    "taker": "Перевага покупців", "hour_sin": "Година доби (sin)", "hour_cos": "Година доби (cos)", "weekend": "Вихідний день", "pair": "Пара",
}


def load_hours(pair: str) -> pd.DataFrame:
    """Погодинний ряд пари з очищеними пропусками."""
    return clean(pd.read_parquet(DATA_DIR / f"{pair}_1h.parquet"))


def clean(hours: pd.DataFrame) -> pd.DataFrame:
    """Неповні години позначає complete = False, а порожні заповнює попередніми значеннями."""
    hours = hours.asfreq("1h")
    hours["complete"] = hours["minutes"].eq(60)
    empty = ~(hours["rv"] > 0)
    hours.loc[empty, ["open", "high", "low", "close", "volume", "quote_volume", "trades",
                      "taker_quote", "rv", "rv_negative", "rv_late"]] = np.nan
    return hours.ffill()


def build_features(hours: pd.DataFrame, btc_volatility: pd.Series, pair: int) -> pd.DataFrame:
    """log_vol – логарифм реалізованої волатильності, стандартного відхилення за годину."""
    log_vol = 0.5 * np.log(hours["rv"])
    returns = np.log(hours["close"] / hours["open"])
    week = lambda series: series.rolling(168).mean()
    data = pd.DataFrame(index=hours.index)
    data["vol_1"] = log_vol
    data["vol_2"] = log_vol.shift(1)
    data["vol_3"] = log_vol.shift(2)
    data["vol_24"] = log_vol.rolling(24).mean()
    data["vol_168"] = week(log_vol)
    data["vol_same_hour"] = log_vol.shift(23)  # та сама година доби, що й у цілі, але вчора
    data["vol_btc"] = btc_volatility.reindex(hours.index)
    # Остання чверть години в перерахунку на годину; межа знизу – для чвертей без руху ціни.
    data["vol_15m"] = 0.5 * np.log((4 * hours["rv_late"]).clip(lower=MIN_VARIANCE))
    data["return_1"] = returns
    data["abs_return_1"] = returns.abs()
    data["range_1"] = np.log(hours["high"] / hours["low"])
    data["downside"] = hours["rv_negative"] / hours["rv"]
    data["volume"] = np.log(hours["quote_volume"] / week(hours["quote_volume"]))
    data["trades"] = np.log(hours["trades"] / week(hours["trades"]))
    data["taker"] = hours["taker_quote"] / hours["quote_volume"] - 0.5
    next_hour = hours.index + pd.Timedelta(hours=1)
    data["hour_sin"] = np.sin(2 * np.pi * next_hour.hour / 24)
    data["hour_cos"] = np.cos(2 * np.pi * next_hour.hour / 24)
    data["weekend"] = (next_hour.day_of_week >= 5).astype(float)
    data["pair"] = float(pair)
    return data


def build_dataset(pairs: list[str] = PAIRS) -> pd.DataFrame:
    """Таблиця всіх пар з індексом (час години t, пара). Години без повної цілі вилучено."""
    btc = 0.5 * np.log(load_hours("BTCUSDT")["rv"])
    parts = []
    for name in pairs:
        hours = load_hours(name)
        data = build_features(hours, btc, PAIRS.index(name))
        data[TARGET] = data["vol_1"].shift(-1)
        data["complete"] = hours["complete"].shift(-1, fill_value=False) & hours["complete"]
        data["symbol"] = name
        parts.append(data)
    dataset = pd.concat(parts).dropna()
    return dataset[dataset["complete"]].drop(columns="complete").sort_index(kind="stable")
