"""Навчання та оцінювання всіх моделей: python -m dexfee.train [версія]

Результат: results/*.csv, results/predictions.parquet і models/<версія>/ з файлом моделі,
карткою та параметрами, потрібними сервісу-оракулу.
"""
import hashlib
import json
import sys
import time
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd
import torch

from .baselines import garch_forecast, har_forecast, last_value, level_shift
from .config import FOLDS, MODEL_DIR, PAIRS, RESULTS_DIR, TEST_START
from .features import TARGET, build_dataset, load_hours
from .metrics import evaluate
from .models import THREADS, fit_lightgbm, predict_lightgbm
from .network import Gru, GruConfig, HourTables, snapshot
from .split import final_split, walk_forward

MODELS = ["last", "garch", "har", "lightgbm", "gru"]
INTERVAL = (0.1, 0.9)  # межі 80-відсоткового інтервалу
CURVE_POINTS = 25


def read_params(model: str) -> dict:
    return json.loads((RESULTS_DIR / f"params_{model}.json").read_text())


def garch_all_pairs(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    forecast = pd.Series(index=range(len(test)), dtype=float)
    for pair in PAIRS:
        hours = load_hours(pair)
        returns = np.log(hours["close"] / hours["close"].shift()).dropna()
        values, _ = garch_forecast(returns, train.index.max())
        mask, known = (test["symbol"] == pair).to_numpy(), train[train["symbol"] == pair]
        # GARCH описує погодинну дохідність, а ціль рахується з хвилинної, тому рівні вирівнюються за навчальними даними.
        shift = level_shift(known[TARGET], values.reindex(known.index))
        forecast[mask] = values.reindex(test.index[mask]).to_numpy() + shift
    return forecast.to_numpy()


def fit_all(train: pd.DataFrame, test: pd.DataFrame, tables: HourTables, curves: bool = False):
    """Навчає кожну модель на train і повертає прогнози для test, час навчання та самі моделі."""
    predictions, seconds, fitted = {}, {}, {}

    def run(name, action):
        started = time.perf_counter()
        predictions[name] = action()
        seconds[name] = time.perf_counter() - started

    def boosting():
        fitted["lightgbm"] = fit_lightgbm(train, **read_params("lightgbm"))
        return predict_lightgbm(fitted["lightgbm"], test)

    def network():
        fitted["gru"] = Gru(GruConfig(**read_params("gru")), tables).fit(train, test if curves else None)
        return fitted["gru"].predict(test)

    run("last", lambda: last_value(train, test))
    run("garch", lambda: garch_all_pairs(train, test))
    run("har", lambda: har_forecast(train, test))
    run("lightgbm", boosting)
    run("gru", network)
    return predictions, seconds, fitted


def boosting_curve(model, train: pd.DataFrame, valid: pd.DataFrame) -> pd.DataFrame:
    trees = np.unique(np.linspace(5, model.n_estimators, CURVE_POINTS).astype(int))
    score = lambda data, n: evaluate(data[TARGET], predict_lightgbm(model, data, num_iteration=n))["qlike"]
    return pd.DataFrame([{"trees": n, "train": score(train, n), "valid": score(valid, n)} for n in trees])


def daily_bootstrap(test: pd.DataFrame, predictions: dict, repeats: int = 1000) -> pd.DataFrame:
    """95-відсоткові інтервали метрик: вибираються цілі дні, бо сусідні години залежні."""
    from .metrics import qlike
    days, codes = np.unique(test.index.floor("1D"), return_inverse=True)
    samples = np.random.default_rng(0).integers(0, len(days), (repeats, len(days)))
    counts = np.bincount(codes)
    rows = []
    for name, predicted in predictions.items():
        for metric, values in {"qlike": qlike(test[TARGET], predicted), "rmse": (predicted - test[TARGET].to_numpy()) ** 2}.items():
            sums = np.bincount(codes, weights=values)
            means = sums[samples].sum(1) / counts[samples].sum(1)
            if metric == "rmse":
                means = np.sqrt(means)
            rows.append({"model": name, "metric": metric, "low": np.quantile(means, 0.025), "high": np.quantile(means, 0.975)})
    return pd.DataFrame(rows)


def latency(model, tables: HourTables, network: Gru, test: pd.DataFrame, repeats: int = 300) -> dict:
    """Час одного прогнозу в мілісекундах, медіана."""
    def measure(action):
        times = []
        for i in range(repeats):
            row = test.iloc[[i]]
            started = time.perf_counter()
            action(row)
            times.append((time.perf_counter() - started) * 1000)
        return float(np.median(times))
    return {"lightgbm": measure(lambda row: predict_lightgbm(model, row)), "gru": measure(network.predict)}


def save_model(version: str, model: lgb.LGBMRegressor, residuals: np.ndarray, scores: dict, train: pd.DataFrame) -> dict:
    """Зберігає файл моделі, параметри та картку й повертає їхні хеші."""
    folder = MODEL_DIR / version
    folder.mkdir(parents=True, exist_ok=True)
    artifact = folder / "model.txt"
    model.booster_.save_model(artifact)
    low, high = np.quantile(residuals, INTERVAL)
    meta = {"version": version, "features": model.feature_name_, "interval": [float(low), float(high)],
            "ranges": {name: [float(v) for v in train[name].quantile([0.001, 0.999])] for name in model.feature_name_},
            "train_end": f"{train.index.max():%Y-%m-%d %H:%M}", "rows": len(train)}
    (folder / "meta.json").write_text(json.dumps(meta, indent=2))
    (folder / "card.md").write_text(card(meta, scores), encoding="utf-8")
    digest = lambda name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
    return {"artifactHash": digest("model.txt"), "cardHash": digest("card.md")}


def card(meta: dict, scores: dict) -> str:
    number = lambda value: f"{value:.3f}".replace(".", ",")
    ours, garch, har = scores["lightgbm"], scores["garch"], scores["har"]
    return f"""# Картка моделі {meta['version']}

**Призначення.** Прогноз волатильності наступної години для BTC/USDT, ETH/USDT і SOL/USDT. За прогнозом контракт `FeeController` обчислює комісію пулу.

**Тип.** Градієнтний бустинг LightGBM, гамма-регресія дисперсії (втрата QLIKE).

**Навчальні дані.** Хвилинні свічки Binance від 1 січня 2023 року до {meta['train_end']} UTC, {meta['rows']} погодинних рядків, {len(meta['features'])} ознак. Час рядка – кінець години, після якої робиться прогноз.

**Перевірка.** П'ять часових фолдів для підбору параметрів і окремий тестовий період від {TEST_START}.

| Метрика на тесті | Модель | HAR | GARCH(1,1) |
| --- | --- | --- | --- |
| QLIKE | {number(ours['qlike'])} | {number(har['qlike'])} | {number(garch['qlike'])} |
| RMSE логарифма | {number(ours['rmse'])} | {number(har['rmse'])} | {number(garch['rmse'])} |
| MAE логарифма | {number(ours['mae'])} | {number(har['mae'])} | {number(garch['mae'])} |
| R² | {number(ours['r2'])} | {number(har['r2'])} | {number(garch['r2'])} |

**Можна використовувати** для повільного керування комісією навчального пулу, коли прогноз обмежено межами та кроком.

**Не можна використовувати** для торгівлі, оцінки ризику портфеля, інших активів чи інших інтервалів.

**Обмеження.**
- Модель не бачить новин, тому перша година різкого руху майже завжди недооцінена.
- Якість нижча для годин із дуже малою або дуже великою волатильністю.
- Дані однієї біржі: її збій або маніпуляція ціною потрапляють у прогноз.
- Поведінка ринку змінюється, тому модель потрібно перевіряти на дрейф і перенавчати.

**Дата навчання.** {date.today():%d.%m.%Y}
"""


def main(version: str = "lightgbm-1.0.0") -> None:
    torch.set_num_threads(THREADS)
    data = build_dataset()
    history, test = final_split(data)
    tables = HourTables()

    folds, parts = [], []
    for number, (train, valid) in enumerate(walk_forward(history), 1):
        last = number == len(FOLDS)
        predictions, _, fitted = fit_all(train, valid, tables, curves=last)
        folds += [{"fold": number, "model": name, **evaluate(valid[TARGET], values)} for name, values in predictions.items()]
        parts.append(valid[["symbol", TARGET]].assign(split="valid", **predictions))
        if last:
            boosting_curve(fitted["lightgbm"], train, valid).to_csv(RESULTS_DIR / "curve_lightgbm.csv", index=False)
            pd.DataFrame(fitted["gru"].history).to_csv(RESULTS_DIR / "curve_gru.csv", index=False)
        print(f"фолд {number}:", {row["model"]: round(row["qlike"], 4) for row in folds[-len(MODELS):]}, flush=True)
    pd.DataFrame(folds).to_csv(RESULTS_DIR / "folds.csv", index=False)

    predictions, seconds, fitted = fit_all(history, test, tables)
    parts.append(test[["symbol", TARGET]].assign(split="test", **predictions))
    everything = pd.concat(parts)
    everything.to_parquet(RESULTS_DIR / "predictions.parquet")
    scores = {name: evaluate(test[TARGET], values) for name, values in predictions.items()}

    valid = everything[everything["split"] == "valid"]
    hashes = save_model(version, fitted["lightgbm"], (valid[TARGET] - valid["lightgbm"]).to_numpy(), scores, history)
    torch.save(snapshot(fitted["gru"]), RESULTS_DIR / "gru.pt")
    milliseconds = latency(fitted["lightgbm"], tables, fitted["gru"], test)
    size = {"lightgbm": (MODEL_DIR / version / "model.txt").stat().st_size, "gru": fitted["gru"].size()}
    summary = [{"model": name, **scores[name], "train_seconds": seconds[name], "predict_ms": milliseconds.get(name), "bytes": size.get(name)} for name in MODELS]
    pd.DataFrame(summary).to_csv(RESULTS_DIR / "test.csv", index=False)
    daily_bootstrap(test, predictions).to_csv(RESULTS_DIR / "test_intervals.csv", index=False)
    low, high = json.loads((MODEL_DIR / version / "meta.json").read_text())["interval"]
    error = test[TARGET] - predictions["lightgbm"]
    (RESULTS_DIR / "model.json").write_text(json.dumps({"version": version, **hashes, "coverage": float(((error >= low) & (error <= high)).mean()), "test_rows": len(test)}, indent=2))
    print(pd.DataFrame(summary).round(4).to_string())


if __name__ == "__main__":
    main(*sys.argv[1:])
