"""Скільки триває кожен етап від даних до нової комісії: python experiments/stages.py

Потрібні локальний вузол, розгорнуті контракти, зареєстрована модель та історичні дані. Етапи виконуються
тим самим кодом, що й у сервісі-оракулі. Пауза на відхилення (120 с) перемотується й додається в аналізі.
"""
import csv
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "ml")]
from web3 import Web3  # noqa: E402

from volaswap import settings  # noqa: E402
from volaswap.chain import Chain  # noqa: E402
from volaswap.forecaster import Forecaster  # noqa: E402
from volaswap.market import ReplayMarket  # noqa: E402
from volaswap.store import Store  # noqa: E402

REPEATS = 30


def main() -> None:
    chain = Chain(settings.RPC_URL, settings.DEPLOYMENT, settings.oracle_key())
    store = Store(Path(tempfile.mkdtemp()) / "stages.db")
    forecaster = Forecaster(settings.MODEL_ROOT / settings.MODEL_VERSION)
    controller, rows = chain.controller.functions, []
    model_id = controller.activeModel().call()
    market = ReplayMarket("2026-10-10T12:00", chain.now())
    request = lambda method, *params: chain.web3.provider.make_request(method, list(params))
    for repeat in range(REPEATS + 1):
        period = chain.now() // 3600 * 3600 + 3600
        request("evm_setNextBlockTimestamp", period)
        request("evm_mine")
        hour, times, start = market.data_hour(period), {}, time.perf_counter()

        def lap(name):
            nonlocal start
            times[name] = (time.perf_counter() - start) * 1000
            start = time.perf_counter()

        row = forecaster.features(market, "ETHUSDT", hour)
        lap("features")
        forecaster.booster.predict(row)
        lap("model")
        forecast = forecaster.predict(row)  # містить прогноз ще раз разом із поясненням TreeSHAP
        lap("explanation")
        digest = store.put_report({"periodStart": period, "forecast": forecast, "inputs": row.iloc[0].to_dict()})
        lap("report")
        chain.send(controller.submitForecast(period, forecast["ppm"], model_id, Web3.to_bytes(hexstr=digest)))
        lap("submit")
        request("evm_setNextBlockTimestamp", period + 125)
        request("evm_mine")
        start = time.perf_counter()
        chain.send(controller.applyForecast(controller.forecastCount().call() - 1))
        lap("apply")
        if repeat:  # перший прохід читає файли з диска
            rows.append({"repeat": repeat - 1, **{name: round(value, 3) for name, value in times.items()}})
    with (ROOT / "experiments/results/stages.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({name: round(sorted(row[name] for row in rows)[REPEATS // 2], 2) for name in rows[0]}))


if __name__ == "__main__":
    main()
