"""Графіки до звіту: python -m dexfee.figures"""
import json

import lightgbm as lgb
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

from . import style
from .config import MODEL_DIR, RESULTS_DIR, ROOT
from .features import FEATURES, LABELS, build_dataset
from .metrics import qlike
from .split import final_split

OUT = ROOT.parent / "docs/img"
NAMES = {"last": "Останнє значення", "garch": "GARCH(1,1)", "har": "HAR", "lightgbm": "LightGBM", "gru": "GRU"}
COLORS = {"last": "#9aa5b1", "garch": style.YELLOW, "har": style.AQUA, "lightgbm": style.BLUE, "gru": style.ORANGE}
RULES = {"standard": "Стала 0,30 %", "static": "Найкраща стала", "last": "За останньою годиною", "garch": "За GARCH", "har": "За HAR",
         "lightgbm": "За LightGBM", "gru": "За GRU", "perfect": "За справжнім майбутнім"}
MONTHS = ["січ", "лют", "бер", "кві", "тра", "чер", "лип", "сер", "вер", "жов", "лис", "гру"]


def comma(value: float, digits: int = 3) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def save(fig, name: str) -> None:
    fig.savefig(OUT / f"{name}.png")
    plt.close(fig)


def curves() -> None:
    boosting, network = pd.read_csv(RESULTS_DIR / "curve_lightgbm.csv"), pd.read_csv(RESULTS_DIR / "curve_gru.csv")
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8), layout="constrained")
    for ax, table, x, title, label in [(axes[0], boosting, "trees", "LightGBM", "Кількість дерев"), (axes[1], network, "epoch", "GRU", "Епоха")]:
        ax.plot(table[x], table["train"], color="#9aa5b1", label="навчальні дані")
        ax.plot(table[x], table["valid"], color=style.BLUE, label="перевірка, фолд 5")
        ax.set(title=title, xlabel=label, ylabel="QLIKE")
        ax.legend()
    axes[0].set_ylim(0, boosting[["train", "valid"]].iloc[2:].max().max() * 1.1)
    save(fig, "m_curves")


def prediction_vs_actual(test: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6), layout="constrained", width_ratios=[1, 1.6])
    ax, limits = axes[0], (-7.6, -2.8)
    image = ax.hexbin(test["lightgbm"], test["target"], gridsize=55, extent=(*limits, *limits), cmap=style.SEQUENTIAL, bins="log", mincnt=1)
    ax.plot(limits, limits, color=style.INK, lw=1, ls="--")
    ticks = np.log([0.001, 0.003, 0.01, 0.03])
    labels = ["0,1", "0,3", "1", "3"]
    ax.set(xlim=limits, ylim=limits, xticks=ticks, xticklabels=labels, yticks=ticks, yticklabels=labels, title="Усі тестові години, три пари",
           xlabel="Прогноз, % за годину", ylabel="Факт, % за годину")
    fig.colorbar(image, ax=ax, label="Кількість годин")
    ax = axes[1]
    eth = test[test["symbol"] == "ETHUSDT"]
    peak = eth["target"].rolling(24).mean().idxmax()
    window = eth[peak - pd.Timedelta(days=5):peak + pd.Timedelta(days=3)]
    ax.plot(window.index, 100 * np.exp(window["target"]), color="#9aa5b1", lw=1.4, label="факт")
    ax.plot(window.index, 100 * np.exp(window["lightgbm"]), color=style.BLUE, lw=1.8, label="прогноз")
    ax.set(title="ETH/USDT навколо найбурхливішої доби", ylabel="Волатильність, % за годину")
    ax.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter("%d.%m"))
    ax.legend()
    save(fig, "m_prediction")


def residuals(test: pd.DataFrame, meta: dict) -> None:
    error = test["target"] - test["lightgbm"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.9), layout="constrained")
    ax = axes[0]
    ax.hist(error, bins=80, range=(-1.5, 2), color=style.BLUE, density=True)
    for value, text in zip(meta["interval"], ["10 %", "90 %"]):
        ax.axvline(value, color=style.INK, lw=1.2, ls="--")
        ax.text(value, ax.get_ylim()[1] * 0.96, f" {text}", fontsize=9)
    ax.set(title="Розподіл залишків", xlabel="ln(факт / прогноз)", ylabel="Щільність")
    (theory, ordered), (slope, intercept, _) = stats.probplot(error, dist="norm")
    keep = np.unique(np.r_[np.linspace(0, len(ordered) - 1, 800).astype(int), np.arange(50), np.arange(len(ordered) - 50, len(ordered))])
    axes[1].plot(theory, intercept + slope * theory, color=style.INK, lw=1, ls="--")
    axes[1].scatter(theory[keep], ordered[keep], s=9, color=style.BLUE)
    axes[1].set(title="Порівняння з нормальним розподілом", xlabel="Теоретичні квантилі", ylabel="Залишки")
    save(fig, "m_residuals")


