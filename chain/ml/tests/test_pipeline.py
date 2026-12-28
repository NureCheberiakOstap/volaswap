"""Перевірки конвеєра на штучних даних: витік майбутнього, поділ, метрики, імітація."""
import numpy as np
import pandas as pd
import pytest

from dexfee.config import FOLDS, TEST_START
from dexfee.features import FEATURES, TARGET, build_features, clean
from dexfee.metrics import qlike
from dexfee.models import fit_lightgbm, predict_lightgbm
from dexfee.simulate import DELAY, MAX_FEE, MAX_STEP, fee_path, simulate
from dexfee.split import final_split, walk_forward


def make_hours(count=600, seed=1) -> pd.DataFrame:
    random = np.random.default_rng(seed)
    index = pd.date_range("2025-01-01", periods=count, freq="1h", tz="UTC")
    volatility = 0.006 * np.exp(0.5 * np.sin(np.arange(count) / 10) + random.normal(0, 0.2, count))
    close = 2000 * np.exp(np.cumsum(random.normal(0, volatility)))
    volume = 1e6 * volatility
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": volume, "quote_volume": volume,
                         "trades": volume, "taker_quote": volume / 2, "rv": volatility**2, "rv_negative": volatility**2 / 2,
                         "rv_late": volatility**2 / 4, "minutes": 60}, index=index)


def features(hours):
    return build_features(hours, 0.5 * np.log(hours["rv"]), 1)


def test_features_do_not_depend_on_the_future():
    hours = make_hours()
    changed = hours.copy()
    moment = hours.index[400]
    changed.loc[changed.index > moment] *= 7.0
    pd.testing.assert_frame_equal(features(hours).loc[:moment], features(changed).loc[:moment])


def test_folds_and_test_never_overlap():
    index = pd.date_range("2023-01-08", "2026-11-30 23:00", freq="1h", tz="UTC")
    data = pd.DataFrame({TARGET: 0.0}, index=index)
    history, test = final_split(data)
    assert history.index.max() < pd.Timestamp(TEST_START, tz="UTC") <= test.index.min()
    folds = list(walk_forward(history))
    assert len(folds) == len(FOLDS)
    for train, valid in folds:
        # ціль останнього навчального рядка – наступна година, вона теж має бути раніше за перевірку
        assert train.index.max() + pd.Timedelta(hours=1) < valid.index.min()
    assert folds[-1][1].index.max() < test.index.min()


def test_incomplete_hours_are_marked():
    hours = make_hours(50).assign(minutes=60)
    hours.iloc[10, hours.columns.get_loc("minutes")] = 59
    assert list(clean(hours)["complete"]).count(False) == 1


def test_qlike_is_zero_only_for_perfect_forecast_and_punishes_underestimation():
    actual = np.array([-5.0])
    assert qlike(actual, actual) == pytest.approx(0)
    assert qlike(actual, actual - 0.5) > qlike(actual, actual + 0.5) > 0


def test_boosting_is_reproducible():
    hours = make_hours()
    data = features(hours).assign(**{TARGET: lambda table: table["vol_1"].shift(-1)}).dropna()
    first, second = (predict_lightgbm(fit_lightgbm(data, n_estimators=20), data[FEATURES]) for _ in range(2))
    np.testing.assert_array_equal(first, second)


def test_simulated_fee_obeys_contract_rules():
    hours = pd.date_range("2025-01-01", periods=30, freq="1h", tz="UTC")
    minutes = pd.date_range(hours[0], periods=30 * 60, freq="1min")
    market = {"hour": minutes.floor("1h"), "minute": minutes.minute.to_numpy()}
    fee = fee_path(market, pd.Series(np.r_[np.full(15, 1.0), np.full(15, 0.0)], hours), 0.001, 0.4)
    assert 0.001 <= fee.min() and fee.max() <= MAX_FEE
    assert np.abs(np.diff(fee)).max() <= MAX_STEP + 1e-12
    assert set(np.flatnonzero(np.diff(fee)) % 60) == {DELAY - 1}  # змінюється лише після паузи на відхилення


def test_pool_loses_to_arbitrage_without_fees_and_earns_from_traders():
    random = np.random.default_rng(3)
    price = 2000 * np.exp(np.cumsum(random.normal(0, 0.001, 20_000)))
    nothing, volume = np.zeros(20_000), np.full(20_000, 1e-3)
    loss = simulate(price, nothing, nothing, nothing)[0].sum()
    # Теорія LVR: втрата дорівнює σ²/8 за крок.
    assert loss == pytest.approx(-(0.001**2) / 8 * 20_000, rel=0.05)
    assert simulate(price, volume, np.full(20_000, 0.003), nothing)[0].sum() > 0
