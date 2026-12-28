"""Дохід постачальників ліквідності за різних правил комісії: python -m dexfee.simulate

Імітація йде по хвилинних цінах ETH/USDT. Щохвилини арбітражер підтягує ціну пулу до біржової,
якщо це вигідно після комісії, а звичайні трейдери обмінюють частку пулу, що залежить від комісії.
Дохід рахується відносно портфеля, який тримає ті самі кількості токенів, але обмінює їх за
біржовою ціною. Різниця дорівнює зібраним комісіям мінус втрати від арбітражу (LVR).
"""
import itertools
import json

import numpy as np
import pandas as pd
from numba import njit

from .config import DATA_DIR, RESULTS_DIR
from .features import load_hours

PAIR = "ETHUSDT"
MINUTES_PER_YEAR = 525_600
STANDARD_FEE = 0.003
MAX_STEP = 0.001  # найбільша зміна комісії за годину, як у контракті
DELAY = 3  # хвилин від початку години до застосування прогнозу: подання й пауза на відхилення
TURNOVER = 0.2  # денний обсяг звичайних трейдерів у частках пулу за комісії 0,30 %
ELASTICITIES = [0, 100, 200, 400]  # наскільки швидко обсяг падає зі зростанням комісії

STATIC = [0.0005, 0.001, 0.002, 0.003, 0.004, 0.005, 0.006, 0.008, 0.01]
MIN_FEES = [0.0005, 0.001, 0.0015, 0.002, 0.003]
SENSITIVITIES = [0.1, 0.2, 0.3, 0.4, 0.6, 0.8]
MAX_FEE = 0.01


@njit(cache=True)
def simulate(price, volume, fee, tolerance):
    """Повертає погодинний дохід понад захищений портфель і частки обсягу."""
    x, y = 1.0, price[0]
    income = np.zeros(len(price))
    noise_volume = arbitrage_volume = 0.0
    for t in range(1, len(price)):
        rate, p = fee[t], price[t]
        before = x * price[t - 1] + y
        held = x * (p - price[t - 1])
        k, spot = x * y, y / x
        if p * (1 - rate) > spot:  # ефір у пулі дешевший, ніж на біржі
            target = np.sqrt(k * p * (1 - rate))
            paid = (target - y) / (1 - rate)
            x, y = k / target, y + paid
            arbitrage_volume += paid / before
        elif p < spot * (1 - rate):
            target = np.sqrt(k * (1 - rate) / p)
            paid = (target - x) / (1 - rate)
            y, x = k / target, x + paid
            arbitrage_volume += paid * p / before
        value = x * p + y
        # Звичайні обміни в обидва боки приблизно врівноважені, тому в пулі лишається тільки комісія.
        traded = volume[t] * np.exp(-tolerance[t] * (rate - 0.003)) * value
        x += traded * rate / 2 / p
        y += traded * rate / 2
        noise_volume += traded / value
        income[t] = (x * p + y - before - held) / before
    return income, noise_volume, arbitrage_volume


def load_market(start: str, end: str) -> dict:
    minutes = pd.read_parquet(DATA_DIR / f"{PAIR}_1m.parquet")["close"].astype("float64")
    minutes = minutes[~minutes.index.duplicated()][start:end]
    hours = load_hours(PAIR)
    activity = (hours["quote_volume"] / hours["quote_volume"].rolling(168).mean().shift()).clip(upper=10)
    volatility = np.sqrt(hours["rv"])
    hour = minutes.index.floor("1h")
    return {
        "price": minutes.to_numpy(), "hour": hour, "minute": minutes.index.minute.to_numpy(),
        "volume": TURNOVER / 1440 * activity.reindex(hour).to_numpy(),
        "relative_volatility": (volatility / volatility.rolling(24 * 30).median().shift()).reindex(hour).to_numpy(),
        "volatility": volatility,
    }


