"""Досліди з моделями: python experiments/models.py significance|robustness|size|versions

Навчання завжди закінчується до тестового періоду, оцінка – на тестових даних від 1 лютого 2026 року.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
from dexfee.config import RESULTS_DIR  # noqa: E402
from dexfee.features import FEATURES, TARGET, build_dataset  # noqa: E402
from dexfee.metrics import evaluate, qlike  # noqa: E402
from dexfee.models import fit_lightgbm, predict_lightgbm  # noqa: E402
from dexfee.split import final_split, walk_forward  # noqa: E402
from dexfee.train import read_params, save_model  # noqa: E402

OUT = ROOT / "experiments/results"
REPEATS = 5
CALENDAR = ["hour_sin", "hour_cos", "weekend", "pair"]
VOLUME = ["volume", "trades", "taker"]  # на ці ознаки торгівлею із собою вплинути найлегше


def diebold_mariano(difference: pd.Series, lags: int = 24) -> tuple[float, float]:
    """Тест рівності втрат. Дисперсія середнього враховує залежність сусідніх годин (Ньюї – Вест)."""
    values = difference.to_numpy()
    n, centered = len(values), values - values.mean()
    variance = centered @ centered / n
    for lag in range(1, lags + 1):
        variance += 2 * (1 - lag / (lags + 1)) * (centered[lag:] @ centered[:-lag]) / n
    statistic = values.mean() / np.sqrt(variance / n)
    return statistic, 2 * stats.norm.sf(abs(statistic))


def significance() -> None:
    table = pd.read_parquet(RESULTS_DIR / "predictions.parquet")
    table = table[table["split"] == "test"]
    rows = []
    for name in ["last", "garch", "har", "gru"]:
        loss = pd.Series(qlike(table["target"], table[name]) - qlike(table["target"], table["lightgbm"]), index=table.index)
        # Три пари в ту саму годину залежні, тому спершу усереднюються.
        statistic, p = diebold_mariano(loss.groupby(level=0).mean())
        rows.append({"model": name, "difference": loss.mean(), "relative": loss.mean() / qlike(table["target"], table[name]).mean(), "statistic": statistic, "p": p})
    result = pd.DataFrame(rows).sort_values("p")
    # Поправка Холма на чотири порівняння.
    result["p_holm"] = (result["p"] * np.arange(len(result), 0, -1)).cummax().clip(upper=1)
    result.to_csv(OUT / "significance.csv", index=False)
    print(result.round(5).to_string())


def robustness() -> None:
    history, test = final_split(build_dataset())
    model = fit_lightgbm(history, **read_params("lightgbm"))
    numeric = [name for name in FEATURES if name not in CALENDAR]
    spread, rows = history[numeric].std(), []

    def record(kind, level, repeat, data, target):
        rows.append({"kind": kind, "level": level, "repeat": repeat, **evaluate(target, predict_lightgbm(model, data))})

    for repeat in range(REPEATS):
        random = np.random.default_rng(repeat)
        for level in [0, 0.1, 0.25, 0.5, 1.0]:
            noisy = test.copy()
            noisy[numeric] += random.normal(0, 1, (len(test), len(numeric))) * spread.to_numpy() * level
            record("noise", level, repeat, noisy, test[TARGET])
        for level in [0, 0.05, 0.2, 0.5]:
            holes = test.copy()
            holes[numeric] = holes[numeric].mask(random.random((len(test), len(numeric))) < level)
            record("missing", level, repeat, holes, test[TARGET])
    for hours in [0, 1, 2, 4, 8]:  # джерело даних відстало
        late = test.copy()
        late[numeric] = test.groupby("symbol")[numeric].shift(hours)
        late = late.dropna()
        record("delay", hours, 0, late, late[TARGET])
    pd.DataFrame(rows).to_csv(OUT / "robustness.csv", index=False)
    print(pd.DataFrame(rows).groupby(["kind", "level"])["qlike"].agg(["mean", "std"]).round(4).to_string())


def spike(data: pd.DataFrame, move: float) -> pd.DataFrame:
    """Зловмисник смикає ціну на move і повертає її назад протягом останньої чверті години."""
    changed, extra = data.copy(), 2 * move**2
    variance, late = np.exp(2 * data["vol_1"]), np.exp(2 * data["vol_15m"]) / 4
    changed["vol_1"] = 0.5 * np.log(variance + extra)
    changed["vol_15m"] = 0.5 * np.log(4 * (late + extra))
    for name, hours in {"vol_24": 24, "vol_168": 168}.items():
        changed[name] += (changed["vol_1"] - data["vol_1"]) / hours
    changed["range_1"] = np.maximum(data["range_1"], move)
    changed["downside"] = (data["downside"] * variance + move**2) / (variance + extra)
    return changed


def wash(data: pd.DataFrame, times: float) -> pd.DataFrame:
    """Зловмисник торгує сам із собою й множить обсяг та кількість угод години."""
    changed = data.copy()
    for name in ["volume", "trades"]:
        changed[name] += np.log(times) - np.log1p((times - 1) * np.exp(data[name]) / 168)
    return changed


def versions() -> None:
    """Версія 1.1.0 без ознак обсягу проти 1.0.0: якість і стійкість до підроблених даних."""
    history, test = final_split(build_dataset())
    params, reduced = read_params("lightgbm"), [name for name in FEATURES if name not in VOLUME]
    models = {"1.0.0": fit_lightgbm(history, **params), "1.1.0": fit_lightgbm(history, reduced, **params)}
    scores = {name: evaluate(test[TARGET], predict_lightgbm(model, test)) for name, model in models.items()}

    folds, residuals = [], []
    for number, (train, valid) in enumerate(walk_forward(history), 1):
        predicted = predict_lightgbm(fit_lightgbm(train, reduced, **params), valid)
        folds.append({"version": "1.1.0", "fold": number, **evaluate(valid[TARGET], predicted)})
        residuals.append(valid[TARGET] - predicted)
    known = pd.read_csv(RESULTS_DIR / "test.csv").set_index("model")
    save_model("lightgbm-1.1.0", models["1.1.0"], np.concatenate(residuals), {"lightgbm": scores["1.1.0"], **known.loc[["har", "garch"]].to_dict("index")}, history)
    old = pd.read_csv(RESULTS_DIR / "folds.csv").query("model == 'lightgbm'").assign(version="1.0.0").drop(columns="model")
    pd.concat([old, pd.DataFrame(folds), pd.DataFrame([{"version": name, "fold": "test", **score} for name, score in scores.items()])]).to_csv(OUT / "versions.csv", index=False)

    loss = pd.Series(qlike(test[TARGET], predict_lightgbm(models["1.1.0"], test)) - qlike(test[TARGET], predict_lightgbm(models["1.0.0"], test)), index=test.index)
    print("різниця QLIKE 1.1.0 − 1.0.0:", loss.mean(), "тест:", diebold_mariano(loss.groupby(level=0).mean()))

    rows, eth = [], test[test["symbol"] == "ETHUSDT"]
    for version, model in models.items():
        clean = predict_lightgbm(model, eth)
        for kind, levels, change in [("wash", [1, 2, 5, 10, 30], wash), ("spike", [0, 0.0025, 0.005, 0.01, 0.02], spike)]:
            for level in levels:
                ratio = np.exp(predict_lightgbm(model, change(eth, level)) - clean)
                rows.append({"version": version, "attack": kind, "level": level, "median": np.median(ratio), "p5": np.quantile(ratio, 0.05), "p95": np.quantile(ratio, 0.95)})
    pd.DataFrame(rows).to_csv(OUT / "attacks_model.csv", index=False)
    print(pd.DataFrame(scores).T.round(4).to_string(), pd.DataFrame(rows).round(3).to_string(), sep="\n")


def size() -> None:
    history, test = final_split(build_dataset())
    rows, end = [], history.index.max()
    for months in [1, 2, 4, 8, 16, 37]:
        train = history[history.index > end - pd.DateOffset(months=months)]
        for repeat in range(REPEATS):
            scores = evaluate(test[TARGET], predict_lightgbm(fit_lightgbm(train, **{**read_params("lightgbm"), "random_state": repeat}), test))
            rows.append({"months": months, "rows": len(train), "repeat": repeat, **scores})
        print(rows[-1], flush=True)
    pd.DataFrame(rows).to_csv(OUT / "size.csv", index=False)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    {"significance": significance, "robustness": robustness, "size": size, "versions": versions}[sys.argv[1]]()
