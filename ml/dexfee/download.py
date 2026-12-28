"""Завантажує хвилинні свічки Binance Public Data і зводить їх до погодинних рядків.

    python -m dexfee.download

Кожен архів звіряється з контрольною сумою SHA-256, яку публікує біржа.
"""
import argparse
import hashlib
import io
import os
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from .config import DATA_DIR, FIRST_MONTH, LAST_MONTH, PAIRS

BASE_URL = os.environ.get("BINANCE_DATA_URL", "https://data.binance.vision")
COLUMNS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
           "quote_volume", "trades", "taker_volume", "taker_quote", "ignore"]


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def download(pair: str, month: str) -> bytes:
    """Повертає архів місяця; повторний запуск бере його з диска."""
    name = f"{pair}-1m-{month}.zip"
    path = DATA_DIR / "raw" / name
    if path.exists():
        return path.read_bytes()
    url = f"{BASE_URL}/data/spot/monthly/klines/{pair}/1m/{name}"
    content = fetch(url)
    expected = fetch(url + ".CHECKSUM").split()[0].decode()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"{name}: контрольна сума не збігається")
    path.write_bytes(content)
    return content


def read_minutes(archive: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        frame = pd.read_csv(bundle.open(bundle.namelist()[0]), header=None, names=COLUMNS,
                            low_memory=False)
    frame = frame[pd.to_numeric(frame["open_time"], errors="coerce").notna()].astype(float)
    # Із 2025 року біржа записує час у мікросекундах, раніше були мілісекунди.
    unit = np.where(frame["open_time"] > 1e14, 1_000, 1)
    frame["time"] = pd.to_datetime((frame["open_time"] // unit).astype("int64"), unit="ms", utc=True)
    return frame.drop(columns=["open_time", "close_time", "ignore"]).set_index("time")


def to_hours(minutes: pd.DataFrame) -> pd.DataFrame:
    """Погодинна свічка та реалізована дисперсія: сума квадратів хвилинних дохідностей."""
    minutes = minutes[~minutes.index.duplicated()].sort_index()
    returns = np.log(minutes["close"] / minutes["open"])
    hours = minutes.resample("1h").agg({
        "open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
        "quote_volume": "sum", "trades": "sum", "taker_quote": "sum"})
    hours["rv"] = (returns**2).resample("1h").sum()
    hours["rv_negative"] = (returns.clip(upper=0) ** 2).resample("1h").sum()
    late = returns.where(returns.index.minute >= 45)
    hours["rv_late"] = (late**2).resample("1h").sum()  # остання чверть години
    hours["minutes"] = returns.resample("1h").count()
    return hours


def main(first: str = FIRST_MONTH, last: str = LAST_MONTH) -> None:
    (DATA_DIR / "raw").mkdir(parents=True, exist_ok=True)
    months = pd.period_range(first, last, freq="M").astype(str)
    jobs = [(pair, month) for pair in PAIRS for month in months]
    with ThreadPoolExecutor(8) as pool:
        archives = list(pool.map(lambda job: download(*job), jobs))
    for pair in PAIRS:
        parts = [read_minutes(archive) for (name, _), archive in zip(jobs, archives) if name == pair]
        minutes = pd.concat(parts)
        hours = to_hours(minutes)
        hours.to_parquet(DATA_DIR / f"{pair}_1h.parquet")
        minutes[["open", "close"]].astype("float32").to_parquet(DATA_DIR / f"{pair}_1m.parquet")
        print(f"{pair}: {len(minutes):,} хвилин, {len(hours):,} годин, "
              f"{hours.index[0]:%Y-%m-%d} – {hours.index[-1]:%Y-%m-%d}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", default=FIRST_MONTH, help="перший місяць, YYYY-MM")
    parser.add_argument("--last", default=LAST_MONTH, help="останній місяць")
    options = parser.parse_args()
    main(options.first, options.last)
