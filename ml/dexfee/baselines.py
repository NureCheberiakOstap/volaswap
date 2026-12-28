"""Базові методи: останнє значення, GARCH(1,1) і лінійна модель HAR."""
import numpy as np
import pandas as pd
from arch import arch_model
from sklearn.linear_model import LinearRegression

HAR = ["vol_1", "vol_24", "vol_168"]


def garch_forecast(returns: pd.Series, train_end: pd.Timestamp) -> tuple[pd.Series, dict]:
    """Логарифм волатильності наступної години за GARCH(1,1).

    Параметри оцінюються лише до train_end, далі дисперсія рекурсивно оновлюється.
    """
    scale = 1 / returns[:train_end].std()  # одинична дисперсія, інакше оптимізатор збивається
    scaled = scale * returns
    model = arch_model(scaled, mean="Zero", vol="GARCH", p=1, q=1, dist="t", rescale=False)
    fitted = model.fit(last_obs=train_end, disp="off")
    omega, alpha, beta = (fitted.params[name] for name in ("omega", "alpha[1]", "beta[1]"))
    values = scaled.to_numpy()
    variance = np.empty(len(values))
    previous = float(values[: 24 * 30].var())
    for i, value in enumerate(values):  # variance[i] – прогноз на годину i + 1
        previous = omega + alpha * value**2 + beta * previous
        variance[i] = previous
    forecast = pd.Series(0.5 * np.log(variance) - np.log(scale), index=returns.index)
    return forecast, fitted.params.to_dict()


def garch_calibrated(forecast: pd.Series, train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Прибирає систематичну різницю між погодинною дохідністю GARCH і хвилинною волатильністю: зсув і нахил з навчальних даних."""
    line = LinearRegression().fit(forecast.reindex(train.index).to_frame("x"), train["target"])
    return line.predict(forecast.reindex(test.index).to_frame("x"))


def har_forecast(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    return LinearRegression().fit(train[HAR], train["target"]).predict(test[HAR])
