"""Підбір гіперпараметрів на п'яти часових фолдах: python -m dexfee.tune lightgbm|gru

Тестовий період тут не використовується. Усі перебрані значення записуються в results/tuning_*.csv.
"""
import argparse
import json
import time

import numpy as np
import optuna
import pandas as pd

from .config import RESULTS_DIR, SEED
from .features import TARGET, build_dataset
from .metrics import evaluate
from .models import fit_lightgbm, predict_lightgbm
from .network import Gru, GruConfig, HourTables
from .split import final_split, walk_forward

LIGHTGBM_TRIALS = 40
GRU_GRID = [
    GruConfig(window=12, hidden=32), GruConfig(window=24, hidden=32), GruConfig(window=48, hidden=32),
    GruConfig(window=24, hidden=64), GruConfig(window=48, hidden=64),
    GruConfig(window=24, hidden=64, learning_rate=5e-4), GruConfig(window=24, hidden=64, learning_rate=8e-3),
    GruConfig(window=24, hidden=64, dropout=0.3),
    # Найкращий крок виявився крайнім у сітці, тому її розширено.
    GruConfig(window=24, hidden=64, learning_rate=1.6e-2), GruConfig(window=24, hidden=64, learning_rate=8e-3, epochs=12),
    GruConfig(window=48, hidden=64, learning_rate=8e-3),
]
# Мережа навчається в десятки разів довше, тому для перебору взято перший, середній і останній фолди.
GRU_FOLDS = (0, 2, 4)


def tune_lightgbm(folds) -> dict:
    def objective(trial: optuna.Trial) -> float:
        params = {
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.1, log=True),
            "n_estimators": trial.suggest_int("n_estimators", 100, 900, step=100),
            "num_leaves": trial.suggest_int("num_leaves", 7, 127, log=True),
            "min_child_samples": trial.suggest_int("min_child_samples", 20, 500, log=True),
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.4, 1.0, step=0.1),
            "reg_lambda": trial.suggest_float("reg_lambda", 1e-3, 30, log=True),
        }
        scores = [evaluate(valid[TARGET], predict_lightgbm(fit_lightgbm(train, **params), valid)) for train, valid in folds]
        trial.set_user_attr("qlike_std", float(np.std([score["qlike"] for score in scores], ddof=1)))
        trial.set_user_attr("rmse", float(np.mean([score["rmse"] for score in scores])))
        return float(np.mean([score["qlike"] for score in scores]))

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(sampler=optuna.samplers.TPESampler(seed=SEED))
    study.optimize(objective, n_trials=LIGHTGBM_TRIALS)
    rows = [{"trial": t.number, **t.params, "qlike": t.value, **t.user_attrs, "seconds": t.duration.total_seconds()} for t in study.trials]
    pd.DataFrame(rows).to_csv(RESULTS_DIR / "tuning_lightgbm.csv", index=False, float_format="%.5f")
    return study.best_params


def tune_gru(folds) -> dict:
    tables, rows = HourTables(), []
    for config in GRU_GRID:
        started = time.perf_counter()
        scores = [evaluate(valid[TARGET], Gru(config, tables).fit(train).predict(valid)) for train, valid in (folds[i] for i in GRU_FOLDS)]
        rows.append({**config.__dict__, "qlike": np.mean([s["qlike"] for s in scores]), "rmse": np.mean([s["rmse"] for s in scores]), "seconds": time.perf_counter() - started})
        print(rows[-1], flush=True)
        pd.DataFrame(rows).to_csv(RESULTS_DIR / "tuning_gru.csv", index=False, float_format="%.5f")
    best = min(rows, key=lambda row: row["qlike"])
    return {key: best[key] for key in GruConfig.__dataclass_fields__}


def main(model: str) -> None:
    history, _ = final_split(build_dataset())
    best = {"lightgbm": tune_lightgbm, "gru": tune_gru}[model](list(walk_forward(history)))
    (RESULTS_DIR / f"params_{model}.json").write_text(json.dumps(best, indent=2))
    print(model, best)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["lightgbm", "gru"])
    main(parser.parse_args().model)
