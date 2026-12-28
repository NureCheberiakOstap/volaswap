"""Повторне навчання з тими самими зернами: python experiments/reproduce.py

Порівнює файл LightGBM байт у байт, а метрики GRU – зі збереженими в ml/results/test.csv.
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
from dexfee.config import RESULTS_DIR  # noqa: E402
from dexfee.features import TARGET, build_dataset  # noqa: E402
from dexfee.metrics import evaluate  # noqa: E402
from dexfee.models import THREADS, fit_lightgbm  # noqa: E402
from dexfee.network import Gru, GruConfig, HourTables  # noqa: E402
from dexfee.split import final_split  # noqa: E402
from dexfee.train import read_params  # noqa: E402

torch.set_num_threads(THREADS)
history, test = final_split(build_dataset())
file = Path(tempfile.mkdtemp()) / "model.txt"
fit_lightgbm(history, **read_params("lightgbm")).booster_.save_model(file)
same = hashlib.sha256(file.read_bytes()).hexdigest() == json.loads((RESULTS_DIR / "model.json").read_text())["artifactHash"]
print("LightGBM, файл моделі:", "збігається байт у байт" if same else "ВІДРІЗНЯЄТЬСЯ")
saved = pd.read_csv(RESULTS_DIR / "test.csv").set_index("model").loc["gru"]
scores = evaluate(test[TARGET], Gru(GruConfig(**read_params("gru")), HourTables()).fit(history).predict(test))
for name, value in scores.items():
    print(f"GRU, {name}: було {saved[name]:.6f}, стало {value:.6f}")
