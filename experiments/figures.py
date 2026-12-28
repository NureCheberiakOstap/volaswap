"""Графіки ЛР 4 із сирих результатів: python experiments/figures.py"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
from dexfee import style  # noqa: E402

DATA, OUT = ROOT / "experiments/results", ROOT / "docs/img"
GRAY = "#9aa5b1"
ERROR = {"elinewidth": 1.2, "capsize": 3}


def read(name: str) -> pd.DataFrame:
    return pd.read_csv(DATA / f"{name}.csv")


def number(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def save(fig, name: str) -> None:
    fig.savefig(OUT / f"{name}.png")
    plt.close(fig)


def spread(table: pd.DataFrame, by: str, value: str) -> pd.DataFrame:
    return table.groupby(by)[value].agg(["mean", "min", "max", "std"])


def latency() -> None:
    table = read("latency_local")
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.7), layout="constrained")
    instant, blocks = (table[table["mode"] == mode]["seconds"] for mode in ["миттєві блоки", "блоки раз на 12 с"])
    axes[0].hist(instant * 1000, bins=15, color=GRAY, rwidth=0.92)
    axes[0].set(title="Миттєві блоки: лише обробка", xlabel="Мілісекунди", ylabel="Транзакцій")
    axes[1].hist(blocks, bins=np.arange(0, 14.5, 1), color=style.BLUE, rwidth=0.92)
    axes[1].axvline(blocks.quantile(0.95), color=style.INK, ls="--", lw=1.2)
    axes[1].text(blocks.quantile(0.95), axes[1].get_ylim()[1] * 0.95, "95 % ", ha="right", fontsize=9.5)
    axes[1].set(title="Блоки раз на 12 секунд, як в Ethereum", xlabel="Секунди")
    save(fig, "x_latency")


def gas() -> None:
    records, inputs, reading = read("gas_records"), read("gas_input"), read("gas_read")
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.9), layout="constrained")
    for name, color in [("submitForecast", style.BLUE), ("swap", style.ORANGE), ("applyForecast", style.AQUA)]:
        part = spread(records[records["operation"] == name], "records", "gas")
        axes[0].plot(part.index, part["mean"] / 1000, marker="o", ms=5, color=color, label=name)
    axes[0].set(title="Записів у контракті", xscale="log", xlabel="Збережених прогнозів", ylabel="Тисяч газу", ylim=(0, 140))
    axes[0].legend(ncol=2, fontsize=9.5, loc="upper left")
    for name, color in [("registerModel", style.MAGENTA), ("rejectForecast", style.YELLOW)]:
        part = spread(inputs[inputs["operation"] == name], "bytes", "gas")
        axes[1].plot(part.index, part["mean"] / 1000, marker="o", ms=5, color=color, label=name)
    axes[1].set(title="Довжина рядка на вході", xlabel="Байтів", ylabel="Тисяч газу", ylim=(0, None))
    axes[1].legend(fontsize=9.5)
    axes[2].plot(reading["limit"], reading["gas"] / 1e6, marker="o", ms=5, color=style.INK)
    axes[2].set(title="Читання сторінки getForecasts", xlabel="Прогнозів на сторінці", ylabel="Мільйонів газу")
    save(fig, "x_gas")


def load() -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.9), layout="constrained")
    for name, title, color in [("api_1", "API, один процес", style.BLUE), ("api_4", "API, чотири процеси", style.AQUA)]:
        table = read(f"load_{name}")
        for ax, column in zip(axes, ["perSecond", "p95"]):
            part = spread(table, "users", column)
            ax.errorbar(part.index, part["mean"], [part["mean"] - part["min"], part["max"] - part["mean"]], marker="o", ms=5, color=color, label=title, **ERROR)
    axes[1].axhline(300, color=style.INK, ls="--", lw=1.2)
    axes[1].text(200, 306, "вимога Н6", ha="right", va="bottom", fontsize=9.5)
    axes[0].set(title="Пропускна здатність", xlabel="Одночасних користувачів", ylabel="Запитів за секунду", ylim=(0, None))
    axes[1].set(title="95-й процентиль відповіді", xlabel="Одночасних користувачів", ylabel="Мілісекунди", ylim=(0, None))
    axes[0].legend()
    save(fig, "x_load")


def stages() -> None:
    table = read("stages").drop(columns="repeat")
    names = {"features": "Ознаки", "model": "Модель", "explanation": "Пояснення TreeSHAP", "report": "Звіт і хеш", "submit": "Подання", "apply": "Застосування"}
    fig, ax = plt.subplots(figsize=(9, 3.6), layout="constrained")
    ax.boxplot([table[name] for name in names], orientation="horizontal", widths=0.55, patch_artist=True, tick_labels=list(names.values()),
               boxprops={"facecolor": "#cfe2fa", "edgecolor": style.BLUE}, medianprops={"color": style.INK}, whiskerprops={"color": style.BLUE},
               capprops={"color": style.BLUE}, flierprops={"markersize": 4, "markeredgecolor": style.BLUE})
    ax.invert_yaxis()
    ax.set(xscale="log", xlabel="Мілісекунди, логарифмічна шкала")
    ax.xaxis.set_major_formatter(plt.matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}".replace(".", ",")))
    ax.grid(axis="y", visible=False)
    save(fig, "x_stages")


def significance() -> None:
    table = read("significance").sort_values("difference")
    names = {"last": "Останнє значення", "garch": "GARCH(1,1)", "har": "HAR", "gru": "GRU"}
    error = 1.96 * (table["difference"] / table["statistic"]).abs()
    fig, ax = plt.subplots(figsize=(8.5, 2.9), layout="constrained")
    ax.errorbar(table["difference"], range(len(table)), xerr=error, fmt="o", ms=7, color=style.BLUE, **ERROR)
    ax.axvline(0, color=style.INK, lw=1)
    ax.set_yticks(range(len(table)), [names[name] for name in table["model"]])
    ax.set(ylim=(-0.6, len(table) - 0.4), xlabel="QLIKE моделі мінус QLIKE LightGBM, 95 % інтервал")
    save(fig, "x_significance")


def robustness() -> None:
    table = read("robustness")
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 3.7), layout="constrained", sharey=True)
    har = pd.read_csv(ROOT / "ml/results/test.csv").set_index("model").loc["har", "qlike"]
    for ax, (kind, title, label) in zip(axes, [("noise", "Шум", "Частка стандартного відхилення ознаки"), ("missing", "Пропуски", "Частка порожніх значень"), ("delay", "Застарілі дані", "Годин запізнення")]):
        part = spread(table[table["kind"] == kind], "level", "qlike")
        ax.errorbar(part.index, part["mean"], part["std"].fillna(0), marker="o", ms=5, color=style.BLUE, label="LightGBM", **ERROR)
        ax.axhline(har, color=style.AQUA, ls="--", lw=1.4, label="HAR на чистих даних")
        ax.set(title=title, xlabel=label)
    axes[0].set_ylabel("QLIKE на тесті")
    axes[0].legend(fontsize=9.5)
    save(fig, "x_robustness")


def size() -> None:
    part = spread(read("size"), "months", "qlike")
    fig, ax = plt.subplots(figsize=(8, 3.5), layout="constrained")
    ax.errorbar(part.index, part["mean"], [part["mean"] - part["min"], part["max"] - part["mean"]], marker="o", ms=6, color=style.BLUE, **ERROR)
    ax.set(xscale="log", xlabel="Місяців у навчальних даних", ylabel="QLIKE на тесті")
    ax.set_xticks(part.index, part.index)
    ax.xaxis.set_minor_locator(plt.matplotlib.ticker.NullLocator())
    save(fig, "x_size")


def attacks() -> None:
    table = read("attacks_model")
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.8), layout="constrained")
    for ax, (kind, title, label) in zip(axes, [("wash", "Торгівля із самим собою", "У скільки разів завищено обсяг"), ("spike", "Короткий ривок ціни", "Розмір ривка, %")]):
        for version, color in [("1.0.0", style.BLUE), ("1.1.0", style.ORANGE)]:
            part = table[(table["attack"] == kind) & (table["version"] == version)]
            x = part["level"] * (100 if kind == "spike" else 1)
            ax.plot(x, 100 * (part["median"] - 1), marker="o", ms=5, color=color, label=f"версія {version}" + (", без обсягів" if version == "1.1.0" else ""))
            ax.fill_between(x, 100 * (part["p5"] - 1), 100 * (part["p95"] - 1), color=color, alpha=0.13, lw=0)
        ax.set(title=title, xlabel=label)
    axes[0].set_ylabel("Зміна прогнозу, %")
    axes[0].legend()
    save(fig, "x_attacks")


def bars(ax, values: dict[str, float], colors: list[str], text) -> None:
    ax.barh(list(values), list(values.values()), color=colors, height=0.6)
    for i, value in enumerate(values.values()):
        ax.text(value * 1.12, i, text(value), va="center", fontsize=9.5)
    ax.set(xscale="log", xlim=(min(values.values()) / 2, max(values.values()) * 9))
    ax.grid(axis="y", visible=False)
    ax.invert_yaxis()


def centralized() -> None:
    chain, central, delay = read("throughput"), read("load_central"), read("latency_local")
    delay = delay.groupby("mode")["seconds"].median() * 1000
    gas_limit, block, swap = 60e6, 12, 74_150  # ліміт газу блоку Ethereum у жовтні 2026 року
    colors = [style.ORANGE, GRAY, style.BLUE]
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 2.9), layout="constrained")
    bars(axes[0], {"Сервер із базою": central.query("users == 1")["median"].median(), "Локальний вузол": delay["миттєві блоки"], "Блоки раз на 12 с": delay["блоки раз на 12 с"]},
         colors, lambda v: f"{number(v, 0 if v > 100 else 1)} мс")
    axes[0].set(title="Медіана часу обміну", xlabel="Мілісекунди, логарифмічна шкала")
    bars(axes[1], {"Сервер із базою": central.query("users == 200")["perSecond"].mean(), "Локальний вузол": chain.query("users == 200")["perSecond"].mean(), "Уся мережа Ethereum": gas_limit / swap / block},
         colors, lambda v: number(v))
    axes[1].set(title="Обмінів за секунду", xlabel="Логарифмічна шкала")
    save(fig, "x_central")


def swap_cost() -> None:
    """Скільки коштує один обмін у різних мережах. Газ виміряно, ціни газу – з ЛР 2."""
    gas, eth = 74_150, 1665.49
    costs = {"Ethereum, 20 gwei": 20, "Ethereum, 0,126 gwei": 0.126, "Arbitrum, 0,02 gwei": 0.02, "Base, 0,0097 gwei": 0.0097}
    values = [gas * price * 1e-9 * eth for price in costs.values()]
    fig, ax = plt.subplots(figsize=(8.5, 2.9), layout="constrained")
    bars(ax, dict(zip(costs, values)), [GRAY, style.BLUE, style.BLUE, style.BLUE], lambda v: f"{number(v, 4 if v < 0.1 else 2)} дол.")
    ax.set(xlabel="Доларів за один обмін, логарифмічна шкала")
    save(fig, "x_cost")


if __name__ == "__main__":
    style.apply()
    for figure in [latency, gas, load, stages, significance, robustness, size, attacks, centralized, swap_cost]:
        try:
            figure()
        except FileNotFoundError as error:
            print(f"{figure.__name__}: немає {Path(error.filename).name}")
