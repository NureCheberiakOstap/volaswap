"""Спільні сталі конвеєра."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
MODEL_DIR = ROOT / "models"
RESULTS_DIR = ROOT / "results"

PAIRS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
FIRST_MONTH = "2023-01"
LAST_MONTH = "2026-11"
SEED = 42

# Часові межі: усе від TEST_START бачить лише фінальна перевірка.
TEST_START = "2026-02-01"
# П'ять перевірок на вікні, що розширюється: навчання до межі, оцінка на трьох місяцях після неї.
FOLDS = ["2024-11-01", "2025-02-01", "2025-05-01", "2025-08-01", "2025-11-01"]
FOLD_MONTHS = 3
