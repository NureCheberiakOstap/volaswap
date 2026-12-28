"""Графіки газу й вартості: python scripts/charts.py (після npm run gas і npm run scenario)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml"))
import matplotlib.pyplot as plt
from dexfee import style

RESULTS = ROOT / "chain" / "results"
ETH_USD = 1665.49  # закриття 30.11.2026 у наборі даних проєкту
# Ціни газу 27.12.2026 (chaingate.dev), gwei; 20 gwei – умовний період завантаженості.
PRICES = {"Ethereum, 20 gwei": 20, "Ethereum, 0,126 gwei": 0.126, "Arbitrum, 0,020 gwei": 0.020, "Base, 0,0097 gwei": 0.0097}


def gas_chart(gas: dict) -> None:
    names = sorted((n for n in gas["after"] if "розгортання" not in n), key=lambda n: gas["after"][n])
    fig, ax = plt.subplots(figsize=(9, 8))
    for offset, key, color, label in [(0.2, "before", "#b9c2cc", "до оптимізації"), (-0.2, "after", style.BLUE, "після оптимізації")]:
        values = [gas[key][n] / 1000 for n in names]
        ax.barh([i + offset for i in range(len(names))], values, height=0.36, color=color, label=label)
        for i, value in enumerate(values):
            ax.text(value + 1.5, i + offset, f"{value:.1f}".replace(".", ","), va="center", fontsize=8.5, color=style.MUTED)
    ax.set_yticks(range(len(names)), names)
    ax.set_xlabel("Газ, тис.")
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right")
    fig.savefig(ROOT / "docs/img/gas.png")


def cost_chart(scenario: dict, gas: dict) -> None:
    after = gas["after"]
    items = {
        "Один обмін": after["swap"],
        "Головний сценарій": scenario["total"],
        "Оракул за місяць\n(720 прогнозів)": 720 * (after["submitForecast"] + after["applyForecast"]),
    }
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.2), sharey=True)
    for ax, (title, units) in zip(axes, items.items()):
        usd = [units * price * 1e-9 * ETH_USD for price in PRICES.values()]
        ax.scatter(usd, list(PRICES), s=90, color=[style.BLUE, style.BLUE, style.ORANGE, style.AQUA], zorder=3)
        for i, value in enumerate(usd):
            digits = 5 if value < 0.01 else 3 if value < 1 else 2
            ax.text(value * 1.8, i, f"${value:.{digits}f}".replace(".", ","), va="center", fontsize=9)
            print(title.replace("\n", " "), list(PRICES)[i], units, f"{units * list(PRICES.values())[i] * 1e-9:.8f} ETH", f"${value:.6f}")
        ax.set_xscale("log")
        ax.set_xlim(min(usd) / 3, max(usd) * 60)
        ax.set_title(title)
        ax.set_xlabel("Долари США, логарифмічна шкала")
        ax.margins(y=0.15)
    axes[0].invert_yaxis()
    fig.savefig(ROOT / "docs/img/l2_cost.png")


if __name__ == "__main__":
    style.apply()
    gas_data = json.loads((RESULTS / "gas.json").read_text())
    gas_chart(gas_data)
    cost_chart(json.loads((RESULTS / "scenario-localhost.json").read_text()), gas_data)
