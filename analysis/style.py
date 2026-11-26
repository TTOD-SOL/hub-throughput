"""Chart colors and matplotlib defaults shared by the stats charts and the report."""

import matplotlib as mpl

mpl.use("Agg")

SURFACE = "#ffffff"
INK = "#191919"
INK_SOFT = "#666666"
GRID = "#e6e6e6"
BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
YELLOW = "#f2a600"
RED = "#ec4647"  # reserved for out-of-control / bad status
MUTED = "#b5b5b5"
SORT_ORDER = ["Preload", "Day", "Twilight", "Night"]
SORT_COLORS = dict(zip(SORT_ORDER, [BLUE, ORANGE, AQUA, YELLOW], strict=True))


def apply() -> None:
    mpl.rcParams.update(
        {
            "figure.facecolor": SURFACE,
            "axes.facecolor": SURFACE,
            "savefig.facecolor": SURFACE,
            "savefig.dpi": 140,
            "savefig.bbox": "tight",
            "font.size": 10,
            "text.color": INK,
            "axes.labelcolor": INK_SOFT,
            "axes.titlecolor": INK,
            "axes.titlesize": 12,
            "axes.titleweight": "bold",
            "axes.titlelocation": "left",
            "axes.edgecolor": GRID,
            "axes.grid": True,
            "axes.axisbelow": True,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "grid.color": GRID,
            "grid.linewidth": 0.8,
            "xtick.color": INK_SOFT,
            "ytick.color": INK_SOFT,
            "lines.linewidth": 2,
            "legend.frameon": False,
        }
    )
