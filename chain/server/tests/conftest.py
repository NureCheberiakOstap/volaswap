"""Заміна мережі, біржі та моделі: тести не потребують ні вузла, ні завантажених даних."""
import json
from types import SimpleNamespace

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest

from dexfee.config import PAIRS
from dexfee.features import FEATURES, build_features, clean
from dexfee.models import to_variance
from volaswap.forecaster import Forecaster
from volaswap.chain import Reverted
from volaswap.market import HISTORY_HOURS, check
from volaswap.oracle import HOUR, Oracle
from volaswap.store import Store

START = 1_767_225_600  # початок години
VETO = 120


def make_hours(count: int, end: pd.Timestamp, seed: int = 0) -> pd.DataFrame:
    random = np.random.default_rng(seed)
    index = pd.date_range(end=end, periods=count, freq="1h")
    volatility = 0.006 * np.exp(0.4 * np.sin(np.arange(count) / 9) + random.normal(0, 0.2, count))
    returns = random.normal(0, volatility)
    close = 2000 * np.exp(np.cumsum(returns))
    volume = 1e6 * volatility / 0.006
    return pd.DataFrame({
        "open": close * np.exp(-returns), "high": close * 1.004, "low": close * 0.996, "close": close, "volume": volume / close,
        "quote_volume": volume, "trades": volume / 100, "taker_quote": volume * 0.51, "rv": volatility**2,
        "rv_negative": volatility**2 * 0.5, "rv_late": volatility**2 / 4, "minutes": 60}, index=index)


class FakeMarket:
    name = "test"

    def __init__(self):
        self.failures, self.incomplete = 0, False

    def data_hour(self, period_start: int) -> pd.Timestamp:
        return pd.Timestamp(period_start - HOUR, unit="s", tz="UTC")

    def hours(self, pair, last_hour):
        if self.failures:
            self.failures -= 1
            raise ConnectionError("біржа недоступна")
        hours = make_hours(HISTORY_HOURS, last_hour, PAIRS.index(pair))
        if self.incomplete:
            hours.iloc[-1, hours.columns.get_loc("minutes")] = 41
        return check(hours, last_hour)


class FakeController:
    """Повторює правила FeeController, важливі для оракула."""

    def __init__(self, artifact_hash: str):
        self.time, self.items, self.is_paused, self.fee = START + 5, [], False, 3000
        self.artifact_hash = artifact_hash
        self.functions = self

    def _result(self, value):
        return SimpleNamespace(call=lambda: value)

    def VETO_DELAY(self): return self._result(VETO)
    def paused(self): return self._result(self.is_paused)
    def activeModel(self): return self._result(1)
    def currentFee(self): return self._result(self.fee)
    def forecastFor(self, period):
        return self._result(next((i + 1 for i, item in enumerate(self.items) if item["periodStart"] == period), 0))
    def submitForecast(self, *args): return ("submit", *args)
    def applyForecast(self, index): return ("apply", index)


class FakeChain:
    def __init__(self, artifact_hash):
        self.controller = FakeController(artifact_hash)
        self.account = SimpleNamespace(address="0xOracle")
        self.transactions, self.network_failures, self.lose_confirmation = [], 0, False
        self.web3 = SimpleNamespace(eth=SimpleNamespace(get_transaction=lambda tx: {}))
        self.identity = "31337:0xController"
        self.deployment = {
            "network": "localhost", "chainId": 31337, "block": 0, "roles": {"oracle": "0xOracle"},
            "contracts": {"controller": {"address": "0xController", "abi": []}}}

    def now(self):
        if self.network_failures:
            self.network_failures -= 1
            raise ConnectionError("вузол недоступний")
        return self.controller.time

    def model(self, model_id):
        return {"id": model_id, "version": "test", "artifactHash": self.controller.artifact_hash, "cardHash": "0x"}

    def forecasts(self, offset, limit):
        result = []
        for i, item in list(enumerate(self.controller.items))[offset:offset + limit]:
            expired = item["status"] == "Pending" and self.controller.time >= item["periodStart"] + HOUR
            result.append({**item, "id": i, "status": "Expired" if expired else item["status"]})
        return result

    def receipt(self, tx):
        return {"status": 1} if tx in self.transactions else None

    def send(self, call, on_hash=lambda tx: None):
        kind, *args = call
        items = self.controller.items
        if kind == "submit":
            period, ppm, model_id, digest = args
            if any(item["periodStart"] == period for item in items):
                raise Reverted("AlreadySubmitted")
            items.append({"periodStart": period, "submittedAt": self.controller.time, "volatility": ppm, "fee": 0,
                          "modelId": model_id, "status": "Pending", "inputHash": "0x" + bytes(digest).hex()})
        else:
            if self.forecasts(args[0], 1)[0]["status"] != "Pending":
                raise Reverted("WrongStatus")
            items[args[0]]["status"] = "Applied"
            self.controller.fee += 1000
        tx = f"0x{len(self.transactions):064x}"
        on_hash(tx)
        self.transactions.append(tx)
        if self.lose_confirmation:
            self.lose_confirmation = False
            raise ConnectionError("зв'язок зник після відправки")
        return {"gasUsed": 100_000, "status": 1}


@pytest.fixture(scope="session")
def model_folder(tmp_path_factory):
    folder = tmp_path_factory.mktemp("model")
    hours = clean(make_hours(1000, pd.Timestamp("2025-06-01", tz="UTC")))
    log_volatility = 0.5 * np.log(hours["rv"])
    rows = build_features(hours, log_volatility, 1).assign(target=log_volatility.shift(-1)).dropna()
    model = lgb.LGBMRegressor(objective="gamma", n_estimators=30, verbose=-1, n_jobs=1).fit(rows[FEATURES], to_variance(rows["target"]))
    model.booster_.save_model(folder / "model.txt")
    (folder / "meta.json").write_text(json.dumps({"version": "test", "features": FEATURES, "interval": [-0.3, 0.3],
                                                   "ranges": {name: [float(rows[name].min()), float(rows[name].max())] for name in FEATURES}}))
    return folder


@pytest.fixture
def forecaster(model_folder):
    return Forecaster(model_folder)


@pytest.fixture
def world(forecaster):
    """Оракул разом із замінами мережі та біржі."""
    chain, store, market, pauses = FakeChain(forecaster.artifact_hash), Store(":memory:"), FakeMarket(), []
    oracle = Oracle(chain, store, forecaster, market, "ETHUSDT", pauses.append)
    return SimpleNamespace(oracle=oracle, chain=chain, controller=chain.controller, store=store, market=market, pauses=pauses, forecaster=forecaster)
