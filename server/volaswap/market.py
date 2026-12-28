"""Джерела ринкових даних. Кожне повертає погодинні рядки до потрібної години включно."""
import json
import time
import urllib.request

import numpy as np
import pandas as pd

from dexfee.config import DATA_DIR
from dexfee.download import to_hours

HISTORY_HOURS = 8 * 24  # 168 годин для тижневих ознак і запас
API_LIMIT = 1000


class DataUnavailable(Exception):
    """Даних бракує або вони неповні: прогноз за ними робити не можна."""


def check(hours: pd.DataFrame, last_hour: pd.Timestamp, now: str = "") -> pd.DataFrame:
    if hours.empty or hours.index[-1] != last_hour:
        raise DataUnavailable(f"немає години {last_hour:%d.%m %H:%M}")
    if hours["minutes"].iloc[-1] != 60 or not hours["rv"].iloc[-1] > 0:
        raise DataUnavailable(f"година {last_hour:%d.%m %H:%M} неповна")
    if len(hours) < 169:
        raise DataUnavailable("історія коротша за тиждень")
    return hours


class ReplayMarket:
    """Історичні дані замість живих: година контракту відповідає зсунутій годині набору."""
    name = "replay"

    def __init__(self, replay_from: str, chain_start: int):
        self.shift = pd.Timestamp(replay_from, tz="UTC") - pd.Timestamp(chain_start // 3600 * 3600, unit="s", tz="UTC")
        self.tables = {}

    def data_hour(self, period_start: int) -> pd.Timestamp:
        """Остання завершена година перед годиною прогнозу."""
        return pd.Timestamp(period_start, unit="s", tz="UTC") + self.shift - pd.Timedelta(hours=1)

    def hours(self, pair: str, last_hour: pd.Timestamp) -> pd.DataFrame:
        if pair not in self.tables:
            self.tables[pair] = pd.read_parquet(DATA_DIR / f"{pair}_1h.parquet")
        table = self.tables[pair]
        return check(table.loc[last_hour - pd.Timedelta(hours=HISTORY_HOURS):last_hour], last_hour)


class BinanceMarket:
    """Хвилинні свічки відкритого API Binance."""
    name = "binance"

    def __init__(self, base_url: str = "https://data-api.binance.vision"):
        self.base_url = base_url

    def data_hour(self, period_start: int) -> pd.Timestamp:
        return pd.Timestamp(period_start, unit="s", tz="UTC") - pd.Timedelta(hours=1)

    def _page(self, pair: str, start: int) -> list:
        url = f"{self.base_url}/api/v3/klines?symbol={pair}&interval=1m&startTime={start}&limit={API_LIMIT}"
        with urllib.request.urlopen(url, timeout=20) as response:
            return json.load(response)

    def hours(self, pair: str, last_hour: pd.Timestamp) -> pd.DataFrame:
        start = int((last_hour - pd.Timedelta(hours=HISTORY_HOURS)).timestamp() * 1000)
        end = int((last_hour + pd.Timedelta(hours=1)).timestamp() * 1000)
        rows = []
        while start < end:
            page = [row for row in self._page(pair, start) if row[0] < end]
            if not page:
                break
            rows += page
            start = page[-1][0] + 60_000
            time.sleep(0.05)
        frame = pd.DataFrame([row[:11] for row in rows], columns=[
            "time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "trades", "taker_volume", "taker_quote"])
        if frame.empty:
            raise DataUnavailable("біржа не повернула даних")
        frame.index = pd.to_datetime(frame.pop("time"), unit="ms", utc=True)
        return check(to_hours(frame.astype(float)), last_hour)


def create(source: str, replay_from: str, chain_start: int):
    return ReplayMarket(replay_from, chain_start) if source == "replay" else BinanceMarket()
