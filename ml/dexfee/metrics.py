"""Метрики прогнозу. Аргументи – логарифми волатильності."""
import numpy as np


def qlike(actual: np.ndarray, predicted: np.ndarray) -> np.ndarray:
    """Втрата QLIKE для дисперсії: 0 – ідеальний прогноз, заниження карається сильніше."""
    ratio = np.exp(2 * (np.asarray(actual) - np.asarray(predicted)))
    return ratio - np.log(ratio) - 1


def evaluate(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    actual, predicted = np.asarray(actual), np.asarray(predicted)
    error = predicted - actual
    return {
        "qlike": float(qlike(actual, predicted).mean()),
        "rmse": float(np.sqrt((error**2).mean())),
        "mae": float(np.abs(error).mean()),
        "r2": float(1 - (error**2).sum() / ((actual - actual.mean()) ** 2).sum()),
    }