def importance(rows: pd.DataFrame, booster: lgb.Booster) -> None:
    sample = rows.sample(3000, random_state=0)
    values = booster.predict(sample[FEATURES], pred_contrib=True)[:, :-1] / 2  # внесок у логарифм волатильності
    order = np.argsort(np.abs(values).mean(0))
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 5.4), layout="constrained", sharey=True, width_ratios=[1, 1.5])
    axes[0].barh(range(len(order)), np.abs(values).mean(0)[order], color=style.BLUE, height=0.65)
    axes[0].set_yticks(range(len(order)), [LABELS[FEATURES[i]] for i in order])
    axes[0].set(title="Середній внесок за модулем", xlabel="|SHAP|, логарифм волатильності")
    random = np.random.default_rng(0)
    for row, i in enumerate(order):
        rank = sample[FEATURES[i]].rank(pct=True)
        dots = axes[1].scatter(values[:, i], row + random.uniform(-0.3, 0.3, len(sample)), c=rank, cmap=style.DIVERGING, s=3)
    axes[1].axvline(0, color=style.AXIS, lw=1)
    axes[1].set(title="Внесок у кожному з 3000 прогнозів", xlabel="SHAP, логарифм волатильності")
    fig.colorbar(dots, ax=axes[1], label="Значення ознаки: мале → велике", ticks=[])
    for ax in axes:
        ax.grid(axis="y", visible=False)
    save(fig, "m_importance")


def comparison() -> None:
    folds, test = pd.read_csv(RESULTS_DIR / "folds.csv"), pd.read_csv(RESULTS_DIR / "test.csv").set_index("model")
    intervals = pd.read_csv(RESULTS_DIR / "test_intervals.csv").set_index(["metric", "model"])
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), layout="constrained")
    for ax, metric in zip(axes, ["qlike", "rmse"]):
        for i, name in enumerate(NAMES):
            scores = folds[folds["model"] == name][metric]
            low, high = intervals.loc[(metric, name)]
            value = test.loc[name, metric]
            ax.bar(i - 0.2, scores.mean(), 0.36, yerr=scores.std(), color="#b9c2cc", error_kw={"lw": 1.2, "capsize": 3}, label="п'ять фолдів, середнє ± СКВ" if i == 0 else None)
            ax.bar(i + 0.2, value, 0.36, yerr=[[value - low], [high - value]], color=style.BLUE, error_kw={"lw": 1.2, "capsize": 3}, label="тест, 95 % інтервал" if i == 0 else None)
            ax.text(i + 0.2, high + 0.01, comma(value), ha="center", fontsize=9)
        ax.set_xticks(range(len(NAMES)), [name.replace(" ", "\n") for name in NAMES.values()], fontsize=9.5)
        ax.set(title={"qlike": "QLIKE, менше – краще", "rmse": "RMSE логарифма, менше – краще"}[metric])
        ax.grid(axis="x", visible=False)
    fig.legend(*axes[1].get_legend_handles_labels(), loc="outside lower center", ncol=2)
    save(fig, "m_comparison")


def hyperparameters() -> None:
    table = pd.read_csv(RESULTS_DIR / "tuning_lightgbm.csv")
    best = table.loc[table["qlike"].idxmin()]
    table["budget"] = table["learning_rate"] * table["n_estimators"]
    top = table["qlike"].quantile(0.9)
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 3.7), layout="constrained", sharey=True)
    for ax, column, title in zip(axes, ["budget", "num_leaves", "min_child_samples"],
                                 ["Крок × кількість дерев", "Листків у дереві", "Найменше рядків у листку"]):
        ax.scatter(table[column], table["qlike"], s=38, color=style.BLUE, alpha=0.75)
        ax.scatter(table.loc[best.name, column], best["qlike"], s=130, facecolors="none", edgecolors=style.ORANGE, lw=2)
        ax.set(xscale="log", xlabel=title, ylim=(best["qlike"] - 0.001, top))
        ax.xaxis.set_major_formatter(plt.matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}".replace(".", ",")))
        ax.xaxis.set_minor_formatter(plt.matplotlib.ticker.NullFormatter())
    axes[0].set_ylabel("QLIKE, середнє п'яти фолдів")
    save(fig, "m_hyper")


def errors_by_level(test: pd.DataFrame) -> None:
    bins = pd.qcut(test["target"], 10, labels=False)
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.9), layout="constrained")
    for name in ["garch", "har", "lightgbm"]:
        loss = pd.Series(qlike(test["target"], test[name]), index=test.index).groupby(bins.to_numpy()).mean()
        bias = (test[name] - test["target"]).groupby(bins.to_numpy()).mean()
        axes[0].plot(loss.index + 1, loss, marker="o", ms=5, color=COLORS[name], label=NAMES[name])
        axes[1].plot(bias.index + 1, 100 * (np.exp(bias) - 1), marker="o", ms=5, color=COLORS[name], label=NAMES[name])
    axes[1].axhline(0, color=style.AXIS, lw=1)
    axes[0].set(title="Середня втрата", ylabel="QLIKE", xlabel="Десята частина годин: спокійні → бурхливі", xticks=range(1, 11))
    axes[1].set(title="Систематичний зсув", ylabel="Прогноз більший за факт, %", xlabel="Десята частина годин: спокійні → бурхливі", xticks=range(1, 11))
    axes[0].legend()
    save(fig, "m_error_level")