def demand(market: dict, elasticity: float, kind: str) -> np.ndarray:
    """Чутливість трейдерів: стала або менша тоді, коли ціна рухається сильніше."""
    constant = np.full(len(market["price"]), float(elasticity))
    return constant if kind == "constant" else constant / np.clip(market["relative_volatility"], 0.25, 4)


def fee_path(market: dict, volatility: pd.Series, minimum: float, sensitivity: float) -> np.ndarray:
    """Комісія кожної хвилини за правилами контракту: межі, крок, затримка застосування.

    volatility індексовано годиною, на яку зроблено прогноз.
    """
    hours = market["hour"].unique()
    target = np.clip(minimum + sensitivity * volatility.reindex(hours).to_numpy(), minimum, MAX_FEE)
    applied, current = np.empty(len(hours)), STANDARD_FEE
    for i, value in enumerate(target):
        if not np.isnan(value):
            current += np.clip(value - current, -MAX_STEP, MAX_STEP)
        applied[i] = current
    previous = np.r_[STANDARD_FEE, applied[:-1]]
    position = hours.get_indexer(market["hour"])
    return np.where(market["minute"] < DELAY, previous[position], applied[position])


def yearly(market: dict, fee: np.ndarray, tolerance: np.ndarray) -> float:
    income, _, _ = simulate(market["price"], market["volume"], fee, tolerance)
    return 100 * income.sum() * MINUTES_PER_YEAR / len(income)


def forecasts(split: str) -> dict[str, pd.Series]:
    """Прогнози для ETH/USDT, індексовані годиною, на яку вони зроблені."""
    table = pd.read_parquet(RESULTS_DIR / "predictions.parquet")
    table = table[(table["symbol"] == PAIR) & (table["split"] == split)]
    table.index = table.index + pd.Timedelta(hours=1)
    return {name: np.exp(table[name]) for name in ["last", "garch", "har", "lightgbm", "gru"]} | {"perfect": np.exp(table["target"])}


def main() -> None:
    valid, test = load_market("2024-11-01", "2026-01-31"), load_market("2026-02-01", "2026-11-30")
    known, future = forecasts("valid"), forecasts("test")
    rows, grid = [], []
    for kind, elasticity in itertools.product(["constant", "volatility"], ELASTICITIES):
        before, after = demand(valid, elasticity, kind), demand(test, elasticity, kind)
        flat = lambda market, value: np.full(len(market["price"]), value)
        static = {value: yearly(valid, flat(valid, value), before) for value in STATIC}
        best = max(static, key=static.get)
        grid += [{"demand": kind, "elasticity": elasticity, "rule": "static", "minimum": v, "sensitivity": 0, "income": r} for v, r in static.items()]
        rows.append({"demand": kind, "elasticity": elasticity, "rule": "standard", "minimum": STANDARD_FEE, "valid": static[STANDARD_FEE], "test": yearly(test, flat(test, STANDARD_FEE), after)})
        rows.append({"demand": kind, "elasticity": elasticity, "rule": "static", "minimum": best, "valid": static[best], "test": yearly(test, flat(test, best), after)})
        for name in known:
            tried = {(m, s): yearly(valid, fee_path(valid, known[name], m, s), before) for m, s in itertools.product(MIN_FEES, SENSITIVITIES)}
            minimum, sensitivity = max(tried, key=tried.get)
            grid += [{"demand": kind, "elasticity": elasticity, "rule": name, "minimum": m, "sensitivity": s, "income": r} for (m, s), r in tried.items()]
            rows.append({"demand": kind, "elasticity": elasticity, "rule": name, "minimum": minimum, "sensitivity": sensitivity, "valid": tried[minimum, sensitivity], "test": yearly(test, fee_path(test, future[name], minimum, sensitivity), after)})
        print(pd.DataFrame(rows[-8:]).round(4).to_string(header=len(rows) == 8), flush=True)
    pd.DataFrame(rows).to_csv(RESULTS_DIR / "simulation.csv", index=False)
    pd.DataFrame(grid).to_csv(RESULTS_DIR / "simulation_grid.csv", index=False)


if __name__ == "__main__":
    main()
