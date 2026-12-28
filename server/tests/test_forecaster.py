import numpy as np
import pandas as pd
import pytest

from conftest import START, FakeMarket, make_hours
from volaswap.market import BinanceMarket, DataUnavailable, ReplayMarket


def test_report_is_reproducible(forecaster):
    first, second = (forecaster.report(FakeMarket(), "ETHUSDT", START, 1) for _ in range(2))
    assert first == second


def test_interval_surrounds_forecast(forecaster):
    forecast = forecaster.report(FakeMarket(), "ETHUSDT", START, 1)["forecast"]
    assert forecast["low"] < forecast["volatility"] < forecast["high"]
    assert forecast["ppm"] == round(forecast["volatility"] * 1e6)


def test_factors_are_sorted_by_influence(forecaster):
    factors = forecaster.report(FakeMarket(), "ETHUSDT", START, 1)["forecast"]["factors"]
    sizes = [abs(np.log1p(factor["effect"])) for factor in factors]
    assert len(factors) == 5
    assert sizes == sorted(sizes, reverse=True)


def test_unusual_inputs_are_named(forecaster):
    row = forecaster.features(FakeMarket(), "ETHUSDT", FakeMarket().data_hour(START))
    row["return_1"] = 0.5
    assert "Зміна ціни за годину" in forecaster.unusual(row)


def test_replay_uses_only_hours_before_the_forecast_period():
    market = ReplayMarket("2026-10-10T12:00", START + 100)
    assert market.data_hour(START) == pd.Timestamp("2026-10-10T11:00", tz="UTC")
    assert market.data_hour(START + 7200) == pd.Timestamp("2026-10-10T13:00", tz="UTC")


def test_binance_pages_are_joined_and_checked(monkeypatch):
    last_hour = pd.Timestamp("2026-10-10T11:00", tz="UTC")
    end = int((last_hour + pd.Timedelta(hours=1)).timestamp() * 1000)

    def page(_, pair, start):
        times = range(start, min(start + 1000 * 60_000, end + 600_000), 60_000)
        return [[t, "100", "101", "99", str(100 + 0.1 * (t // 60_000 % 2)), "1", t + 59_999, "100", 5, "0.5", "50", "0"] for t in times]

    monkeypatch.setattr(BinanceMarket, "_page", page)
    monkeypatch.setattr("volaswap.market.time.sleep", lambda _: None)
    hours = BinanceMarket().hours("ETHUSDT", last_hour)
    assert hours.index[-1] == last_hour
    assert (hours["minutes"] == 60).all()


def test_binance_gap_is_reported(monkeypatch):
    monkeypatch.setattr(BinanceMarket, "_page", lambda *_: [])
    with pytest.raises(DataUnavailable):
        BinanceMarket().hours("ETHUSDT", pd.Timestamp("2026-10-10T11:00", tz="UTC"))