def errors_by_time(test: pd.DataFrame) -> None:
    loss = pd.DataFrame({name: qlike(test["target"], test[name]) for name in ["har", "lightgbm"]}, index=test.index)
    target_hour = test.index + pd.Timedelta(hours=1)
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.8), layout="constrained")
    for name in loss:
        hourly, monthly = loss[name].groupby(target_hour.hour).mean(), loss[name].groupby(target_hour.month).mean().iloc[:11]
        monthly = monthly[monthly.index.isin(range(2, 12))]
        axes[0].plot(hourly.index, hourly, marker="o", ms=4, color=COLORS[name], label=NAMES[name])
        axes[1].plot(range(len(monthly)), monthly, marker="o", ms=5, color=COLORS[name], label=NAMES[name])
    axes[0].set(title="За годиною доби", xlabel="Година, UTC", ylabel="QLIKE", xticks=range(0, 24, 3))
    axes[1].set(title="За місяцем тесту", xlabel="2026 рік", xticks=range(len(monthly)), xticklabels=[MONTHS[m - 1] for m in monthly.index])
    axes[0].legend()
    save(fig, "m_error_time")


def errors_after_jumps(test: pd.DataFrame, rows: pd.DataFrame) -> None:
    """Похибка залежно від того, наскільки волатильність змінилася проти попередньої години."""
    change = (test["target"].to_numpy() - rows["vol_1"].to_numpy())
    edges = np.quantile(change, np.linspace(0, 1, 21))
    group = np.clip(np.digitize(change, edges[1:-1]), 0, 19)
    fig, ax = plt.subplots(figsize=(8.5, 4), layout="constrained")
    for name in ["har", "lightgbm"]:
        loss = pd.Series(qlike(test["target"], test[name])).groupby(group).mean()
        ax.plot(pd.Series(np.exp(change)).groupby(group).median(), loss, marker="o", ms=5, color=COLORS[name], label=NAMES[name])
    ax.axvline(1, color=style.AXIS, lw=1)
    ax.set(xscale="log", xlabel="У скільки разів волатильність змінилася за годину", ylabel="QLIKE")
    ax.set_xticks([0.5, 0.7, 1, 1.5, 2, 3], ["0,5", "0,7", "1", "1,5", "2", "3"])
    ax.xaxis.set_minor_formatter(plt.matplotlib.ticker.NullFormatter())
    ax.legend()
    save(fig, "m_error_jump")


def simulation() -> None:
    """Дохід на тесті відносно найкращої сталої комісії: вище нуля – змінна комісія вигідніша."""
    table = pd.read_csv(RESULTS_DIR / "simulation.csv")
    titles = {"constant": "Однакова чутливість до комісії", "volatility": "Чутливість менша в бурхливі години"}
    shown = {"garch": style.YELLOW, "har": style.AQUA, "lightgbm": style.BLUE, "perfect": style.INK}
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4), layout="constrained", sharey=True)
    for ax, (kind, title) in zip(axes, titles.items()):
        income = table[table["demand"] == kind].pivot(index="elasticity", columns="rule", values="test")
        for rule, color in shown.items():
            gain = 100 * (income[rule] / income["static"] - 1)
            ax.plot(range(len(gain)), gain, marker="o", ms=6, lw=1.6, color=color, label=RULES[rule], ls="--" if rule == "perfect" else "-")
        ax.axhline(0, color=style.MUTED, lw=1)
        ax.set(title=title, xlabel="Еластичність попиту", xticks=range(len(income)), xticklabels=income.index)
    axes[0].set_ylabel("Різниця з найкращою сталою, %")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside lower center", ncol=4, fontsize=10)
    save(fig, "m_simulation")


def main() -> None:
    style.apply()
    table = pd.read_parquet(RESULTS_DIR / "predictions.parquet")
    test = table[table["split"] == "test"]
    _, rows = final_split(build_dataset())
    version = json.loads((RESULTS_DIR / "model.json").read_text())["version"]
    booster = lgb.Booster(model_file=MODEL_DIR / version / "model.txt")
    curves()
    prediction_vs_actual(test)
    residuals(test, json.loads((MODEL_DIR / version / "meta.json").read_text()))
    importance(rows, booster)
    comparison()
    hyperparameters()
    errors_by_level(test)
    errors_by_time(test)
    errors_after_jumps(test, rows)
    simulation()


if __name__ == "__main__":
    main()
