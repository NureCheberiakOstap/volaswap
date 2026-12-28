"""Єдиний вигляд графіків."""
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.ticker import ScalarFormatter

BLUE, ORANGE, AQUA, YELLOW, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
PAIR_COLORS = {"BTCUSDT": BLUE, "ETHUSDT": ORANGE, "SOLUSDT": AQUA}
SEQUENTIAL = LinearSegmentedColormap.from_list("blue", ["#ffffff", "#84b9f3", "#257de0", "#0e3d7e"])
DIVERGING = LinearSegmentedColormap.from_list("diverging", ["#1757ac", "#84b9f3", "#efefef", "#f59a9a", "#b52f30"])


class CommaFormatter(ScalarFormatter):
    """Десяткова кома на осях."""

    def __call__(self, x, pos=None):
        return super().__call__(x, pos).replace(".", ",")


def apply() -> None:
    plt.matplotlib.axis.ScalarFormatter = plt.matplotlib.scale.ScalarFormatter = CommaFormatter
    plt.rcParams.update({
        "figure.dpi": 100, "savefig.dpi": 170, "savefig.bbox": "tight", "font.size": 11,
        "font.family": "DejaVu Sans", "axes.titlesize": 11.5, "axes.titleweight": "bold",
        "axes.titlelocation": "left", "axes.spines.top": False, "axes.spines.right": False,
        "axes.edgecolor": AXIS, "axes.labelcolor": MUTED, "text.color": INK, "xtick.color": MUTED,
        "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.axisbelow": True, "lines.linewidth": 2, "legend.frameon": False,
        "axes.prop_cycle": plt.cycler(color=[BLUE, ORANGE, AQUA, YELLOW, MAGENTA]),
    })
